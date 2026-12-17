"""Local geometric evidence, never a CATIA selection or a write instruction."""
import math

from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps


def area(shape):
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, props, 1e-7)
    return abs(props.Mass())


def common(a, b):
    operation = BRepAlgoAPI_Common(a, b)
    if not operation.IsDone():
        raise ValueError("Cannot verify face intersection")
    return area(operation.Shape())


def equal(a, b):
    return math.isclose(a, b, abs_tol=1e-5, rel_tol=1e-6)


def trace(old, new, index):
    """Compare one face to coincident support regions in two STEP snapshots."""
    if not 0 <= index < len(old) or max(len(old), len(new)) > 512:
        raise ValueError("Invalid face index or more than 512 faces")
    src = old[index]
    size = area(src)
    if size <= 1e-5:
        raise ValueError("Degenerate source face")
    hits = [(i, common(src, face)) for i, face in enumerate(new)]
    hits = [(i, a) for i, a in hits if a > 1e-5]
    result = {"source": f"f{index+1}", "relation": "unresolved",
              "source_area_mm2": size, "basis": "STEP common surface area in world coordinates",
              "targets": [{"id": f"f{i+1}", "overlap_mm2": a, "area_mm2": area(new[i])}
                          for i, a in hits]}
    if not hits:
        return result
    if len(hits) > 1:
        total = sum(a for _, a in hits)
        if (len(hits) <= 32 and (total < size or equal(total, size))
                and all(equal(area(new[i]), a) for i, a in hits)
                and all(common(old[j], new[i]) <= 1e-5 for i, _ in hits for j in range(len(old)) if j != index)
                and all(common(new[i], new[j]) <= 1e-5 for i, _ in hits for j, _ in hits if i < j)):
            result["relation"] = "split" if equal(total, size) else "split_with_loss"
            result["lost_area_mm2"] = max(0, size - total)
        else:
            result["relation"] = "ambiguous"
        return result
    i, overlap = hits[0]
    target = new[i]
    reverse = [(j, common(target, face)) for j, face in enumerate(old)]
    reverse = [(j, a) for j, a in reverse if a > 1e-5]
    result["contributors"] = [f"f{j+1}" for j, _ in reverse]
    if len(reverse) > 1:
        total = sum(a for _, a in reverse)
        if (len(reverse) <= 32 and (total < area(target) or equal(total, area(target)))
                and all(equal(area(old[j]), a) for j, a in reverse)
                and all(common(old[j], new[k]) <= 1e-5 for j, _ in reverse for k in range(len(new)) if k != i)
                and all(common(old[j], old[k]) <= 1e-5 for j, _ in reverse for k, _ in reverse if j < k)):
            result["relation"] = "merged" if equal(total, area(target)) else "merged_with_gain"
            result["gained_area_mm2"] = max(0, area(target) - total)
        else:
            result["relation"] = "ambiguous"
    elif len(reverse) == 1 and reverse[0][0] == index and equal(overlap, reverse[0][1]):
        result["relation"] = ("coincident" if equal(overlap, size) and equal(overlap, area(target))
                              else "partial_overlap")
    return result
