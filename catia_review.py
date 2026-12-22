"""Optional CATIA-Conn native review actions. Run only inside the adapter's STA plan."""
import math
import catia_pmi
import catia_drafting


def reject(message):
    return {"ok": False, "code": "REVIEW_REJECTED", "message": message}


class NativeReview:
    def __init__(self, connection):
        self.connection = connection

    def get_tool_definitions(self):
        return [catia_drafting.definition(), catia_pmi.definition(), {"name": "catia_review",
                 "description": ("Saved CATPart operations. activate supports an exact open CATPart or CATDrawing path. "
                                 "geoset_visibility uses feature and visible. annotations reads counts. "
                                 "Read selection or clip. faces replaces selection with "
                                 "main body faces, then clears it. highlight uses exact feature or "
                                 "face label from faces. read_color returns RGB. color and annotate modify "
                                 "the document. clip sets "
                                 "camera limits, mode 0 clear/1 near/2 far/3 both."),
                 "inputSchema": {"type": "object", "required": ["document_id", "action"],
                                 "additionalProperties": False, "properties": {
                    "document_id": {"type": "string", "minLength": 1},
                    "action": {"enum": ["selection", "faces", "highlight", "clear", "color", "annotate",
                                        "clip", "activate", "geoset_visibility", "read_color", "annotations"]},
                    "visible": {"type": "boolean"},
                    "feature": {"type": "string", "minLength": 1},
                    "label": {"type": "string", "minLength": 1, "maxLength": 16384},
                    "rgb": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 255},
                            "minItems": 3, "maxItems": 3},
                    "text": {"type": "string", "minLength": 1, "maxLength": 240},
                    "mode": {"type": "integer", "minimum": 0, "maximum": 3},
                    "near": {"type": "number"}, "far": {"type": "number"},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100}
                }}}]

    def execute(self, name, args):
        if name == "catia_drafting":
            return catia_drafting.execute(self.connection.app, args)
        action = args["action"]
        if action == "activate":
            docs = self.connection.app.Documents
            hits = [docs.Item(i) for i in range(1, docs.Count+1)
                    if docs.Item(i).FullName == args["document_id"] and docs.Item(i).Path
                    and docs.Item(i).Name.lower().endswith((".catpart", ".catdrawing"))]
            if len(hits) != 1:
                return reject("Need one exact open CATPart or CATDrawing")
            hits[0].Activate()
            if self.connection.app.ActiveDocument.FullName != args["document_id"]:
                return reject("Activation did not switch to the requested document")
            return {"ok": True, "path": hits[0].FullName}
        doc = self.connection.app.ActiveDocument
        if not doc.Path or doc.FullName != args["document_id"] or not doc.Name.lower().endswith(".catpart"):
            return reject("Expected the exact active saved CATPart")
        if name == "catia_pmi":
            return catia_pmi.pmi(doc, args)
        viewer = self.connection.app.ActiveWindow.ActiveViewer
        if action == "clip":
            if "mode" in args:
                near = args.get("near", viewer.NearLimit)
                far = args.get("far", viewer.FarLimit)
                adjust = args["mode"] or "near" in args or "far" in args
                if adjust and not (0 < near < far and math.isfinite(far)):
                    return reject("Require 0 < near < far")
                if adjust:
                    if near >= viewer.FarLimit:
                        viewer.FarLimit = far
                    viewer.NearLimit = near
                    viewer.FarLimit = far
                viewer.ClippingMode = args["mode"]
                viewer.Update()
            return {"ok": True, "mode": viewer.ClippingMode, "near": viewer.NearLimit,
                    "far": viewer.FarLimit, "focus": viewer.Viewpoint3D.FocusDistance}
        sel = doc.Selection
        if action == "clear":
            sel.Clear()
            return {"ok": True, "count": sel.Count2}
        if action == "selection":
            return self.page(sel, args)
        part = doc.Part
        if action == "geoset_visibility":
            sets = part.HybridBodies
            hits = [sets.Item(i) for i in range(1, sets.Count+1) if sets.Item(i).Name == args.get("feature")]
            if len(hits) != 1 or "visible" not in args:
                return reject("Need exact geometry set name and visible")
            sel.Clear()
            sel.Add(hits[0])
            sel.VisProperties.SetShow(0 if args["visible"] else 1)
            sel.Clear()
            viewer.Update()
            return {"ok": True, "visible": args["visible"]}
        if action == "annotations":
            sets = part.AnnotationSets
            return {"ok": True, "sets": [{"name": sets.Item(i).Name,
                    "count": sets.Item(i).Annotations.Count} for i in range(1, sets.Count+1)]}
        if action == "color" and "rgb" not in args:
            return reject("Provide rgb")
        if action == "annotate" and (not args.get("text", "").strip() or not args.get("label")):
            return reject("Need a face label and annotation text")
        if action == "faces" or "label" in args:
            shapes = part.MainBody.Shapes
            if not shapes.Count or "feature" in args:
                return reject("Use a single label on the main body")
            sel.Clear()
            try:
                sel.Add(part.MainBody)
                sel.Search("Topology.CGMFace,sel")
                if action == "faces":
                    return self.page(sel, args)
                hits = [sel.Item2(i).Value for i in range(1, sel.Count2 + 1)
                        if sel.Item2(i).Reference.DisplayName == args["label"]]
            finally:
                sel.Clear()
        else:
            hits = []
            for i in range(1, part.Bodies.Count + 1):
                shapes = part.Bodies.Item(i).Shapes
                for j in range(1, shapes.Count + 1):
                    shape = shapes.Item(j)
                    if shape.Name == args.get("feature"):
                        hits.append(shape)
        if len(hits) != 1:
            return reject(f"Expected one exact target, found {len(hits)}")
        sel.Clear()
        sel.Add(hits[0])
        if sel.Count2 != 1:
            return reject("CATIA did not select exactly one object")
        ref = sel.Item2(1).Reference
        label = ref.DisplayName
        if args.get("label", label) != label:
            return reject("Native label changed during selection")
        result = {"ok": True, "label": label}
        if action in ("color", "read_color"):
            props = sel.VisProperties
            if action == "color":
                props.SetRealColor(*args["rgb"], 0)
                result["requested_rgb"] = args["rgb"]
            result["rgb"] = self.rgb(props)
            if action == "color" and result["rgb"] != args["rgb"]:
                result.update(ok=False, message="Color assigned but RGB verification failed")
            sel.Clear()
        if action == "annotate":
            try:
                snapshot = catia_pmi.selected(doc)
                if not snapshot.get("ok"):
                    return snapshot
                return {**catia_pmi.pmi(doc, {"action":"note", "text":args["text"],
                        "token":snapshot["token"], "x":30., "y":25.}), "label":label}
            finally:
                sel.Clear()
        viewer.Update()
        return result

    @staticmethod
    def rgb(props):
        import pythoncom
        raw = props._oleobj_
        out = (pythoncom.VT_BYREF | pythoncom.VT_I4, pythoncom.PARAMFLAG_FOUT)
        values = raw.InvokeTypes(raw.GetIDsOfNames("GetRealColor"), 0, pythoncom.DISPATCH_METHOD,
                                 (pythoncom.VT_I4, 0), (out, out, out))
        return list(values[1:]) if values[0] == 0 else None

    @staticmethod
    def page(sel, args):
        start = args.get("offset", 0)
        count = sel.Count2
        return {"ok": True, "count": count, "items": [
            {"type": sel.Item2(i).Type, "label": sel.Item2(i).Reference.DisplayName}
            for i in range(start + 1, min(count, start + args.get("limit", 10)) + 1)]}
