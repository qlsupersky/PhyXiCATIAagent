"""Loopback-only WebUI, per-process authentication, no generic OpenCode proxy."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import secrets
import threading
import time
from urllib.parse import parse_qs, urlparse
import webbrowser

ROOT = Path(__file__).resolve().parent


def create_server(backend, port=0, token=None):
    token = token or secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass

        def reply(self, value, status=200):
            raw = json.dumps(value, ensure_ascii=False).encode()
            self.send_response(status); self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store'); self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)

        def authorized(self):
            expected_host = '127.0.0.1:' + str(self.server.server_port)
            if self.headers.get('Host') != expected_host: return False
            origin = self.headers.get('Origin')
            if origin and origin != 'http://' + expected_host: return False
            return hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token)

        def stream_events(self):
            query = parse_qs(urlparse(self.path).query)
            cursor = int(self.headers.get('Last-Event-ID') or query.get('since_seq', ['0'])[0])
            if cursor < 0 or cursor >= 2**63:
                return self.reply({'error': 'Invalid event cursor'}, 400)
            state = backend.runtime.connector.state
            if query.get("watch") == ["1"]:
                backend.runtime.window_events.start()
            if query.get("tail") == ["1"] and not self.headers.get("Last-Event-ID"):
                with state.transaction() as db:
                    cursor = db.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            try:
                while True:
                    events = state.events(cursor)
                    for event in events:
                        cursor = event['seq']
                        self.wfile.write(f"id: {cursor}\nevent: {event['event']}\ndata: {json.dumps(event)}\n\n".encode())
                    if not events:
                        self.wfile.write(b': heartbeat\n\n')
                    self.wfile.flush()
                    time.sleep(1)
            except (ConnectionError, OSError):
                return

        def do_GET(self):
            path = urlparse(self.path).path
            if path.startswith('/api/'):
                if not self.authorized(): return self.reply({'error': 'Unauthorized'}, 401)
                try:
                    if path == '/api/events' and getattr(backend, 'mode', None) == 'direct':
                        return self.stream_events()
                    if path == '/api/state': return self.reply(backend.state())
                    if path.startswith('/api/jobs/'): return self.reply(backend.job(path.split('/')[-1]))
                    return self.reply({'error': 'Not found'}, 404)
                except (ValueError, KeyError) as error: return self.reply({'error': str(error)}, 400)
            mapping = {'/': 'index.html', '/app.js': 'app.js', '/style.css': 'style.css', '/pmi.js': 'pmi.js'}
            if path not in mapping: return self.reply({'error': 'Not found'}, 404)
            raw = (ROOT / 'webui' / mapping[path]).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', (mimetypes.guess_type(mapping[path])[0] or 'text/plain') + '; charset=utf-8')
            self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' blob: data:; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header('Cache-Control', 'no-store'); self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)

        def do_POST(self):
            if not self.authorized(): return self.reply({'error': 'Unauthorized'}, 401)
            try:
                count = int(self.headers.get('Content-Length', '0'))
                if count <= 0 or count > 24*1024*1024: return self.reply({'error': 'Invalid body size'}, 413)
                body = json.loads(self.rfile.read(count))
                route = urlparse(self.path).path
                if route == '/api/connect': result = backend.connect()
                elif route == '/api/observe' and getattr(backend, 'mode', None) == 'direct':
                    result = backend.observe(body.get('capture') is True, **({'auto_dfm':body['auto_dfm']} if body.get('auto_dfm') else {}))
                elif route == '/api/review' and getattr(backend, 'mode', None) == 'direct':
                    result = backend.review(body)
                elif route == '/api/drafting' and getattr(backend, 'mode', None) == 'direct':
                    result = backend.drafting(body)
                elif route == '/api/pmi' and getattr(backend, 'mode', None) == 'direct':
                    result = backend.pmi(body)
                elif route == '/api/radial' and getattr(backend, 'mode', None) == 'direct':
                    result = backend.radial.enable(body.get("enabled") is True)
                elif route == '/api/new': result = backend.new(body.get('model'), body.get('agent'))
                elif route == '/api/select': result = backend.select(body['session'])
                elif route == '/api/refresh': result = backend.refresh()
                elif route == '/api/send': result = backend.send(body['operation_id'], body.get('text', ''), body.get('files', []), body.get('model'), body.get('agent'))
                elif route == '/api/interrupt': result = backend.interrupt()
                elif route == '/api/stop-waiting': result = backend.stop_waiting()
                elif route == '/api/full':
                    if getattr(backend,'mode',None) == 'direct':
                        return self.reply({'error':'当前入口使用本机 GLM 连接器'},404)
                    with backend.guard:
                        if not backend.link.session: backend.new()
                        result = {'pid': backend.link.open_full_interface()}
                else: return self.reply({'error': 'Not found'}, 404)
                self.reply(result)
            except (ValueError, KeyError, TypeError) as error: self.reply({'error': str(error)}, 400)
            except Exception as error:
                # Avoid exposing provider/server bodies or auth values to browsers.
                self.reply({'error': type(error).__name__ + '；请刷新同一会话核对，未自动重发'}, 500)

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    return server, token


def main():
    from web_backend import WebBackend
    parser = argparse.ArgumentParser()
    parser.add_argument('--workspace', type=Path)
    parser.add_argument('--project', type=Path)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--browser', action='store_true')
    parser.add_argument('--descriptor-stdout', action='store_true')
    args = parser.parse_args()
    config = json.loads((ROOT / 'config.json').read_text(encoding='utf-8-sig')) if (ROOT / 'config.json').exists() else {}
    workspace = args.workspace or Path(config.get('workspace', str(Path.home() / 'Documents/PhyXiCATIAAgent')))
    backend = WebBackend(workspace, args.project or config.get('opencode_project'))
    server, token = create_server(backend, args.port)
    url = 'http://127.0.0.1:' + str(server.server_port)
    if args.descriptor_stdout: print(json.dumps({'url': url, 'token': token}), flush=True)
    else: print('PhyXi WebUI: ' + url + ' (authenticated browser opens automatically)', flush=True)
    if args.browser: webbrowser.open(url + '/#token=' + token)
    if args.descriptor_stdout:
        # Electron closing the input pipe ends only this observer, never OpenCode/CATIA.
        import sys
        def parent_watch():
            for line in sys.stdin:
                if line.strip() == 'shutdown': break
            backend.cancel.set(); server.shutdown()
        threading.Thread(target=parent_watch, daemon=True).start()
    try: server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt: backend.cancel.set()
    finally: server.server_close()


if __name__ == '__main__': main()
