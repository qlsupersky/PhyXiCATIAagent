"""Native-selection guards, geometric primitives and gesture contract."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from jsonschema import validate, ValidationError
import catia_pmi as pmi
from catia_radial import DIRECTIONS, gesture, sector, release_action, is_frame
from catia_review import NativeReview


class PMITest(unittest.TestCase):
    def setUp(self):
        self.doc = MagicMock()
        self.doc.FullName = "C:\\test.CATPart"
        self.doc.Path = "C:\\"
        self.doc.Name = "test.CATPart"
        self.doc.Selection.Count2 = 1
        self.doc.Selection.Item2.return_value = NS(Type="Edge", Reference=NS(DisplayName="edge1"))
        self.doc.Part.AnnotationSets.Count = 0

    def test_binding_changes(self):
        snap = pmi.selected(self.doc)
        self.doc.Selection.Item2.return_value.Reference.DisplayName = "edge2"
        self.assertFalse(pmi.pmi(self.doc, {"action":"note","token":snap["token"],"text":"x"})["ok"])
        self.doc.Part.AnnotationSets.Add.assert_not_called()

    def test_wrong_path(self):
        server = NativeReview(NS(app=NS(ActiveDocument=self.doc)))
        self.assertFalse(server.execute("catia_pmi", {"action":"selection","document_id":"other"})["ok"])

    def test_empty(self):
        self.doc.Selection.Count2 = 0
        self.assertFalse(pmi.pmi(self.doc, {"action":"datum","token":pmi.selected(self.doc)["token"]})["ok"])

    def test_duplicate(self):
        self.doc.Selection.Count2 = 2
        self.assertFalse(pmi.selected(self.doc)["ok"])

    def test_invalid_payloads_no_writes(self):
        token = pmi.selected(self.doc)["token"]
        for action, text in [("note", "   "), ("datum", "ABCD"), ("distance", "")]:
            self.assertFalse(pmi.pmi(self.doc, {"action":action,"text":text,"token":token})["ok"])
        self.doc.Part.UserSurfaces.Generate.assert_not_called()

    def test_whole_sketch(self):
        self.doc.Selection.Item2.return_value.Type = "Sketch"
        token = pmi.selected(self.doc)["token"]
        self.assertFalse(pmi.pmi(self.doc, {"action":"note","token":token,"text":"x"})["ok"])
        self.doc.Part.UserSurfaces.Generate.assert_not_called()

    def test_measure_no_rescaling(self):
        token = pmi.selected(self.doc)["token"]
        self.doc.GetWorkbench.return_value.GetMeasurable.return_value = NS(GeometryName=9, Radius=33)
        self.assertEqual(pmi.pmi(self.doc, {"action":"measure","token":token})["diameter_mm"], 66)

    def test_wrong_geometry_before_write(self):
        token = pmi.selected(self.doc)["token"]
        self.doc.GetWorkbench.return_value.GetMeasurable.return_value = NS(GeometryName=7)
        self.assertFalse(pmi.pmi(self.doc, {"action":"radius","token":token})["ok"])
        self.doc.Part.AnnotationSets.Add.assert_not_called()

    def test_schema(self):
        for opts in [{"action":"delete"}, {"action":"note","macro":"x"}, {"action":"radius","tolerance":0},
                     {"action":"pick","labels":["a","a"]}, {"action":"sketch","plane":"xx"}]:
            with self.assertRaises(ValidationError):
                validate(dict(opts,document_id="x"),pmi.definition()["inputSchema"])

    def test_rect(self):
        geometry = pmi.segments([{"type":"rect","points":[-2,-3,4,8]}])
        self.assertEqual(len(geometry),4)
        for i, item in enumerate(geometry):
            self.assertEqual(item[1][2:],geometry[(i+1)%4][1][:2])

    def test_reject_invalid_before_edition(self):
        for kind, pts in [("point",[1]), ("line",[1,1,1,1]), ("rect",[0,0,0,5]), ("circle",[0,0,-2]),
                          ("line",[0,0,0,float("nan")])]:
            result = pmi.sketch(self.doc.Part, {"shapes":[{"type":kind,"points":pts}]})
            self.assertFalse(result["ok"])
        self.doc.Part.MainBody.Sketches.Add.assert_not_called()

    def test_sketch_closes_on_error(self):
        item = self.doc.Part.MainBody.Sketches.Add.return_value
        item.OpenEdition.return_value.CreatePoint.side_effect = ValueError("not supported")
        with self.assertRaises(ValueError):
            pmi.sketch(self.doc.Part, {"shapes":[{"type":"point","points":[1,2]}]})
        item.CloseEdition.assert_called_once()

    def test_quick_press_and_hold(self):
        self.assertTrue(is_frame("CATDlgDocument [ l_CATDlgMfcDocumentMDI ..."))
        self.assertFalse(is_frame("Notepad"))
        self.assertEqual(list(DIRECTIONS.values()), ["note", "datum", "dimension", "section"])
        self.assertEqual(release_action("key", None, .12), "keyboard")
        self.assertIsNone(release_action("mouse", None, .12))
        self.assertIsNone(release_action("key", None, .7))
        for duration in (.1, .6):
            for trigger in ("key", "mouse"):
                for target in DIRECTIONS.values():
                    self.assertEqual(release_action(trigger, target, duration), target)

    def test_dfm_stale(self):
        result = pmi.pmi(self.doc,dict(action="dfm",token="stale",text="check",issue_id="A"))
        self.assertFalse(result["ok"])
        self.doc.Part.AnnotationSets.Add.assert_not_called()

    def test_dfm_pass_and_preview(self):
        token = pmi.selected(self.doc)["token"]
        self.doc.GetWorkbench.return_value.GetMeasurable.return_value = NS(GeometryName=9,Radius=3)
        for rule,limit,passes,op in [("diameter",6,True,"dfm"),("radius",2,True,"dfm"),
                                     ("diameter",8,False,"dfm_check")]:
            result=pmi.pmi(self.doc,dict(action=op,rule=rule,minimum_mm=limit,token=token))
            self.assertEqual(result["passes"],passes)
            self.assertFalse(result["written"])
        self.doc.Part.AnnotationSets.Add.assert_not_called()

    def test_dfm_gap(self):
        m=self.doc.GetWorkbench.return_value.GetMeasurable.return_value
        m.GetMinimumDistance.return_value=8
        result=pmi.dfm_check(self.doc,{"rule":"gap","minimum_mm":9},["A","B"])
        self.assertFalse(result["passes"])
        self.assertEqual(result["actual_mm"],8)
        m.GetMinimumDistance.assert_called_once_with("B")

    def test_dfm_invalid(self):
        for rule,limit in [("gap",1),("radius",float("nan")),("diameter",0),("depth",8)]:
            self.assertFalse(pmi.dfm_check(self.doc,dict(rule=rule,minimum_mm=limit),["A"])["ok"])
        self.doc.GetWorkbench.assert_not_called()

    def test_dfm_duplicate(self):
        sets=self.doc.Part.AnnotationSets
        sets.Count=1
        notes=sets.Item.return_value.Annotations
        notes.Count=1
        note=notes.Item.return_value
        note.Type,note.SuperType="FTA_Text","FTA_NonSemantic"
        note.Text.return_value.Text="[DFM:DRILL-01:warning] test"
        self.assertEqual(pmi.pmi(self.doc,dict(action="dfm_list"))["items"][0]["issue_id"],"DRILL-01")
        r=pmi.dfm(self.doc,dict(action="dfm",text="check",issue_id="DRILL-01"),["A"])
        self.assertIn("already exists",r["message"])
        self.doc.Part.UserSurfaces.Generate.assert_not_called()

    def test_radial(self):
        self.assertEqual(gesture(True, True, False), "key")
        self.assertEqual(gesture(True, False, True), "mouse")
        self.assertIsNone(gesture(False, True, False))
        self.assertIsNone(gesture(True, True, False, shift=True))
        self.assertIsNone(gesture(True, False, True, ctrl=True))
        self.assertIsNone(sector(3, 5))
        self.assertEqual([sector(*p) for p in [(0,-90),(90,0),(0,90),(-90,0)]],
                         ["note", "datum", "dimension", "section"])
