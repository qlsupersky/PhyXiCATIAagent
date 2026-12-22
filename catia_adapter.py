"""Optional upstream extension, with original tool names/STA routing retained."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid
from native_mcp import NativeTools
from plan_engine import PlanEngine, PlanInputError, PLAN_TOOLS

ADAPTER_SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def make_server(upstream=None, workspace=None, gate=None, interactive=False):
    if upstream: sys.path.insert(0, str(Path(upstream).resolve()))
    from catia_mcp.server import CATIAMCPServer, structured_result, failure
    from jsonschema import validate, ValidationError
    from mcp.types import ImageContent, EmbeddedResource
    workspace = Path(workspace or os.environ['PHYXI_NATIVE_WORKSPACE']).resolve()
    gate = gate or os.environ['PHYXI_NATIVE_GATE']

    class PlanModule:
        def get_tool_definitions(self): return PLAN_TOOLS

    class EnhancedServer(CATIAMCPServer):
        def __init__(self):
            super().__init__()
            self.server.name = "catia-v5"
            if interactive:
                from catia_review import NativeReview
                module = NativeReview(self.connection)
                self._tool_modules.append(module)
                for spec in module.get_tool_definitions():
                    if spec["name"] in self._tool_router:
                        raise ValueError("Conflicting review tool")
                    self._tool_router[spec["name"]] = module
                    self._schemas[spec["name"]] = spec["inputSchema"]
            self.original_schemas = dict(self._schemas)
            self.native = NativeTools(workspace, gate)
            self._tool_modules.extend([PlanModule(), self.native])
            names = [t["name"] for m in self._tool_modules for t in m.get_tool_definitions()]
            if len(names) != len(set(names)):
                raise ValueError("Duplicate catia-v5 tool definition")
            self.plans = PlanEngine(workspace, gate, self.raw_dispatch, self.validate_original)

        def raw_dispatch(self, name, args):
            args = dict(args)
            if name in ('catia_save_document','catia_open_document') and args.get('file_path'):
                # CATIA SaveAs on this V5 rejects Windows paths with / separators.
                args['file_path'] = os.path.normpath(args['file_path'])
            result = super()._execute_tool(name, args)
            # Upstream treats V5 drawings as Other/Unknown. Preserve the rest of the envelope.
            if name in ("catia_get_active_document_info", "catia_list_documents") and not result.isError:
                for block in result.content:
                    if block.type != "text":
                        continue
                    try:
                        payload = json.loads(block.text)
                    except ValueError:
                        continue
                    changed = False
                    for doc in payload if isinstance(payload, list) else [payload]:
                        if isinstance(doc, dict) and str(doc.get("name", "")).lower().endswith(".catdrawing"):
                            doc["type"] = "CATDrawing"
                            changed = True
                    if changed:
                        block.text = json.dumps(payload, ensure_ascii=False)
            return result

        def validate_original(self, name, args):
            if name not in self.original_schemas: raise ValueError('Unknown original CATIA tool: ' + name)
            validate(args, self.original_schemas[name])

        def catalog(self, names=(), include_schema=False):
            definitions = [d for m in self._tool_modules for d in m.get_tool_definitions()]
            if names: definitions = [d for d in definitions if d['name'] in names]
            tools = definitions if include_schema else [{'name':d['name'],'description':d['description']} for d in definitions]
            return {'ok': True, 'tools': tools, 'schemas_included': include_schema,
                    'dispatch': 'serial-STA / native shared gate', 'atomic_plan_mutex': True, 'automatic_retry_allowed': False,
                    'adapter': {'version': '0.7.0', 'pid': os.getpid(),
                                'source_sha256': ADAPTER_SOURCE_SHA256}}

        async def call_tool(self, name, arguments):
            if name in self.native.schemas:
                try:
                    validate(arguments, self.native.schemas[name])
                except ValidationError as error:
                    return failure('INVALID_ARGUMENT', error.message, 'validate', False, name)
                try:
                    data = await asyncio.to_thread(self.native.execute, name, arguments)
                except ValueError as error:
                    return failure('NATIVE_INPUT', str(error), 'validate', False, name)
                except Exception as error:
                    # Dispatch may already have happened. Preserve uncertainty for the broker.
                    return structured_result({'ok': False, 'tool': name, 'message': str(error),
                        'completion': 'UNCERTAIN' if name == 'modeling_execute' else 'KNOWN_FINISHED'})
                ok = name == 'modeling_status' or (data.get('state') != 'FAILED'
                    and (data.get('final') or {}).get('passed') is True)
                return structured_result({**data, 'ok': ok})
            # Progress/catalog is not queued behind long COM work on the STA.
            if name == 'catia_plan_status':
                try: validate(arguments, PLAN_TOOLS[1]['inputSchema'])
                except ValidationError as error: return failure('INVALID_ARGUMENT', error.message, 'validate', False, name)
                status = await asyncio.to_thread(self.plans.status, arguments.get('request_id'))
                if not arguments.get('request_id'):
                    status['plans'] = [{k:r.get(k) for k in ('request_id','status','completion','updated_at','declared_checks_passed','skipped_steps')}
                                       | {'last_event':r.get('events',[])[-1:] } for r in status['plans']]
                return structured_result({'ok': True, **status})
            if name == 'catia_plan_catalog':
                try: validate(arguments, PLAN_TOOLS[2]['inputSchema'])
                except ValidationError as error: return failure('INVALID_ARGUMENT', error.message, 'validate', False, name)
                return structured_result(self.catalog(arguments.get('names', ()), arguments.get('include_schema', False)))
            return await super().call_tool(name, arguments)

        def _execute_tool(self, name, arguments):
            try:
                if name == 'catia_plan_run':
                    validate(arguments, PLAN_TOOLS[0]['inputSchema'])
                    record = self.plans.run(arguments['request_id'], arguments['steps'])
                else:
                    record = self.plans.run('single-' + uuid.uuid4().hex, [{'id': 'single', 'tool': name, 'arguments': arguments}])
                result = structured_result({'ok': record['status'] == 'SUCCEEDED', 'code': record['status'],
                                            'tool': name, 'plan': record, 'effects': {'modified': None}})
                # Preserve native MCP images rather than hiding them in JSON text.
                for step in record['results']:
                    for content in step['raw'].get('content', []):
                        if content.get('type') == 'image': result.content.append(ImageContent(**content))
                        elif content.get('type') == 'resource': result.content.append(EmbeddedResource(**content))
                return result
            except (PlanInputError, ValidationError) as error:
                return failure('INVALID_PLAN', str(error), 'validate', False, name)

    return EnhancedServer()


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--upstream', default=os.environ.get('CATIA_UPSTREAM'))
    parser.add_argument('--interactive', action='store_true')
    args = parser.parse_args()
    workspace = Path(os.environ['PHYXI_NATIVE_WORKSPACE']).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault('CATIA_MCP_LOG_FILE', str(workspace / 'catia-mcp.log'))
    output = workspace / 'catia-v5-models'; output.mkdir(exist_ok=True)
    os.chdir(output)
    asyncio.run(make_server(args.upstream, interactive=args.interactive).run())


if __name__ == '__main__': main()
