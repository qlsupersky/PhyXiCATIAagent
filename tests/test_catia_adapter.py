"""Optional upstream contract checks; no CATIA COM calls are dispatched."""
import asyncio
import base64
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catia_adapter import make_server


@unittest.skipUnless(os.environ.get('PHYXI_TEST_CATIA_UPSTREAM'), 'set PHYXI_TEST_CATIA_UPSTREAM to the deployed upstream source')
class AdapterContract(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        base = Path(os.environ['PHYXI_TEST_WORK']); base.mkdir(parents=True, exist_ok=True)
        os.environ['CATIA_MCP_LOG_FILE'] = str(base / 'adapter-offline.log')
        self.temp = tempfile.TemporaryDirectory(dir=base); self.root = Path(self.temp.name)
        self.server = make_server(os.environ['PHYXI_TEST_CATIA_UPSTREAM'], self.root, self.root / 'gate.sqlite')

    async def asyncTearDown(self):
        await self.server.close()
        self.temp.cleanup()

    async def test_original_schemas_and_compact_catalog(self):
        result = await self.server.call_tool('catia_plan_catalog', {})
        data = result.structuredContent
        names = [row['name'] for row in data['tools']]
        self.assertEqual(self.server.server.name, 'catia-v5')
        self.assertEqual(len(names), 103)
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual({n for n in names if n.startswith('modeling_')}, {'modeling_execute', 'modeling_status'})
        self.assertNotIn('modeling_execute', self.server.original_schemas)
        self.assertEqual(len(self.server.original_schemas), 98)
        self.assertNotIn('inputSchema', data['tools'][0])
        selected = await self.server.call_tool('catia_plan_catalog', {'names':['catia_pad'], 'include_schema':True})
        self.assertEqual(selected.structuredContent['tools'][0]['inputSchema'], self.server.original_schemas['catia_pad'])
        self.assertEqual(data['adapter']['version'], '0.7.0')

    async def test_interactive_unified_catalog(self):
        server = make_server(None, self.root, self.root / 'gate.sqlite', interactive=True)
        try:
            names = [item["name"] for item in server.catalog()["tools"]]
            self.assertEqual(len(names),106)
            self.assertEqual(len(set(names)),106)
            self.assertTrue({"catia_drafting","catia_pmi","catia_review"} <= set(names))
            server.validate_original("catia_drafting", {"document_id":"x","action":"project","pdf":True})
            server.validate_original("catia_pmi", {"document_id":"x","action":"dfm_check","rule":"gap","minimum_mm":2})
        finally:
            await server.close()

    async def test_native_routes_require_exactly_one_mode(self):
        direct = dict(request_id='fresh', requirement='part', macro_ascii='ascii', checks={})
        prepared = dict(job_id='native-' + 'f' * 24, macro_ascii='ascii')
        self.server.plans.run = lambda *a: self.fail('nested plan gate')
        with patch('native_mcp.NativeService') as service:
            for invalid in ({}, {**direct, **prepared}, {**prepared, 'summary': 'bad'}, {'macro_ascii': 'ascii'}):
                self.assertTrue((await self.server.call_tool('modeling_execute', invalid)).isError)
            service.assert_not_called()
            service.return_value.execute_request.return_value = {'final': {'passed': True}}
            self.assertFalse((await self.server.call_tool('modeling_execute', direct)).isError)
            service.return_value.execute_request.assert_called_once_with(**direct)
            service.return_value.run.return_value = {'state': 'FAILED', 'completion': 'KNOWN_FINISHED'}
            result = await self.server.call_tool('modeling_execute', prepared)
            service.return_value.run.assert_called_once_with(**prepared)
            self.assertTrue(result.isError)
            self.assertEqual(result.structuredContent['completion'], 'KNOWN_FINISHED')
            service.return_value.run.side_effect = RuntimeError('lost bridge')
            result = await self.server.call_tool('modeling_execute', prepared)
            self.assertEqual(result.structuredContent['completion'], 'UNCERTAIN')

    async def test_native_status_and_plan_share_gate(self):
        self.server.plans.dispatch = lambda *a: self.fail('CAD dispatched')
        state = await self.server.call_tool('modeling_status', {})
        self.assertEqual(state.structuredContent['gate'], self.server.plans.gate.snapshot())
        self.assertFalse(state.structuredContent['CAD_dispatch'])
        invalid = await self.server.call_tool('modeling_execute', {'job_id':'native-'+'b'*24, 'macro_ascii':'X'})
        self.assertTrue(invalid.isError)
        self.assertEqual(self.server.plans.gate.snapshot()['status'], 'IDLE')

    async def test_duplicate_tool_rejected(self):
        with patch('native_mcp.NATIVE_TOOLS', [{'name': 'catia_pad', 'inputSchema': {}}]):
            with self.assertRaisesRegex(ValueError, 'Duplicate'):
                make_server(None, self.root, self.root / 'gate.sqlite')

    async def test_status_validates_without_dispatch(self):
        self.server.plans.dispatch = lambda n,a:self.fail('dispatched')
        result = await self.server.call_tool('catia_plan_status', {'request_id':{}})
        self.assertTrue(result.isError)
        self.assertEqual(self.server.plans.gate.snapshot()['status'], 'IDLE')

    async def test_native_mcp_image_is_preserved(self):
        data = base64.b64encode(b'image-fixture').decode()
        self.server.plans.dispatch = lambda n,a:{'content':[{'type':'image','mimeType':'image/png','data':data}]}
        result = self.server._execute_tool('catia_plan_run', {'request_id':'image-fixture','steps':[{'id':'image','tool':'catia_list_documents'}]})
        self.assertTrue(result.structuredContent['ok'])
        self.assertEqual(result.content[-1].type, 'image')
        self.assertEqual(result.content[-1].data, data)

    async def test_runtime_value_error_keeps_uncertainty(self):
        def crash(n,a): raise ValueError('after dispatch')
        self.server.plans.dispatch = crash
        with self.assertRaises(ValueError):
            self.server._execute_tool('catia_plan_run', {'request_id':'runtime-fixture','steps':[{'id':'one','tool':'catia_list_documents'}]})
        self.assertEqual(self.server.plans.gate.snapshot()['status'], 'FROZEN')


if __name__ == '__main__': unittest.main()
