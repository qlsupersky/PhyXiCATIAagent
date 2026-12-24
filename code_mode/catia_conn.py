"""Standalone stdio MCP connector for CATIA V5. No model credentials required."""
import argparse
import base64
from contextlib import asynccontextmanager
import json
import math
import os
from pathlib import Path
import shutil
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent

from conn_core import Connector, ConnectorEngine, interactive_config
from engine import load_config
from feedback import content_for_status


def picture(info, data, mime):
    return CallToolResult(structuredContent=info, content=[
        TextContent(type="text", text=json.dumps(info, ensure_ascii=False)),
        ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType=mime)])


def server(conn):
    @asynccontextmanager
    async def lifespan(_):
        try:
            yield {}
        finally:
            await conn.engine.aclose()

    mcp = FastMCP("CATIA-Conn", lifespan=lifespan, instructions=(
        "Read catia://skill and catia://api. Call context for the exact active document_id. "
        "Use operation_script_exec with a unique request_id. Poll operation_status if running. "
        "Never repeat uncertain mutations. Python mode is trusted local execution, opt-in only."))

    @mcp.resource("catia://skill")
    def skill() -> str:
        return Path(__file__).with_name("CATIA-CONN.md").read_text(encoding="utf-8")

    @mcp.resource("catia://api")
    async def api() -> str:
        lines = ["Python cad.NAME(**kwargs) or JavaScript await tools.catia_v5.TOOL({...})"]
        for server_name in ("catia-v5",):
            for item in (await conn.engine.catalog(server_name, []))["tools"]:
                name = item["name"]
                description = " ".join(item["description"].split())
                lines.append(f"cad.{name.removeprefix('catia_')} / tools.catia_v5.{name} — {description}")
        return "\n".join(lines)

    @mcp.tool()
    async def health() -> dict:
        """Check backend tool discovery and enabled runtimes. Does not dispatch CATIA."""
        return await conn.health()

    @mcp.tool()
    async def ptc_catalog(server: str, names: list[str] | None = None) -> dict:
        """Discover unified catia-v5 names, or inspect up to 12 exact schemas."""
        return await conn.engine.catalog(server, names or [])

    @mcp.tool()
    async def operation_script_exec(request_id: str, code: str, args: dict | None = None,
                                    language: Literal["javascript", "python"] = "javascript",
                                    wait_ms: int = 20000) -> CallToolResult:
        """Run a QuickJS body with args, tools, cad.near and return, or trusted opt-in Python
        with cad, args and result. CATIA auto-connects. Partial writes possible. Never replay.
        """
        result = await conn.script(request_id, code, args or {}, language, wait_ms)
        return content_for_status(result, True)

    @mcp.tool()
    async def operation_status(operation_id: str, wait_ms: int = 0, include_feedback: bool = True) -> CallToolResult:
        """Read durable operation status and available native feedback without resubmitting."""
        result = await conn.engine.wait_status(operation_id, wait_ms)
        return content_for_status({**result, "operation_id": operation_id}, include_feedback)

    @mcp.tool()
    async def context() -> dict:
        """Connect to CATIA, launching if necessary. Return open documents and active identity."""
        return await conn.context()

    @mcp.tool()
    async def inspect_document(document_id: str, parameter_filter: str = "", offset: int = 0,
                               limit: int = 40) -> dict:
        """Read active document tree, inertia and paged native parameters. Use the exact context path."""
        if offset < 0 or not 1 <= limit <= 200:
            raise ValueError("Invalid page")
        item = await conn.inspect(document_id)
        entries = [p for p in item["parameters"] if parameter_filter.casefold() in p["name"].casefold()]
        return {**item, "matching_parameters": len(entries), "parameters": entries[offset:offset+limit]}

    @mcp.tool()
    async def capture_view(document_id: str, fit: bool = False) -> CallToolResult:
        """Capture the actual CATIA viewport as JPEG. fit changes the view to isometric."""
        return picture({"document_id": document_id}, await conn.capture(document_id, fit), "image/jpeg")

    @mcp.tool()
    async def live_state(document_id: str | None = None, since_seq: int = 0,
                         include_parameters: bool = False, auto_dfm: bool = False) -> dict:
        """Sample active model, compare recorded snapshots, auto_dfm=True remeasures and updates managed FT&A notes on change."""
        return await conn.live(document_id, since_seq, include_parameters, auto_dfm)

    @mcp.tool()
    async def live_brep(document_id: str, surface: str = "", offset: int = 0, limit: int = 40,
                        snapshot_id: str | None = None, edges: bool = False) -> dict:
        """Export a fresh STEP, analyze B-Rep via OCP. Optional surface filter e.g. cylinder.
        Face signatures describe this snapshot only. No persistent native identity.
        """
        if offset < 0 or not 1 <= limit <= 200:
            raise ValueError("Invalid page")
        info = conn.brep_snapshot(document_id, snapshot_id) if snapshot_id else await conn.geometry(document_id)
        faces = [face for face in info.pop("faces") if not surface or face["surface"] == surface.lower()]
        edge_list = info.pop("edges")
        if edges:
            return {**info, "edges": edge_list[offset:offset+limit]}
        return {**info, "matching_faces": len(faces), "faces": faces[offset:offset+limit]}

    @mcp.tool()
    def find_faces(document_id: str, snapshot_id: str, surface: str = "",
                   radius_mm: float | None = None, normal: list[float] | None = None,
                   center_mm: list[float] | None = None, tolerance_mm: float = 0.001,
                   expected_count: int = 1) -> dict:
        """Filter STEP faces by type, cylinder radius, plane normal or area centroid.
        Check matched before use. Snapshot IDs are not CATIA automation references.
        """
        return conn.find_faces(document_id, snapshot_id, surface, radius_mm, normal,
                               center_mm, tolerance_mm, expected_count)

    @mcp.tool()
    async def trace_face(document_id: str, before: str, after: str, face_id: str) -> dict:
        """Compare a STEP face f-number between two saved-model snapshot IDs by measured overlap.
        Evidence only, never use STEP indices to select CATIA geometry.
        """
        return await conn.trace_face(document_id, before, after, face_id)

    @mcp.tool()
    async def drafting(document_id: str, action: Literal["project", "flatten", "inspect", "profile", "rebuild", "ortho", "analyze", "reconstruct", "entities"],
                       options: dict | None = None) -> dict:
        """Project CATPart to linked views or flatten into a separate isolated view. Inspect active sheet. ortho produces isolated XY/XZ/YZ views with hidden lines and optional dimensions. analyze/reconstruct read those views instead of using a fixed thickness.
        Profile/rebuild require view_name. Rebuild requires explicit thickness_mm and treats circles as
        through holes inside a single boundary. Optional new output_path. project/flatten/ortho support pdf and dimensions. Check dimension_scope and limitation for extents-only results."""
        return await conn.drafting(document_id, action, **(options or {}))

    @mcp.tool()
    async def native_pmi(document_id: str, action: Literal["selection", "comment", "note", "datum",
                         "diameter", "radius", "distance", "measure", "list", "pick", "browse", "sketch", "dfm", "dfm_check", "dfm_list", "dfm_scan", "dfm_recheck"],
                         options: dict | None = None) -> dict:
        """Read selection first. Supply its token in options for local comment, native note, datum,
        diameter, radius, distance or measure. list reads FT&A. browse/pick replace selection.
        dfm_check verifies a minimum in mm. dfm writes a native FT&A issue. dfm_list reads issues. dfm_scan uses rules with minimum diameter/radius/gap. dfm_recheck remeasures tagged geometry. write defaults to false.
        sketch writes planar geometry. Inspect catia_pmi schema for options. No automatic save."""
        return await conn.pmi(document_id, action, **(options or {}))

    @mcp.tool()
    async def native_faces(document_id: str, offset: int = 0, limit: int = 20) -> dict:
        """Enumerate current main-body CATIA face labels. Replaces and clears current selection."""
        return await conn.review(document_id, "faces", offset=offset, limit=limit)

    @mcp.tool()
    async def pin_face(document_id: str, item_id: str, label: str) -> dict:
        """Highlight one exact native face, then store the verified reference for later use."""
        await conn.inspect(document_id)
        hit = await conn.review(document_id, "highlight", label=label)
        return conn.state.item(document_id, item_id, "face", {"label": hit["label"]})

    @mcp.tool()
    async def locate_face(document_id: str, item_id: str) -> dict:
        """Re-resolve a stored exact main-body face label. Never substitute nearest geometry."""
        item = conn.state.item(document_id, item_id)
        if item["kind"] != "face":
            raise ValueError("Expected a pinned CATIA face")
        return await conn.review(document_id, "highlight", label=item["label"])

    @mcp.tool()
    def trace_lineage(document_id: str, entity_id: str) -> dict:
        """Query observed name history by exact Body/Feature or full parameter name."""
        return conn.state.lineage(document_id, entity_id)

    @mcp.tool()
    def events_since(since_seq: int = 0, document_id: str | None = None, limit: int = 100) -> dict:
        """Read recorded deltas and review events without CAD. Use live_state to sample changes."""
        return {"events": conn.state.events(since_seq, document_id, limit)}

    @mcp.tool()
    async def stage_run(document_id: str, stage_id: str, expected_revision: int, steps: list[dict]) -> dict:
        """Append 1–28 native steps {id,tool,arguments,expect?} with path/revision guards.
        A successful new stage rechecks managed DFM notes without saving. Identical stage returns the earlier record. Changed inputs require a new stage. No rollback.
        """
        return await conn.stage(document_id, stage_id, expected_revision, steps)

    @mcp.tool()
    async def fta_query(document_id: str, kind: str | None = None, health: str | None = None,
                        source: Literal["local", "native", "dfm"] = "local",
                        offset: int = 0, limit: int = 20) -> dict:
        """Use source=native for CATPart FT&A or dfm for its DFM issues, both paged.
        Default local keeps the original offline review query with kind and health filters."""
        if source != "local":
            if kind or health or offset < 0 or not 1 <= limit <= 100:
                raise ValueError("Native PMI accepts offset >= 0 and limit 1..100, no local filters")
            result = await conn.pmi(document_id, "dfm_list" if source == "dfm" else "list",
                                    offset=offset, limit=limit)
            return {**result, "source": source}
        items = conn.state.query(document_id, kind)
        return {"items": [i for i in items if not health or i.get("health") == health]}

    @mcp.tool()
    def review_note(document_id: str, item_id: str, text: str,
                    kind: Literal["annotation", "datum", "linter"] = "annotation",
                    target: str = "", severity: Literal["info", "warning", "error"] = "info") -> dict:
        """Store a local annotation, datum label or separate linter hint for an inspected model."""
        conn.state.read(document_id)
        return conn.state.item(document_id, item_id, kind, {"text": text, "target": target, "severity": severity})

    @mcp.tool()
    def delete_review_item(document_id: str, item_id: str) -> dict:
        """Remove a local overlay only."""
        return conn.state.item(document_id, item_id, delete=True)

    @mcp.tool()
    def update_measurement_tolerance(document_id: str, measurement_id: str, nominal: float,
                                     plus_tol: float, minus_tol: float, target: str | None = None) -> dict:
        """Create/update a local check using volume_mm3, area_mm2 or an exact parameter in native units."""
        conn.state.read(document_id)
        if not target:
            target = conn.state.item(document_id, measurement_id)["target"]
        conn.state.item(document_id, measurement_id, "measurement", {
            "target": target, "nominal": nominal, "plus_tol": plus_tol, "minus_tol": minus_tol})
        return next(row for row in conn.state.query(document_id) if row["id"] == measurement_id)

    @mcp.tool()
    def update_section_view(document_id: str, section_id: str, plane_preset: Literal["X", "Y", "Z"],
                            offset_mm: float) -> dict:
        """Define a local section at an absolute X/Y/Z coordinate in mm."""
        conn.state.read(document_id)
        if not math.isfinite(offset_mm):
            raise ValueError("Invalid offset")
        return conn.state.item(document_id, section_id, "section",
                               {"axis": plane_preset, "offset_mm": offset_mm, "enabled": False})

    @mcp.tool()
    async def activate_section_view(document_id: str, section_id: str, enabled: bool = True) -> CallToolResult:
        """Render a STEP section as a PNG for review. Does not modify CATIA's native viewport."""
        spec = conn.state.item(document_id, section_id)
        if spec["kind"] != "section":
            raise ValueError("Expected section ID")
        if not enabled:
            item = conn.state.item(document_id, section_id, "section", {"enabled": False})
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(item))], structuredContent=item)
        data = await conn.geometry(document_id, spec)
        conn.state.item(document_id, section_id, "section", {"enabled": True})
        return picture(data, Path(data["image"]).read_bytes(), "image/png")

    return mcp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backends", default=os.getenv("PHYXI_PTC_BACKENDS",
                        Path.home() / ".codex/phyxi-code-mode/backends.json"))
    parser.add_argument("--node", default=os.getenv("PHYXI_PTC_NODE") or shutil.which("node"))
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--trusted-python", action="store_true",
                        help="Allow trusted local Python code with the user's OS access")
    options = parser.parse_args()
    if not options.node:
        parser.error("Specify --node or add Node.js to PATH")
    config = interactive_config(load_config(options.backends))
    engine = ConnectorEngine(config["catia-v5"]["env"]["PHYXI_NATIVE_WORKSPACE"],
                             config, options.node, worker=options.worker)
    engine.trusted_python = options.trusted_python
    server(Connector(engine)).run(transport="stdio")


if __name__ == "__main__":
    main()
