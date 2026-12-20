"""Saved CATPart selection and FT&A. Invoked only by the interactive adapter STA."""
import hashlib
import json
import math
import re


def reject(message):
    return {"ok": False, "message": message, "code": "PMI_REJECTED"}


def definition():
    number = {"type": "number", "minimum": -100000, "maximum": 100000}
    return {"name": "catia_pmi", "description": (
        "Use selection for native CATIA selected references, then pass the exact token to note, datum, "
        "diameter, radius, distance or measure. browse/pick replace selection. list reads FT&A. "
        "sketch creates an editable planar sketch from segments in mm. Writes are not saved automatically."),
        "inputSchema": {"type": "object", "required": ["document_id", "action"], "additionalProperties": False,
            "properties": {
                "document_id": {"type": "string", "minLength": 1},
                "action": {"enum": ["selection", "browse", "pick", "note", "datum", "diameter", "radius",
                                    "distance", "measure", "list", "sketch"]},
                "kind": {"enum": ["face", "edge", "vertex", "feature", "sketch", "construction"]},
                "labels": {"type": "array", "items": {"type": "string", "minLength": 1},
                           "minItems": 1, "maxItems": 8, "uniqueItems": True},
                "token": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                "text": {"type": "string", "maxLength": 240},
                "semantic": {"type": "boolean"},
                "x": number, "y": number,
                "tolerance": {"type": "number", "exclusiveMinimum": 0, "maximum": 1000},
                "plane": {"enum": ["xy", "yz", "zx"]},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                "shapes": {"type": "array", "minItems": 1, "maxItems": 100, "items": {
                    "type": "object", "additionalProperties": False, "required": ["type", "points"],
                    "properties": {"type": {"enum": ["line", "circle", "rect", "point"]},
                                   "points": {"type": "array", "items": number, "minItems": 2, "maxItems": 4}}}}
            }}}


def digest(doc, items):
    return hashlib.sha256(json.dumps([doc, items], sort_keys=True).encode()).hexdigest()


def reference(doc, obj):
    import pywintypes
    try:
        return obj.Reference
    except pywintypes.com_error as exc:
        if not exc.excepinfo or exc.excepinfo[5] != -2147467259:
            raise
        return doc.Part.CreateReferenceFromObject(obj.Value)


def selected(doc):
    sel = doc.Selection
    if sel.Count2 > 8:
        return reject("Select up to eight objects")
    rows = []
    for i in range(1, sel.Count2 + 1):
        obj = sel.Item2(i)
        label = reference(doc, obj).DisplayName
        if not label:
            return reject("Object has no CATIA reference")
        rows.append({"type": obj.Type, "label": label})
    if len(set((x["type"], x["label"]) for x in rows)) != len(rows):
        return reject("Duplicate reference. Select objects with unique names")
    return {"ok": True, "items": rows, "token": digest(doc.FullName, rows), "count": len(rows)}


def browse(doc, args):
    part, sel = doc.Part, doc.Selection
    kind = args.get("kind", "face")
    topology = {"face": "CGMFace", "edge": "CGMEdge", "vertex": "CGMVertex"}
    sel.Clear()
    try:
        if kind in topology:
            sel.Add(part.MainBody)
            sel.Search("Topology." + topology[kind] + ",sel")
        else:
            groups = part.HybridBodies if kind == "construction" else part.Bodies
            for i in range(1, groups.Count + 1):
                group = groups.Item(i)
                objects = (group.HybridShapes if kind == "construction" else
                           group.Sketches if kind == "sketch" else group.Shapes)
                for j in range(1, objects.Count + 1):
                    sel.Add(objects.Item(j))
        total = sel.Count2
        if args["action"] == "browse":
            start = args.get("offset", 0)
            return {"ok": True, "count": total, "items": [
                {"type": sel.Item2(i).Type, "label": reference(doc, sel.Item2(i)).DisplayName}
                for i in range(start+1, min(start+args.get("limit", 15), total)+1)]}
        wanted = args.get("labels", [])
        hits = {label: [] for label in wanted}
        for i in range(1, total+1):
            item = sel.Item2(i)
            label = reference(doc, item).DisplayName
            if label in hits:
                hits[label].append(item.Value)
        if not wanted or any(len(values) != 1 for values in hits.values()):
            return reject("Missing or ambiguous reference")
    finally:
        sel.Clear()
    for label in wanted:
        sel.Add(hits[label][0])
    data = selected(doc)
    if [item["label"] for item in data.get("items", [])] != wanted:
        return reject("CATIA resolved a different selection")
    return data


def segments(shapes):
    result = []
    for shape in shapes:
        kind, p = shape["type"], shape["points"]
        if len(p) != {"line": 4, "rect": 4, "circle": 3, "point": 2}[kind] or not all(map(math.isfinite, p)):
            raise ValueError("Invalid coordinates")
        if kind == "circle" and p[2] <= 0:
            raise ValueError("Radius must be positive")
        if kind == "line" and p[:2] == p[2:]:
            raise ValueError("Empty line")
        if kind == "rect":
            x, y, u, v = p
            if x == u or y == v:
                raise ValueError("Empty rectangle")
            result.extend(("line", q) for q in [[x,y,u,y], [u,y,u,v], [u,v,x,v], [x,v,x,y]])
        else:
            result.append((kind, p))
    return result


def sketch(part, args):
    if not args.get("shapes"):
        return reject("Specify shapes")
    try:
        geometry = segments(args["shapes"])
    except ValueError as e:
        return reject(str(e))
    support = getattr(part.OriginElements, "Plane" + args.get("plane", "xy").upper())
    collection = part.MainBody.Sketches
    before = collection.Count
    item = collection.Add(support)
    factory = item.OpenEdition()
    try:
        for kind, coords in geometry:
            method = {"circle": "CreateClosedCircle", "line": "CreateLine", "point": "CreatePoint"}[kind]
            getattr(factory, method)(*coords)
    finally:
        item.CloseEdition()
    part.UpdateObject(item)
    return {"ok": collection.Count == before + 1, "name": item.Name, "primitives": len(geometry),
            "sketch_count": collection.Count, "geometric_elements": item.GeometricElements.Count}


def tolerances(dim):
    import pythoncom as com
    raw = dim._oleobj_
    args = tuple((com.VT_BYREF | t, 3) for t in (3, 8, 8, 8, 5, 5, 3))
    values = raw.InvokeTypes(raw.GetIDsOfNames("GetTolerances"), 0, com.DISPATCH_METHOD,
                             (com.VT_VOID, 0), args, 0, "", "", "", 0., 0., 0)
    return list(values)[-7:]


def describe(note):
    data = {"name": note.Name, "type": note.Type, "super": note.SuperType,
            "supports": note.GetSurfacesCount()}
    kind = (data["type"] + " " + data["super"]).lower()
    if "text" in kind:
        data["text"] = note.Text().Text
    elif "dimension" in kind:
        dim = note.Dimension3D().Get2dAnnot()
        data.update(dim_type=dim.DimType, value=dim.GetValue().Value, tolerance=tolerances(dim))
    elif "datum" in kind and "target" not in kind:
        data["datum"] = note.DatumSimple().Label
    return data


def pmi(doc, args):
    action = args["action"]
    part = doc.Part
    if action == "selection":
        return selected(doc)
    if action in ("browse", "pick"):
        return browse(doc, args)
    if action == "sketch":
        return sketch(part, args)
    sets = part.AnnotationSets
    if action == "list":
        start = args.get("offset", 0)
        end = start + args.get("limit", 20)
        items, count = [], 0
        for i in range(1, sets.Count+1):
            notes = sets.Item(i).Annotations
            for j in range(1, notes.Count+1):
                if start <= count < end:
                    items.append({"set": i, **describe(notes.Item(j))})
                count += 1
        return {"ok": True, "items": items, "count": count}
    selection = selected(doc)
    if not selection.get("count") or selection["token"] != args.get("token"):
        return reject("Selection changed or empty. Read the current selection first")
    refs = [reference(doc, doc.Selection.Item2(i+1)) for i in range(selection["count"])]
    if action == "measure":
        if len(refs) > 2:
            return reject("Select one or two objects")
        metric = doc.GetWorkbench("SPAWorkbench").GetMeasurable(refs[0])
        kind = metric.GeometryName
        data = {"ok": True, "geometry": kind}
        if len(refs) == 2:
            data["minimum_mm"] = metric.GetMinimumDistance(refs[1])
        elif kind in (4, 5, 9):
            data.update(radius_mm=metric.Radius, diameter_mm=2*metric.Radius)
        elif kind in (8, 10):
            data["length_mm"] = metric.Length
        else:
            return reject("Choose a circle, cylinder, curve or pair of geometry references")
        return data
    text = args.get("text", "").strip()
    if action == "note" and not text:
        return reject("Enter annotation text")
    if action == "note" and any(row["type"].lower() == "sketch" for row in selection["items"]):
        return reject("整张草图请使用本地批注。若需原生文字，请选择单条草图曲线。")
    if action == "datum" and not re.fullmatch("[A-Z]{1,3}", text):
        return reject("Enter 1-3 uppercase datum letters")
    if action != "note" and len(refs) != (2 if action == "distance" else 1):
        return reject("Select two objects for distance or one for datum/diameter/radius")
    if ("x" in args) != ("y" in args):
        return reject("Specify both X and Y")
    if sets.Count > 1:
        return reject("Multiple annotation sets. Choose a single-set model")
    if action in ("diameter", "radius"):
        metric = doc.GetWorkbench("SPAWorkbench").GetMeasurable(refs[0])
        if metric.GeometryName not in (4, 9):
            return reject("Choose a circle or cylinder")
        expected_radius = metric.Radius
    aset = sets.Item(1) if sets.Count else sets.Add("ISO")
    if not aset.TPSViews.Count:
        plane = part.CreateReferenceFromObject(part.OriginElements.PlaneXY)
        aset.TPSViewFactory.CreateView(plane, 0)
    count = aset.Annotations.Count
    surf = part.UserSurfaces.Generate(refs[0])
    for ref in refs[1:]:
        if action == "distance":
            surf = part.UserSurfaces.MakeUserSurfaceNode(surf, part.UserSurfaces.Generate(ref))
        else:
            surf.AddReference(ref)
    factory = aset.AnnotationFactory
    x, y = args.get("x", 60.), args.get("y", 20.+count*18)
    if action == "note":
        note = factory.CreateText(surf)
        content = note.Text()
        content.Text = text
        note.SetXY(x, y)
    elif action == "datum":
        note = factory.CreateDatum(surf)
        note.DatumSimple().Label = text
        note.SetXY(x, y)
    else:
        subtype = {"diameter": 1, "radius": 2, "distance": 0}[action]
        method = factory.CreateSemanticDimension if args.get("semantic") else factory.CreateNonSemanticDimension
        note = method(surf, 1, subtype)
        if note is None:
            return reject("CATIA did not return a native dimension. Inspect annotation set before continuing")
        dim = note.Dimension3D()
        if "tolerance" in args:
            t = args["tolerance"]
            dim.Get2dAnnot().SetTolerances(1, "TOL_ALP1", str(t), str(-t), t, -t, 0)
        if "x" in args and "y" in args:
            dim.MoveValue(x, y, 0, 0)
    note.ModifyVisu()
    doc.Application.ActiveWindow.ActiveViewer.Update()
    data = describe(note)
    verified = aset.Annotations.Count == count + 1
    if action in ("note", "datum"):
        verified &= data.get("text" if action == "note" else "datum") == text
    else:
        verified &= data.get("super") == ("FTA_Dimension" if args.get("semantic") else "FTA_NonSemantic")
        if action in ("diameter", "radius"):
            verified &= math.isclose(data["value"], expected_radius * (2 if action == "diameter" else 1),
                                     abs_tol=1e-5)
        if "tolerance" in args:
            verified &= (math.isclose(data["tolerance"][4], t, abs_tol=1e-8)
                         and math.isclose(data["tolerance"][5], -t, abs_tol=1e-8))
    if not verified:
        return {**reject("CATIA created an annotation but readback differs. Inspect the list before editing."), **data}
    return {"ok": True, "count": aset.Annotations.Count, **data}
