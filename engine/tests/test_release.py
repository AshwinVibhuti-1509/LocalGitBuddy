"""Release-specific regressions, with real isolated staged repositories."""
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from localgitbuddy import cli, git_client, ollama_client, privacy
from scripts import verify_local_inference as native

TOKEN = 'SYNTHETIC_TEST_VALUE_123'

class PrivacyRelease(unittest.TestCase):
    def test_all_four_workflows_block_actual_hunk_header(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, native.isolated_env(), clear=True):
            repo = native.create_repo(Path(temp)/'repo')
            path = repo/'sample.py'
            path.write_bytes(f'API_KEY={TOKEN}\nvalue = 1\n'.encode())
            native.fixture_git(repo, 'add', '--', 'sample.py')
            native.fixture_git(repo, 'commit', '-m', 'synthetic fixture')
            native.fixture_git(repo, 'config', 'diff.context', '0')
            path.write_bytes(f'API_KEY={TOKEN}\nvalue = 1 / 0\n'.encode())
            native.fixture_git(repo, 'add', '--', 'sample.py')
            diff = git_client.get_staged_diff(cwd=repo)
            self.assertIn('@@ API_KEY='+TOKEN, diff)
            self.assertNotIn('+API_KEY=', diff)
            self.assertIn('credential_assignment_unquoted', privacy.secret_indicators(diff))
            before = native.snapshot(repo)
            previous = Path.cwd()
            try:
                os.chdir(repo)
                for args in (['commit'], ['review'], ['commit','--structured','--format','json'],
                             ['review','--mode','hybrid','--format','json']):
                    with self.subTest(args=args), patch.object(ollama_client, '_make_ollama_request') as request:
                        out, err = io.StringIO(), io.StringIO()
                        with redirect_stdout(out), redirect_stderr(err):
                            code = cli.main(args)
                        self.assertEqual(code, 3)
                        request.assert_not_called()
                        self.assertNotIn(TOKEN, out.getvalue()+err.getvalue())
                        if args[0]=='review' and '--mode' in args:
                            report = json.loads(out.getvalue())
                            self.assertEqual(report['components']['ai']['status'], 'blocked')
                            self.assertEqual(report['status'], 'incomplete')
                            self.assertTrue(any(o['rule']=='python.literal-zero-divisor'
                                for f in report['findings'] for o in f['observations']))
                        self.assertEqual(before, native.snapshot(repo))
            finally:
                os.chdir(previous)

    def test_unquoted_credential_representations(self):
        for prefix in ('', '+', '-', ' ', '@@ -3 +3 @@ ', '@@ -4,2 +8,4 @@ '):
            with self.subTest(prefix=prefix):
                self.assertIn('credential_assignment_unquoted', privacy.secret_indicators(prefix+'API_KEY='+TOKEN+'\n'))
        self.assertFalse(privacy.secret_indicators('@@ -3 +3 @@ ordinary_assignment='+TOKEN))
        self.assertFalse(privacy.secret_indicators('@@ -3 +3 @@ API_KEY=short'))

class ReleaseInfrastructure(unittest.TestCase):
    def test_metrics_count_duplicate_observations_and_undefined_denominators(self):
        from scripts import evaluate
        self.assertEqual(evaluate.counts([('r',1),('r',2)],[('r',1),('r',1)]),dict(tp=1,fp=1,fn=1))
        self.assertEqual(evaluate.metrics([dict(tp=1,fp=1,fn=1)])['f1'],0.5)
        self.assertIsNone(evaluate.metrics([])['precision'])
        self.assertIsNone(evaluate.metrics([])['recall'])

    def test_synthetic_structural_transport_and_schema_distinct(self):
        from scripts import evaluate
        from localgitbuddy import staged
        with tempfile.TemporaryDirectory() as temp:
            repo=native.create_repo(Path(temp)/'repo')
            evaluate.stage(repo,'sample.py','def ratio():\n    return 10 / 0\n')
            snap=staged.read_snapshot(cwd=repo)
            before=native.snapshot(repo)
            cases={c['id']:c for c in evaluate.load('ai_structural.json')}
            for name,kind in (('review-valid',None),('duplicate-key','schema'),('http-error','transport')):
                row=evaluate.structural_case(cases[name],snap)
                self.assertTrue(row['passed']);self.assertEqual(row['failure_kind'],kind)
            self.assertEqual(before,native.snapshot(repo))

    def test_deterministic_staged_not_worktree_fixture(self):
        from scripts import evaluate
        with tempfile.TemporaryDirectory() as temp:
            case=next(c for c in evaluate.load('deterministic.json') if c['id']=='index-isolation')
            row=evaluate.deterministic_case(case,native.create_repo(Path(temp)/'repo'))
            self.assertTrue(row['passed']); self.assertEqual((row['tp'],row['fp'],row['fn']),(1,0,0))

    def test_release_guard_does_not_run_any_checks_or_inference(self):
        from scripts import final_acceptance as final
        from types import SimpleNamespace
        args=SimpleNamespace(live=True,confirm_local_only=False,model='qwen3.5:9b')
        with patch.object(final,'verify_manifest') as verify, patch.object(final.evaluate,'run_offline') as offline, patch.object(native,'run_acceptance') as live:
            self.assertEqual(final.run(args)['status'],'FAIL')
            verify.assert_not_called();offline.assert_not_called();live.assert_not_called()

    def test_release_offline_failure_blocks_native_inference(self):
        from scripts import final_acceptance as final
        from types import SimpleNamespace
        args=SimpleNamespace(live=True,confirm_local_only=True,model='qwen3.5:9b')
        with patch.object(final,'verify_manifest',return_value={'passed':True}), patch.object(final.evaluate,'run_offline',return_value={'passed':False}), patch.object(final.check_package,'run_package',return_value={'passed':True}), patch.object(native,'run_acceptance') as live:
            self.assertEqual(final.run(args)['status'],'FAIL');live.assert_not_called()

    def test_manifest_detects_tampering_and_unlisted_required_source(self):
        import hashlib
        from scripts import final_acceptance as final
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); files={}
            for name in ('README.md','pyproject.toml','setup.py','MANIFEST.in','.github/workflows/ci.yml','localgitbuddy/example.py'):
                p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'synthetic')
                files[name]=hashlib.sha256(p.read_bytes()).hexdigest()
            manifest=root/final.MANIFEST;manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({'baseline_sha256':native.BASELINE_SHA256,'version':final.check_package.VERSION,'files':files}),encoding='utf-8')
            self.assertTrue(final.verify_manifest(root)['passed'])
            (root/'localgitbuddy/example.py').write_bytes(b'changed')
            self.assertFalse(final.verify_manifest(root)['passed'])
            (root/'localgitbuddy/example.py').write_bytes(b'synthetic')
            (root/'localgitbuddy/extra.py').write_bytes(b'extra')
            self.assertFalse(final.verify_manifest(root)['passed'])

    def test_packaging_identity_and_shim_compile(self):
        import tomllib
        from scripts import check_package
        root=check_package.ROOT
        data=tomllib.loads((root/'pyproject.toml').read_text(encoding='utf-8'))
        self.assertEqual(data['project']['version'],check_package.VERSION)
        self.assertEqual(data['project']['dependencies'],[])
        self.assertEqual(data['project']['scripts']['gitbuddy'],'localgitbuddy.cli:main')
        self.assertEqual(data['tool']['setuptools']['packages']['find']['include'],['localgitbuddy','localgitbuddy.*'])
        compile((root/'setup.py').read_text(encoding='utf-8'),'setup.py','exec')

if __name__ == '__main__':
    unittest.main()
