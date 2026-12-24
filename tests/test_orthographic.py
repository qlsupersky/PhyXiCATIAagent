"""Synthetic drawings only. No CATIA license needed."""

import math
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from catia_drafting import target_path
from catia_projections import overlaps
from orthographic import solve, windows


def rectangle(x, y, a, b):
    return [[x, y, a, y], [a, y, a, b], [a, b, x, b], [x, b, x, y]]


def axial(circles):
    # z=0..8, radius 20. Horizontal segments split at the centre line.
    side = rectangle(-20, 0, 20, 8)
    xy = [[0, 0, 20]]
    for r, lo, hi in circles:
        xy.append([0, 0, r])
        for x in (-r, r):
            side.append([x, lo, x, hi])
        for z in (lo, hi):
            if z not in (0, 8):
                side.extend([[-r, z, 0, z], [0, z, r, z]])
    return {
        "XY": {"lines": [], "circles": xy},
        "XZ": {"lines": side, "circles": []},
        "YZ": {"lines": deepcopy(side[::-1]), "circles": []},
    }


class MultiView(unittest.TestCase):
    def test_different_depths(self):
        for a, b, kind in [(0, 8, "through"), (0, 4, "blind"), (4, 8, "blind"), (8, 12, "boss")]:
            plan = solve(axial([(3, a, b)]))
            self.assertEqual(plan["features"][0]["kind"], kind)
            self.assertAlmostEqual(
                plan["expected_mm3"], math.pi * (3200 + 9 * (b - a) * (1 if kind == "boss" else -1))
            )

    def test_step(self):
        p = solve(axial([(3, 0, 6), (5, 6, 8)]))
        self.assertEqual(p["hole_count"], 1)
        self.assertAlmostEqual(p["expected_mm3"], math.pi * (3200 - 54 - 50))

    def test_invalid_stack(self):
        for stack in [
            [(3, 0, 4), (5, 5, 8)],
            [(3, 0, 5), (5, 4, 8)],
            [(4, 1, 6)],
            [(4, 0, 8)] * 2,
            [(4, 0, 9)],
        ]:
            with self.subTest(stack=stack), self.assertRaises(ValueError):
                solve(axial(stack))

    def test_conflicting_projection(self):
        for mode in range(5):
            p = axial([(3, 0, 6)])
            v = p["YZ"]
            if mode == 0:
                v["lines"].pop(0)
            if mode == 1:
                v["lines"].append([8, 0, 8, 8])
            if mode == 2:
                v["lines"].append([1, 1, 4, 2])
            if mode == 3:
                v["circles"].append([0, 1, 1])
            if mode == 4:
                v["lines"][0][0] = math.nan
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                solve(p)

    def test_rim(self):
        xy = {"lines": rectangle(5, -1, 7, 1), "circles": [[0, 0, 10], [0, 0, 8], [0, 0, 4], [0, 0, 1]]}
        a = rectangle(-10, 0, 10, 9) + [[-8, 2, 8, 2], [-4, 6, 4, 6]]
        for x, low, high in [(8, 2, 9), (4, 2, 6), (1, 0, 6)]:
            a.extend([[s * x, low, s * x, high] for s in (1, -1)])
        p = {
            "XY": xy,
            "XZ": {"lines": a + [[5, 0, 5, 2], [7, 0, 7, 2]], "circles": []},
            "YZ": {"lines": a + [[-1, 0, -1, 2], [1, 0, 1, 2]], "circles": []},
        }
        plan = solve(p)
        self.assertEqual((plan["window_count"], plan["hole_count"]), (1, 1))
        self.assertAlmostEqual(plan["expected_mm3"], math.pi * (200 + 36 * 7 + 16 * 4 - 6) - 8)
        p["YZ"]["lines"].pop()
        with self.assertRaises(ValueError):
            solve(p)

    def test_contours(self):
        a = rectangle(0, 0, 10, 10)
        self.assertEqual(len(windows(a + rectangle(20, 20, 22, 22))), 2)
        for b in [rectangle(1, 1, 2, 2), rectangle(9, 9, 11, 11), a, a[:2]]:
            with self.assertRaises(ValueError):
                windows(a + b)

    def test_collision(self):
        self.assertTrue(overlaps((0, 10, 5, 8), (11, 20, 6, 9)))
        self.assertFalse(overlaps((0, 10, 5, 8), (12, 20, 6, 9)))
        self.assertFalse(overlaps((0, 10, 5, 8), (5, 9, 11, 14)))

    def test_split_pdf_guard(self):
        with tempfile.TemporaryDirectory() as f:
            p = Path(f).resolve() / "review.CATDrawing"
            (p.parent / "review-views.pdf").touch()
            with self.assertRaisesRegex(ValueError, "Sheet PDF"):
                target_path({"action": "project", "output_path": str(p), "dimensions": True, "pdf": True})

    def test_solid_projections(self):
        from catia_projections import planes

        result = planes([-2, -5, -1, 3, 8, 9])
        self.assertEqual(result["XY"], (-2, 3, -5, 8))
        self.assertEqual(result["XZ"], (-2, 3, -1, 9))
        self.assertEqual(result["YZ"], (-5, 8, -1, 9))
        with self.assertRaises(ValueError):
            planes([0, 0, 0, 2, 4, 0])
        with self.assertRaises(ValueError):
            planes([0, 0, 0, 2, 4, math.nan])
