"""Companion-only playground security and frozen analyzer integration."""
import json
import unittest
from unittest.mock import patch
from studio import backend
from tests import test_studio
from tests.test_studio import snapshot

class PlaygroundTests(unittest.TestCase):
    def test_python_ast(self):
        result=backend.analyze_snippet('python','def f(x=[]):\n    return 1 / 0\n    x.append(1)\n')
        self.assertEqual(result['status'],'complete')
        self.assertEqual({x['rule'] for x in result['findings']},{'python.mutable-default','python.literal-zero-divisor','python.after-return'})
        self.assertTrue(all(x['location_status']=='submitted_source_line' for x in result['findings']))
    def test_cpp(self):
        result=backend.analyze_snippet('cpp','// gets(x);\nstrcpy(a,b);\nconst char* s="1 / 0";\n')
        self.assertEqual([x['rule'] for x in result['findings']],['cpp.buffer-operation.strcpy'])
    def test_no_execution_or_inference(self):
        with patch('builtins.exec',side_effect=AssertionError('exec forbidden')),patch.object(backend.staged,'read_snapshot',side_effect=AssertionError('Git forbidden')),patch.object(backend.intelligence,'review',side_effect=AssertionError('inference forbidden')):
            result=backend.analyze_snippet('python','exec("raise RuntimeError()")\n')
        self.assertEqual(result['findings'][0]['rule'],'python.dynamic-execution')
    def test_parse_failure_not_clean(self):
        self.assertEqual(backend.analyze_snippet('python','def :')['status'],'unavailable')
    def test_empty(self):
        self.assertEqual(backend.analyze_snippet('python','  \n')['status'],'empty')
    def test_invalid_and_limit(self):
        for language,source in [('javascript','x'),('python',[]),('python','\0'),('python','a\rb'),('python','\ud800'),('python','é'*16385)]:
            with self.subTest(language=language),self.assertRaises(backend.APIError):backend.analyze_snippet(language,source)
        self.assertEqual(backend.analyze_snippet('cpp',' '*32768)['status'],'empty')
    def test_http_authorization_and_read_only(self):
        fixture=test_studio.StudioTests();fixture.setUp()
        try:
            payload={'language':'python','source':'x = 10 / 0\n'}
            self.assertEqual(fixture.data('/api/playground',payload,headers={'Authorization':'Bearer nope'})[0],401)
            self.assertEqual(fixture.data('/api/playground',payload,headers={'Origin':'http://evil.invalid'})[0],403)
            self.assertEqual(fixture.data('/api/playground',{**payload,'path':'a.py'})[0],400)
            code,result=fixture.data('/api/playground',payload)
            self.assertEqual(code,200);self.assertEqual(result['findings'][0]['line_start'],1)
            self.assertEqual(snapshot(fixture.repo),fixture.before)
        finally:fixture.doCleanups()
    def test_http_large_unicode(self):
        fixture=test_studio.StudioTests();fixture.setUp()
        try:
            source='# '+('ಕ'*5000)+'\nx=1/0\n'
            code,result=fixture.data('/api/playground',{'language':'python','source':source})
            self.assertEqual(code,200);self.assertEqual(result['findings'][0]['line_start'],2)
        finally:fixture.doCleanups()
# Avoid unittest discovering imported baseline class twice.

    def test_no_repository_required(self):
        workspace=backend.Workspace([])
        with patch.object(backend.git_client,'_run',side_effect=AssertionError('Git forbidden')):
            result=workspace.dispatch('/api/playground',{'language':'python','source':'x=1/0'})
        self.assertEqual(result['status'],'complete');self.assertEqual(len(result['findings']),1)

    def test_public_subpath_assets(self):
        """Serve the actual Pages directory at a nested path using a test-only server."""
        from functools import partial
        from html.parser import HTMLParser
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
        import http.client, shutil, tempfile, threading
        from pathlib import Path
        from urllib.parse import urljoin
        root=Path(__file__).resolve().parents[1]
        class Links(HTMLParser):
            def __init__(self):super().__init__();self.links=[]
            def handle_starttag(self,tag,attrs):
                a=dict(attrs)
                if tag=='script' and 'src' in a:self.links.append(a['src'])
                if tag=='link' and a.get('rel')=='stylesheet':self.links.append(a['href'])
        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self,*args):pass
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'owner'/'repo';shutil.copytree(root/'web',dest)
            with ThreadingHTTPServer(('127.0.0.1',0),partial(Quiet,directory=tmp)) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    def get(path):
                        conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
                        try:
                            conn.request('GET',path);r=conn.getresponse();self.assertEqual(r.status,200,path);return r.read()
                        finally:conn.close()
                    html=get('/owner/repo/').decode();self.assertIn("connect-src 'none'",html)
                    parser=Links();parser.feed(html);self.assertEqual(set(parser.links),{'style.css','evidence.js','demo-data.js','adapter.js','app.js'})
                    for link in parser.links:
                        self.assertEqual(get(urljoin('/owner/repo/',link)),(root/'web'/link).read_bytes())
                    self.assertNotIn(b'fetch(',get('/owner/repo/adapter.js'))
                    self.assertNotIn(b'/api/playground',get('/owner/repo/adapter.js'))
                finally:server.shutdown();thread.join(timeout=3)
