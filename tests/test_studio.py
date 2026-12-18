import hashlib, http.client, json, os, subprocess, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
from studio import backend, demo_server
from localgitbuddy import intelligence
from tools.generate_demo import git, write

ROOT=Path(__file__).resolve().parents[1]

def snapshot(repo):
    return {str(x.relative_to(repo)):(hashlib.sha256(x.read_bytes()).hexdigest(),x.stat().st_mtime_ns) for x in repo.rglob('*') if x.is_file()}

class StudioTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.repo=Path(self.temp.name)/'repo';self.repo.mkdir();git(self.repo,'init','-q','--template=','-b','main');git(self.repo,'config','user.name','Fixture');git(self.repo,'config','user.email','fixture@example.invalid');git(self.repo,'config','core.autocrlf','false');git(self.repo,'config','commit.gpgsign','false');write(self.repo,{'a.py':'def ratio():\n    return 2 / 1\n'});git(self.repo,'add','--','.');git(self.repo,'commit','-qm','Synthetic baseline','--no-gpg-sign');write(self.repo,{'a.py':'def ratio():\n    return 2 / 0\n'});git(self.repo,'add','--','.');write(self.repo,{'a.py':'UNSTAGED_PRIVATE_MARKER\n','untracked.txt':'UNTRACKED_PRIVATE_MARKER'});self.before=snapshot(self.repo)
        self.workspace=backend.Workspace([self.repo]);self.repo_id=next(iter(self.workspace.repos));self.server=backend.Server(self.workspace);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.close)
    def close(self): self.server.shutdown();self.server.server_close();self.thread.join(timeout=3)
    def request(self,route,body=None,headers=None,method='POST',raw=None):
        h={'Host':self.server.host,'Origin':self.server.origin,'Authorization':'Bearer '+self.workspace.token,'Content-Type':'application/json'};h.update(headers or {})
        c=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=30)
        try:
            c.request(method,route,body=raw if raw is not None else json.dumps(body if body is not None else {}).encode(),headers=h);r=c.getresponse();return r.status,r.read(),dict(r.getheaders())
        finally:c.close()
    def data(self,route,body=None,**kwargs):
        status,raw,_=self.request(route,body,**kwargs);return status,json.loads(raw)
    def snap(self):
        code,obj=self.data('/api/snapshot',{'repo':self.repo_id});self.assertEqual(code,200,obj);return obj
    def body(self,s,**extra):return {'repo':self.repo_id,'revision':s['revision'],'model':'qwen3.5:9b','confirm':True,**extra}
    def test_loopback_only(self):self.assertEqual(self.server.server_address[0],'127.0.0.1')
    def test_host_rebinding(self):self.assertEqual(self.data('/api/repos',headers={'Host':'host.invalid'})[0],403)
    def test_wrong_origin(self):self.assertEqual(self.data('/api/repos',headers={'Origin':'http://evil.invalid'})[0],403)
    def test_wrong_token(self):self.assertEqual(self.data('/api/repos',headers={'Authorization':'Bearer nope'})[0],401)
    def test_cross_site(self):self.assertEqual(self.data('/api/repos',headers={'Sec-Fetch-Site':'cross-site'})[0],403)
    def test_selection_opaque(self):
        self.assertEqual(self.data('/api/repos')[1]['repos'][0]['id'],self.repo_id)
        self.assertEqual(self.data('/api/snapshot',{'repo':str(self.repo)})[0],403)
    def test_subdir_not_auto_authorized(self):
        sub=self.repo/'sub';sub.mkdir();self.assertRaises(backend.APIError,backend.Workspace,[sub])
    def test_arbitrary_fields(self):self.assertEqual(self.data('/api/snapshot',{'repo':self.repo_id,'command':'git reset'})[0],400)
    def test_malformed_json(self):
        for raw in (b'{',b'[]',b'{"repo":"x","repo":"y"}',b'{"repo":NaN}'):
            self.assertEqual(self.data('/api/snapshot',raw=raw)[0],400)
    def test_oversize(self):self.assertEqual(self.data('/api/repos',raw=b'x'*9000)[0],413)
    def test_static_asset_boundary(self):
        code,_,headers=self.request('/index.html',method='GET');self.assertEqual(code,200);self.assertIn("connect-src 'self'",headers['Content-Security-Policy']);self.assertEqual(self.request('/../engine/README.md',method='GET')[0],404)
    def test_no_repo_session(self):self.assertEqual(backend.Workspace([]).dispatch('/api/repos',{}),{'repos':[]})
    def test_snapshot_index_only(self):
        s=self.snap();self.assertEqual(s['summary']['file_count'],1);self.assertIn('return 2 / 0',s['files'][0]['patch']);self.assertNotIn('PRIVATE_MARKER',json.dumps(s));self.assertEqual(s['report']['findings'][0]['observations'][0]['rule'],'python.literal-zero-divisor');self.assertEqual(snapshot(self.repo),self.before)
    def test_static_no_model(self):
        s=self.snap();body=self.body(s,mode='static');body['confirm']=False
        with patch.object(backend,'preflight',side_effect=AssertionError('must not call')):
            code,out=self.data('/api/review',body)
        self.assertEqual(code,200);self.assertEqual(out['exit'],1);self.assertEqual(snapshot(self.repo),self.before)
    def test_stale_revision(self):self.assertEqual(self.data('/api/review',{**self.body(self.snap(),mode='static'),'revision':'stale'})[0],409)
    def test_invalid_mode(self):self.assertEqual(self.data('/api/review',self.body(self.snap(),mode='bogus'))[0],400)
    def test_live_confirmation(self):
        body=self.body(self.snap());body['confirm']=False
        with patch.object(backend,'preflight',side_effect=AssertionError('must not call')):self.assertEqual(self.data('/api/commit',body)[0],403)
    def test_hybrid_metadata_unavailable(self):
        with patch.object(backend,'preflight',side_effect=RuntimeError('SENSITIVE_MARKER')):
            code,out=self.data('/api/review',self.body(self.snap(),mode='hybrid'))
        self.assertEqual(code,200);self.assertEqual(out['exit'],3);self.assertEqual(out['report']['status'],'incomplete');self.assertTrue(out['report']['findings']);self.assertNotIn('SENSITIVE_MARKER',json.dumps(out))
    def test_secret_gate(self):
        write(self.repo,{'a.py':'API_KEY = "SYNTHETIC_TEST_VALUE_123"\ndef ratio():\n    return 2 / 0\n'});git(self.repo,'add','--','a.py');s=self.snap();before=snapshot(self.repo)
        with patch.object(backend,'preflight',side_effect=AssertionError('must not call')),patch.object(intelligence.ollama,'_make_ollama_request',side_effect=AssertionError('must not call')):
            code,out=self.data('/api/review',self.body(s,mode='hybrid'));self.assertEqual(code,200);self.assertEqual(out['report']['status'],'incomplete');self.assertTrue(out['report']['findings']);self.assertEqual(self.data('/api/commit',self.body(s))[0],422)
        self.assertEqual(snapshot(self.repo),before)
    def test_structured_ai_real_loopback(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        received=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));received.append(body)
                if 'Conventional Commit' in body['prompt']:response=[{'type':'fix','scope':None,'subject':'Handle divisor','body':None,'rationale':'Synthetic response','suitability':'high'}]
                else:response=[{'file':'a.py','line_start':2,'line_end':2,'severity':'high','category':'correctness','issue':'Literal zero divisor','evidence':'Synthetic explanation','suggestion':'Handle the zero case.'}]
                raw=json.dumps({'response':json.dumps(response),'done':True}).encode();self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as stub:
            t=threading.Thread(target=stub.serve_forever,daemon=True);t.start();original=http.client.HTTPConnection
            def redirect(host,port=None,*args,**kwargs):
                if port==11434:return original(host,stub.server_port,*args,**kwargs)
                return original(host,port,*args,**kwargs)
            try:
                s=self.snap()
                with patch.object(backend,'preflight',return_value={}),patch.object(intelligence.ollama.http.client,'HTTPConnection',side_effect=redirect):
                    code,result=self.data('/api/commit',self.body(s));self.assertEqual(code,200,result);self.assertEqual(result['suggestions'][0]['rank'],1)
                    code,result=self.data('/api/review',self.body(s,mode='hybrid'));self.assertEqual(code,200,result);self.assertEqual(result['report']['status'],'complete');self.assertEqual(result['report']['findings'][0]['sources'],['ai','static'])
            finally:stub.shutdown();t.join()
        self.assertEqual(len(received),2);self.assertTrue(all(x['model']=='qwen3.5:9b' and 'return 2 / 0' in x['prompt'] and 'PRIVATE_MARKER' not in x['prompt'] for x in received));self.assertEqual(snapshot(self.repo),self.before)
    def test_invalid_model(self):
        body=self.body(self.snap());body['model']='\u2800';self.assertEqual(self.data('/api/commit',body)[0],400)
    def test_public_assets_no_local_adapter(self):
        source=(ROOT/'web/adapter.js').read_text();self.assertNotIn('fetch(',source);self.assertNotIn('/api/',source);self.assertNotIn('127.0.0.1',source);self.assertNotIn('demo-data.js',backend.ASSETS.values());self.assertIn("connect-src 'none'",(ROOT/'web/index.html').read_text());self.assertNotIn('/api/repos',demo_server.ASSETS)

if __name__=='__main__':unittest.main()
