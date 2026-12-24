"""Whole CATPart native SPA scan and remeasurement of tagged FT&A annotations."""

import hashlib
import itertools
import math
import re
from collections import Counter, defaultdict

import catia_pmi as pmi

# Store the identity in the CATPart itself. Never choose a nearest/similar object.
TAG = re.compile(
    r"^\[DFM:([A-Za-z0-9_-]{1,28}):(info|warning|error)\] "
    r"(diameter|radius|gap) ([0-9.eE+-]+) (?:<|>=) ([0-9.eE+-]+) mm "
    r"\[([a-f0-9.,]+)\] \| (.*)$",
    re.DOTALL,
)


def key(label):
    return hashlib.sha256(label.encode("utf-8")).hexdigest()[:20]


def text(issue, severity, metric, keys, comment):
    op = ">=" if metric["passes"] else "<"
    return (
        f"[DFM:{issue}:{severity}] {metric['rule']} {metric['actual_mm']:.12g} "
        f"{op} {metric['minimum_mm']:.15g} mm [{','.join(keys)}] | {comment}"
    )


def measure(fn, errors, context):
    """Record only a local, definite E_FAIL. Transport and unknown failures propagate."""
    try:
        return fn()
    except Exception as exc:
        hr = getattr(exc, "hresult", None)
        detail = getattr(exc, "excepinfo", None)
        if hr == -2147352567 and detail:
            hr = detail[-1]
        if hr != -2147467259:
            raise
        errors.append(context + " (SPA E_FAIL)")
        return None


def collect(doc, edges=False):
    sel = doc.Selection
    rows = defaultdict(list)
    counts = Counter()
    errors = []
    spa = doc.GetWorkbench("SPAWorkbench")
    bodies = doc.Part.Bodies
    active = [bodies.Item(i) for i in range(1, bodies.Count + 1) if bodies.Item(i).Shapes.Count]
    if not active:
        raise ValueError("No solid features found in Part.Bodies")
    for kind in ["Face", "Edge"] if edges else ["Face"]:
        sel.Clear()
        for body in active:
            sel.Add(body)
        sel.Search("Topology.CGM" + kind + ",sel")
        counts[kind] = sel.Count2
        for i in range(1, sel.Count2 + 1):
            item = sel.Item2(i)
            ref = pmi.reference(doc, item)
            label = ref.DisplayName
            if not label:
                errors.append(f"Unnamed {kind} {i}")
                continue
            m = measure(lambda ref=ref: spa.GetMeasurable(ref), errors, f"{kind} {i}")
            if m is not None:
                code = measure(lambda m=m: m.GeometryName, errors, f"{kind} {i} type")
                if code is not None:
                    rows[key(label)].append(
                        {
                            "ref": ref,
                            "geom": m,
                            "code": code,
                            "kind": kind,
                            "obj": item.Value,
                            "label": label,
                            "index": i,
                        }
                    )
    counts["Bodies"] = len(active)
    if edges and not counts["Edge"]:
        errors.append("No edges returned")
    if not counts["Face"]:
        errors.append("No faces returned")
    if any(len(group) != 1 for group in rows.values()):
        errors.append("Ambiguous native geometry references")
    return {k: v[0] for k, v in rows.items() if len(v) == 1}, dict(counts), errors


def tagged(sets):
    for i in range(1, sets.Count + 1):
        notes = sets.Item(i).Annotations
        for j in range(1, notes.Count + 1):
            note = notes.Item(j)
            if "text" not in note.Type.lower():
                continue
            value = note.Text().Text
            match = pmi.DFM.match(value)
            if match:
                tag = TAG.fullmatch(value)
                if tag:
                    try:
                        actual, limit = float(tag[4]), float(tag[5])
                        valid = (
                            math.isfinite(actual)
                            and actual >= 0
                            and 0 < limit <= 100000
                            and all(re.fullmatch("[a-f0-9]{20}", k) for k in tag[6].split(","))
                        )
                    except ValueError:
                        valid = False
                    if not valid:
                        tag = None
                yield match[1], note, value, tag


def recheck(doc, write, records=None):
    if records is None:
        records = list(tagged(doc.Part.AnnotationSets))
    ids = Counter(row[0] for row in records)
    if any(t for _, _, _, t in records):
        refs, counts, errors = collect(doc, True)
    else:
        refs, counts, errors = {}, {}, []
    items = []
    updated = 0
    for issue, note, old, tag in records:
        item = {"issue_id": issue, "status": "unresolved", "updated": False}
        items.append(item)
        if not tag:
            item["reason"] = "Manual or legacy issue without an exact geometry key"
            continue
        _, severity, rule, old_value, limit, labels, comment = tag.groups()
        keys = labels.split(",")
        if (
            ids[issue] != 1
            or len(keys) != (2 if rule == "gap" else 1)
            or len(set(keys)) != len(keys)
            or note.GetSurfacesCount() != len(keys)
            or not all(k in refs for k in keys)
        ):
            item["reason"] = "Duplicate issue, missing support or changed geometry reference"
            continue
        metric = measure(
            lambda rule=rule, limit=limit, keys=keys: pmi.dfm_check(
                doc, {"rule": rule, "minimum_mm": float(limit)}, [refs[k]["ref"] for k in keys]
            ),
            errors,
            issue,
        )
        if metric is None:
            item["reason"] = "Native measurement unavailable"
            continue
        if not metric.get("ok"):
            item["reason"] = metric["message"]
            continue
        new = text(issue, severity, metric, keys, comment)
        item.update(
            rule=rule,
            previous_mm=float(old_value),
            actual_mm=metric["actual_mm"],
            minimum_mm=float(limit),
            status="pass" if metric["passes"] else "fail",
            changed=new != old,
        )
        if write and old != new:
            if note.Text().Text != old or len(new) > 240:
                item.update(status="unresolved", reason="Text changed or exceeds length limit")
                continue
            note.Text().Text = new
            note.ModifyVisu()
            if note.Text().Text != new:
                raise ValueError("FT&A update readback mismatch. Inspect unsaved annotations.")
            updated += 1
            item["updated"] = True
    return {
        "items": items,
        "count": len(items),
        "updated": updated,
        "coverage": counts,
        "errors": errors,
        "statuses": dict(Counter(i["status"] for i in items)),
    }


def scan(doc, args):
    rules = args.get("rules", {})
    if (
        not rules
        or set(rules) - {"diameter", "radius", "gap"}
        or not all(math.isfinite(x) and 0 < x <= 100000 for x in rules.values())
    ):
        raise ValueError("Provide positive minimum limits in mm")
    objects, counts, errors = collect(doc, "radius" in rules)
    faces = [k for k, row in objects.items() if row["kind"] == "Face"]
    counts.update(touching=0)
    hits = []
    tested = Counter()

    def check(rule, keys, value):
        if not math.isfinite(value) or value < 0:
            errors.append("Invalid measurement " + rule)
            return
        tested[rule] += 1
        if rule == "gap" and value <= 1e-7:
            counts["touching"] += 1
            return
        limit = rules[rule]
        if value >= limit or math.isclose(value, limit, abs_tol=1e-8, rel_tol=1e-10):
            return
        issue = "AUTO-" + key(rule + "|".join(sorted(keys)))[:14]
        hits.append(
            {
                "issue_id": issue,
                "rule": rule,
                "actual_mm": round(value, 9),
                "minimum_mm": limit,
                "refs": keys,
                "targets": [objects[k]["kind"] + str(objects[k]["index"]) for k in keys],
            }
        )

    for k, row in objects.items():
        if row["code"] not in (4, 9):
            continue
        if not ("radius" in rules or ("diameter" in rules and row["kind"] == "Face")):
            continue
        radius = measure(lambda row=row: row["geom"].Radius, errors, "Radius " + k)
        if radius is None:
            continue
        if "radius" in rules:
            check("radius", [k], radius)
        if row["kind"] == "Face" and "diameter" in rules:
            check("diameter", [k], radius * 2)
    if "gap" in rules:
        for k, q in itertools.combinations(faces, 2):
            value = measure(
                lambda k=k, q=q: objects[k]["geom"].GetMinimumDistance(objects[q]["ref"]),
                errors,
                f"Faces {objects[k]['index']}, {objects[q]['index']}",
            )
            if value is not None:
                check("gap", [k, q], value)
    hits.sort(key=lambda i: (i["actual_mm"] / i["minimum_mm"], i["issue_id"]))
    old = list(tagged(doc.Part.AnnotationSets))
    existing = {i for i, _, _, _ in old}
    linked = {
        (tag[3], tuple(sorted(tag[6].split(",")))): (issue, float(tag[5])) for issue, _, _, tag in old if tag
    }
    for hit in hits:
        alias, limit = linked.get((hit["rule"], tuple(sorted(hit["refs"]))), ("", None))
        if alias and limit != hit["minimum_mm"]:
            hit["previous_limit_mm"] = limit
        hit["existing"] = alias or (hit["issue_id"] if hit["issue_id"] in existing else "")
    written = []
    if args.get("write"):
        if errors:
            raise ValueError("Incomplete geometry enumeration. No new annotations")
        if doc.Part.AnnotationSets.Count > 1:
            raise ValueError("Multiple annotation sets. Inspect before adding issues")
        for h in hits:
            if h["existing"]:
                continue
            if len(written) >= args.get("max_notes", 12):
                break
            sel = doc.Selection
            sel.Clear()
            for k in h["refs"]:
                sel.Add(objects[k]["obj"])
            selection = pmi.selected(doc)
            if [key(i["label"]) for i in selection.get("items", [])] != h["refs"]:
                raise ValueError("CATIA selection changed during scan. Inspect prior writes")
            result = pmi.pmi(
                doc,
                {
                    "action": "dfm",
                    "token": selection["token"],
                    "issue_id": h["issue_id"],
                    "rule": h["rule"],
                    "minimum_mm": h["minimum_mm"],
                    "severity": args.get("severity", "warning"),
                    "text": args.get("text", "复核工艺下限及几何尺寸"),
                },
            )
            if not result.get("written"):
                raise ValueError(result.get("message", "Measurement changed before write"))
            written.append(h["issue_id"])
    return {
        "items": hits,
        "count": len(hits),
        "tested": dict(tested),
        "coverage": counts,
        "errors": errors,
        "complete": not errors,
        "written": written,
        "pending": sum(not h["existing"] for h in hits) - len(written),
    }


def execute(doc, args):
    records = list(tagged(doc.Part.AnnotationSets)) if args["action"] == "dfm_recheck" else None
    if records is not None and not any(row[3] for row in records):
        data = recheck(doc, False, records)
        start = args.get("offset", 0)
        data["items"] = data["items"][start : start + args.get("limit", 50)]
        return {"ok": True, **data}
    sel = doc.Selection
    original = [sel.Item2(i).Value for i in range(1, sel.Count2 + 1)]
    try:
        if args["action"] == "dfm_recheck":
            data = recheck(doc, args.get("write", False), records)
        else:
            data = scan(doc, args)
        start = args.get("offset", 0)
        data["items"] = data["items"][start : start + args.get("limit", 50)]
        return {"ok": True, **data}
    except ValueError as exc:
        return pmi.reject(str(exc))
    finally:
        sel.Clear()
        for obj in original:
            sel.Add(obj)
