"""Trusted local Python worker. The controller mediates cad.* through the PTC wire."""
import contextlib
import io
import json
import math
import sys
import traceback


class Cad:
    def __init__(self, spec, request_id, reader, writer):
        self.request_id = request_id
        self.reader, self.writer = reader, writer
        self.sequence = 0
        self.methods = {}
        for table in spec["tools"].values():
            for name in table["names"]:
                if name.removeprefix("catia_") in self.methods:
                    raise ValueError("Duplicate Python method: " + name)
                self.methods[name.removeprefix("catia_")] = (table["server"], name)

    def __getattr__(self, name):
        if name not in self.methods:
            raise AttributeError(f"Unknown cad.{name}. Read catia://api or ptc_catalog.")
        server, tool = self.methods[name]

        def call(**arguments):
            self.sequence += 1
            if tool == "catia_plan_run" or (tool == "modeling_execute" and "job_id" not in arguments):
                arguments.setdefault("request_id", f"{self.request_id}-{self.sequence}")
            message = {"type": "call", "id": self.sequence, "server": server,
                       "tool": tool, "arguments": arguments}
            self.writer.write(json.dumps(message, allow_nan=False) + "\n")
            self.writer.flush()
            response = json.loads(self.reader.readline())
            if response["id"] != self.sequence:
                raise RuntimeError("Unexpected PTC reply ID")
            reply = response["result"]
            if not reply["ok"]:
                raise RuntimeError(reply.get("error_detail") or reply["error"])
            return reply["data"]
        return call

    def active_document(self):
        return self.get_active_document_info()

    def require_document(self, path):
        doc = self.active_document()
        if doc["path"] != path:
            raise ValueError("Active document changed")
        return doc

    def inspect(self, path):
        doc = self.require_document(path)
        if doc["type"] == "CATPart":
            doc["inertia"] = self.get_inertia()
            doc["parameters"] = self.get_parameters()
        self.require_document(path)
        return doc

    def set_dimension(self, path, name, expected, value, tolerance=1e-6):
        """Compare, write, rebuild and check the exact named native parameter."""
        if not all(math.isfinite(x) for x in (expected, value, tolerance)) or tolerance < 0:
            raise ValueError("Invalid dimension or tolerance")

        def read():
            self.require_document(path)
            params = self.get_parameters(filter=name)
            matches = [p["value"] for p in params if p["name"] == name]
            if len(matches) != 1:
                raise ValueError("Expected one exact parameter")
            return matches[0]

        old = read()
        if not math.isclose(old, expected, abs_tol=tolerance, rel_tol=0):
            raise ValueError("Driving dimension changed")
        self.plan_run(steps=[
            {"id": "guard", "tool": "catia_get_active_document_info",
             "expect": [{"path": "/path", "value": path}]},
            {"id": "edit", "tool": "catia_set_parameter",
             "arguments": {"name": name, "value": value}},
            {"id": "update", "tool": "catia_update_part"}])
        actual = read()
        if not math.isclose(actual, value, abs_tol=tolerance, rel_tol=0):
            raise ValueError(f"Readback {actual} differs from requested {value}")
        return {"name": name, "before": old, "after": actual}

    def make_disk(self, radius_mm, height_mm, bore_mm=0):
        """Create a native annular or solid disk in a new Part and check its volume."""
        if not all(math.isfinite(x) for x in (radius_mm, height_mm, bore_mm)):
            raise ValueError("Dimensions must be finite")
        if not 0 <= bore_mm < 2 * radius_mm or height_mm <= 0:
            raise ValueError("Check disk diameter, bore diameter and height")
        steps = [{"id": "part", "tool": "catia_new_part"},
                 {"id": "profile", "tool": "catia_create_sketch", "arguments": {"plane": "xy"}},
                 {"id": "rim", "tool": "catia_sketch_circle",
                  "arguments": {"cx": 0, "cy": 0, "radius": radius_mm}}]
        if bore_mm:
            steps.append({"id": "bore", "tool": "catia_sketch_circle",
                          "arguments": {"cx": 0, "cy": 0, "radius": bore_mm / 2}})
        steps.extend([{"id": "close", "tool": "catia_close_sketch"},
                      {"id": "pad", "tool": "catia_pad", "arguments": {"height": height_mm}},
                      {"id": "update", "tool": "catia_update_part"}])
        self.plan_run(steps=steps)
        doc = self.active_document()
        actual = self.get_inertia()["volume_mm3"]
        expected = math.pi * (radius_mm ** 2 - (bore_mm / 2) ** 2) * height_mm
        if not math.isclose(actual, expected, abs_tol=0.001, rel_tol=1e-8):
            raise ValueError(f"Disk volume mismatch {actual} vs {expected}")
        return {"document": doc, "volume_mm3": actual, "expected_mm3": expected}


class Output(io.StringIO):
    def write(self, text):
        super().write(text[:max(0, 1024 - self.tell())])
        return len(text)


def main():
    wire = sys.stdout
    try:
        spec = json.loads(sys.stdin.readline())
        payload = json.loads(spec["code"].split("\n", 1)[1])
        source = compile(payload["code"], "operation.py", "exec")
        sdk = Cad(spec, payload["id"], sys.stdin, wire)
        scope = {"cad": sdk, "args": payload["args"], "__name__": "__main__"}
        output = Output()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            if sdk.modeling_status()["gate"]["status"] != "IDLE":
                raise RuntimeError("CATIA gate is busy")
            sdk.connect()
            exec(source, scope)
        data = {"result": scope.get("result"), "stdout": output.getvalue()}
        if len(json.dumps(data, ensure_ascii=False, allow_nan=False).encode()) > 8192:
            raise ValueError("Return a smaller result under 8192 bytes")
        response = {"type": "done", "value": data}
    except BaseException:
        response = {"type": "error", "error": traceback.format_exc(limit=4)[-1800:]}
    wire.write(json.dumps(response, allow_nan=False) + "\n")
    wire.flush()


if __name__ == "__main__":
    main()
