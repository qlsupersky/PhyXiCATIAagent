"""Check selected material/clearance rays on STEP exports of the connector examples."""
import argparse
from math import cos, pi, sin
from pathlib import Path
import sys

from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.TopAbs import TopAbs_SOLID

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surface_quality import entities, facts, load_step


def check(path, kind, spokes=16):
    shape = load_step(path)
    solid, = entities(shape, TopAbs_SOLID)
    if not facts(solid)["valid"]:
        raise ValueError("Invalid B-Rep solid")
    rays = IntCurvesFace_ShapeIntersector()
    rays.Load(solid, 1e-5)
    count = 0

    def sample(x, y, material):
        nonlocal count
        if kind == "fender":
            line = gp_Lin(gp_Pnt(x, 0, y), gp_Dir(0, 1, 0))
        else:
            line = gp_Lin(gp_Pnt(x, y, 0), gp_Dir(0, 0, 1))
        rays.Perform(line, -1000., 1000.)
        if not rays.IsDone():
            raise ValueError("Intersection failed")
        hits = rays.NbPnt()
        if (material and hits < 2) or (not material and hits != 0):
            raise ValueError(f"Unexpected intersections at {x}, {y}: expected material={material}, hits={hits}")
        count += 1

    def hole(x, y, radius):
        sample(x, y, False)
        for i in range(8):
            angle = (i + .27) * pi/4
            for offset, material in [(-.3, False), (.3, True)]:
                sample(x + (radius+offset)*cos(angle), y + (radius+offset)*sin(angle), material)

    if kind == "wheel":
        hole(0, 0, 33)
        for i in range(5):
            hole(58*cos(i*2*pi/5), 58*sin(i*2*pi/5), 7)
        for i in range(spokes):
            for angle, material in [(i, False), (i+.5, True)]:
                a = angle*2*pi/spokes
                sample(145*cos(a), 145*sin(a), material)
    else:
        roof = kind == "roof"
        for x in [-1, 1]:
            for y in [-1, 1]:
                hole(x*(630 if roof else 498), y*(392 if roof else 252), 8)
        if roof:
            sample(0, 0, False)
            for sign in (-1, 1):
                for offset, material in [(-.3, False), (.3, True)]:
                    sample(sign*(270+offset), 0, material)
                    sample(0, sign*(165+offset), material)
        else:
            for i in range(9):
                a = pi*(i+1)/10
                for offset, material in [(-.3, False), (.3, True)]:
                    sample((330+offset)*cos(a), -300+(330+offset)*sin(a), material)
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["wheel", "roof", "fender"])
    parser.add_argument("path", type=Path)
    parser.add_argument("--spokes", type=int, choices=range(8, 25), default=16)
    args = parser.parse_args()
    print(args.kind, check(args.path, args.kind, args.spokes), "ray checks passed")
