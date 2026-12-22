"""Native V5 Drafting batch. Input is the exact active document, output is always a new file."""
import math
from pathlib import Path


def definition():
    return {"name": "catia_drafting", "description": (
        "Exact active saved document. project: CATPart to 3 linked orthographic views and an isometric view with optional PDF. "
        "flatten: CATPart to separate isolated 2D front view. inspect: CATDrawing view inventory. "
        "profile: read a named non-generative 2D profile. rebuild: extrude that profile in a new CATPart "
        "using explicit thickness_mm. Never overwrite files or infer thickness."),
        "inputSchema": {"type": "object", "additionalProperties": False,
            "required": ["action", "document_id"], "properties": {
                "action": {"enum": ["project", "flatten", "inspect", "profile", "rebuild"]},
                "document_id": {"type": "string", "minLength": 1},
                "output_path": {"type": "string", "minLength": 1},
                "dimensions": {"type": "boolean", "description": "On flatten add sample native length and diameter dimensions for a simple profile"},
                "dfm_index": {"type": "boolean", "description": "Copy a static native DFM ID index to the sheet"},
                "pdf": {"type": "boolean"}, "view_name": {"type": "string", "minLength": 1},
                "thickness_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 10000},
                "plane": {"enum": ["xy", "yz", "zx"]}}}}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def target_path(args):
    dest = Path(args.get("output_path", ""))
    ext = ".catpart" if args["action"] == "rebuild" else ".catdrawing"
    require(dest.is_absolute() and dest.suffix.lower() == ext and dest.parent.is_dir(),
            "Provide a new absolute " + ext + " path in an existing folder")
    require(not dest.exists() and not dest.is_symlink(), "Output already exists")
    if args.get("pdf"):
        pdf = dest.with_suffix(".pdf")
        require(not pdf.exists() and not pdf.is_symlink(), "PDF already exists")
    return dest


def inventory(doc):
    sheet = doc.Sheets.ActiveSheet
    rows = []
    for i in range(1, sheet.Views.Count + 1):
        view = sheet.Views.Item(i)
        rows.append({"name": view.Name, "linked": bool(view.IsGenerative()),
                     "geometry": view.GeometricElements.Count, "dimensions": view.Dimensions.Count,
                     "scale": view.Scale, "texts": view.Texts.Count})
    return {"sheet": sheet.Name, "views": rows}


def project(source, args):
    from catia_mcp.tools.measurement import read_measurable_array
    app = source.Application
    from catia_pmi import issue_rows
    issues = list(issue_rows(source.Part.AnnotationSets)) if args.get("dfm_index") else []
    drawing = app.Documents.Add("Drawing")
    sheet = drawing.Sheets.ActiveSheet
    sheet.PaperSize = 5  # catPaperA3
    sheet.Orientation = 1  # landscape
    width, height = sheet.GetPaperWidth(), sheet.GetPaperHeight()
    require(min(width, height) > 150, "Unexpected sheet size")
    plane = args.get("plane", "xy")
    axes = {"xy": (1, 0, 0, 0, 1, 0), "yz": (0, 1, 0, 0, 0, 1), "zx": (0, 0, 1, 1, 0, 0)}
    flat = args["action"] == "flatten"
    front = sheet.Views.Add("Profile" if flat else "Front")
    gb = front.GenerativeBehavior
    gb.Document = source
    gb.DefineFrontView(*axes[plane])
    gb.Update()
    views = [front]
    if not flat:
        for name, direction in (("Right", 0), ("Top", 2)):
            view = sheet.Views.Add(name)
            behavior = view.GenerativeBehavior
            behavior.Document = source
            behavior.DefineProjectionView(gb, direction)
            behavior.Update()
            views.append(view)
        iso = sheet.Views.Add("Isometric")
        behavior = iso.GenerativeBehavior
        behavior.Document = source
        behavior.DefineIsometricView(1., -1., 0., 1., 1., 2.)
        behavior.Update()
        views.append(iso)
    # View.Size returns sheet coordinates, including the view position and scale.
    def bounds(view):
        box = read_measurable_array(app, view, "Size", 4)
        require(all(map(math.isfinite, box)) and box[1] > box[0] and box[3] > box[2],
                "Projection has no measurable area")
        return box
    boxes = [bounds(v) for v in views]
    first = int(sheet.ProjectionMethod) == 0
    xs, ys = ((.73, .71) if first else (.27, .29))
    centers = [(.5, .5)] if flat else [(xs, ys), (1-xs, ys), (xs, 1-ys), (1-xs, 1-ys)]
    ratio = min(min(width * (.85 if flat else .37) / (b[1]-b[0]),
                    height * (.78 if flat else .32) / (b[3]-b[2])) for b in boxes)
    scale = 1 / next((n for n in (1,2,2.5,4,5,10,20,25,50,100,200,500,1000) if 1/n <= ratio),
                     max(1, math.ceil(1/ratio)))
    if flat:
        # Preserve model units for independent profiles.
        require(ratio >= 1, "Isolated profile exceeds the 1:1 sheet area. Use a linked projection.")
    for v, (x, y) in zip(views, centers):
        v.Scale = scale
        b = bounds(v)
        v.x = float(v.x) + x * width - (b[0] + b[1]) / 2
        v.y = float(v.y) + y * height - (b[2] + b[3]) / 2
        v.GenerativeBehavior.Update()
    final = [bounds(v) for v in views]
    for i, (left, right, bottom, top) in enumerate(final):
        require(left >= 4 and right <= width-4 and bottom >= 24 and top <= height-4,
                "Projection outside printable area. Inspect unsaved drawing.")
        for a,b,c,d in final[:i]:
            require(right < a or left > b or top < c or bottom > d, "Overlapping projections")
    measurements = []
    if flat:
        front.Isolate()
        require(not front.IsGenerative() and front.GeometricElements.Count > 1, "Profile isolation failed")
        if args.get("dimensions"):
            measurements = dimension_profile(front)
    else:
        require(all(v.IsGenerative() for v in views), "Missing source link")
    main = sheet.Views.Item(1)
    main.Activate()
    frame = main.Factory2D
    for x1,y1,x2,y2 in [(8,8,width-8,8), (width-8,8,width-8,height-8),
                          (width-8,height-8,8,height-8), (8,height-8,8,8),
                          (8,25,width-8,25), (width-135,25,width-135,8)]:
        frame.CreateLine(x1,y1,x2,y2)
    title = source.Name[:65] + "   /   " + plane.upper() + "   /   " + (
        "ISOLATED 2D" if flat else "FIRST ANGLE" if first else "THIRD ANGLE")
    main.Texts.Add(title, 13., 21.)
    main.Texts.Add(f"CATIA V5    |    A3    |    1 : {1/scale:.5g}    |    mm", width-130., 21.)
    main.Texts.Add("DESIGN REVIEW   /   NOT FOR PRODUCTION", width-130., 14.)
    if issues:
        ids = ", ".join(issue["issue_id"] for issue in issues)
        main.Texts.Add(f"DFM snapshot ({len(issues)})   " + (ids if len(ids)<72 else ids[:69]+"..."), 13., 14.)
    return drawing, {"source": source.FullName, "sheet_mm": [width, height], "boxes_mm": final,
                     "measurements": measurements, "dfm_index_count": len(issues), "scale": scale, **inventory(drawing)}


def find_view(doc, name):
    views = doc.Sheets.ActiveSheet.Views
    matches = [views.Item(i) for i in range(1, views.Count+1) if views.Item(i).Name == name]
    require(len(matches) == 1, "Specify one exact view_name on the active sheet")
    return matches[0]


def execute(app, args):
    stage = "validate"
    try:
        source = app.ActiveDocument
        action = args["action"]
        drawing = action in ("inspect", "profile", "rebuild")
        ext = ".catdrawing" if drawing else ".catpart"
        require(source.Path and source.FullName == args["document_id"] and source.Name.lower().endswith(ext),
                "Expected exact active saved " + ext)
        require(not args.get("dimensions") or action == "flatten", "Dimensions option requires flatten")
        if action == "inspect":
            return {"ok": True, **inventory(source)}
        if action == "profile":
            return {"ok": True, **read_profile(find_view(source, args.get("view_name")))}
        require(not args.get("pdf") or not drawing, "PDF requires a drawing output")
        dest = target_path(args)
        if action == "rebuild":
            depth = args.get("thickness_mm")
            require(depth and math.isfinite(depth) and 0 < depth <= 10000, "Specify extrusion thickness in mm")
            profile = read_profile(find_view(source, args.get("view_name")))
            stage = "rebuild"
            doc, data = rebuild(app, profile, depth)
        else:
            stage = "project"
            doc, data = project(source, args)
        stage = "save"
        require(not dest.exists(), "Destination changed")
        doc.SaveAs(str(dest))
        require(dest.is_file() and dest.stat().st_size and Path(doc.FullName) == dest, "SaveAs path mismatch")
        if args.get("pdf"):
            stage = "export"
            pdf = dest.with_suffix(".pdf")
            require(not pdf.exists(), "PDF destination changed")
            doc.ExportData(str(pdf), "pdf")
            require(pdf.is_file() and pdf.read_bytes()[:5] == b"%PDF-", "Missing native PDF")
            data["pdf"] = str(pdf)
        return {"ok": True, "document_id": doc.FullName, **data}
    except ValueError as error:
        return {"ok": False, "code": "DRAFTING_REJECTED", "stage": stage, "message": str(error),
                "effects": {"modified": False if stage == "validate" else None}}
    except AttributeError as error:
        return {"ok": False, "code": "UNSUPPORTED_CAPABILITY", "stage": stage, "message": str(error),
                "effects": {"modified": None}}


def read_profile(view):
    require(math.isclose(float(view.Scale), 1, abs_tol=1e-9), "Require a 1:1 independent view")
    require(not view.IsGenerative(), "Choose a non-generative 2D view. Use flatten on the CATPart first if needed.")
    require(not view.Name.lower().startswith(("background view", "main view")),
            "Do not rebuild the sheet border or background")
    geo = view.GeometricElements
    from catia_mcp.tools.measurement import read_measurable_array
    app = view.Application
    lines, circles = [], []
    require(geo.Count <= 300, "Too many entities for single-profile reconstruction")
    for i in range(1, geo.Count+1):
        item = geo.Item(i)
        kind = item._oleobj_.GetTypeInfo().GetDocumentation(-1)[0]
        if kind in ("Axis2D", "Point2D"):
            continue
        require(kind in ("Line2D", "Circle2D"), "Unsupported 2D geometry: " + kind)
        if item.Construction:
            continue
        if kind == "Line2D":
            lines.append(read_measurable_array(app, item, "GetEndPoints", 4))
        elif kind == "Circle2D":
            a, b = read_measurable_array(app, item, "GetParamExtents", 2)
            require(math.isclose(abs(b-a), math.tau, abs_tol=1e-7), "Arc is not a complete circle")
            circles.append([*read_measurable_array(app, item, "GetCenter", 2), item.Radius])
        else:
            raise ValueError("Unsupported 2D geometry: " + kind)
    from profile_geometry import validate_profile
    profile = validate_profile(lines, circles)
    return {**profile, "scale": view.Scale, "view": view.Name, "units": "mm"}


def dimension_profile(view):
    """One native dimension per distinct length/diameter. Deliberately no position inference."""
    from catia_mcp.tools.measurement import read_measurable_array
    read_profile(view)
    seen, measurements = set(), []
    view.Activate()
    geo = view.GeometricElements
    for i in range(1, geo.Count+1):
        elem = geo.Item(i)
        kind = elem._oleobj_.GetTypeInfo().GetDocumentation(-1)[0]
        if kind not in ("Circle2D", "Line2D") or elem.Construction:
            continue
        if kind == "Circle2D":
            code, nominal = 9, 2 * elem.Radius
        else:
            coords = read_measurable_array(view.Application, elem, "GetEndPoints", 4)
            code, nominal = 2, math.dist(coords[:2], coords[2:])
        key = (code, round(nominal, 6))
        if key in seen:
            continue
        seen.add(key)
        dim = view.Dimensions.Add(code, [elem], [0., 0.], 3)
        value = dim.GetValue().Value
        require(math.isclose(value, nominal, abs_tol=1e-5), "Drawing dimension readback mismatch")
        measurements.append({"type": "diameter" if code == 9 else "length", "value_mm": value})
        if len(measurements) == 8:
            break
    return measurements


def rebuild(app, profile, depth):
    import catia_pmi
    from catia_mcp.tools.measurement import _bound_measurable
    doc = app.Documents.Add("Part")
    part = doc.Part
    body = part.MainBody
    def sketch(shapes, name):
        part.InWorkObject = body
        result = catia_pmi.sketch(part, {"shapes": shapes})
        require(result["ok"], "Sketch creation failed")
        sk = body.Sketches.Item(body.Sketches.Count)
        sk.Name = name
        return sk
    pad = part.ShapeFactory.AddNewPad(sketch(profile["outer"], "Outline"), float(depth))
    pad.Name = "ProfilePad"
    part.Update()
    if profile["holes"]:
        cuts = [{"type": "circle", "points": circle} for circle in profile["holes"]]
        cut = part.ShapeFactory.AddNewPocket(sketch(cuts, "ThroughCircles"), depth*2.)
        cut.Name = "ThroughHoles"
        cut.IsSymmetric = True
        part.Update()
    ref = part.CreateReferenceFromObject(body)
    volume = _bound_measurable(doc.GetWorkbench("SPAWorkbench").GetMeasurable(ref)).Volume * 1e9
    expected = profile["area_mm2"] * depth
    require(math.isclose(expected, volume, rel_tol=1e-7, abs_tol=.001),
            f"Volume mismatch: expected {expected}, read {volume} mm3. Unsaved candidate retained.")
    return doc, {"hole_count": len(profile["holes"]), "expected_mm3": expected,
                 "volume_mm3": volume, "view": profile["view"], "thickness_mm": depth,
                 "sketches": body.Sketches.Count, "features": body.Shapes.Count}
