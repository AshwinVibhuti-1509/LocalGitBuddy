"""M02/M03 contracts, real staged-index fixtures and synthetic loopback E2E."""
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from localgitbuddy import analysis, cli, git_client, intelligence, ollama_client, privacy, staged
from scripts import verify_local_inference as native
from test_end_to_end import server, redirect_connection, envelope

MODEL = 'qwen3.5:9b'
MARKER = 'SYNTHETIC_ONLY_PRIVATE_MARKER_321'
CREDENTIAL = 'synthetic-not-a-real-credential-1234'


def commit_item(**changes):
    item = {'type': 'docs', 'scope': 'guide', 'subject': 'Update café guide',
            'body': 'Explain setup.\n\nClarify ಕನ್ನಡ example.', 'rationale': 'Documentation changed.',
            'suitability': 'high'}
    return dict(item, **changes)


def review_item(**changes):
    item = {'file': 'sample.py', 'line_start': 2, 'line_end': 2,
            'severity': 'high', 'category': 'correctness', 'issue': 'Literal zero divisor',
            'evidence': 'The denominator is zero.', 'suggestion': 'Guard the divisor.'}
    return dict(item, **changes)


def source_file(path, text, lines=None, status='A'):
    entry = staged.Entry(path, status, '000000', '100644', '0'*40, 'a'*40)
    return staged.StagedFile(entry, text, tuple(lines if lines is not None else range(1, len(text.splitlines())+1)),
                             0, staged.language_for(path), '')


def sample_snapshot():
    return staged.Snapshot('synthetic staged patch', (source_file('sample.py', 'def ratio():\n    return 10 / 0\n', (2,)),))


class StructuredContracts(unittest.TestCase):
    def test_commit_rank_categories_optional_fields_unicode(self):
        for kind in intelligence.COMMIT_TYPES:
            with self.subTest(kind=kind):
                result = intelligence.validate_commit_suggestions([commit_item(type=kind), commit_item(type=kind, scope=None, subject='Second', body=None)])
                self.assertEqual([r['rank'] for r in result], [1, 2])
                self.assertEqual(result[0]['type'], kind)
                self.assertEqual(result[0]['body'], commit_item()['body'])
                self.assertEqual(result[0]['suitability_source'], 'model_reported')
                self.assertIsNone(result[1]['scope'])

    def test_commit_rejects_invalid_shape_types_and_count(self):
        values = [None, {}, [], [commit_item()]*4, [None], [dict(commit_item(), rank=1)],
                  [{k:v for k,v in commit_item().items() if k != 'body'}]]
        values += [[commit_item(**{key:value})] for key, value in (
            ('type', 'feature'), ('type', []), ('scope', []), ('scope', 'a) : inject'),
            ('scope', '\u2800'), ('subject', 'x'*73), ('subject', 'x\nline'),
            ('subject', '\x1b[31m'), ('subject', '\u034f'), ('subject', True),
            ('body', '\u2800'), ('body', 'ok\r\nsecret'), ('body', 'x'*601),
            ('body', 1), ('rationale', ''), ('rationale', 'x\x00'),
            ('suitability', 0.95), ('suitability', 'certain'))]
        for value in values:
            with self.subTest(value=repr(value)[:80]), self.assertRaises(ollama_client.OllamaGeneratedResponseError):
                intelligence.validate_commit_suggestions(value)

    def test_commit_duplicate_suggestions_rejected(self):
        with self.assertRaises(ollama_client.OllamaGeneratedResponseError):
            intelligence.validate_commit_suggestions([commit_item(subject='A useful change'), commit_item(subject='a  useful change')])

    def test_structured_review_validates_provenance_and_location(self):
        snapshot = sample_snapshot()
        result = intelligence.validate_review_findings([review_item(), review_item(line_start=None, line_end=None)], snapshot)
        self.assertEqual(result[0]['location_status'], 'validated_added_lines')
        self.assertEqual(result[1]['location_status'], 'file_only')
        self.assertTrue(all(r['source']=='ai' and r['verification_status']=='unverified' for r in result))
        self.assertEqual(intelligence.validate_review_findings([], snapshot), [])

    def test_structured_review_rejects_invalid_paths_ranges_and_fields(self):
        snapshot = sample_snapshot()
        cases = [('file', '../sample.py'), ('file', 'other.py'), ('file', []), ('file', 'a/sample.py'),
                 ('line_start', True), ('line_end', False), ('line_start', 0), ('line_end', 1),
                 ('line_start', 1), ('line_end', 10**30), ('line_end', None), ('line_start', '2'),
                 ('severity', 'urgent'), ('severity', []), ('category', 'arbitrary'),
                 ('issue', '\u2800'), ('issue', 'unsafe\x1b'), ('issue', []),
                 ('evidence', ''), ('suggestion', 'a\nb')]
        for key,value in cases:
            with self.subTest(key=key,value=value), self.assertRaises(ollama_client.OllamaGeneratedResponseError):
                intelligence.validate_review_findings([review_item(**{key:value})], snapshot)
        for item in (dict(review_item(), source='static'), dict(review_item(), verification_status='verified'),
                     {k:v for k,v in review_item().items() if k != 'evidence'}):
            with self.assertRaises(ollama_client.OllamaGeneratedResponseError):
                intelligence.validate_review_findings([item], snapshot)
        with self.assertRaises(ollama_client.OllamaGeneratedResponseError):
            intelligence.validate_review_findings([review_item()]*65, snapshot)

    def test_line_range_must_not_cross_unchanged_line(self):
        snap = staged.Snapshot('patch', (source_file('sample.py','a\nb\nc\n',(1,3)),))
        with self.assertRaises(ollama_client.OllamaGeneratedResponseError):
            intelligence.validate_review_findings([review_item(line_start=1,line_end=3)], snap)
        snap = staged.Snapshot('patch', (source_file('sample.py','a\nb\nc\n',(1,2,3)),))
        self.assertEqual(intelligence.validate_review_findings([review_item(line_start=1,line_end=3)],snap)[0]['line_end'],3)

    def test_strict_json_failures_no_retry(self):
        for raw in ('```json\n[]\n```', '[] trailing', '[{"x":1,"x":2}]', '[NaN]', '{', '<think>reasoning</think>', '{"response":[]}'):
            for function in (intelligence.get_commit_suggestions_v2, intelligence.run_structured_review_v2):
                with self.subTest(raw=raw), patch.object(ollama_client,'_make_ollama_request',return_value={'response':raw,'done':True}) as req:
                    with self.assertRaises(ollama_client.OllamaGeneratedResponseError):
                        function(sample_snapshot(),MODEL)
                    req.assert_called_once()

    def test_secret_scanner_blocks_direct_legacy_and_structured_calls(self):
        text = 'password = "'+CREDENTIAL+'"\n'
        snap = staged.Snapshot(text, (source_file('sample.py',text),))
        with patch.object(ollama_client,'_make_ollama_request') as req:
            for function,arg in ((ollama_client.get_commit_messages,text),(ollama_client.run_code_review,text),
                                 (intelligence.get_commit_suggestions_v2,snap),(intelligence.run_structured_review_v2,snap)):
                with self.assertRaises(privacy.SensitiveContentError) as caught:
                    function(arg,MODEL)
                self.assertNotIn(CREDENTIAL,str(caught.exception))
            req.assert_not_called()

    def test_credential_indicators_are_categories_not_values(self):
        examples = ('-----BEGIN PRIVATE KEY-----', 'ghp_'+'X'*36,
                    'API_KEY='+CREDENTIAL, 'password = "'+CREDENTIAL+'"',
                    'Authorization: Bearer '+CREDENTIAL)
        for example in examples:
            with self.subTest(example=example[:12]):
                result = privacy.secret_indicators(example)
                self.assertTrue(result)
                self.assertNotIn(example,repr(result))
        self.assertEqual(privacy.secret_indicators('password = os.getenv("PASSWORD")\nprivate_marker = 1'),())

    def test_static_hybrid_dedup_and_provenance(self):
        snap = sample_snapshot()
        with patch.object(ollama_client,'_make_ollama_request',return_value={'response':json.dumps([review_item(), review_item()]),'done':True}) as req:
            report, code = intelligence.review(snap,'hybrid',MODEL)
        self.assertEqual((code,report['status']),(1,'complete'))
        self.assertEqual(len(report['findings']),1)
        item=report['findings'][0]
        self.assertEqual(item['sources'],['ai','static'])
        self.assertEqual({o['verification_status'] for o in item['observations']},{'pattern_detected','unverified'})
        self.assertEqual(len(item['observations']),2)
        req.assert_called_once()

    def test_incomplete_hybrid_preserves_static_and_sanitizes(self):
        for error in (ollama_client.OllamaUnavailableError(MARKER),ollama_client.OllamaTimeoutError(MARKER),
                      ollama_client.OllamaGeneratedResponseError(MARKER),ollama_client.OllamaHTTPStatusError(MARKER)):
            with patch.object(ollama_client,'_make_ollama_request',side_effect=error):
                report,code=intelligence.review(sample_snapshot(),'hybrid',MODEL)
            self.assertEqual((report['status'],code),('incomplete',3))
            self.assertTrue(report['findings'])
            self.assertEqual(report['findings'][0]['sources'],['static'])
            self.assertNotIn(MARKER,json.dumps(report))

    def test_static_only_without_inference_and_ai_only_failure(self):
        with patch.object(ollama_client,'_make_ollama_request',side_effect=ollama_client.OllamaUnavailableError(MARKER)) as req:
            report,code=intelligence.review(sample_snapshot(),'static',MODEL)
            self.assertEqual((report['status'],code),('complete',1))
            req.assert_not_called()
            report,code=intelligence.review(sample_snapshot(),'ai',MODEL)
            self.assertEqual((report['status'],code),('incomplete',3))
            self.assertEqual(report['findings'],[])
            req.assert_called_once()

    def test_no_changes_and_nonapplicable_are_explicit(self):
        with patch.object(ollama_client,'_make_ollama_request') as req:
            report,code=intelligence.review(staged.Snapshot('',()),'hybrid',MODEL)
            self.assertEqual((report['status'],code),('no_changes',0))
            report,code=intelligence.review(staged.Snapshot('patch',(source_file('README.md','text'),)),'static',MODEL)
            self.assertEqual((report['status'],report['components']['static']['status'],code),('not_applicable','not_applicable',0))
            self.assertTrue(report['warnings'])
            req.assert_not_called()


class StaticPatterns(unittest.TestCase):
    def test_python_all_rules_with_exact_changed_locations(self):
        text = ('def f(x=[]):\n    try:\n        y = 10 / -0.0\n    except:\n        eval("x")\n'
                '    return 1\n    print("unreachable")\n')
        file=source_file('sample.py',text)
        findings=analysis.python_findings(file)
        self.assertEqual({f['rule']:f['line_start'] for f in findings}, {
            'python.mutable-default':1,'python.literal-zero-divisor':3,'python.bare-except':4,
            'python.dynamic-execution':5,'python.after-return':7})
        self.assertTrue(all(f['verification_status']=='pattern_detected' for f in findings))

    def test_python_no_unmodified_findings_or_string_false_positives(self):
        text = '# eval("x")\ntext = "1 / 0"\nresult = 10 / 0\nvalue = 5\n'
        self.assertEqual(analysis.python_findings(source_file('x.py',text,(1,2,4))),[])
        self.assertEqual([f['line_start'] for f in analysis.python_findings(source_file('x.py',text,(3,)))],[3])

    def test_python_parse_failure_is_partial_not_clean(self):
        snap=staged.Snapshot('patch',(source_file('a.py','def broken(\n'),source_file('b.py','x=1/0\n')))
        report,code=intelligence.review(snap,'static')
        self.assertEqual((report['status'],code),('incomplete',3))
        self.assertEqual([r['status'] for r in report['components']['static']['coverage']],['unavailable','analyzed'])
        self.assertEqual(report['findings'][0]['file'],'b.py')

    def test_cpp_comments_strings_raw_strings_and_macros_suppressed(self):
        text=('// gets(x); 1 / 0\n/* strcpy(a,b);\n 1/0 */\nconst char *s = "strcpy(a,b) 1/0";\n'
              'auto r = R"tag(gets(a)\n10/0)tag";\n#define RISK 1/0\n'
              'char c = \'/\';\nauto n = 1 / 0.5;\nauto m = 1 / 0x1;\nauto d = 1 / 0\'1;\n'
              '// continued \\\ngets(a);\n')
        self.assertEqual(analysis.cpp_findings(source_file('x.cpp',text)),[])

    def test_cpp_reports_obvious_division_and_buffer_patterns(self):
        text='int x = 10 / 0;\nstrcpy(dst, src);\nmemcpy(dst, src, n);\nstd::puts("safe");\n'
        findings=analysis.cpp_findings(source_file('x.cpp',text,(1,2,3,4)))
        self.assertEqual({f['rule']:f['line_start'] for f in findings}, {'cpp.literal-zero-divisor':1,
                        'cpp.buffer-operation.strcpy':2,'cpp.buffer-operation.memcpy':3})
        self.assertTrue(all(f['source']=='static' for f in findings))

    def test_cpp_changed_lines_only_and_multiline_call(self):
        text='gets(old);\nstrcpy\n (dst, src);\nint z=1;\n'
        result=analysis.cpp_findings(source_file('x.cpp',text,(3,4)))
        self.assertEqual([(r['rule'],r['line_start']) for r in result],[('cpp.buffer-operation.strcpy',3)])

    def test_lone_cr_python_locations_not_misreported(self):
        snap=staged.Snapshot('patch',(source_file('a.py','x=1\ry=1/0\n'),))
        report,code=intelligence.review(snap,'static')
        self.assertEqual((report['status'],code),('incomplete',3))
        self.assertFalse(report['findings'])


class PatchContracts(unittest.TestCase):
    def test_hunk_exact_transformation_and_no_final_newline(self):
        patch_text='diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n\\ No newline at end of file\n+new\n\\ No newline at end of file\n'
        self.assertEqual(staged.parse_hunks(patch_text,'old','new'),((1,),1))
        for wrong in (patch_text.replace('+new','+fake'),patch_text.replace('@@ -1 +1 @@','@@ -1 +2 @@'),patch_text.replace('+new\n','')):
            with self.assertRaises(staged.StagedCoverageError):
                staged.parse_hunks(wrong,'old','new')

    def test_hunk_rejects_missing_changes_and_fake_metadata_only(self):
        with self.assertRaises(staged.StagedCoverageError):
            staged.parse_hunks('diff --git a/x b/x\nold mode 100644\nnew mode 100755\n','a\n','b\n')
        self.assertEqual(staged.parse_hunks('diff --git a/x b/x\nold mode 100644\nnew mode 100755\n','a\n','a\n'),((),0))

    def test_raw_rejects_unsafe_paths_statuses_and_oids(self):
        prefix=b':000000 100644 '+b'0'*40+b' '+b'a'*40+b' A\0'
        self.assertEqual(staged.parse_raw(prefix+'dir/日本.py'.encode()+b'\0')[0].path,'dir/日本.py')
        for raw in (prefix+b'../x\0',prefix+b'x\nname\0',prefix+b'/x\0',prefix+b'x',
                    prefix.replace(b' A\0',b' R100\0')+b'x\0',prefix.replace(b'a'*40,b'z'*40)+b'x\0'):
            with self.assertRaises(staged.StagedCoverageError): staged.parse_raw(raw)


@unittest.skipUnless(shutil.which('git'),'Git unavailable')
class IndexAndPipeline(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='lgb-m23-'); self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.repo=native.create_repo(self.root/'repo space')
        self.env=patch.dict(os.environ,native.isolated_env(),clear=True); self.env.start(); self.addCleanup(self.env.stop)

    def stage(self,path,text):
        file=self.repo/path; file.parent.mkdir(parents=True,exist_ok=True)
        file.write_bytes(text if isinstance(text,bytes) else text.encode('utf-8'))
        native.fixture_git(self.repo,'add','--',':(literal)'+path)

    def capture(self,cwd=None):
        before=native.snapshot(self.repo)
        try: return staged.read_snapshot(cwd=cwd or self.repo)
        finally: self.assertEqual(before,native.snapshot(self.repo))

    def invoke(self,args):
        before=native.snapshot(self.repo); old=Path.cwd(); out=io.StringIO(); err=io.StringIO()
        try:
            os.chdir(self.repo)
            with redirect_stdout(out),redirect_stderr(err): code=cli.main(args)
        finally: os.chdir(old)
        self.assertEqual(before,native.snapshot(self.repo))
        return code,out.getvalue(),err.getvalue()

    def loop(self,args,body,status=200):
        with server(body,status) as (port,requests), redirect_connection(port) as factory:
            result=self.invoke(args)
            return result, requests, factory.call_count

    def test_real_index_blob_not_worktree_and_unicode_paths(self):
        self.stage('sample.py','def ratio():\n    return 10 / 0\n')
        self.stage('dir space/ಕನ್ನಡ.py','value = 5 / 0\n')
        (self.repo/'sample.py').write_text('UNSTAGED_ONLY\n',encoding='utf-8')
        (self.repo/'untracked.py').write_text('UNTRACKED_ONLY\n',encoding='utf-8')
        snap=self.capture(self.repo/'dir space')
        files={f.entry.path:f for f in snap.files}
        self.assertEqual(set(files),{'sample.py','dir space/ಕನ್ನಡ.py'})
        self.assertEqual(files['sample.py'].source,'def ratio():\n    return 10 / 0\n')
        self.assertEqual(files['sample.py'].added_lines,(2,))
        self.assertNotIn('UNSTAGED_ONLY',snap.patch)
        self.assertNotIn('UNTRACKED_ONLY',snap.patch)
        self.assertEqual(analysis.summarize(snap)['added'],2)
        self.assertEqual({f['file'] for f in analysis.analyze(snap)[0]},set(files))

    def test_initial_empty_add_delete_rename_and_mode_only(self):
        self.stage('empty.txt','')
        self.stage('new.py','a = 1')
        native.fixture_git(self.repo,'rm','--','sample.py')
        snap=self.capture()
        rows={f.entry.path:f for f in snap.files}
        self.assertEqual((rows['sample.py'].entry.status,rows['sample.py'].source,rows['sample.py'].removed_count),('D',None,2))
        self.assertEqual(rows['empty.txt'].added_lines,())
        self.assertEqual(rows['new.py'].added_lines,(1,))
        self.repo=native.create_repo(self.root/'initial',initial=True)
        snap=self.capture()
        self.assertEqual((snap.files[0].entry.status,snap.files[0].added_lines),('A',(1,2)))
        self.repo=native.create_repo(self.root/'mode')
        native.fixture_git(self.repo,'update-index','--chmod=+x','--','sample.py')
        snap=self.capture()
        self.assertEqual((snap.files[0].entry.new_mode,snap.files[0].added_lines),('100755',()))
        # Actual rename is represented as deletion + addition under frozen policy.
        self.repo=native.create_repo(self.root/'rename')
        native.fixture_git(self.repo,'mv','--','sample.py','renamed.py')
        snap=self.capture()
        self.assertEqual({f.entry.path:f.entry.status for f in snap.files},{'sample.py':'D','renamed.py':'A'})

    def test_multiple_hunks_crlf_no_newline_and_zero_context(self):
        original=''.join(f'line_{i}\r\n' for i in range(1,20))+'tail'
        self.stage('text.txt',original); native.fixture_git(self.repo,'commit','--quiet','-m','fixture')
        self.stage('text.txt',original.replace('line_2\r\n','second\r\n').replace('line_17\r\n','seventeenth\r\n').replace('tail','end'))
        native.fixture_git(self.repo,'config','diff.context','0')
        f=self.capture().files[0]
        self.assertEqual(f.added_lines,(2,17,20)); self.assertEqual(f.removed_count,3)

    def test_binary_and_attribute_hidden_changes_rejected(self):
        self.stage('sample.py','x=10/0\n')
        (self.repo/'.gitattributes').write_text('*.py -diff\n',encoding='utf-8')
        with self.assertRaises(git_client.GitIncompletePatchError): self.capture()
        (self.repo/'.gitattributes').unlink()
        self.stage('bin.dat',b'\x00\x01')
        with self.assertRaises(git_client.GitIncompletePatchError): self.capture()
        with patch.object(ollama_client,'_make_ollama_request') as req:
            code,out,err=self.invoke(['review','--mode','hybrid','--format','json'])
            self.assertEqual(code,3); self.assertEqual(json.loads(out)['status'],'error'); self.assertEqual(err,'')
            req.assert_not_called()

    def test_unmerged_state_rejected(self):
        native.fixture_git(self.repo,'branch','other')
        self.stage('sample.py','ours=1\n'); native.fixture_git(self.repo,'commit','--quiet','-m','ours')
        original=native.fixture_git(self.repo,'branch','--show-current').strip()
        native.fixture_git(self.repo,'checkout','--quiet','other')
        self.stage('sample.py','theirs=2\n'); native.fixture_git(self.repo,'commit','--quiet','-m','theirs')
        native.fixture_git(self.repo,'checkout','--quiet',original)
        merge=native.execute(['git','merge','--no-edit','other'],cwd=self.repo)
        self.assertNotEqual(merge['exit'],0)
        with self.assertRaises(git_client.GitUnmergedIndexError): self.capture()

    def test_limits_and_invalid_utf8_rejected(self):
        self.stage('sample.py',b'bad=\xff\n')
        with self.assertRaises(git_client.GitDiffEncodingError): self.capture()
        self.stage('sample.py','a=1\n'+'# synthetic\n'*100)
        with patch.object(staged,'MAX_BLOB_BYTES',32):
            with self.assertRaises(git_client.GitDiffSizeError): self.capture()
        with patch.object(staged,'MAX_TOTAL_BLOB_BYTES',32):
            with self.assertRaises(git_client.GitDiffSizeError): self.capture()

    def test_summary_and_static_json_without_ollama(self):
        self.stage('sample.py','def ratio():\n    return 10 / 0\n')
        with patch.object(ollama_client,'_make_ollama_request') as req:
            code,out,err=self.invoke(['summary','--format','json'])
            self.assertEqual((code,err),(0,'')); summary=json.loads(out)['summary']; self.assertEqual((summary['added'],summary['removed']),(1,1))
            code,out,err=self.invoke(['review','--mode','static','--format','json'])
            self.assertEqual((code,err),(1,'')); report=json.loads(out)
            self.assertEqual(report['findings'][0]['observations'][0]['rule'],'python.literal-zero-divisor')
            req.assert_not_called()

    def test_structured_commit_complete_loopback(self):
        self.stage('README.md','New documentation café\n')
        (self.repo/'README.md').write_text('UNSTAGED_ONLY',encoding='utf-8')
        result,requests,calls=self.loop(['commit','--structured','--model',MODEL,'--format','json'],envelope([commit_item()]))
        self.assertEqual((result[0],result[2],calls),(0,'',1)); self.assertEqual(len(requests),1)
        self.assertEqual(json.loads(result[1])['suggestions'][0]['type'],'docs')
        payload=json.loads(requests[0][3]); self.assertEqual(payload['model'],MODEL); self.assertIs(payload['stream'],False)
        self.assertIn('New documentation café',payload['prompt']); self.assertNotIn('UNSTAGED_ONLY',payload['prompt'])
        self.assertIn('untrusted data',payload['prompt'])

    def test_hybrid_complete_loopback_with_dedup(self):
        self.stage('sample.py','def ratio():\n    return 10 / 0\n')
        result,requests,calls=self.loop(['review','--mode','hybrid','--model',MODEL,'--format','json'],envelope([review_item()]))
        self.assertEqual((result[0],result[2],calls),(1,'',1)); report=json.loads(result[1])
        self.assertEqual(report['status'],'complete'); self.assertEqual(report['findings'][0]['sources'],['ai','static'])
        payload=json.loads(requests[0][3]); self.assertIn('"added_ranges": [[2, 2]]',payload['prompt'])

    def test_ai_only_clean_and_invalid_location_loopback(self):
        self.stage('sample.py','def ratio():\n    return 10 / 0\n')
        args=['review','--mode','ai','--format','json']
        result,requests,calls=self.loop(args,envelope([]))
        self.assertEqual((result[0],calls),(0,1)); self.assertEqual(json.loads(result[1])['components']['static']['status'],'not_requested')
        result,requests,calls=self.loop(args,envelope([review_item(line_start=999,line_end=999)]))
        report=json.loads(result[1]); self.assertEqual((result[0],report['status'],calls),(3,'incomplete',1)); self.assertEqual(report['findings'],[])

    def test_hybrid_http_failure_and_reasoning_only_preserve_static(self):
        self.stage('sample.py','def ratio():\n    return 10 / 0\n')
        for body,status in ((MARKER.encode(),400),(json.dumps({'response':'','thinking':MARKER,'done':True}).encode(),200),
                            (json.dumps({'response':'[]','done':False}).encode(),200),
                            (json.dumps({'response':'```json\n[]\n```','done':True}).encode(),200)):
            result,requests,calls=self.loop(['review','--format','json'],body,status)
            report=json.loads(result[1]); self.assertEqual((result[0],report['status'],calls),(3,'incomplete',1))
            self.assertEqual(report['findings'][0]['sources'],['static']); self.assertNotIn(MARKER,result[1]+result[2])

    def test_secret_outside_diff_context_blocks_enhanced_inference(self):
        text='password = "'+CREDENTIAL+'"\n'+'boundary = 1\n'+'# line\n'*15+'value = 1\n'
        self.stage('sample.py',text); native.fixture_git(self.repo,'commit','--quiet','-m','synthetic secret fixture')
        self.stage('sample.py',text.replace('value = 1','value = 10 / 0'))
        self.assertNotIn(CREDENTIAL,git_client.get_staged_diff(cwd=self.repo))
        snap=self.capture(); self.assertTrue(analysis.snapshot_indicators(snap))
        with patch.object(ollama_client,'_make_ollama_request') as req:
            code,out,err=self.invoke(['review','--mode','hybrid','--format','json'])
            report=json.loads(out); self.assertEqual((code,report['components']['ai']['status']),(3,'blocked'))
            self.assertTrue(report['findings']); self.assertNotIn(CREDENTIAL,out+err)
            code,out,err=self.invoke(['commit','--structured','--format','json']); self.assertEqual(code,3)
            self.assertNotIn(CREDENTIAL,out+err); req.assert_not_called()

    def test_removed_secret_never_reaches_legacy_or_enhanced_inference(self):
        self.stage('sample.py','password = "'+CREDENTIAL+'"\n'); native.fixture_git(self.repo,'commit','--quiet','-m','fixture')
        self.stage('sample.py','value = 1\n')
        with patch.object(ollama_client,'_make_ollama_request') as req:
            for args in (['commit'],['review'],['commit','--structured'],['review','--mode','ai','--format','json']):
                code,out,err=self.invoke(args); self.assertEqual(code,3); self.assertNotIn(CREDENTIAL,out+err)
            req.assert_not_called()

    def test_no_staged_enhanced_commands_do_not_infer(self):
        with patch.object(ollama_client,'_make_ollama_request') as req:
            for args in (['commit','--format','json'],['review','--format','json'],['summary','--format','json']):
                code,out,err=self.invoke(args); self.assertEqual((code,json.loads(out)['status']),(0,'no_changes'))
            req.assert_not_called()


    def test_literal_pathspec_special_characters_and_credential_path(self):
        self.stage('a[1].py','x = 1 / 0\n')
        self.stage('a1.py','safe = 1\n')
        # Fixture Git staging uses a literal pathspec for a leading dash path.
        self.stage('-dash.py','y = 2 / 0\n')
        snap=self.capture()
        self.assertEqual({f.entry.path for f in snap.files},{'a[1].py','a1.py','-dash.py'})
        self.assertEqual({f['file'] for f in analysis.analyze(snap)[0]},{'a[1].py','-dash.py'})
        name='ghp_'+'X'*36+'.txt'
        self.stage(name,'synthetic\n')
        with patch.object(ollama_client,'_make_ollama_request') as req:
            code,out,err=self.invoke(['summary','--format','json'])
            self.assertEqual(code,3); self.assertNotIn(name,out+err); req.assert_not_called()

    def test_snapshot_race_and_object_hash_guard(self):
        self.stage('sample.py','x=1/0\n')
        original=staged._run
        seen=[]
        def race(args,cwd):
            result=original(args,cwd)
            if args == staged._RAW:
                seen.append(1)
                if len(seen)==2:
                    return result+b'changed'
            return result
        with patch.object(staged,'_run',side_effect=race):
            with self.assertRaises(staged.StagedCoverageError): self.capture()
        def incorrect_blob(args,cwd):
            result=original(args,cwd)
            if args[:2]==('cat-file','blob') and result:
                return bytes([result[0]^1])+result[1:]
            return result
        with patch.object(staged,'_run',side_effect=incorrect_blob):
            with self.assertRaises(staged.StagedCoverageError): self.capture()

    def test_file_directory_replacement_preserves_each_exact_patch(self):
        self.stage('dir','old file\n'); native.fixture_git(self.repo,'commit','--quiet','-m','fixture')
        (self.repo/'dir').unlink()
        (self.repo/'dir').mkdir()
        (self.repo/'dir'/'inside.py').write_text('x=1/0\n',encoding='utf-8')
        native.fixture_git(self.repo,'add','-A')
        snap=self.capture()
        self.assertEqual({f.entry.path:f.entry.status for f in snap.files},{'dir':'D','dir/inside.py':'A'})
        self.assertEqual({f['file'] for f in analysis.analyze(snap)[0]},{'dir/inside.py'})

    def test_enhanced_commit_invalid_response_fails_without_retry(self):
        self.stage('sample.py','x=1/0\n')
        result,requests,calls=self.loop(['commit','--format','json'],envelope([commit_item(subject='')]))
        self.assertEqual((result[0],calls),(3,1)); self.assertEqual(json.loads(result[1])['status'],'error')
        self.assertEqual(len(requests),1)

    def test_forced_text_binary_outside_patch_rejected(self):
        original=b'\x00blob\n'+b'# ordinary line\n'*30+b'end=1\n'
        self.stage('.gitattributes','*.py diff\n'); self.stage('sample.py',original)
        native.fixture_git(self.repo,'commit','--quiet','-m','synthetic forced text')
        self.stage('sample.py',original.replace(b'end=1',b'end=2'))
        # Git may include the NUL in the hunk header. Either boundary must reject.
        with self.assertRaises(git_client.GitIncompletePatchError): self.capture()


class EnhancedNativeAcceptance(unittest.TestCase):
    def result(self, document, exit_code):
        return {'exit':exit_code,'seconds':0.01,'stdout':json.dumps(document),'stderr':''}

    def test_enhanced_commit_checks_structured_output_and_rank(self):
        suggestions=intelligence.validate_commit_suggestions([commit_item()])
        doc={'schema_version':2,'status':'complete','suggestions':suggestions}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(native,'execute',return_value=self.result(doc,0)) as execute:
                result=native.enhanced_workflow(Path(tmp),'structured_commit',MODEL)
                self.assertTrue(result['structural_success']); self.assertEqual(result['suggestions_count'],1)
                self.assertIn('--structured',execute.call_args.args[0]); self.assertIn('--format',execute.call_args.args[0])
            doc['suggestions'][0]['rank']=True
            with patch.object(native,'execute',return_value=self.result(doc,0)):
                self.assertFalse(native.enhanced_workflow(Path(tmp),'structured_commit',MODEL)['structural_success'])

    def test_enhanced_static_and_hybrid_semantic_observations_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            static,code=intelligence.review(sample_snapshot(),'static',MODEL)
            with patch.object(native,'execute',return_value=self.result(static,code)):
                result=native.enhanced_workflow(Path(tmp),'static_review',MODEL)
                self.assertTrue(result['structural_success']); self.assertTrue(result['static_expected_pattern'])
                self.assertIsNone(result['ai_expected_issue_heuristic'])
            for items,expected in (([],False),([review_item(issue='Division by zero')],True)):
                with patch.object(ollama_client,'_make_ollama_request',return_value={'response':json.dumps(items),'done':True}):
                    report,code=intelligence.review(sample_snapshot(),'hybrid',MODEL)
                with patch.object(native,'execute',return_value=self.result(report,code)):
                    result=native.enhanced_workflow(Path(tmp),'hybrid_review',MODEL)
                self.assertTrue(result['structural_success']); self.assertTrue(result['static_expected_pattern'])
                self.assertEqual(result['ai_expected_issue_heuristic'],expected)
            with patch.object(ollama_client,'_make_ollama_request',side_effect=ollama_client.OllamaUnavailableError(MARKER)):
                report,code=intelligence.review(sample_snapshot(),'hybrid',MODEL)
            with patch.object(native,'execute',return_value=self.result(report,code)):
                result=native.enhanced_workflow(Path(tmp),'hybrid_review',MODEL)
                self.assertFalse(result['structural_success']); self.assertNotIn(MARKER,json.dumps(result))

    def test_enhanced_offline_and_confirmation_guard(self):
        def execute(args,**kwargs):
            return {'exit':0,'seconds':0.01,'stdout':'git version 2.47.3' if args[0]=='git' else '',
                    'stderr':f'Ran {native.EXPECTED_TEST_COUNT} tests in 1s\n\nOK\n' if 'unittest' in args else ''}
        with patch.object(native,'execute',side_effect=execute), patch.object(native,'preflight') as preflight, patch.object(native,'enhanced_workflow') as enhanced, patch.object(native,'live_workflow') as legacy:
            args=SimpleNamespace(live=False,confirm_local_only=False,enhanced=True,model=MODEL)
            self.assertEqual(native.run_acceptance(args)['status'],'OFFLINE_PASS_LIVE_PENDING')
            args.live=True
            self.assertEqual(native.run_acceptance(args)['status'],'FAIL')
            preflight.assert_not_called(); enhanced.assert_not_called(); legacy.assert_not_called()

    @unittest.skipUnless(shutil.which('git'),'Git unavailable')
    def test_consolidated_native_orchestration_simulated(self):
        original=native.execute
        def execute(args,**kwargs):
            if args[0]=='git' and len(args)>1 and args[1]=='-c': return original(args,**kwargs)
            return {'exit':0,'seconds':0.01,'stdout':'git version 2.47.3' if args[0]=='git' else '',
                    'stderr':f'Ran {native.EXPECTED_TEST_COUNT} tests in 1s\n\nOK\n' if 'unittest' in args else ''}
        legacy_result={'structural_success':True,'repository_unchanged':True,'expected_issue_reported_heuristic':True}
        enhanced_result={'structural_success':True,'repository_unchanged':True,'ai_expected_issue_heuristic':True}
        with patch.object(native,'execute',side_effect=execute), patch.object(native,'preflight',return_value={}), patch.object(native,'live_workflow',return_value=legacy_result) as legacy, patch.object(native,'enhanced_workflow',return_value=enhanced_result) as enhanced:
            args=SimpleNamespace(live=True,confirm_local_only=True,enhanced=True,model=MODEL)
            result=native.run_acceptance(args)
            self.assertEqual(result['status'],'PASS_STRUCTURAL_EXPECTED_ISSUE_HEURISTIC_MATCH')
            self.assertEqual([c.args[1] for c in legacy.call_args_list],['commit','review'])
            self.assertEqual([c.args[1] for c in enhanced.call_args_list],['structured_commit','static_review','hybrid_review'])


if __name__ == '__main__':
    unittest.main()
