"""Document snapshots, change history and local review overlays, shared by UI and MCP."""
from contextlib import contextmanager
import hashlib
import json
import math
import sqlite3
import time


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def changes(before, after):
    def index(state):
        values = {}
        doc = state.get("document", {})
        for body in doc.get("bodies", []):
            for name in body["features"]:
                key = body["name"] + "/" + name
                values[key] = values.get(key, 0) + 1
        for item in state.get("parameters", []):
            values[item["name"]] = item["value"]
        return values
    left, right = index(before), index(after)
    return {"added": sorted(right.keys() - left.keys()), "removed": sorted(left.keys() - right.keys()),
            "changed": {key: [left[key], right[key]] for key in sorted(left.keys() & right.keys())
                        if left[key] != right[key]}}


class State:
    def __init__(self, root):
        self.path = root / "catia-conn.sqlite"
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS snapshots(
                    doc TEXT PRIMARY KEY, seq INTEGER, digest TEXT, data TEXT);
                CREATE TABLE IF NOT EXISTS events(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, doc TEXT, kind TEXT, ts REAL, data TEXT);
                CREATE INDEX IF NOT EXISTS event_doc ON events(doc,seq);
                CREATE TABLE IF NOT EXISTS items(
                    doc TEXT, id TEXT, data TEXT, PRIMARY KEY(doc,id));
            """)

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    @staticmethod
    def emit(db, doc, kind, data):
        return db.execute("INSERT INTO events(doc,kind,ts,data) VALUES(?,?,?,?)",
                          (doc, kind, time.time(), canonical(data))).lastrowid

    def record(self, doc, snapshot):
        digest = fingerprint(snapshot)
        with self.transaction() as db:
            previous = db.execute("SELECT seq,digest,data FROM snapshots WHERE doc=?", (doc,)).fetchone()
            if previous and previous[1] == digest:
                return previous[0]
            delta = changes(json.loads(previous[2]) if previous else {}, snapshot)
            seq = self.emit(db, doc, "live_delta", {"digest": digest, **delta})
            db.execute("INSERT OR REPLACE INTO snapshots VALUES(?,?,?,?)",
                       (doc, seq, digest, canonical(snapshot)))
            return seq

    def read(self, doc):
        with self.transaction() as db:
            row = db.execute("SELECT seq,digest,data FROM snapshots WHERE doc=?", (doc,)).fetchone()
        if not row:
            raise ValueError("Inspect the active document first")
        return {"document_id": doc, "revision": row[0], "digest": row[1], **json.loads(row[2])}

    def events(self, since=0, doc=None, limit=100):
        if since < 0 or not 1 <= limit <= 512:
            raise ValueError("Invalid event range")
        with self.transaction() as db:
            rows = db.execute("""SELECT seq,doc,kind,ts,data FROM events
                WHERE seq>? AND (? IS NULL OR doc=?) ORDER BY seq LIMIT ?""",
                              (since, doc, doc, limit)).fetchall()
        return [{"seq": seq, "document_id": name, "event": kind, "time": ts, "data": json.loads(raw)}
                for seq, name, kind, ts, raw in rows]

    def lineage(self, doc, entity):
        if not entity:
            raise ValueError("Specify body/feature or an exact parameter name")
        with self.transaction() as db:
            rows = db.execute("SELECT seq,data FROM events WHERE doc=? AND kind='live_delta' ORDER BY seq",
                              (doc,)).fetchall()
        history = []
        for seq, raw in rows:
            delta = json.loads(raw)
            for kind in ("added", "removed", "changed"):
                if entity in delta[kind]:
                    history.append({"seq": seq, "change": kind,
                                    "values": delta["changed"].get(entity)})
        return {"entity_id": entity, "observations": history, "basis": "snapshot names"}

    def item(self, doc, item_id, kind=None, update=None, delete=False):
        if not item_id or len(item_id) > 128:
            raise ValueError("Specify a local review item ID")
        with self.transaction() as db:
            row = db.execute("SELECT data FROM items WHERE doc=? AND id=?", (doc, item_id)).fetchone()
            existing = json.loads(row[0]) if row else None
            if delete:
                if not existing:
                    raise ValueError("Review item not found")
                db.execute("DELETE FROM items WHERE doc=? AND id=?", (doc, item_id))
                self.emit(db, doc, "removed", {"id": item_id, "kind": existing["kind"]})
                return {"removed": item_id}
            if not update:
                if not existing:
                    raise ValueError("Review item not found")
                return existing
            if not existing and not kind:
                raise ValueError("Review item not found")
            if existing and kind and kind != existing["kind"]:
                raise ValueError("ID already belongs to a different item type")
            item = {**(existing or {"id": item_id, "kind": kind}), **update}
            if item["kind"] == "measurement":
                if not all(math.isfinite(item[k]) for k in ("nominal", "plus_tol", "minus_tol")):
                    raise ValueError("Non-finite target")
                if min(item["minus_tol"], item["plus_tol"]) < 0:
                    raise ValueError("Tolerances are positive magnitudes")
            db.execute("INSERT OR REPLACE INTO items VALUES(?,?,?)", (doc, item_id, canonical(item)))
            self.emit(db, doc, item["kind"] + "_changed", item)
            return item

    def query(self, doc, kind=None):
        snapshot = self.read(doc)
        with self.transaction() as db:
            items = [json.loads(row[0]) for row in db.execute(
                "SELECT data FROM items WHERE doc=? ORDER BY id", (doc,))]
        output = []
        for item in items:
            if kind and item["kind"] != kind:
                continue
            if item["kind"] == "measurement":
                name = item["target"]
                if name in ("volume_mm3", "area_mm2"):
                    actual = snapshot.get("inertia", {}).get(name)
                else:
                    matches = [p["value"] for p in snapshot["parameters"] if p["name"] == name]
                    actual = matches[0] if len(matches) == 1 else None
                item.update(actual=actual, health="unresolved")
                if type(actual) in (int, float) and math.isfinite(actual):
                    delta = actual - item["nominal"]
                    passed = -item["minus_tol"] <= delta <= item["plus_tol"]
                    item.update(delta=delta, health="pass" if passed else "fail")
            output.append(item)
        return output
