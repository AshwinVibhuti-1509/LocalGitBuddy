"""Real CLI/Git/HTTP integration with synthetic repositories and ephemeral loopback."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import socket
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from localgitbuddy import cli, ollama_client
from scripts import verify_local_inference as native

MODEL = 'qwen3.5:9b'
SECRET = 'SYNTHETIC_PRIVATE_MARKER_927'
STAGED = 'STAGED_ONLY_ಕನ್ನಡ_café'
UNSTAGED = 'UNSTAGED_ONLY_927'
UNTRACKED = 'UNTRACKED_ONLY_927'
SUGGESTIONS = [{'type': 'feat', 'msg': 'Add café support'},
               {'type': 'fix', 'msg': 'Correct ratio'},
               {'type': 'refactor', 'msg': 'Simplify ಕನ್ನಡ calculation'}]
FINDINGS = [{'file': 'sample.py', 'issue': 'Potential division by zero'}]


def envelope(value):
    return json.dumps({'response': json.dumps(value, ensure_ascii=False), 'done': True},
                      ensure_ascii=False).encode('utf-8')


@contextmanager
def server(body, status=200, *, stall=False):
    requests = []
    release = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            data = self.rfile.read(int(self.headers['Content-Length']))
            requests.append((self.command, self.path, self.headers.get('Content-Type'), data))
            if stall:
                release.wait(3)
                return
            try:
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass
    with HTTPServer(('127.0.0.1', 0), Handler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        try:
            yield httpd.server_port, requests
        finally:
            release.set()
            httpd.shutdown()
            thread.join(3)


@contextmanager
def redirect_connection(port, timeout=None):
    """Only substitute TCP destination port (and timeout for timeout test)."""
    original = http.client.HTTPConnection
    def connect(host, requested_port, *, timeout=120):
        if (host, requested_port) != ('127.0.0.1', 11434):
            raise AssertionError('Unexpected production destination')
        if timeout != 120:
            raise AssertionError('Unexpected production timeout')
        return original(host, port, timeout=timeout_override if timeout_override is not None else timeout)
    timeout_override = timeout
    with patch.object(ollama_client.http.client, 'HTTPConnection', side_effect=connect) as factory:
        yield factory


@unittest.skipUnless(shutil.which('git'), 'Git executable unavailable')
class EndToEndTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='lgb-e2e-')
        self.addCleanup(temp.cleanup)
        self.repo = native.create_repo(Path(temp.name)/'repo')
        self.stage('sample.py', f'# {STAGED}\n# {SECRET}\ndef ratio():\n    return 10 / 0\n')
        (self.repo/'sample.py').write_text(UNSTAGED, encoding='utf-8')
        (self.repo/'untracked.txt').write_text(UNTRACKED, encoding='utf-8')

    def stage(self, name, data):
        path = self.repo/name
        path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
        native.fixture_git(self.repo, 'add', '--', name)

    def invoke(self, args):
        before = native.snapshot(self.repo)
        old = Path.cwd()
        out, err = io.StringIO(), io.StringIO()
        try:
            os.chdir(self.repo)
            with patch.dict(os.environ, native.isolated_env(), clear=True), redirect_stdout(out), redirect_stderr(err):
                code = cli.main(args)
        finally:
            os.chdir(old)
        self.assertEqual(before, native.snapshot(self.repo), 'Production operation altered synthetic repository')
        return code, out.getvalue(), err.getvalue()

    def call(self, command, body, *, status=200, stall=False, args=None):
        with server(body, status, stall=stall) as (port, requests), redirect_connection(port, .08 if stall else None) as factory:
            result = self.invoke(args if args is not None else [command, '--model', MODEL])
            calls = factory.call_count
        return result, requests, calls

    def check_request(self, requests):
        self.assertEqual(len(requests), 1)
        method, path, content_type, data = requests[0]
        self.assertEqual((method, path, content_type), ('POST', '/api/generate', 'application/json'))
        payload = json.loads(data.decode('utf-8'))
        self.assertEqual(payload['model'], MODEL)
        self.assertIs(payload['stream'], False)
        self.assertEqual(payload['options'], {'temperature': 0.7})
        self.assertIn(STAGED, payload['prompt'])
        self.assertIn(SECRET, payload['prompt'])
        self.assertIn('+    return 10 / 0', payload['prompt'])
        self.assertNotIn(UNSTAGED, payload['prompt'])
        self.assertNotIn(UNTRACKED, payload['prompt'])
        self.assertIn('BEGIN UNTRUSTED STAGED DIFF', payload['prompt'])
        self.assertIn('END UNTRUSTED STAGED DIFF', payload['prompt'])
        return payload

    def test_commit_full_pipeline(self):
        result, requests, calls = self.call('commit', envelope(SUGGESTIONS), args=['--model', MODEL, 'commit'])
        self.assertEqual(result, (0, '1. feat: Add café support\n2. fix: Correct ratio\n3. refactor: Simplify ಕನ್ನಡ calculation\n', ''))
        self.assertEqual(calls, 1)
        self.check_request(requests)

    def test_clean_review_full_pipeline(self):
        result, requests, calls = self.call('review', envelope([]))
        self.assertEqual(result[0], 0)
        self.assertIn('no potential findings reported', result[1])
        self.assertIn('does not guarantee bug-free code', result[1])
        self.assertEqual(result[2], '')
        self.assertEqual(calls, 1)
        self.check_request(requests)

    def test_review_with_findings(self):
        result, requests, calls = self.call('review', envelope(FINDINGS))
        self.assertEqual(result[0], 1)
        self.assertIn('- sample.py: Potential division by zero', result[1])
        self.assertEqual(result[2], '')
        self.assertEqual(calls, 1)
        self.check_request(requests)

    def test_initial_repository_without_head(self):
        self.repo = native.create_repo(self.repo.parent/'initial', initial=True)
        result, requests, calls = self.call('commit', envelope(SUGGESTIONS))
        self.assertEqual(result[0], 0)
        self.assertEqual(calls, 1)
        self.assertEqual(len(requests), 1)
        self.assertIn('+    return 10 / 2', json.loads(requests[0][3])['prompt'])

    def assert_rejected(self, result, requests, calls, message, code=3):
        self.assertEqual(result[0], code)
        self.assertEqual(result[1], '')
        self.assertIn(message, result[2])
        self.assertNotIn(SECRET, result[2])
        self.assertEqual(requests, [])
        self.assertEqual(calls, 0)

    def test_no_staged_changes(self):
        self.repo = native.create_repo(self.repo.parent/'clean')
        (self.repo/'sample.py').write_text(UNSTAGED, encoding='utf-8')
        for command in ('commit', 'review'):
            with self.subTest(command=command):
                result, requests, calls = self.call(command, envelope([]))
                self.assertEqual(result[0], 0)
                self.assertIn('No staged changes', result[1])
                self.assertEqual(result[2], '')
                self.assertEqual(requests, [])
                self.assertEqual(calls, 0)

    def failure_case(self, command, body, message, **kwargs):
        result, requests, calls = self.call(command, body, **kwargs)
        self.assertEqual(result[0], 3)
        self.assertEqual(result[1], '')
        self.assertIn(message, result[2])
        self.assertNotIn(SECRET, result[2])
        self.assertEqual(calls, 1)
        self.check_request(requests)

    def test_http_status_failure(self):
        self.failure_case('review', SECRET.encode(), 'HTTP error', status=500)

    def test_connection_refusal(self):
        # A bound, non-listening port is held throughout the refusal attempt.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(('127.0.0.1', 0))
            with redirect_connection(s.getsockname()[1]) as factory:
                result = self.invoke(['review', '--model', MODEL])
            self.assertEqual(factory.call_count, 1)
        self.assertEqual(result, (3, '', 'Error: Local Ollama server is unavailable.\n'))

    def test_short_socket_timeout(self):
        self.failure_case('review', b'', 'timed out', stall=True)

    def test_invalid_http_envelope(self):
        for body in (SECRET.encode(), json.dumps({'response': SECRET, 'done': False}).encode()):
            with self.subTest(body=body):
                self.failure_case('review', body, 'invalid HTTP response')

    def test_invalid_generated_json(self):
        body = json.dumps({'response': SECRET, 'done': True}).encode()
        self.failure_case('review', body, 'failed response validation')

    def test_markdown_wrapped_output(self):
        body = json.dumps({'response': '```json\n[]\n```', 'done': True}).encode()
        self.failure_case('review', body, 'failed response validation')

    def test_invalid_commit_schema(self):
        self.failure_case('commit', envelope([{'type': 'feat', 'msg': SECRET}]), 'failed response validation')

    def test_invalid_review_schema(self):
        self.failure_case('review', envelope([{'issue': SECRET}]), 'failed response validation')

    def test_oversized_staged_input(self):
        self.stage('large.py', '# ' + 'x' * (256 * 1024) + '\n')
        for command in ('commit', 'review'):
            self.assert_rejected(*self.call(command, envelope([])), 'size limit')

    def test_unmerged_index(self):
        git = lambda *a: native.fixture_git(self.repo, *a)
        # Build a real conflict using only the isolated fixture repository.
        self.repo = native.create_repo(self.repo.parent/'conflict')
        branch = git('symbolic-ref', '--short', 'HEAD').strip()
        git('checkout', '-b', 'other')
        self.stage('sample.py', '# other\n')
        git('commit', '-m', 'other', '--no-gpg-sign')
        git('checkout', branch)
        self.stage('sample.py', '# main\n')
        git('commit', '-m', 'main', '--no-gpg-sign')
        merge = native.execute(['git', 'merge', '--no-edit', 'other'], cwd=self.repo)
        self.assertEqual(merge['exit'], 1)
        self.assertTrue(git('ls-files', '--unmerged'))
        for command in ('commit', 'review'):
            self.assert_rejected(*self.call(command, envelope([])), 'resolve conflicts manually')

    def test_mixed_text_binary(self):
        self.stage('binary.dat', b'\x00\x01\xff')
        for command in ('commit', 'review'):
            self.assert_rejected(*self.call(command, envelope([])), 'unsupported binary')

    def test_invalid_model_argument(self):
        self.assert_rejected(*self.call('review', envelope([]), args=['review', '--model', '\u2800']),
                             'invalid arguments', code=2)

    def test_underlying_exception_sanitized(self):
        # Narrow fault injection only: all Git, CLI and prompt work remains real.
        with patch.object(ollama_client.http.client, 'HTTPConnection', side_effect=OSError(SECRET)) as factory:
            result = self.invoke(['review', '--model', MODEL])
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(result, (3, '', 'Error: Local Ollama server is unavailable.\n'))


class NativeAcceptanceTests(unittest.TestCase):
    def args(self, live=False, confirm=False):
        return SimpleNamespace(live=live, confirm_local_only=confirm, model=MODEL)

    def commands(self, args, **kwargs):
        text = 'git version 2.47.3' if args[0] == 'git' else ''
        stderr = f'Ran {native.EXPECTED_TEST_COUNT} tests in 1s\n\nOK\n' if 'unittest' in args else ''
        return {'exit': 0, 'seconds': 0.01, 'stdout': text, 'stderr': stderr}

    def test_offline_never_contacts_metadata_or_inference(self):
        with patch.object(native, 'execute', side_effect=self.commands), patch.object(native, 'metadata') as metadata, patch.object(native, 'live_workflow') as live:
            result = native.run_acceptance(self.args())
        self.assertEqual(result['status'], 'OFFLINE_PASS_LIVE_PENDING')
        metadata.assert_not_called()
        live.assert_not_called()

    def test_live_requires_server_confirmation(self):
        with patch.object(native, 'execute', side_effect=self.commands), patch.object(native, 'metadata') as metadata, patch.object(native, 'live_workflow') as live:
            result = native.run_acceptance(self.args(live=True))
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn('confirmation', result['failure'])
        metadata.assert_not_called()
        live.assert_not_called()

    def test_missing_model_preflight(self):
        with patch.object(native, 'execute', side_effect=self.commands), patch.object(native, 'metadata', side_effect=[{'version':'0.40.18'}, {'models':[]}]), patch.object(native, 'live_workflow') as live:
            result = native.run_acceptance(self.args(True, True))
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn('not present', result['failure'])
        live.assert_not_called()

    def test_remote_model_refused(self):
        with patch.object(native, 'metadata', side_effect=[{'version':'0.40.18'}, {'models':[{'name':MODEL, 'remote_host':SECRET}]}]):
            with self.assertRaisesRegex(RuntimeError, 'cloud inference') as cm:
                native.preflight(MODEL)
        self.assertNotIn(SECRET, str(cm.exception))

    def test_regression_skips_not_pass(self):
        data = {'exit':0,'seconds':1,'stdout':'','stderr':f'Ran {native.EXPECTED_TEST_COUNT} tests in 1s\n\nOK (skipped=1)\n'}
        self.assertFalse(native.summarize_regression(data)['passed'])

    def test_live_failure_classification_without_logging(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            (repo/'file').write_text('synthetic', encoding='utf-8')
            with patch.object(native, 'execute', return_value={'exit':3,'seconds':1,'stdout':SECRET,'stderr':'Error: Model output failed response validation.\n'}):
                result = native.live_workflow(repo, 'review', MODEL)
            self.assertFalse(result['structural_success'])
            self.assertTrue(result['repository_unchanged'])
            self.assertEqual(result['failure'], 'generated response rejected')
            self.assertNotIn(SECRET, json.dumps(result))

    def test_clean_review_not_semantic_detection(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(native, 'execute', return_value={'exit':0,'seconds':1,'stdout':'Review completed: no potential findings reported. This does not guarantee bug-free code.\n','stderr':''}):
            result = native.live_workflow(Path(temp), 'review', MODEL)
        self.assertTrue(result['structural_success'])
        self.assertFalse(result['expected_issue_reported_heuristic'])
        self.assertFalse(result['potential_findings'])

    def test_partial_regression_suite_not_pass(self):
        data = {'exit':0,'seconds':1,'stdout':'','stderr':'Ran 188 tests in 1s\n\nOK\n'}
        self.assertFalse(native.summarize_regression(data)['passed'])

    def test_metadata_success_and_duplicate_rejection(self):
        for body, accepted in ((b'{"models":[{"name":"qwen3.5:9b"}]}', True),
                               (b'{"models":[],"models":[]}', False)):
            with self.subTest(accepted=accepted):
                class Handler(BaseHTTPRequestHandler):
                    def log_message(self, *args): pass
                    def do_GET(self):
                        self.send_response(200)
                        self.send_header('Content-Length', str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                original = http.client.HTTPConnection
                with HTTPServer(('127.0.0.1', 0), Handler) as httpd:
                    thread = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval':.01}, daemon=True)
                    thread.start()
                    try:
                        def connect(host, port, timeout):
                            self.assertEqual((host, port, timeout), ('127.0.0.1', 11434, 5))
                            return original(host, httpd.server_port, timeout=timeout)
                        with patch.object(native.http.client, 'HTTPConnection', side_effect=connect):
                            if accepted:
                                self.assertEqual(native.metadata('/api/tags'), {'models':[{'name':MODEL}]})
                            else:
                                with self.assertRaisesRegex(RuntimeError, 'metadata unavailable or invalid'):
                                    native.metadata('/api/tags')
                    finally:
                        httpd.shutdown()
                        thread.join(3)

    @unittest.skipUnless(shutil.which('git'), 'Git executable unavailable')
    def test_native_workflow_orchestration_simulated(self):
        original = native.execute
        calls = []
        def dispatch(args, **kwargs):
            if 'localgitbuddy.cli' in args and '-m' in args:
                repo = kwargs['cwd']
                command = args[3]
                self.assertEqual(args[4:], ['--model', MODEL])
                self.assertEqual(kwargs['timeout'], native.LIVE_TIMEOUT)
                calls.append(command)
                self.assertTrue((repo/'.git'/'index').is_file())
                diff = original(['git','diff','--cached'], cwd=repo)['stdout']
                self.assertIn('return 10 / ' + ('5' if command == 'commit' else '0'), diff)
                text = ('1. feat: Add feature\n2. fix: Correct ratio\n3. refactor: Simplify code\n' if command == 'commit' else
                        'Review completed: potential findings (not confirmed defects):\n- sample.py: Division by zero\n')
                return {'exit':0 if command=='commit' else 1,'seconds':.1,'stdout':text,'stderr':''}
            if args[0] == 'git' and len(args) > 1 and args[1] == '-c':
                return original(args, **kwargs)
            return self.commands(args, **kwargs)
        with patch.object(native, 'execute', side_effect=dispatch), patch.object(native, 'metadata', side_effect=[{'version':'0.40.18'}, {'models':[{'name':MODEL}]}]):
            result = native.run_acceptance(self.args(True, True))
        self.assertEqual(calls, ['commit', 'review'])
        self.assertEqual(result['status'], 'PASS_STRUCTURAL_EXPECTED_ISSUE_HEURISTIC_MATCH')
        self.assertTrue(all(v['repository_unchanged'] for v in result['live'].values()))
        self.assertTrue(result['live']['review']['expected_issue_reported_heuristic'])

    def test_source_manifest_contains_frozen_modules(self):
        result = native.source_identity()
        self.assertEqual(result['baseline_expected_sha256'], native.BASELINE_SHA256)
        for name in ('localgitbuddy/cli.py','localgitbuddy/git_client.py','localgitbuddy/ollama_client.py','tests/test_end_to_end.py'):
            self.assertRegex(result['source_file_sha256'][name], r'^[0-9a-f]{64}$')

    def test_metadata_redirect_not_followed(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                self.send_response(302)
                self.send_header('Location', 'http://127.0.0.1:1/never')
                self.end_headers()
        original = http.client.HTTPConnection
        with HTTPServer(('127.0.0.1', 0), Handler) as httpd:
            thread = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval':.01}, daemon=True)
            thread.start()
            try:
                def connect(host, port, timeout):
                    self.assertEqual((host, port, timeout), ('127.0.0.1', 11434, 5))
                    return original(host, httpd.server_port, timeout=timeout)
                with patch.object(native.http.client, 'HTTPConnection', side_effect=connect) as factory:
                    with self.assertRaisesRegex(RuntimeError, 'HTTP error'):
                        native.metadata('/api/tags')
                    self.assertEqual(factory.call_count, 1)
            finally:
                httpd.shutdown()
                thread.join(3)


class RegressionSummaryTests(unittest.TestCase):
    def summarize(self, stderr, *, stdout='', exit_code=0, expected=None):
        with patch.object(native, 'EXPECTED_TEST_COUNT',
                          native.EXPECTED_TEST_COUNT if expected is None else expected):
            return native.summarize_regression({'exit': exit_code, 'seconds': .01,
                                                'stdout': stdout, 'stderr': stderr})

    def report(self, summary='OK', *, count=None, prefix=''):
        count = native.EXPECTED_TEST_COUNT if count is None else count
        return f'{prefix}Ran {count} tests in 0.005s\n\n{summary}\n'

    def test_earlier_ok_does_not_mask_skip(self):
        result = self.summarize(self.report('OK (skipped=1)', prefix='OK\n'))
        self.assertFalse(result['passed'])
        self.assertEqual((result['failures'], result['errors'], result['skips']), (0, 0, 1))
        self.assertEqual(result['summary'], 'not fully passed')

    def test_earlier_ok_does_not_mask_failure(self):
        result = self.summarize(self.report('FAILED (failures=2, errors=1, skipped=3)', prefix='OK\n'), exit_code=1)
        self.assertFalse(result['passed'])
        self.assertEqual((result['failures'], result['errors'], result['skips']), (2, 1, 3))

    def test_earlier_failed_diagnostic_does_not_mask_clean(self):
        result = self.summarize(self.report(prefix='FAILED\n'))
        self.assertTrue(result['passed'])
        self.assertEqual((result['failures'], result['errors'], result['skips']), (0, 0, 0))

    def test_exact_historical_and_current_clean_counts(self):
        for count in (218, native.EXPECTED_TEST_COUNT):
            with self.subTest(count=count):
                result = self.summarize(self.report(count=count), expected=count)
                self.assertTrue(result['passed'])
                self.assertEqual(result['tests'], count)
                self.assertEqual(result['summary'], 'OK')

    def test_incorrect_count_not_pass(self):
        for count in (native.EXPECTED_TEST_COUNT - 1, native.EXPECTED_TEST_COUNT + 1):
            with self.subTest(count=count):
                result = self.summarize(self.report(count=count))
                self.assertFalse(result['passed'])
                self.assertEqual(result['tests'], count)

    def test_missing_final_summary_not_pass(self):
        result = self.summarize(self.report(prefix='OK\n', summary=''))
        self.assertFalse(result['passed'])
        self.assertIsNone(result['skips'])

    def test_malformed_summary_not_pass(self):
        for summary in ('OK (skipped=x)', 'OK (skipped=1, skipped=2)',
                        'OK (unknown=1)', 'OK (failures=1)', 'FAILED (skipped=1)',
                        'OK ()', 'OK extra', 'OK (skipped=0)', 'FAILED'):
            with self.subTest(summary=summary):
                result = self.summarize(self.report(summary, prefix='OK\n'))
                self.assertFalse(result['passed'])
                self.assertIsNone(result['skips'])

    def test_clean_text_with_nonzero_exit_not_pass(self):
        for code in (1, 3, None):
            with self.subTest(code=code):
                result = self.summarize(self.report(), exit_code=code)
                self.assertFalse(result['passed'])
                self.assertEqual(result['summary'], 'OK')

    def test_expected_failures_and_unexpected_successes_not_pass(self):
        for summary, code, expected, unexpected in (
                ('OK (expected failures=2)', 0, 2, 0),
                ('FAILED (unexpected successes=1)', 1, 0, 1),
                ('FAILED (skipped=1, expected failures=2, unexpected successes=1)', 1, 2, 1)):
            with self.subTest(summary=summary):
                result = self.summarize(self.report(summary, prefix='OK\n'), exit_code=code)
                self.assertFalse(result['passed'])
                self.assertEqual((result['expected_failures'], result['unexpected_successes']), (expected, unexpected))

    def test_startup_diagnostics_not_persisted(self):
        result = self.summarize(self.report(prefix=f'{SECRET}\nstartup diagnostic\n'), stdout=f'{SECRET}\nOK\n')
        self.assertTrue(result['passed'])
        self.assertNotIn(SECRET, json.dumps(result))

    def test_ambiguous_or_unassociated_records_not_pass(self):
        for stderr in (self.report() + self.report(), self.report() + 'OK\n',
                       self.report('OK\nFAILED (failures=1)'),
                       self.report('diagnostic\nOK'), self.report() + 'trailing diagnostic\n',
                       f'Ran {native.EXPECTED_TEST_COUNT} tests in invalid\n\nOK\n'):
            with self.subTest(stderr=stderr):
                self.assertFalse(self.summarize(stderr)['passed'])
        self.assertFalse(self.summarize('', stdout=self.report())['passed'])
        self.assertFalse(self.summarize(self.report(summary=''), stdout='OK\n')['passed'])

    def test_real_synthetic_218_test_skip_reproduction(self):
        # Separate child suite: the actual regression suite has no synthetic skips.
        code = '''import sys, unittest
print("OK", file=sys.stderr, flush=True)
class Synthetic(unittest.TestCase):
    pass
for i in range(217):
    setattr(Synthetic, "test_%03d" % i, lambda self: None)
Synthetic.test_skipped = unittest.skip("synthetic skip")(lambda self: None)
unittest.main(argv=["synthetic"], verbosity=1)
'''
        process = native.execute([native.sys.executable, '-c', code], timeout=30)
        self.assertEqual(process['exit'], 0)
        self.assertIn('Ran 218 tests in ', process['stderr'])
        self.assertTrue(process['stderr'].rstrip().endswith('OK (skipped=1)'))
        with patch.object(native, 'EXPECTED_TEST_COUNT', 218):
            result = native.summarize_regression(process)
        self.assertEqual(result['tests'], 218)
        self.assertEqual(result['skips'], 1)
        self.assertFalse(result['passed'])


if __name__ == '__main__':
    unittest.main()
