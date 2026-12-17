"""CATIA-Conn uses the existing durable Code Mode broker and shared CAD gate."""
import asyncio
import json
import math
import ntpath
from pathlib import Path
import re
import sys
import uuid

from conn_state import State, canonical, fingerprint
from engine import Engine, project

PYTHON = "# catia-conn trusted python v1\n"
START = """
const gate = (await tools.native_modeling.modeling_status({})).data.gate.status;
assert(gate === 'IDLE', 'CATIA gate: ' + gate);
const v5 = tools.catia_v5;
await v5.catia_connect({});
"""
DOC = """
const active = async () => (await v5.catia_get_active_document_info({})).data;
const document = await active();
assert(document.path === expectedPath, 'Active document changed');
"""
END = """
assert((await active()).path === expectedPath, 'Document switched during inspection');
return true;
"""


class ConnectorEngine(Engine):
    trusted_python = False

    def worker_command(self, record):
        if record["code"].startswith(PYTHON):
            if not self.trusted_python:
                raise ValueError("Trusted Python is disabled")
            return sys.executable, "-I", "-S", "-X", "utf8", str(Path(__file__).with_name("conn_python.py"))
        return super().worker_command(record)


def unpack(record, name):
    """Only read the broker's recorded response for an internally generated probe."""
    folder = Path(record["evidence_directory"])
    for i in range(1, record["calls"] + 1):
        intent = json.loads((folder / f"{i:03d}-intent.json").read_text(encoding="utf-8"))
        if intent["tool"] == name:
            raw = json.loads((folder / f"{i:03d}-result.json").read_text(encoding="utf-8"))
            reply = project(raw)
            if reply["ok"]:
                return reply["data"]
    raise ValueError(f"Missing successful {name} response")


def path_id(info):
    path = info["path"]
    if not path or path == "unsaved":
        raise ValueError("Document has no unambiguous identity")
    return path


def guarded(doc, body):
    return START + "const expectedPath = " + canonical(doc) + ";\n" + DOC + body + END


class Connector:
    def __init__(self, engine):
        self.engine = engine
        self.state = State(engine.root)
        self.assets = engine.root / "conn-assets"
        self.assets.mkdir(exist_ok=True)
        self.lock = asyncio.Lock()

    async def health(self):
        names = {}
        for server in ("catia-v5", "native-modeling"):
            names[server] = len((await self.engine.catalog(server, []))["tools"])
        return {"backends": names, "trusted_python": getattr(self.engine, "trusted_python", False),
                "workspace": str(self.engine.root), "cad_probe": "use context to check the active CATIA instance"}

    async def script(self, request_id, code, args, language, wait_ms):
        if not code.strip() or not 0 <= wait_ms <= 20000:
            raise ValueError("Provide code and wait_ms between 0 and 20000")
        if language == "python":
            if not getattr(self.engine, "trusted_python", False):
                raise ValueError("Python runs trusted local code. Start with --trusted-python to enable.")
            source = PYTHON + canonical({"code": code, "args": args, "id": request_id})
        elif language == "javascript":
            source = ("const args = JSON.parse(" + canonical(canonical(args)) + ");\n"
                      "const connectorRequestId = " + canonical(request_id) + ";\n" + START + code)
        else:
            raise ValueError("Choose javascript or python")
        state = await self.engine.start(request_id, source)
        if state.get("status") == "RUNNING" and not state.get("cached_no_dispatch"):
            state = await self.engine.wait_status(request_id, wait_ms)
        return {**state, "operation_id": request_id}

    async def probe(self, code):
        request = "conn-" + uuid.uuid4().hex
        state = await self.engine.start(request, code)
        while state["status"] == "RUNNING":
            state = await self.engine.wait_status(request, 20000)
        if state["status"] != "SUCCEEDED":
            reason = (state.get("upstream_failure") or {}).get("message") or state.get("error", "")
            raise ValueError(f"{state['status']} {request} {reason}")
        return state

    async def context(self):
        record = await self.probe(START + """
const docs = (await v5.catia_list_documents({})).data;
if (Array.isArray(docs) && docs.length) await v5.catia_get_active_document_info({});
return Array.isArray(docs) && docs.length > 0;
""")
        docs = unpack(record, "catia_list_documents")
        if docs == "No documents open in CATIA":
            docs = []
        if not isinstance(docs, list):
            raise ValueError("Unexpected document list from CATIA")
        active = unpack(record, "catia_get_active_document_info") if record["output"] else None
        return {"documents": docs, "active": active, "document_id": path_id(active) if active else None}

    async def inspect(self, doc):
        async with self.lock:
            record = await self.probe(guarded(doc, """
if (document.type === 'CATPart') {
    await v5.catia_get_parameters({});
    if (document.bodies.some(body => body.features.length)) await v5.catia_get_inertia({});
}
"""))
            info = unpack(record, "catia_get_active_document_info")
            snapshot = {"document": info, "parameters": [], "inertia": {}}
            if info["type"] == "CATPart":
                params = unpack(record, "catia_get_parameters")
                if isinstance(params, list):
                    snapshot["parameters"] = params
                elif params != "No parameters found":
                    raise ValueError("Unexpected parameter results")
                if any(b["features"] for b in info["bodies"]):
                    snapshot["inertia"] = unpack(record, "catia_get_inertia")
            self.state.record(doc, snapshot)
            return self.state.read(doc)

    async def live(self, doc=None, since=0, include_parameters=False):
        if not doc:
            doc = (await self.context())["document_id"]
        if not doc:
            return {"document_id": None, "events": []}
        snapshot = await self.inspect(doc)
        if not include_parameters:
            snapshot.pop("parameters")
        events = self.state.events(since, doc)
        return {**snapshot, "reviews": self.state.query(doc), "events": events,
                "next_seq": events[-1]["seq"] if events else since}

    async def capture(self, doc, fit=False):
        path = self.assets / (uuid.uuid4().hex + ".jpg")
        body = "await v5.catia_set_view({view:'isometric'});\n" if fit else ""
        await self.probe(guarded(doc, body + "await v5.catia_screenshot({file_path:" + canonical(str(path)) + "});"))
        if not path.is_file() or not 0 < path.stat().st_size <= 8 * 1024 * 1024:
            raise ValueError("Missing or oversized CATIA capture")
        return path.read_bytes()

    async def geometry(self, doc, section=None):
        base = self.assets / uuid.uuid4().hex
        step = base.with_suffix(".stp")
        await self.probe(guarded(doc, """
assert(document.type === 'CATPart', 'Select a CATPart');
await v5.catia_export({format:'step', file_path:""" + canonical(str(step)) + "});"))
        if not step.is_file() or not step.stat().st_size:
            raise ValueError("CATIA did not produce the requested STEP snapshot")
        # OpenCascade may write progress to stdout. Keep MCP stdio isolated.
        child = await asyncio.create_subprocess_exec(
            sys.executable, str(Path(__file__).with_name("conn_geometry.py")), str(step),
            canonical(section), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, error = await asyncio.wait_for(child.communicate(), timeout=180)
        except (TimeoutError, asyncio.CancelledError):
            if child.returncode is None:
                child.kill()
                await child.wait()
            raise
        if child.returncode:
            raise ValueError("STEP analysis failed: " + error.decode(errors="replace")[-480:])
        data = json.loads(base.with_suffix(".json").read_text(encoding="utf-8"))
        info = {"document_id": doc, "source": "CATIA STEP snapshot", "file": str(step), **data}
        if section is None:
            info["snapshot_id"] = base.name
            base.with_suffix(".brep.json").write_text(canonical(info), encoding="utf-8")
        return info

    def brep_snapshot(self, doc, snapshot_id):
        if not re.fullmatch("[0-9a-f]{32}", snapshot_id):
            raise ValueError("Invalid STEP snapshot ID")
        file = self.assets / (snapshot_id + ".brep.json")
        if not file.is_file():
            raise ValueError("STEP snapshot unavailable")
        info = json.loads(file.read_text(encoding="utf-8"))
        if info["document_id"] != doc:
            raise ValueError("Snapshot belongs to another document")
        return info

    def find_faces(self, doc, snapshot_id, surface, radius, normal, target, tolerance, expected):
        if not math.isfinite(tolerance) or tolerance < 0 or expected < 1:
            raise ValueError("Provide a nonnegative tolerance and positive expected count")
        if normal is not None and (len(normal) != 3 or not math.isclose(math.hypot(*normal), 1, abs_tol=1e-6)):
            raise ValueError("Provide a unit plane normal")
        if target is not None and (len(target) != 3 or not all(map(math.isfinite, target))):
            raise ValueError("Provide a face centroid in mm")
        if radius is not None and (not math.isfinite(radius) or radius <= 0):
            raise ValueError("Radius must be positive")
        matches = []
        for face in self.brep_snapshot(doc, snapshot_id)["faces"]:
            if surface and face["surface"] != surface.lower():
                continue
            if radius is not None and abs(face.get("radius_mm", math.inf) - radius) > tolerance:
                continue
            if normal is not None and ("normal" not in face or math.dist(normal, face["normal"]) > 1e-6):
                continue
            if target is not None and math.dist(target, face["center_mm"]) > tolerance:
                continue
            matches.append(face)
        return {"matched": len(matches) == expected, "expected": expected, "count": len(matches),
                "snapshot_id": snapshot_id, "candidates": matches[:20]}

    async def stage(self, doc, stage_id, revision, steps):
        if not ntpath.isabs(doc) or not stage_id.strip() or not 1 <= len(steps) <= 28:
            raise ValueError("Use a saved document, a named stage and 1–28 actions")
        request = "stage-" + fingerprint([ntpath.normcase(doc), stage_id])[:48]
        allowed = ("catia_sketch_", "catia_gsd_")
        supported = {"catia_" + name for name in (
            "create_sketch close_sketch pad pocket shaft groove fillet chamfer hole "
            "rect_pattern circ_pattern user_pattern mirror shell draft thickness "
            "create_parameter set_parameter set_formula update_part get_inertia "
            "list_features get_parameters get_active_document_info").split()}
        for step in steps:
            tool = step["tool"]
            if not tool.startswith(allowed) and tool not in supported:
                raise ValueError("Use only in-document modeling actions in a stage")
        plan = [{"id": "guard", "tool": "catia_get_active_document_info",
                 "expect": [{"path": "/path", "value": doc}]}, *steps,
                {"id": "readback", "tool": "catia_get_active_document_info",
                 "expect": [{"path": "/path", "value": doc}]}]
        source = START + "\nconst stageRevision = " + canonical(revision) + ";\n" + """
const run = await v5.catia_plan_run(""" + canonical({"request_id": request, "steps": plan}) + """);
return {revision:stageRevision, steps:run.data.plan.results.length};
"""
        prior = self.engine.status(request)
        if prior["status"] == "NOT_FOUND":
            current = await self.inspect(doc)
            if current["revision"] != revision:
                raise ValueError(f"Stale stage revision. Current revision {current['revision']}")
        state = await self.engine.start(request, source)
        if state["status"] == "RUNNING":
            state = await self.engine.wait_status(request, 20000)
            if prior["status"] != "NOT_FOUND":
                state["cached_no_dispatch"] = True
        result = {"stage_id": stage_id, "operation_id": request, **state}
        if state["status"] == "SUCCEEDED" and not state.get("cached_no_dispatch"):
            try:
                result["new_revision"] = (await self.inspect(doc))["revision"]
            except ValueError as error:
                result["readback_error"] = str(error)
        return result
