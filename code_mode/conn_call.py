"""Run one CATIA-Conn tool or script from the console using the actual stdio protocol."""
import argparse
import asyncio
import base64
import json
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main(options):
    server_args = [str(Path(__file__).with_name("catia_conn.py"))]
    for key in ("backends", "node", "worker"):
        value = getattr(options, key)
        if value:
            server_args.extend(["--" + key, value])
    if options.trusted_python:
        server_args.append("--trusted-python")
    params = StdioServerParameters(command=sys.executable, args=server_args)
    payload = json.loads(options.args)
    if options.file:
        if options.tool != "operation_script_exec" or not options.request_id:
            raise ValueError("Use operation_script_exec --request-id ID with --file")
        payload = {"request_id": options.request_id, "code": options.file.read_text(encoding="utf-8-sig"),
                   "language": "python" if options.file.suffix == ".py" else "javascript", "args": payload}
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            if options.tool == "list":
                print("\n".join(t.name for t in (await session.list_tools()).tools))
                return 0
            result = await session.call_tool(options.tool, payload)
            while True:
                if result.isError:
                    print(result.content[0].text, file=sys.stderr)
                    return 1
                data = result.structuredContent or json.loads(result.content[0].text)
                if data.get("status") != "RUNNING" or options.tool not in ("operation_script_exec", "stage_run"):
                    break
                result = await session.call_tool("operation_status", {"operation_id": data["operation_id"], "wait_ms": 20000})
            print(json.dumps(data, ensure_ascii=False, indent=2))
            if options.image:
                image = next((c for c in result.content if c.type == "image"), None)
                if not image:
                    raise ValueError("No image in this result")
                with options.image.open("xb") as output:
                    output.write(base64.b64decode(image.data))
            if data.get("status") in ("FAILED", "UNCERTAIN", "REJECTED_BUSY", "NOT_FOUND"):
                return 1
            return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tool", nargs="?", default="health")
    parser.add_argument("--args", default="{}", help="JSON tool arguments or script arguments")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--image", type=Path, help="Save the first returned MCP image to a new file")
    parser.add_argument("--request-id")
    parser.add_argument("--trusted-python", action="store_true")
    for key in ("backends", "node", "worker"):
        parser.add_argument("--" + key)
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(asyncio.run(main(parser.parse_args())))
