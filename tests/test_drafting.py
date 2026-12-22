"""Exercise the drafting boundary without starting CATIA."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import MagicMock

from jsonschema import validate, ValidationError
import catia_drafting as draft
from profile_geometry import validate_profile


def loop(*points):
    return [[*a, *b] for a, b in zip(points, points[1:] + points[:1])]


PLATE = loop((-50,-30), (50,-30), (50,30), (-50,30))


class Profiles(unittest.TestCase):
    def test_plate(self):
        holes = [[0,0,12]] + [[x,y,3] for x in (-34,34) for y in (-17,17)]
        a,b,c,d = PLATE
        result = validate_profile([a,c,b[2:]+b[:2],d], holes)
        self.assertAlmostEqual(result['area_mm2']*8, 43476.10657883)
        self.assertEqual(len(result['holes']), 5)
        self.assertEqual(result['outer'][-1]['points'][2:],result['outer'][0]['points'][:2])

    def test_annulus(self):
        self.assertAlmostEqual(validate_profile([], [[0,0,5],[0,0,8]])['area_mm2'],39*math.pi)

    def test_bad_boundary(self):
        for lines in [[], PLATE[:-1], PLATE+[PLATE[0]], PLATE+[[1,1,1,1]],
                      loop((0,0),(5,5),(5,0),(0,5)), loop((0,0),(5,0),(3,0),(0,5)),
                      PLATE + loop((1,1),(1,2),(2,2),(2,1))]:
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                validate_profile(lines, [])

    def test_bad_circles(self):
        for circles in [[[0,0,-1]], [[0,0,0]], [[math.inf,0,3]], [[0,0,2],[4,0,2]],
                        [[47,0,3]], [[0,0,4],[0,0,1]], [[8,0,3],[10,0,3]], [[51,0,0.1]]]:
            with self.subTest(circles=circles), self.assertRaises(ValueError):
                validate_profile(PLATE, circles)
        with self.assertRaises(ValueError):
            validate_profile([], [[0,0,5], [12,0,3]])

    def test_concave(self):
        lines = loop((0,0),(8,0),(8,3),(3,3),(3,8),(0,8))
        self.assertAlmostEqual(validate_profile(lines,[[1.5,6,1]])['area_mm2'],39-math.pi)
        with self.assertRaises(ValueError):
            validate_profile(lines, [[6,6,1]])


class Guard(unittest.TestCase):
    def test_schema(self):
        for args in [dict(action='replace'),dict(action='rebuild',thickness_mm=-1),
                     dict(action='flatten',plane='xyz'),dict(action='project',overwrite=True)]:
            with self.assertRaises(ValidationError):
                validate(dict(args,document_id='x'),draft.definition()['inputSchema'])

    def test_refuse_output_conflicts(self):
        with TemporaryDirectory() as d:
            dest = Path(d).resolve()/'x.CATDrawing'
            args = dict(action='project', output_path=str(dest), pdf=True)
            self.assertEqual(draft.target_path(args),dest)
            dest.with_suffix('.pdf').touch()
            with self.assertRaisesRegex(ValueError,'PDF already'):
                draft.target_path(args)
            dest.touch()
            with self.assertRaisesRegex(ValueError,'Output already'):
                draft.target_path(args)

    def test_reject_before_creation(self):
        app = MagicMock()
        src = app.ActiveDocument
        src.Path, src.Name, src.FullName = 'dir','p.CATDrawing','p.CATDrawing'
        views = src.Sheets.ActiveSheet.Views
        views.Count=1
        view=views.Item.return_value
        view.Name,view.Scale='Front',1
        view.IsGenerative.return_value=True
        with TemporaryDirectory() as d:
            args = dict(action='rebuild', document_id=src.FullName, view_name='Front',
                        output_path=str(Path(d).resolve()/'out.CATPart'))
            for extra,reason in [({},'thickness'),({'document_id':'wrong'},'exact'),
                                 ({'thickness_mm':1,'view_name':'Other'},'exact view'),
                                 ({'thickness_mm':1},'non-generative')]:
                r=draft.execute(app,{**args,**extra})
                self.assertFalse(r['ok'])
                self.assertIn(reason,r['message'])
                self.assertFalse(r['effects']['modified'])
        app.Documents.Add.assert_not_called()

    def test_reject_scaled_and_border(self):
        for name,scale in [('Profile',.5),('Main View',1),('Background View',1)]:
            with self.assertRaises(ValueError):
                draft.read_profile(Obj(Scale=scale,Name=name,IsGenerative=lambda:False))
