"""Create isolated orthogonal views and read only their editable drafting geometry."""

import math

if __name__ == "__main__":
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
import itertools

from catia_drafting import find_view, inventory, require

AXES = {"XY": (1, 0, 0, 0, 1, 0), "XZ": (1, 0, 0, 0, 0, 1), "YZ": (0, 1, 0, 0, 0, 1)}


def array(app, obj, method, count):
    from catia_mcp.tools.measurement import read_measurable_array

    return read_measurable_array(app, obj, method, count)


def entities(view):
    require(not view.IsGenerative(), "Use isolated views, including hidden lines")
    app = view.Application
    items = view.GeometricElements
    result = {"lines": [], "circles": []}
    require(items.Count <= 1500, "Too many drawing elements")
    for i in range(1, items.Count + 1):
        e = items.Item(i)
        kind = e._oleobj_.GetTypeInfo().GetDocumentation(-1)[0]
        if kind in ("Point2D", "Axis2D"):
            continue
        require(kind in ("Line2D", "Circle2D"), "Unsupported curve: " + kind)
        if e.Construction:
            continue
        if kind == "Line2D":
            coords = array(app, e, "GetEndPoints", 4)
            key = "lines"
        else:
            a, b = array(app, e, "GetParamExtents", 2)
            require(math.isclose(abs(b - a), math.tau, abs_tol=1e-6), "Partial arc outside supported profile")
            coords = [*array(app, e, "GetCenter", 2), e.Radius]
            key = "circles"
        result[key].append([round(x, 7) for x in coords])
    return result


def analyze(doc, args):
    from orthographic import solve

    names = args.get("view_names", list(AXES))
    views = {key: find_view(doc, name) for key, name in zip(AXES, names)}
    for v in views.values():
        require(math.isclose(v.Scale, 1) and abs(v.Angle) < 1e-8, "Use unrotated 1:1 views")
    return solve({k: entities(v) for k, v in views.items()})


def ortho(source, args, drawing=None):
    app = source.Application
    if drawing is None:
        drawing = app.Documents.Add("Drawing")
        sheet = drawing.Sheets.ActiveSheet
    else:
        sheet = drawing.Sheets.Add("Dimensions")
        sheet.Activate()
    sheet.PaperSize = 5
    sheet.Orientation = 1
    views = {}
    for key, vec in AXES.items():
        view = sheet.Views.Add(key)
        gb = view.GenerativeBehavior
        gb.Document = source
        gb.DefineFrontView(*vec)
        gb.HiddenLineMode = 1
        gb.Update()
        views[key] = view
    sizes = [array(app, v, "Size", 4) for v in views.values()]
    dx, dy, dz = sizes[0][1] - sizes[0][0], sizes[0][3] - sizes[0][2], sizes[1][3] - sizes[1][2]
    # Keep the actual geometry at unit scale, enlarge the sheet first.
    for paper in (5, 4, 3, 2, 13):
        sheet.PaperSize = paper
        if paper == 13:
            factor = max(3, math.ceil(10 * max((dx + 100) / 200, (dy + 100) / 155, (dz + 65) / 95)) / 10)
            require(factor <= 12, "Views exceed custom sheet limits at 1:1")
            sheet.SetPaperWidth(round(420 * factor))
            sheet.SetPaperHeight(round(297 * factor))
        sheet.Orientation = 1
        scale = min(sheet.GetPaperWidth() / 420, sheet.GetPaperHeight() / 297)
        split = max(29 * scale + dz + 54, 70 * scale)
        border = max(222 * scale, dx + 90)
        if (
            border + dy + 48 <= 412 * scale
            and split + dy + 82 <= 286 * scale
            and border <= 260 * scale
            and split < 130 * scale
        ):
            break
    else:
        raise ValueError(f"Views exceed sheet at 1:1: {dx:g} x {dy:g} x {dz:g}, scale {scale:g}")
    zones = {
        "XY": (12, split + 1, border - 2, 286 * scale),
        "XZ": (12, 29 * scale, border - 2, split - 1),
        "YZ": (border + 2, 29 * scale, 407 * scale, split - 1),
    }
    for key, view in views.items():
        left, base, right, top = zones[key]
        cx = (left + right) / 2
        cy = (base + top) / 2 + (0 if key == "XY" else 6)
        l, r, b, t = array(app, view, "Size", 4)
        view.x = float(view.x) + cx - (l + r) / 2
        view.y = float(view.y) + cy - (b + t) / 2
        view.GenerativeBehavior.Update()
        view.Isolate()
        require(not view.IsGenerative() and math.isclose(view.Scale, 1), "Expected 1:1 isolated view")

    return finish(drawing, sheet, views, source, args, scale, zones)


def build(app, plan):
    from collections import defaultdict

    from catia_mcp.tools.measurement import _bound_measurable

    from catia_pmi import segments

    doc = app.Documents.Add("Part")
    part = doc.Part
    body = part.MainBody
    planes = {}

    def sketch(name, shapes, z=0):
        if z not in planes:
            ref = part.CreateReferenceFromObject(part.OriginElements.PlaneXY)
            if z:
                offset = part.HybridShapeFactory.AddNewPlaneOffset(ref, float(z), False)
                group = part.HybridBodies.Add()
                group.Name = "Section_" + str(z)
                group.AppendHybridShape(offset)
                part.UpdateObject(offset)
                ref = part.CreateReferenceFromObject(offset)
            planes[z] = ref
        part.InWorkObject = body
        sk = body.Sketches.Add(planes[z])
        sk.Name = name + "_profile"
        factory = sk.OpenEdition()
        try:
            for kind, points in segments(shapes):
                if kind == "circle":
                    factory.CreateClosedCircle(*points)
                else:
                    factory.CreateLine(*points)
        finally:
            sk.CloseEdition()
        part.UpdateObject(sk)
        return sk

    factory = part.ShapeFactory
    base = factory.AddNewPad(sketch("Base", plan["outer"]), float(plan["base_mm"]))
    base.Name = "Base"
    part.Update()
    groups = defaultdict(list)
    for f in plan["features"]:
        if f["kind"] == "ring":
            groups[("ring", f["start"], f["end"])].append(
                {"type": "circle", "points": [*f["center"], f["inner"]]}
            )
        groups[(f["kind"], f["start"], f["end"])].append(
            {"type": "circle", "points": [*f["center"], f["radius"]]}
        )
    if plan.get("windows"):
        groups[("windows", 0, plan["base_mm"])] = [p for window in plan["windows"] for p in window]
    for i, (key, shapes) in enumerate(
        sorted(groups.items(), key=lambda p: (p[0][0] not in ("boss", "ring"), p[0][1])), 1
    ):
        kind, lo, hi = key
        name = kind.title() + "_" + str(i)
        if kind in ("boss", "ring"):
            feature = factory.AddNewPad(sketch(name, shapes), float(hi))
        elif not lo:
            feature = factory.AddNewPocket(sketch(name, shapes), float(hi))
            feature.IsSymmetric = True
        else:
            feature = factory.AddNewPocket(sketch(name, shapes, hi), float(hi - lo))
        feature.Name = name
        part.Update()
    ref = part.CreateReferenceFromObject(body)
    volume = _bound_measurable(doc.GetWorkbench("SPAWorkbench").GetMeasurable(ref)).Volume * 1e9
    require(
        math.isclose(volume, plan["expected_mm3"], rel_tol=1e-7, abs_tol=0.001),
        f"Reconstruction volume mismatch {volume} vs {plan['expected_mm3']}. Inspect unsaved part",
    )
    return doc, {
        **plan,
        "volume_mm3": volume,
        "native_features": body.Shapes.Count,
        "sketches": body.Sketches.Count,
    }


def overlaps(a, b, margin=1.8):
    return not (a[1] + margin < b[0] or b[1] + margin < a[0] or a[3] + margin < b[2] or b[3] + margin < a[2])


def layout(view, zone, side=False, envelope=None, data=None):
    """Dimension an isolated view. Linear stations are native construction points.
    Re-read every CATIA text box after placement, shifting lanes on collision."""
    from orthographic import bounds, circular_windows

    view.Activate()
    if envelope is not None:
        x0, x1, y0, y1 = envelope
        data = {"lines": [], "circles": []}
    elif side:
        data = data or entities(view)
        x0, x1, y0, y1 = (
            op(p[j] for p in data["lines"] for j in pair) for pair in [(0, 2), (1, 3)] for op in (min, max)
        )
    else:
        data = data or entities(view)
        ((x0, x1), (y0, y1)), _ = bounds(data)
    app = view.Application
    vx, vy = view.x, view.y
    left, bottom, right, top = zone
    require(
        left <= x0 + vx and x1 + vx <= right and bottom <= y0 + vy and y1 + vy <= top,
        "View too large for available dimension area",
    )
    used = [(x0, x1, y0, y1), ((x0 + x1) / 2 - 17, (x0 + x1) / 2 + 17, y0 - 18, y0 - 2)]
    placed = []

    def box(dim):
        corners = array(app, dim, "GetBoundaryBox", 8)
        x, y = corners[::2], corners[1::2]
        return (min(x), max(x), min(y), max(y))

    def move(dim, kind, val, candidates):
        actual = float(dim.GetValue().Value)
        require(math.isclose(actual, val, abs_tol=0.0001), f"Unexpected {kind}: {actual} vs {val}")
        for x, y in candidates:
            dim.MoveValue(float(x), float(y), 0, 0)
            b = box(dim)
            if not (left <= b[0] + vx and b[1] + vx <= right and bottom <= b[2] + vy and b[3] + vy <= top):
                continue
            if not any(overlaps(b, r) for r in used):
                used.append(b)
                placed.append((dim, kind, actual))
                return
        raise ValueError("No clear label lane for " + kind + " " + str(val))

    def linear(a, b, axis, anchor, offsets, kind):
        if b - a < 1e-5:
            return
        pairs = [(a, anchor), (b, anchor)] if not axis else [(anchor, a), (anchor, b)]
        pts = [view.Factory2D.CreatePoint(float(x), float(y)) for x, y in pairs]
        for p in pts:
            p.Construction = True
        dim = view.Dimensions.Add(0, pts, [*pairs[0], *pairs[1]], axis + 1)
        mid = (a + b) / 2
        move(dim, kind, b - a, [(q, mid) if axis else (mid, q) for q in offsets])

    circles = data["circles"]
    if envelope is not None:
        if not side:
            linear(x0, x1, 0, y1, [y1 + k for k in (18, 28, 10)], "width")
        linear(y0, y1, 1, x1, [x1 + k for k in (16, 26, 10)], "Z" if side else "height")
    elif side:
        levels = sorted({p[j] for p in data["lines"] for j in (1, 3)})
        # Depth stations measured from the same base datum, alternate sides for short gaps.
        for i, z in enumerate(levels[1:]):
            sign = -1 if i % 2 == 0 else 1
            anchor = x0 if sign < 0 else x1
            linear(y0, z, 1, anchor, [anchor + sign * k for k in range(12 + 11 * (i // 2), 60, 10)], "Z")
    else:
        contour = [] if circular_windows(data) else data["lines"]
        xs = sorted({x0, x1, *[p[0] for p in circles], *[p[j] for p in contour for j in (0, 2)]})
        ys = sorted({y0, y1, *[p[1] for p in circles], *[p[j] for p in contour for j in (1, 3)]})
        for axis, seq, anchor, sign in [(0, xs, y1, 1), (1, ys, x0, -1)]:
            if len(seq) > 2:
                for a, b in itertools.pairwise(seq):
                    linear(
                        a,
                        b,
                        axis,
                        anchor,
                        [anchor + sign * k for k in (12, 21, 30, 39)],
                        "Y" if axis else "X",
                    )
        linear(x0, x1, 0, y1, [y1 + k for k in (29, 38, 47, 56, 18)], "width")
        linear(y0, y1, 1, x1, [x1 + k for k in (16, 26, 36, 46)], "height")
        by_radius = {}
        geo = view.GeometricElements
        for i in range(1, geo.Count + 1):
            e = geo.Item(i)
            if e._oleobj_.GetTypeInfo().GetDocumentation(-1)[0] == "Circle2D" and not e.Construction:
                x, y = array(app, e, "GetCenter", 2)
                by_radius.setdefault(round(e.Radius, 6), []).append((x, y, e))
        labels = []
        for r, items in sorted(by_radius.items()):
            x, y, elem = min(items, key=lambda p: p[1])
            dim = view.Dimensions.Add(9, [elem], [x + r, y], 3)
            xs = [x0 + i * (x1 - x0) / 16 for i in range(17)]
            xs.extend([x0 - 21, x1 + 21])
            targets = [(u, y0 - d) for d in (16, 26, 36) for u in xs if abs(u - (x0 + x1) / 2) > 18]

            def penalty(p, x=x, y=y):
                angle = math.atan2(p[1] - y, p[0] - x)
                clashes = sum(
                    1 for a, b, t in labels if math.hypot(x - a, y - b) < 0.01 and abs(t - angle) < 0.42
                )
                return 200 * clashes + abs(x - p[0]) + 0.4 * abs(y - p[1])

            targets.sort(key=penalty)
            move(dim, "diameter", r * 2, targets)
            a, b, c, d = used[-1]
            labels.append((x, y, math.atan2((c + d) / 2 - y, (a + b) / 2 - x)))
    values = []
    for dim, name, value in placed:
        a, b, c, d = box(dim)
        bounds_mm = [a + vx, b + vx, c + vy, d + vy]
        require(
            left <= a + vx
            and b + vx <= right
            and bottom <= c + vy
            and d + vy <= top
            and not any(overlaps(bounds_mm, row["box_mm"], 0.5) for row in values),
            "Dimension moved outside lane after update",
        )
        values.append({"type": name, "value_mm": round(value, 6), "box_mm": [round(v, 3) for v in bounds_mm]})
    return values


def finish(drawing, sheet, views, source, args, scale, zones):
    from catia_pmi import issue_rows
    from orthographic import solve

    split = (zones["XY"][1] - 1) / scale
    border = (zones["XY"][2] + 2) / scale
    for key, v in views.items():
        a, b, c, d = array(drawing.Application, v, "Size", 4)
        l, f, r, t = zones[key]
        require(l <= a < b <= r and f <= c < d <= t, "Projection exceeds available area: " + key)
    measures = []
    plan = None
    data = {}
    projected = {}
    limitation = None
    if args.get("dimensions"):
        try:
            data = {k: entities(v) for k, v in views.items()}
            plan = solve(data)
        except ValueError as exc:
            # Overall dimensions only. Never pass this fallback to the inverse solver.
            limitation = str(exc)
            projected = solid_bounds(source, drawing)
        for k in ("XY", "XZ"):
            measures.extend(
                layout(
                    views[k],
                    zones[k],
                    k == "XZ",
                    envelope=None if plan else projected[k],
                    data=data[k] if plan else None,
                )
            )
    main = sheet.Views.Item(1)
    main.Activate()
    frame = main.Factory2D
    for a, b, c, d in [
        (8, 8, 412, 8),
        (412, 8, 412, 289),
        (412, 289, 8, 289),
        (8, 289, 8, 8),
        (8, 25, 412, 25),
        (border, split, 412, split),
        (border, split, border, 289),
    ]:
        frame.CreateLine(a * scale, b * scale, c * scale, d * scale)

    def label_at(value, x, y):
        main.Texts.Add(value, x * scale, y * scale)

    label_at("ISOLATED    /    XY    XZ    YZ      1 : 1      mm      /      DESIGN REVIEW", 14.0, 20.0)
    label_at(source.Name[:65], 14.0, 14.0)
    if args.get("dfm_index"):
        ids = [row["issue_id"] for row in issue_rows(source.Part.AnnotationSets)]
        label_at("DFM snapshot   " + ", ".join(ids)[:59], 255.0, 20.0)
    label_at("SOLID EXTENTS    /    mm" if limitation else "AXIAL FEATURES     /     mm", 260.0, 279.0)
    if plan:
        label_at("DATUM    XY origin      Z = 0 at base", 260.0, 266.0)
    if plan:
        spacing = min(9.0, (230 - split) / max(len(plan["features"]), 1))
        require(spacing * scale >= 5, "Feature table exceeds available area")
        for x, label in zip((260, 301, 325, 349, 373), ("TYPE", "X", "Y", "DIA", "Z RANGE")):
            label_at(label, float(x), 251.0)
        for i, f in enumerate(plan["features"]):
            fields = [
                f["kind"].upper(),
                *(f"{v:g}" for v in f["center"]),
                f"{2 * f['radius']:g}",
                f"{f['start']:g} - {f['end']:g}",
            ]
            for x, value in zip((260, 301, 325, 349, 373), fields):
                label_at(value, float(x), 240.0 - spacing * i)
        if plan.get("windows"):
            heading = 240 - spacing * len(plan["features"]) - 5
            label_at(
                f"THROUGH WINDOWS    {plan['window_count']}     /     RING ID    {plan['features'][0]['inner'] * 2:g}",
                260.0,
                heading,
            )
            label_at("WINDOW VERTICES   /   XY    mm", 260.0, heading - 7)
            for i, loop in enumerate(plan["windows"]):
                require(
                    (heading - 21 - split) * scale >= 5 * (i + 1), "Window schedule exceeds available space"
                )
                row = "     ".join(f"{p['points'][0]:.4f},{p['points'][1]:.4f}" for p in loop)
                require(len(row) * 3 < 140 * scale, "Window schedule column overflow")
                label_at(f"{i + 1:02}     " + row, 260.0, heading - 14.0 - i * 5 / scale)
        label_at(f"BASE   {plan['base_mm']:g}     /     BORES   {plan['hole_count']}", 260.0, split + 6)
    elif limitation:
        label_at("STEP SOLID EXTENTS ONLY", 260.0, 257.0)
        label_at("Reconstruction not validated.", 260.0, 245.0)
    else:
        label_at("Hidden edges included. Verify before reconstruction.", 260.0, 245.0)
    return drawing, dict(
        sheet_mm=[sheet.GetPaperWidth(), sheet.GetPaperHeight()],
        measurements=measures,
        dimension_scope="axial" if plan else "envelope" if limitation else "none",
        limitation=limitation,
        **inventory(drawing),
    )


def solid_bounds(source, drawing):
    """Never dimension a display range. Use all valid solids of a temporary STEP."""
    import json
    import subprocess
    import sys
    from pathlib import Path
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as folder:
        root = Path(folder)
        source.ExportData(str(root / "part.stp"), "stp")
        require((root / "part.stp").is_file(), "Missing STEP for envelope dimensions")
        app = source.Application
        if app.ActiveDocument.FullName == source.FullName:
            drawing.Activate()
        require(
            app.ActiveDocument.Name == drawing.Name,
            f"Expected {drawing.Name} during STEP readback, found {app.ActiveDocument.Name}",
        )
        script = Path(__file__).resolve()
        from importlib.util import find_spec

        python = sys.executable if find_spec("OCP") else getattr(sys, "_base_executable", sys.executable)
        result = subprocess.run(
            [python, "-E", "-P", str(script)],
            check=False,
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=120,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        require(result.returncode == 0, "Cannot compute STEP solid extents. Requires OCP and a valid solid.")
        return planes(json.loads((root / "bounds.json").read_text(encoding="utf-8")))


def planes(values):
    x, y, z, u, v, w = values
    require(-1e6 < x < u < 1e6 and -1e6 < y < v < 1e6 and -1e6 < z < w < 1e6, "Invalid solid extents")
    return {"XY": (x, u, y, v), "XZ": (x, u, z, w), "YZ": (y, v, z, w)}


if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path

    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_SOLID

    from surface_quality import entities, load_step

    box = Bnd_Box()
    for solid in entities(load_step("part.stp"), TopAbs_SOLID):
        require(BRepCheck_Analyzer(solid).IsValid(), "Invalid STEP solid")
        BRepBndLib.AddOptimal_s(solid, box, False, False)
    require(not box.IsVoid(), "No STEP solids")
    with open("bounds.json", "x", encoding="utf-8") as out:
        json.dump(box.Get(), out, allow_nan=False)
