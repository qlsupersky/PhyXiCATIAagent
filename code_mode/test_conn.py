"""Connector regressions. All tests use temporary workspaces and synthetic MCP replies."""
import shutil
import tempfile
import unittest

from catia_conn import server
from conn_core import Connector, ConnectorEngine
from conn_state import State

DOC = r"C:\work\example.CATPart"


class Fixture:
    def __init__(self, config, folder):
        self.calls = config["calls"]
        self.height = 12
        tools = ("connect", "get_active_document_info", "get_parameters", "list_documents",
                 "get_inertia", "plan_run", "pad")
        self.schemas = {"catia-v5": {}}
        for name in ["catia_" + key for key in tools] + ["modeling_status"]:
            self.schemas["catia-v5"][name] = {"name": name, "inputSchema": {"type": "object"}}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def call(self, server, tool, args):
        self.calls.append(tool)
        document = {"type": "CATPart", "path": DOC, "name": "example.CATPart",
                    "bodies": [{"name": "Body", "features": ["Pad"]}]}
        if tool == "catia_plan_run":
            steps = args["steps"]
            self.height = steps[1]["arguments"]["value"]
            return {"structuredContent": {"plan": {"steps": steps, "status": "SUCCEEDED",
                                                   "results": [{"data": {}} for _ in steps]}}}
        return {"structuredContent": {
            "modeling_status": {"gate": {"status": "IDLE"}},
            "catia_connect": "connected", "catia_get_active_document_info": document,
            "catia_get_parameters": [{"name": "height", "value": self.height}],
            "catia_get_inertia": {"volume_mm3": self.height * 100},
            "catia_list_documents": [document], "catia_pad": {"ok": False, "message": "bad profile"}
        }[tool]}


class ConnectorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.calls = []
        self.engine = ConnectorEngine(folder.name, {"calls": self.calls}, shutil.which("node"), backend_factory=Fixture)
        self.addAsyncCleanup(self.engine.aclose)
        self.conn = Connector(self.engine)

    async def test_mcp_surface(self):
        mcp = server(self.conn)
        names = {tool.name for tool in await mcp.list_tools()}
        self.assertTrue({"health", "capture_view", "live_brep", "operation_script_exec",
                         "update_measurement_tolerance", "stage_run", "drafting", "native_pmi"} <= names)
        self.assertEqual(len(await mcp.list_resources()), 2)
        self.assertEqual((await self.conn.health())['backends'], {'catia-v5': 8})
        self.assertFalse(self.calls)

    async def test_fta_sources(self):
        from unittest.mock import AsyncMock
        mcp = server(self.conn)
        self.conn.pmi = AsyncMock(return_value={"ok":True,"count":0,"items":[]})
        for src, op in [("native","list"),("dfm","dfm_list")]:
            await mcp.call_tool("fta_query", {"document_id":DOC,"source":src})
            self.conn.pmi.assert_awaited_with(DOC,op,offset=0,limit=20)
        await self.conn.inspect(DOC)
        await mcp.call_tool("fta_query",{"document_id":DOC})
        self.assertEqual(self.conn.pmi.await_count,2)

    async def test_unified_guest_and_legacy_status(self):
        code = 'await tools.native_modeling.modeling_status({}); return Object.keys(tools);'
        r = await self.conn.script('unified', code, {}, 'javascript', 10000)
        self.assertEqual(r['output'], ['catia_v5'])
        self.assertEqual(self.calls, ['modeling_status', 'catia_connect', 'modeling_status'])
        self.assertEqual(r['last_call']['server'], 'catia-v5')

    async def test_trusted_python_opt_in(self):
        with self.assertRaisesRegex(ValueError, "trusted-python"):
            await self.conn.script("trust", "result = 1", {}, "python", 10000)
        self.assertFalse(self.calls)

    async def test_python_compile_before_dispatch(self):
        self.engine.trusted_python = True
        state = await self.conn.script("syntax", "result = (", {}, "python", 10000)
        self.assertEqual(state["status"], "FAILED")
        self.assertIn("SyntaxError", state["error"])
        self.assertFalse(self.calls)

    async def test_python_sdk_and_duplicate(self):
        self.engine.trusted_python = True
        code = 'print("test")\nresult = sum(cad.get_inertia()["volume_mm3"] for _ in range(args["n"]))'
        state = await self.conn.script("disk", code, {"n": 2}, "python", 10000)
        self.assertEqual(state["output"], {"result": 2400, "stdout": "test\n"})
        duplicate = await self.conn.script("disk", code, {"n": 2}, "python", 10000)
        self.assertTrue(duplicate["cached_no_dispatch"])
        with self.assertRaises(ValueError):
            await self.conn.script("disk", code, {"n": 3}, "python", 10000)
        self.assertEqual(self.calls.count("catia_get_inertia"), 2)

    async def test_python_failure_cannot_continue(self):
        self.engine.trusted_python = True
        state = await self.conn.script("fail", "try:\n cad.pad()\nexcept RuntimeError:\n cad.get_inertia()",
                                       {}, "python", 10000)
        self.assertEqual(state["status"], "FAILED")
        self.assertNotIn("catia_get_inertia", self.calls)

    async def test_script_argument_is_data(self):
        text = '"; throw Error("oops"); //'
        record = await self.conn.script("js", "return args.text;", {"text": text}, "javascript", 10000)
        self.assertEqual(record["output"], text)

    async def test_identity_and_revision(self):
        self.assertEqual((await self.conn.context())["document_id"], DOC)
        with self.assertRaisesRegex(ValueError, "Active document changed"):
            await self.conn.inspect("other")
        a = await self.conn.live(DOC)
        b = await self.conn.live(DOC, a["next_seq"])
        self.assertEqual(a["revision"], b["revision"])
        self.assertEqual(b["events"], [])
        with self.assertRaisesRegex(ValueError, "Stale stage"):
            await self.conn.stage(DOC, "edit", 0, [{"tool": "catia_update_part", "id": "u"}])
        self.assertNotIn("catia_plan_run", self.calls)

    async def test_append_guard_and_measurement(self):
        a = await self.conn.inspect(DOC)
        state = self.conn.state
        state.item(DOC, "V", "measurement", {"target": "volume_mm3", "nominal": 1200,
                                            "plus_tol": 1, "minus_tol": 1})
        self.assertEqual(state.query(DOC)[0]["health"], "pass")
        steps = [{"id": "h", "tool": "catia_set_parameter", "arguments": {"name": "height", "value": 15}}]
        record = await self.conn.stage(DOC, "edit", a["revision"], steps)
        self.assertEqual(record["status"], "SUCCEEDED")
        self.assertGreater(record["new_revision"], a["revision"])
        self.assertTrue((await self.conn.stage(DOC, "edit", a["revision"], steps))["cached_no_dispatch"])
        steps[0]["arguments"]["value"] = 17
        with self.assertRaisesRegex(ValueError, "consumed"):
            await self.conn.stage(DOC, "edit", a["revision"], steps)
        self.assertEqual(self.calls.count("catia_plan_run"), 1)
        activity = [e for e in state.events() if e["event"] == "cad_activity"]
        self.assertEqual([e["data"]["tool"] for e in activity], ["catia_plan_run"])
        self.assertEqual(state.query(DOC)[0]["health"], "fail")
        self.assertEqual(state.lineage(DOC, "height")["observations"][-1]["values"], [12, 15])
        self.assertEqual(State(self.engine.root).read(DOC)["revision"], record["new_revision"])

    async def test_recheck_scoped_to_path_and_revision(self):
        from unittest.mock import AsyncMock
        self.conn.pmi = AsyncMock(return_value={"statuses":{"pass":1},"updated":1})
        self.assertNotIn("dfm",await self.conn.live(DOC,auto_dfm=DOC+".other"))
        first=await self.conn.live(DOC,auto_dfm=DOC)
        self.assertEqual(first["dfm"]["updated"],1)
        self.assertTrue((await self.conn.live(DOC,auto_dfm=True))["dfm"]["cached"])
        self.conn.pmi.assert_awaited_once_with(DOC,"dfm_recheck",write=True,limit=100)
        await self.conn.refresh_dfm(dict(document_id=DOC,revision=first["revision"]+1))
        self.assertEqual(self.conn.pmi.await_count,2)
        self.assertIsNone(await self.conn.refresh_dfm(dict(document_id="sample.CATDrawing")))

    async def test_delayed_stage_only_rechecks_once(self):
        from unittest.mock import AsyncMock,Mock
        self.engine.status=Mock(return_value={"status":"NOT_FOUND"})
        self.engine.start=AsyncMock(return_value={"status":"RUNNING"})
        self.engine.wait_status=AsyncMock(side_effect=[{"status":"RUNNING"},{"status":"SUCCEEDED"}])
        self.engine.catalog=AsyncMock(return_value={"tools":[{"name":"catia_pmi"}]})
        self.conn.inspect=AsyncMock(side_effect=[{"revision":1},{"revision":2,"document_id":DOC}])
        self.conn.refresh_dfm=AsyncMock(return_value={"updated":1})
        r=await self.conn.stage(DOC,"slow",1,[{"id":"u","tool":"catia_update_part"}])
        self.assertEqual(r["dfm"]["updated"],1)
        self.engine.start.assert_awaited_once()
        self.conn.refresh_dfm.assert_awaited_once()

    async def test_stage_cannot_switch_document(self):
        with self.assertRaisesRegex(ValueError, "in-document"):
            await self.conn.stage(DOC, "edit", 1, [{"id": "switch", "tool": "catia_open_document"}])
        self.assertFalse(self.calls)

    async def test_overlay_isolation(self):
        state = self.conn.state
        await self.conn.inspect(DOC)
        state.item(DOC, "A", "annotation", {"text": "human"})
        state.item(DOC, "B", "linter", {"text": "review"})
        with self.assertRaises(ValueError):
            state.item(DOC, "A", "linter", {"text": "invalid"})
        state.item(DOC, "B", delete=True)
        self.assertEqual(state.query(DOC), [{"id": "A", "kind": "annotation", "text": "human"}])
        self.assertEqual(state.events(0, "other"), [])
