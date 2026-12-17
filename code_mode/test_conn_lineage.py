"""Geometric matching, reference persistence and adapter contract tests."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from conn_core import Connector, interactive_config

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catia_review import NativeReview

try:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    from conn_lineage import trace
except ModuleNotFoundError as exc:
    if exc.name != "OCP":
        raise
    trace = None


@unittest.skipUnless(trace, "Requires cadquery-ocp")
class EvidenceTests(unittest.TestCase):
    def setUp(self):
        def face(x1, x2, z=0):
            plane = gp_Pln(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1))
            return BRepBuilderAPI_MakeFace(plane, x1, x2, 0, 10).Face()
        self.full = face(0, 20)
        self.left = face(0, 8)
        self.right = face(8, 20)
        self.moved = face(0, 20, 1)
        self.trimmed = face(10, 20)

    def test_rib_and_removal(self):
        split = trace([self.full], [self.left, self.trimmed], 0)
        merged = trace([self.left, self.trimmed], [self.full], 0)
        self.assertEqual(split["relation"], "split_with_loss")
        self.assertAlmostEqual(split["lost_area_mm2"], 20)
        self.assertEqual(merged["relation"], "merged_with_gain")
        self.assertAlmostEqual(merged["gained_area_mm2"], 20)

    def test_split(self):
        data = trace([self.full], [self.left, self.moved, self.right], 0)
        self.assertEqual(data["relation"], "split")
        self.assertEqual([x["id"] for x in data["targets"]], ["f1", "f3"])

    def test_merge(self):
        data = trace([self.left, self.right], [self.full], 1)
        self.assertEqual(data["relation"], "merged")
        self.assertEqual(data["contributors"], ["f1", "f2"])

    def test_reindex(self):
        data = trace([self.full], [self.moved, self.full], 0)
        self.assertEqual(data["relation"], "coincident")
        self.assertEqual(data["targets"][0]["id"], "f2")

    def test_duplicate_geometry_is_ambiguous(self):
        self.assertEqual(trace([self.full], [self.full, self.full], 0)["relation"], "ambiguous")
        self.assertEqual(trace([self.full, self.full], [self.full], 0)["relation"], "ambiguous")

    def test_moved_unresolved(self):
        self.assertEqual(trace([self.full], [self.moved], 0)["relation"], "unresolved")

    def test_resize_only(self):
        self.assertEqual(trace([self.left], [self.full], 0)["relation"], "partial_overlap")


class ContractTests(unittest.IsolatedAsyncioTestCase):
    def test_custom_backend_kept(self):
        config = {"catia-v5": {"args": ["other.py"]}}
        self.assertEqual(interactive_config(config)["catia-v5"]["args"], ["other.py"])

    def test_enable_once(self):
        config = {"catia-v5": {"args": ["catia_adapter.py", "--upstream", "example"]}}
        args = interactive_config(interactive_config(config))["catia-v5"]["args"]
        self.assertEqual(args[1:], ["--upstream", "example", "--interactive"])

    def test_wrong_document_before_selection(self):
        doc = SimpleNamespace(Path="X", FullName="Y")
        module = NativeReview(SimpleNamespace(app=SimpleNamespace(ActiveDocument=doc)))
        data = module.execute("catia_review", {"action": "clear", "document_id": "Z"})
        self.assertFalse(data["ok"])

    def test_invalid_clip_before_mutation(self):
        viewer = SimpleNamespace(NearLimit=5, FarLimit=8)
        doc = SimpleNamespace(Path="X", FullName="Y", Name="test.CATPart")
        app = SimpleNamespace(ActiveDocument=doc, ActiveWindow=SimpleNamespace(ActiveViewer=viewer))
        data = NativeReview(SimpleNamespace(app=app)).execute(
            "catia_review", {"action": "clip", "mode": 1, "document_id": "Y", "near": 9})
        self.assertFalse(data["ok"])
        self.assertEqual(viewer.NearLimit, 5)

    async def test_changed_or_cross_doc_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            conn = Connector(SimpleNamespace(root=Path(folder)))
            conn.analyze = AsyncMock()
            for key, doc in [("a"*32, r"C:\a"), ("b"*32, r"C:\b")]:
                (conn.assets / (key+".brep.json")).write_text(json.dumps({
                    "document_id": doc, "step_sha256": hashlib.sha256(b"123").hexdigest()}))
                (conn.assets / (key+".stp")).write_bytes(b"123")
            with self.assertRaisesRegex(ValueError, "another document"):
                await conn.trace_face(r"C:\a", "a"*32, "b"*32, "f1")
            (conn.assets / ("a"*32+".stp")).write_bytes(b"altered")
            with self.assertRaisesRegex(ValueError, "digest"):
                await conn.trace_face(r"C:\a", "a"*32, "b"*32, "f1")
            conn.analyze.assert_not_called()
