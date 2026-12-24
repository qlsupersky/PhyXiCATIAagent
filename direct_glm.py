"""Direct GLM transport and program protocol for the local CAD connector."""
import base64
import json
import os
from pathlib import Path
import re
import sqlite3
import tomllib
from urllib.parse import urlsplit
from urllib.request import Request, build_opener
from urllib.error import HTTPError, URLError

from providers import NoRedirect

DEFAULT_MODEL = 'glm-5.3-flash'
DEFAULT_PROVIDER = 'phyxi-catia-micu-glm-5-3-flash'

SYSTEM = """You operate CATIA using JavaScript Code Mode. Respond with exactly one JSON object:
{"action":"catalog","server":"catia-v5","names":["exact_tool_name"]}
{"action":"run","code":"const r = await ...; return {summary: r.data};"}
{"action":"reply","text":"Answer or ask a clarification in the user's language"}
Catalog supports catia-v5 only. An empty names array lists names;
provide up to 12 exact names to inspect input schemas. Catalog is read-only.
Programs are async JavaScript function bodies. Use tools.catia_v5 with await. Results are {ok,data,uncertain,images}.
No shell, imports, files or network in the guest. Keep final JSON under 8192
UTF-8 bytes. Use loops, filtering, and assertions. The connector handles IDs
and waiting. Check modeling_status gate before changes and after any ambiguity.
Use catia_plan_run for dependent sketch create, draw, close and feature steps.
Before the first document operation, use catia_connect to acquire CATIA.
For drawing requests discover catia_drafting. Use project for linked orthographic views and flatten
for a separate isolated 2D view. The single-view rebuild requires explicit thickness and a profile.
Use ortho for independent XY/XZ/YZ including hidden lines. dimensions=true lays out native dimensions
and adds a detail sheet to project. Return all pdfs. Analyze three aligned independent 1:1 views with
analyze before reconstruct: axial bores, blind steps, bosses and supported windowed rims. Reject
ambiguous or missing edges. Summarize counts, do not return raw contours or measurements.
For DFM use catia_pmi selection, dfm_check, dfm, dfm_list or dfm_scan across Part bodies with
rules containing requested diameter, radius or gap lower bounds in mm. Ask for missing limits.
Report incomplete coverage, contact exclusions and unresolved issues. Cylinders include bosses.
Gap is minimum face distance, not certified wall thickness. Use write=true only for requested
native annotations. After modifying a managed part call dfm_recheck with write=true on the exact
edited copy before saving and report pass, fail, unresolved and errors. Never replay writes.
Use native FT&A for attached notes, datums, dimensions and DFM. Clearly label local comments.
For new native parts, modeling_execute accepts ASCII CATScript beginning
Language="VBSCRIPT", with CATMain(runId, outputPath, resultPath), one new Part
and body.Name="Own_" & runId. Its checks object has features (name and optional
depth_mm and symmetric), sketch_count and volume_mm3 (number or null).
For immutable inner requests such as modeling_execute or catia_plan_run,
derive a unique ID from the injected JS constant connectorRequestId and a
short suffix. Do not invent a repeated fixed ID.
For edits, verify the exact active file path, SaveAs a new copy before edits,
and preserve other documents. Document, save and export paths use file_path.
Use {} to save an already named file. Compare actual named parameters and
explicit tolerances before and after reopening. No arbitrary macro OS access.
Only claim geometry checks supported by real measurements. Image attachments
are supplied as pixels. Distinguish observations from inferred dimensions.
Ask about ambiguous design changes. No automatic repair after a known failure:
read the diagnostic and describe the issue. Never retry uncertain work.
For a chat-only task, use reply without needing to access CAD.
"""


class ConnectorError(ValueError):
    """A bounded, user-facing error that does not include upstream content."""


def credentials(provider=DEFAULT_PROVIDER):
    base = os.getenv('PHYXI_GLM_BASE_URL')
    key = os.getenv('PHYXI_GLM_API_KEY')
    if base or key:
        if not base or not key:
            raise ConnectorError('请同时设置 PHYXI_GLM_BASE_URL 和 PHYXI_GLM_API_KEY')
        return base, key
    db = Path.home()/'.cc-switch/cc-switch.db'
    try:
        with sqlite3.connect(db.as_uri()+'?mode=ro', uri=True) as conn:
            row = conn.execute("select settings_config from providers where id=? and app_type='codex'",
                               (provider,)).fetchone()
        settings = json.loads(row[0])
        config = tomllib.loads(settings['config'])
        return config['model_providers'][config['model_provider']]['base_url'], settings['auth']['OPENAI_API_KEY']
    except (sqlite3.Error, ValueError, TypeError, KeyError, IndexError):
        raise ConnectorError('找不到 GLM 配置。请通过 CCSwitch 或本机环境变量配置。') from None


def image_part(data, mime):
    encoded = base64.b64encode(data).decode('ascii')
    return {'type':'image_url','image_url':{'url':f'data:{mime};base64,{encoded}'}}


def parse_action(content):
    if not isinstance(content,str) or len(content.encode()) > 420_000:
        raise ConnectorError('模型没有返回有效的编排动作')
    fenced = re.fullmatch(r'\s*```(?:json)?\s*([\s\S]+?)\s*```\s*', content, re.I)
    try:
        row = json.loads(fenced[1] if fenced else content)
    except ValueError:
        raise ConnectorError('模型没有返回有效的 JSON 编排动作') from None
    if not isinstance(row,dict):
        raise ConnectorError('模型动作必须是 JSON 对象')
    action = row.get('action')
    if action == 'reply' and set(row)=={'action','text'} and isinstance(row['text'],str) and row['text'].strip():
        return row
    if action == 'run' and set(row)=={'action','code'} and isinstance(row['code'],str) and 0 < len(row['code'].strip().encode()) <= 65536:
        return row
    if action == 'catalog' and set(row)=={'action','server','names'} and row['server'] == 'catia-v5':
        names = row['names']
        if isinstance(names,list) and len(names)<=12 and all(isinstance(n,str) and re.fullmatch(r'[a-z0-9_]{1,100}',n) for n in names):
            return row
    raise ConnectorError('模型动作字段不符合连接器协议')


class GLM:
    def __init__(self, base, key, model=DEFAULT_MODEL, protocol='chat'):
        if protocol not in ('chat','responses'):
            raise ConnectorError('不支持的 API 接口类型')
        suffix = '/responses' if protocol == 'responses' else '/chat/completions'
        base = base.strip().rstrip('/')
        parsed = urlsplit(base)
        if (parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment
                or parsed.path.endswith(('/chat/completions','/responses'))):
            raise ConnectorError('请配置模型服务根地址，如 https://服务地址/v1')
        if not key or '\r' in key or '\n' in key:
            raise ConnectorError('GLM API Key 格式无效')
        if not re.fullmatch(r'[A-Za-z0-9_./-]{1,120}', model):
            raise ConnectorError('模型标识无效')
        self.url, self.key, self.model = base + suffix, key, model
        self.protocol = protocol
        self.opener = build_opener(NoRedirect())

    def complete(self, messages):
        if self.protocol == 'responses':
            converted = []
            for message in messages:
                content = message['content']
                parts = [{'type':'input_text','text':content}] if isinstance(content,str) else [
                    {'type':'input_text','text':p['text']} if p['type']=='text' else
                    {'type':'input_image','image_url':p['image_url']['url'],'detail':'auto'} for p in content]
                converted.append({'role':message['role'],'content':parts})
            payload = {'model':self.model,'input':converted,'stream':False,'store':False}
        else:
            payload = {'model':self.model,'messages':messages,'stream':False}
        request = Request(self.url, json.dumps(payload,ensure_ascii=False).encode(),
                          {'Authorization':'Bearer '+self.key,'Content-Type':'application/json'})
        try:
            with self.opener.open(request, timeout=150) as result:
                raw = result.read(4*1024*1024+1)
            if len(raw)>4*1024*1024:
                raise ConnectorError('GLM 响应超过 4 MiB')
            data = json.loads(raw)
            if self.protocol == 'responses':
                if data.get('status') != 'completed':
                    raise ConnectorError('GLM 响应未完成')
                return ''.join(part['text'] for item in data['output'] if item.get('type')=='message'
                               for part in item['content'] if part.get('type')=='output_text')
            choice = data['choices'][0]
            if choice.get('finish_reason') != 'stop':
                raise ConnectorError('GLM 回复未正常结束')
            return choice['message']['content']
        except HTTPError as error:
            raise ConnectorError(f'GLM API 返回 HTTP {error.code}，请检查模型、凭据和接口类型') from None
        except (URLError, TimeoutError, OSError):
            raise ConnectorError('无法取得 GLM 响应，请检查网络或服务状态') from None
        except (KeyError, IndexError, TypeError, AttributeError, UnicodeError, json.JSONDecodeError):
            raise ConnectorError('GLM 响应格式与当前接口类型不匹配') from None
