import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch

import dfm_scan as dfm


def native(*texts):
    doc = MagicMock()
    sets = doc.Part.AnnotationSets
    sets.Count = 1
    notes = sets.Item.return_value.Annotations
    notes.Count = len(texts)
    items = []
    for text in texts:
        note = MagicMock(Type="FTA_Text")
        note.GetSurfacesCount.return_value = 1
        note.Text.return_value.Text = text
        items.append(note)
    notes.Item.side_effect = lambda i: items[i - 1]
    return doc, items


def objects():
    def row(i):
        geom = Obj(Radius=3, GetMinimumDistance=lambda j: 0 if i == 1 else 2.5)
        return {"kind": "Face", "index": i, "ref": i, "code": 4, "geom": geom}

    return {dfm.key(str(i)): row(i) for i in range(1, 4)}, {}, []


def issue():
    return dfm.text(
        "A",
        "warning",
        {"rule": "diameter", "actual_mm": 6, "passes": False, "minimum_mm": 7},
        [dfm.key("1")],
        "Keep original comment",
    )


class Scan(unittest.TestCase):
    def test_touching_and_dedup(self):
        doc, _ = native(issue())
        with patch.object(dfm, "collect", return_value=objects()):
            result = dfm.scan(doc, {"rules": {"diameter": 8, "gap": 3}})
        self.assertEqual(result["count"], 4)
        self.assertEqual(result["coverage"]["touching"], 2)
        self.assertEqual(result["pending"], 3)
        self.assertEqual(next(i for i in result["items"] if i["existing"])["previous_limit_mm"], 7)
        self.assertEqual(result["tested"], {"diameter": 3, "gap": 3})

    def test_failure_isolation(self):
        for code in [-2147467259, -2147023174]:
            err = RuntimeError()
            err.hresult = code
            doc, _ = native()
            rows = objects()
            next(iter(rows[0].values()))["geom"].GetMinimumDistance = MagicMock(side_effect=err)
            with patch.object(dfm, "collect", return_value=rows):
                if code == -2147023174:
                    with self.assertRaises(RuntimeError):
                        dfm.scan(doc, {"rules": {"gap": 3}})
                else:
                    r = dfm.scan(doc, {"rules": {"gap": 3}})
                    self.assertFalse(r["complete"])
                    self.assertEqual(r["tested"]["gap"], 1)
                    with self.assertRaisesRegex(ValueError, "Incomplete"):
                        dfm.scan(doc, {"rules": {"gap": 3}, "write": True})

    def test_bidirectional(self):
        doc, notes = native(issue(), "[DFM:LEGACY:info] Manual")
        with patch.object(dfm, "collect", side_effect=lambda *_: objects()):
            metric = doc.GetWorkbench.return_value.GetMeasurable.return_value
            metric.GeometryName = 4
            for radius, state, updated in [(4, "pass", 1), (4, "pass", 0), (3, "fail", 1)]:
                metric.Radius = radius
                r = dfm.recheck(doc, True)
                self.assertEqual(r["statuses"], {state: 1, "unresolved": 1})
                self.assertEqual(r["updated"], updated)
                self.assertTrue(notes[0].Text().Text.endswith("Keep original comment"))
        self.assertEqual(notes[0].Text().Text, issue())

    def test_missing_support_and_ambiguous_id(self):
        for texts in [(issue(), issue()), (issue(),)]:
            doc, notes = native(*texts)
            if len(notes) == 1:
                notes[0].GetSurfacesCount.return_value = 0
            with patch.object(dfm, "collect", return_value=objects()):
                self.assertEqual(dfm.recheck(doc, True)["statuses"], {"unresolved": len(texts)})
            doc.GetWorkbench.assert_not_called()

    def test_empty_no_selection_change(self):
        doc, _ = native()
        self.assertEqual(dfm.execute(doc, {"action": "dfm_recheck", "write": True})["count"], 0)
        doc.Selection.Clear.assert_not_called()

    def test_restores_selection(self):
        doc, _ = native()
        doc.Selection.Count2 = 1
        with patch.object(dfm, "collect", return_value=objects()):
            r = dfm.execute(doc, {"action": "dfm_scan", "rules": {"radius": 5}, "limit": 1})
        self.assertEqual(len(r["items"]), 1)
        doc.Selection.Add.assert_called_once_with(doc.Selection.Item2.return_value.Value)

    def test_multiple_bodies(self):
        doc, _ = native()
        bodies = doc.Part.Bodies
        bodies.Count = 3
        bodies.Item.side_effect = lambda i: Obj(Shapes=Obj(Count=int(i != 3)))
        doc.Selection.Count2 = 2
        with patch.object(dfm.pmi, "reference", side_effect=[Obj(DisplayName="A"), Obj(DisplayName="B")]):
            rows, counts, errors = dfm.collect(doc)
        self.assertEqual((counts["Bodies"], len(rows), errors), (2, 2, []))
        self.assertEqual(doc.Selection.Add.call_count, 2)

    def test_bad_rule(self):
        for rules in [{}, {"radius": -1}, {"gap": float("nan")}, {"width": 1}]:
            with self.assertRaises(ValueError):
                dfm.scan(None, {"rules": rules})

    def test_corrupt_or_detached_rule_preserves_original(self):
        doc, notes = native(issue().replace(" < 7 ", " < +..1 "))
        self.assertEqual(
            dfm.execute(doc, {"action": "dfm_recheck", "write": True})["statuses"], {"unresolved": 1}
        )
        doc.Selection.Clear.assert_not_called()
        doc, notes = native(issue())
        notes[0].GetSurfacesCount.return_value = 2
        with patch.object(dfm, "collect", return_value=objects()):
            self.assertEqual(dfm.recheck(doc, True)["updated"], 0)
        doc.GetWorkbench.assert_not_called()
