"""Analyze one connector-owned STEP snapshot in an isolated process."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_REVERSED, TopAbs_SOLID
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from surface_quality import entities, faces, facts, load_step


def describe(shape):
    report = facts(shape)
    volume = 0
    for solid in entities(shape, TopAbs_SOLID):
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid, props, 1e-7)
        volume += props.Mass()
    report["volume_mm3"] = volume
    items = []
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape
    index = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_EDGE, index)
    edges = []
    for number in range(1, index.Extent() + 1):
        edge = TopoDS.Edge_s(index.FindKey(number))
        curve = BRepAdaptor_Curve(edge)
        props = GProp_GProps()
        BRepGProp.LinearProperties_s(edge, props)
        edge_info = {"id": f"e{number}", "curve": curve.GetType().name.removeprefix("GeomAbs_").lower(),
                     "length_mm": props.Mass(), "face_ids": []}
        if edge_info["curve"] == "circle":
            edge_info.update(radius_mm=curve.Circle().Radius(), center_mm=list(curve.Circle().Location().Coord()))
        edges.append(edge_info)
    for number, face in enumerate(faces(shape), 1):
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props, 1e-7)
        surface = BRepAdaptor_Surface(face)
        kind = surface.GetType().name.removeprefix("GeomAbs_").lower()
        data = {"surface": kind, "area_mm2": round(props.Mass(), 6),
                "center_mm": [round(x, 6) for x in props.CentreOfMass().Coord()]}
        if kind == "plane":
            direction = surface.Plane().Axis().Direction()
            if face.Orientation() == TopAbs_REVERSED:
                direction.Reverse()
            data["normal"] = list(direction.Coord())
        if kind == "cylinder":
            cylinder = surface.Cylinder()
            data.update(radius_mm=cylinder.Radius(), axis=list(cylinder.Axis().Direction().Coord()),
                        axis_point_mm=list(cylinder.Location().Coord()))
        encoded = json.dumps(data, sort_keys=True).encode()
        data["signature"] = hashlib.sha256(encoded).hexdigest()[:24]
        data["id"] = f"f{number}"
        data["edge_ids"] = []
        for edge in entities(face, TopAbs_EDGE):
            entry = edges[index.FindIndex(edge) - 1]
            entry["face_ids"].append(data["id"])
            data["edge_ids"].append(entry["id"])
        items.append(data)
    report["surface_counts"] = dict(Counter(item["surface"] for item in items))
    report["faces"] = items
    report["edges"] = edges
    return report


def section_image(shape, spec, target):
    axis = "XYZ".index(spec["axis"])
    normal = [0, 0, 0]
    normal[axis] = 1
    origin = [0, 0, 0]
    origin[axis] = spec["offset_mm"]
    plane = gp_Pln(gp_Pnt(*origin), gp_Dir(*normal))
    cut = BRepAlgoAPI_Section(shape, plane, True)
    if not cut.IsDone():
        raise ValueError("Intersection failed")
    u, v = ((1, 2), (0, 2), (0, 1))[axis]
    paths = []
    for edge in entities(cut.Shape(), TopAbs_EDGE):
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
        start, stop = curve.FirstParameter(), curve.LastParameter()
        line = []
        for k in range(101):
            point = curve.Value(start + k * (stop - start) / 100).Coord()
            line.append((point[u], point[v]))
        paths.append(line)
    if not paths:
        raise ValueError("Plane does not intersect this snapshot")
    xs, ys = zip(*(point for line in paths for point in line))
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    scale = min(880 / max(width, 1e-9), 520 / max(height, 1e-9))
    image = Image.new("RGB", (960, 640), "#f6f9fc")
    draw = ImageDraw.Draw(image)
    draw.text((26, 18), f"CATIA   /   {spec['axis']} = {spec['offset_mm']:g} mm    "
              f"{'XYZ'[u]} x {'XYZ'[v]}    {len(paths)} section edges", fill="#223954", font_size=20)
    for line in paths:
        draw.line([(480 + scale * (x - min(xs) - width / 2),
                    338 - scale * (y - min(ys) - height / 2)) for x, y in line],
                  fill="#086a86", width=3)
    image.save(target)
    return {"axis": spec["axis"], "offset_mm": spec["offset_mm"],
            "section_edges": len(paths), "image": str(target)}


if __name__ == "__main__":
    path = Path(sys.argv[1])
    spec = json.loads(sys.argv[2])
    shape = load_step(path)
    output = path.with_suffix(".json")
    if spec and "compare" in spec:
        from conn_lineage import trace
        report = trace(faces(shape), faces(load_step(Path(spec["compare"]))), spec["index"])
        output = Path(sys.argv[3])
    else:
        report = section_image(shape, spec, path.with_suffix(".png")) if spec else describe(shape)
    output.write_text(json.dumps(report, allow_nan=False), encoding="utf-8")
