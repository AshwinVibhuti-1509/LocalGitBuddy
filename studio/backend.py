"""Loopback-only companion to the immutable RC1 engine. No runtime dependencies."""
import argparse
import hashlib
import hmac
import json
import mimetypes
import os
from pathlib import Path
import secrets
import sys
import threading
from types import SimpleNamespace
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / 'engine'
sys.path.insert(0, str(ENGINE))
from localgitbuddy import git_client, staged, analysis, intelligence
from localgitbuddy.cli import _operational_message, _model_name
from scripts.verify_local_inference import preflight

MAX_REQUEST = 8192
ASSETS = {'/': 'index.html', '/index.html': 'index.html', '/app.js': 'app.js',
          '/style.css': 'style.css', '/adapter.js': 'adapter.js', '/evidence.js': 'evidence.js'}

class APIError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def _git_text(root, *args):
    result = git_client._run(args, str(root))
    if result.returncode:
        raise APIError(422, 'Selected folder is not an accessible Git working tree.')
    return result.stdout.decode('utf-8', 'strict').rstrip('\r\n')


def repo_root(path):
    root = Path(path).expanduser().resolve(strict=True)
    if os.name == 'nt' and str(root).startswith('\\\\'):
        raise APIError(422, 'Network paths are not supported.')
    if not root.is_dir():
        raise APIError(422, 'Select a local repository directory.')
    actual = Path(_git_text(root, 'rev-parse', '--show-toplevel')).resolve(strict=True)
    if actual != root:
        raise APIError(422, 'Select the repository root, not a subdirectory.')
    return root


def snapshot_id(snapshot):
    data = [(f.entry.path, f.entry.old_oid, f.entry.new_oid, f.entry.old_mode, f.entry.new_mode)
            for f in snapshot.files]
    return hashlib.sha256(json.dumps([data, snapshot.patch], ensure_ascii=True).encode()).hexdigest()


def view(snapshot, name, branch):
    report, _ = intelligence.review(snapshot, 'static')
    coverage = report['components']['static']
    return {'revision': snapshot_id(snapshot), 'name': name, 'branch': branch,
            'summary': analysis.summarize(snapshot), 'coverage': coverage,
            'files': [{'path': f.entry.path, 'patch': f.patch, 'added_lines': list(f.added_lines),
                       'status': f.entry.status, 'language': f.language} for f in snapshot.files],
            'report': report}


def unique(pairs):
    result = {}
    for key, val in pairs:
        if key in result:
            raise ValueError('Duplicate key')
        result[key] = val
    return result


def reject_constant(value):
    raise ValueError('Invalid numeric constant')


def analyze_snippet(language, source):
    """Only explicit pasted text; no filesystem, Git, model or source execution."""
    if language not in ('python', 'cpp') or not isinstance(source, str):
        raise APIError(400, 'Use Python or C/C++ source text.')
    try:
        size = len(source.encode('utf-8'))
    except UnicodeError:
        raise APIError(400, 'Invalid source encoding.') from None
    if size > 32768 or '\x00' in source or '\r' in source.replace('\r\n', ''):
        raise APIError(400, 'Use source up to 32 KiB without NUL or lone CR.')
    source = source.replace('\r\n', '\n')
    file = SimpleNamespace(entry=SimpleNamespace(path='<playground>'), source=source,
                           added_lines=tuple(range(1, source.count('\n') + 2)))
    status = 'complete' if source.strip() else 'empty'
    try:
        findings = (analysis.python_findings(file) if language == 'python' else analysis.cpp_findings(file)) if status != 'empty' else []
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        findings, status = [], 'unavailable'
    for finding in findings:
        finding['location_status'] = 'submitted_source_line'
    return {'engine': 'frozen_rc1', 'language': language, 'status': status, 'findings': findings,
            'limitations': 'All submitted lines are eligible, not a Git snapshot. Pattern observations only; no source execution, model request or repository access.'}


class Workspace:
    def __init__(self, paths):
        self.repos = {}
        for path in paths:
            root = repo_root(path)
            if root not in self.repos.values():
                self.repos[secrets.token_hex(12)] = root
        self.lock = threading.Lock()
        self.token = secrets.token_urlsafe(32)

    def dispatch(self, route, body):
        if route == '/api/playground':
            if set(body) != {'language', 'source'}:
                raise APIError(400, 'Invalid playground fields.')
            return analyze_snippet(body['language'], body['source'])
        if route == '/api/repos' and body == {}:
            return {'repos': [{'id': k, 'name': v.name, 'path': str(v)} for k,v in self.repos.items()]}
        if route == '/api/model' and set(body) == {'model', 'confirm'}:
            model = self._model(body)
            return self._model_check(model)
        allowed = {'/api/snapshot': {'repo'}, '/api/review': {'repo','revision','mode','model','confirm'},
                   '/api/commit': {'repo','revision','model','confirm'}}
        if route not in allowed:
            raise APIError(404, 'Unknown operation.')
        if set(body) != allowed[route]:
            raise APIError(400, 'Invalid operation fields.')
        key = body['repo']
        if not isinstance(key, str) or key not in self.repos:
            raise APIError(403, 'Repository has not been selected at launch.')
        root = self.repos[key]
        if root.resolve(strict=True) != root or repo_root(root) != root:
            raise APIError(403, 'Selected repository identity changed; restart Studio.')
        if route == '/api/review' and body['mode'] not in ('static','ai','hybrid'):
            raise APIError(400, 'Unsupported review mode.')
        snapshot = staged.read_snapshot(cwd=str(root))
        if route == '/api/snapshot':
            try:
                branch = _git_text(root, 'symbolic-ref', '--quiet', '--short', 'HEAD')
            except APIError:
                branch = 'Detached HEAD / unavailable'
            return view(snapshot, root.name, branch)
        if body['revision'] != snapshot_id(snapshot):
            raise APIError(409, 'Staged changes have changed. Refresh the repository before analysis.')
        if route == '/api/review' and body['mode'] == 'static':
            report, code = intelligence.review(snapshot, 'static')
            return {'report': report, 'exit': code}
        # No model requests, including metadata, for empty or credential-bearing snapshots.
        if not snapshot.files or analysis.snapshot_indicators(snapshot):
            if route == '/api/review':
                report, code = intelligence.review(snapshot, body['mode'])
                return {'report': report, 'exit': code}
            raise APIError(422, 'Potential credential detected; inference withheld.' if snapshot.files else 'No staged changes.')
        model = self._model(body)
        try:
            self._model_check(model)
        except APIError as err:
            if route == '/api/review' and body['mode'] == 'hybrid':
                report, _ = intelligence.review(snapshot, 'static')
                report.update(mode='hybrid', status='incomplete')
                report['components']['ai'] = {'status':'unavailable','reason':err.message}
                report['warnings'].append(err.message)
                return {'report': report, 'exit': 3}
            raise
        if route == '/api/commit':
            return {'suggestions': intelligence.get_commit_suggestions_v2(snapshot, model), 'exit':0}
        report, code = intelligence.review(snapshot, body['mode'], model)
        return {'report': report, 'exit': code}

    @staticmethod
    def _model(body):
        if body['confirm'] is not True:
            raise APIError(403, 'Confirm the running Ollama server is configured for local-only inference.')
        val = body['model']
        if not isinstance(val,str) or len(val)>128:
            raise APIError(400, 'Invalid model name.')
        try:
            return _model_name(val)
        except Exception:
            raise APIError(400, 'Invalid model name.') from None

    @staticmethod
    def _model_check(model):
        try:
            result = preflight(model)
        except Exception:
            raise APIError(422, 'Local model unavailable or metadata not accepted. No inference performed.') from None
        return {'available': True, 'model': model, 'note': 'Installed model metadata accepted; local-only operation is owner-confirmed.'}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    def __init__(self, workspace, port=0):
        self.workspace = workspace
        super().__init__(('127.0.0.1', port), Handler)
        self.host = f'127.0.0.1:{self.server_port}'
        self.origin = 'http://' + self.host


class Handler(BaseHTTPRequestHandler):
    server_version = 'LocalGitBuddyStudio/2.1'
    sys_version = ''
    def setup(self):
        super().setup()
        self.connection.settimeout(15)
    def log_message(self, *args):
        pass  # No request bodies, paths, tokens or repository data logged.
    def _headers(self, status, content_type, length):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.send_header('Connection','close')
        self.end_headers()
    def _send(self, status, payload):
        raw = json.dumps(payload, ensure_ascii=True, allow_nan=False).encode('utf-8')
        self._headers(status, 'application/json; charset=utf-8', len(raw))
        self.wfile.write(raw)
    def _boundary(self, sensitive=False):
        if self.headers.get_all('Host') != [self.server.host]:
            raise APIError(403, 'Host not allowed.')
        origins = self.headers.get_all('Origin')
        if (origins is not None and origins != [self.server.origin]) or self.headers.get('Sec-Fetch-Site') in ('cross-site','same-site'):
            raise APIError(403, 'Origin not allowed.')
        if sensitive:
            auth = self.headers.get_all('Authorization')
            if not auth or len(auth)!=1 or not hmac.compare_digest(auth[0].encode('utf-8'), ('Bearer '+self.server.workspace.token).encode()):
                raise APIError(401, 'Session authorization required. Reopen the launcher URL.')
            if origins != [self.server.origin]:
                raise APIError(403, 'Origin not allowed.')
    def do_GET(self):
        try:
            self._boundary()
            if self.path not in ASSETS:
                raise APIError(404,'Not found.')
            file = ROOT / 'local' / ASSETS[self.path]
            raw = file.read_bytes()
            self._headers(200, (mimetypes.guess_type(file.name)[0] or 'application/octet-stream')+'; charset=utf-8',len(raw))
            self.wfile.write(raw)
        except APIError as exc:
            self._send(exc.status, {'error':exc.message})
    def do_POST(self):
        try:
            self._boundary(True)
            lengths = self.headers.get_all('Content-Length')
            if self.headers.get('Transfer-Encoding') is not None or not lengths or len(lengths)!=1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0])>6:
                raise APIError(400, 'Invalid request framing.')
            size = int(lengths[0])
            if not 0 < size <= (256 * 1024 if self.path == '/api/playground' else MAX_REQUEST):
                raise APIError(413, 'Request too large or empty.')
            if self.headers.get_content_type() != 'application/json':
                raise APIError(415,'JSON required.')
            raw = self.rfile.read(size)
            if len(raw)!=size:
                raise APIError(400,'Incomplete request.')
            body = json.loads(raw.decode('utf-8'), object_pairs_hook=unique, parse_constant=reject_constant)
            if not isinstance(body,dict):
                raise APIError(400,'JSON object required.')
            if not self.server.workspace.lock.acquire(blocking=False):
                raise APIError(409,'An operation is already running.')
            try:
                result = self.server.workspace.dispatch(self.path, body)
            finally:
                self.server.workspace.lock.release()
            self._send(200,result)
        except APIError as exc:
            self._send(exc.status,{'error':exc.message})
        except (ValueError, UnicodeError, RecursionError, TimeoutError):
            self._send(400,{'error':'Invalid or incomplete request.'})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self._send(422,{'error':_operational_message(exc)})
    def do_OPTIONS(self):
        self._send(405,{'error':'Cross-origin requests not supported.'})


def main():
    parser = argparse.ArgumentParser(description='LocalGitBuddy Studio Local (read-only)')
    parser.add_argument('--repo', action='append', default=[], help='Explicit local Git directory; repeat for multiple repositories')
    parser.add_argument('--choose', action='store_true', help='Open native folder chooser at launch')
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    # Ignore inherited repository selectors, Git config overrides, and hooks from global config.
    for key in list(os.environ):
        if key.upper().startswith('GIT_'):
            os.environ.pop(key, None)
    os.environ.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    if args.choose and not args.repo:
        try:
            import tkinter as tk
            from tkinter import filedialog
            window = tk.Tk(); window.withdraw()
            selected = filedialog.askdirectory(title='Select a trusted local Git repository (Cancel for empty Studio)')
            window.destroy()
            if selected: args.repo.append(selected)
        except Exception:
            print('Native folder chooser unavailable. Launch with --repo "PATH" to select a repository.')
    try:
        workspace = Workspace(args.repo)
        server = Server(workspace, args.port)
    except Exception:
        print('Could not open selected repository or start local server. Check Git, folder and port.'); return 3
    url = server.origin + '/#session=' + workspace.token
    print('Studio listening on IPv4 loopback. Keep this terminal open. Ctrl+C stops the session.')
    print('Private session URL (do not share):',url,flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
