"""Offline/native acceptance runner. Never invokes generation without explicit opt-in."""
import argparse
from datetime import datetime, timezone
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
BASELINE_SHA256 = 'ee6e31a07076d444d8de1920398f8ddfe45fc2634807477cea0394da12ca95c9'
DEFAULT_MODEL = 'qwen3.5:9b'
LIVE_TIMEOUT = 330
METADATA_LIMIT = 4 * 1024 * 1024
EXPECTED_TEST_COUNT = 285


def isolated_env():
    """Child-only settings: ignore inherited Git repository selectors/config."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.pop('PYTHONHOME', None)
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_SYSTEM=os.devnull, GIT_ALLOW_PROTOCOL='',
               GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0', GIT_NO_LAZY_FETCH='1',
               PYTHONPATH=str(ROOT), PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1', PYTHON_COLORS='0', NO_COLOR='1')
    return env


def execute(args, cwd=ROOT, timeout=60, env=None):
    """Capture output in memory only; callers must not persist raw errors."""
    start = time.monotonic()
    try:
        p = subprocess.run(args, cwd=cwd, env=isolated_env() if env is None else env,
                           shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=timeout)
        return {'exit': p.returncode, 'seconds': round(time.monotonic()-start, 3),
                'stdout': p.stdout.decode('utf-8', 'replace'),
                'stderr': p.stderr.decode('utf-8', 'replace')}
    except (OSError, subprocess.SubprocessError):
        return {'exit': None, 'seconds': round(time.monotonic()-start, 3),
                'stdout': '', 'stderr': '', 'failure': 'process unavailable or timed out'}


def fixture_git(repo, *args):
    result = execute(['git', '-c', 'core.hooksPath=' + str(repo / '.git' / 'disabled-hooks'),
                      *args], cwd=repo, timeout=30)
    if result['exit'] != 0:
        raise RuntimeError('Synthetic Git fixture preparation failed.')
    return result['stdout']


def create_repo(repo, *, initial=False):
    repo.mkdir()
    fixture_git(repo, 'init', '--quiet', '--template=')
    fixture_git(repo, 'config', 'user.name', 'Synthetic Fixture')
    fixture_git(repo, 'config', 'user.email', 'fixture@example.invalid')
    fixture_git(repo, 'config', 'core.autocrlf', 'false')
    fixture_git(repo, 'config', 'commit.gpgsign', 'false')
    (repo / 'sample.py').write_bytes(b'def ratio():\n    return 10 / 2\n')
    fixture_git(repo, 'add', '--', 'sample.py')
    if not initial:
        fixture_git(repo, 'commit', '--quiet', '--no-gpg-sign', '-m', 'Synthetic baseline')
    return repo


def snapshot(repo):
    """All fixture file hashes and mtime_ns, including .git/index and refs."""
    return {p.relative_to(repo).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(),
                                               p.stat().st_mtime_ns)
            for p in repo.rglob('*') if p.is_file()}


def source_identity():
    names = ['.gitignore', 'README.md', 'pyproject.toml', 'setup.py']
    for pattern in ('localgitbuddy/*.py', 'tests/*.py', 'scripts/verify_local_inference.py',
                    'audit/*/*.md', 'audit/*/*MANIFEST.json'):
        names.extend(p.relative_to(ROOT).as_posix() for p in ROOT.glob(pattern))
    files = {n: hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in sorted(names)}
    return {'baseline_expected_sha256': BASELINE_SHA256, 'source_file_sha256': files,
            'source_manifest_sha256': hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()}


def metadata(path):
    """Bounded local metadata GET; no redirects, proxies or model downloads."""
    if path not in ('/api/version', '/api/tags'):
        raise RuntimeError('Unsupported metadata endpoint.')
    from localgitbuddy.ollama_client import _BoundedHTTPResponse, OllamaInvalidResponseError
    conn = http.client.HTTPConnection('127.0.0.1', 11434, timeout=5)
    conn.response_class = _BoundedHTTPResponse
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate metadata key.')
            result[key] = value
        return result

    def reject_constant(_value):
        raise ValueError('Nonstandard metadata constant.')

    try:
        conn.request('GET', path)
        with conn.getresponse() as response:
            if response.status != 200:
                raise RuntimeError('Local Ollama metadata returned an HTTP error.')
            raw = response.read(METADATA_LIMIT + 1)
            if len(raw) > METADATA_LIMIT or response.length not in (None, 0):
                raise RuntimeError('Local Ollama metadata is incomplete or oversized.')
        obj = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object,
                         parse_constant=reject_constant)
        if not isinstance(obj, dict):
            raise ValueError()
        return obj
    except (OSError, http.client.HTTPException, ValueError, RecursionError, OllamaInvalidResponseError):
        raise RuntimeError('Local Ollama metadata unavailable or invalid.') from None
    finally:
        try:
            conn.close()
        except (OSError, http.client.HTTPException):
            pass


def safe_version(text, pattern):
    return text if isinstance(text, str) and re.fullmatch(pattern, text) else None


def preflight(model):
    version = metadata('/api/version')
    tags = metadata('/api/tags')
    entries = tags.get('models')
    if not isinstance(entries, list):
        raise RuntimeError('Local Ollama model metadata is invalid.')
    matches = [m for m in entries if isinstance(m, dict) and model in (m.get('name'), m.get('model'))]
    if not matches:
        raise RuntimeError('Requested model is not present in local Ollama metadata; no download attempted.')
    if any(m.get('remote_host') or m.get('remote_model') or
           (isinstance(m.get('details'), dict) and
            (m['details'].get('remote_host') or m['details'].get('remote_model')))
           for m in matches) or model.lower().endswith(':cloud') or '-cloud' in model.lower():
        raise RuntimeError('Requested model appears to require cloud inference; refused.')
    return {'ollama_version': safe_version(version.get('version'), r'[0-9A-Za-z.+_-]{1,80}'),
            'model_listed': True, 'cloud_metadata_check': 'No recognized remote markers; not proof of local inference'}


def summarize_regression(result):
    # unittest's default TextTestRunner writes its complete report to stderr.
    # Do not concatenate separately captured streams or match unrelated diagnostics.
    lines = result['stderr'].splitlines()
    count_pattern = r'Ran ([0-9]+) tests? in [0-9]+(?:\.[0-9]+)?s'
    records = [(i, re.fullmatch(count_pattern, line)) for i, line in enumerate(lines)]
    records = [(i, match) for i, match in records if match is not None]
    tests = None
    counts = None
    clean = False
    if len(records) == 1:
        i, count = records[0]
        try:
            tests = int(count.group(1))
        except ValueError:
            pass
        # Only one nonblank line may follow the count; it must be the actual
        # terminal result. Extra or missing result lines fail closed.
        tail = [line for line in lines[i + 1:] if line.strip()]
        if len(tail) == 1:
            summary = re.fullmatch(r'(OK|FAILED)(?: \(([^()]+)\))?', tail[0])
            if summary:
                status, details = summary.groups()
                parsed = {}
                valid = True
                if details is not None:
                    for field in details.split(', '):
                        match = re.fullmatch(
                            r'(failures|errors|skipped|expected failures|unexpected successes)=([1-9][0-9]*)',
                            field)
                        if not match or match.group(1) in parsed:
                            valid = False
                            break
                        try:
                            parsed[match.group(1)] = int(match.group(2))
                        except ValueError:
                            valid = False
                            break
                # OK cannot report failures/errors/unexpected successes;
                # FAILED must report at least one such outcome.
                unsuccessful = any(parsed.get(k, 0) for k in
                                   ('failures', 'errors', 'unexpected successes'))
                if valid and (status == 'FAILED') == unsuccessful:
                    counts = parsed
                    clean = status == 'OK' and details is None
    return {'exit': result['exit'], 'seconds': result['seconds'],
            'tests': tests, 'expected_tests': EXPECTED_TEST_COUNT,
            'failures': counts.get('failures', 0) if counts is not None else None,
            'errors': counts.get('errors', 0) if counts is not None else None,
            'skips': counts.get('skipped', 0) if counts is not None else None,
            'expected_failures': counts.get('expected failures', 0) if counts is not None else None,
            'unexpected_successes': counts.get('unexpected successes', 0) if counts is not None else None,
            'summary': 'OK' if clean else 'not fully passed',
            'passed': result['exit'] == 0 and tests == EXPECTED_TEST_COUNT and clean}


def live_workflow(repo, command, model):
    before = snapshot(repo)
    result = execute([sys.executable, '-m', 'localgitbuddy.cli', command, '--model', model],
                     cwd=repo, timeout=LIVE_TIMEOUT)
    lines = result['stdout'].splitlines()
    if command == 'commit':
        displayed = len(lines) == 3 and all(re.match(rf'^{i}\. (feat|fix|refactor): .+', line)
                                             for i, line in enumerate(lines, 1))
        structural = result['exit'] == 0 and displayed and not result['stderr']
        evidence = {'suggestions_displayed': displayed, 'review_completed': None,
                    'potential_findings': None, 'expected_issue_reported_heuristic': None}
    else:
        findings = result['exit'] == 1 and lines[:1] == [
            'Review completed: potential findings (not confirmed defects):'] and len(lines) > 1 and all(
                line.startswith('- ') for line in lines[1:])
        clean = result['exit'] == 0 and lines == [
            'Review completed: no potential findings reported. This does not guarantee bug-free code.']
        structural = bool((findings or clean) and not result['stderr'])
        expected = bool(findings and any('sample.py' in line.lower() and re.search(
            r'division by zero|divide by zero|divid\w* by (?:0|zero)|zerodivisionerror|10\s*/\s*0',
            line.lower()) for line in lines[1:]))
        evidence = {'suggestions_displayed': None, 'review_completed': structural,
                    'potential_findings': bool(findings), 'expected_issue_reported_heuristic': expected}
    # Fixed categories only: raw child output could contain arbitrary model text.
    failure = None
    if not structural:
        safe_errors = {'Error: Model output failed response validation.': 'generated response rejected',
                       'Error: Ollama returned an invalid HTTP response.': 'HTTP envelope rejected',
                       'Error: Local Ollama operation timed out.': 'socket timeout',
                       'Error: Local Ollama server is unavailable.': 'server unavailable',
                       'Error: Ollama returned an HTTP error; check the local server and model.': 'HTTP status failure'}
        failure = safe_errors.get(result['stderr'].strip(), result.get('failure', 'CLI failed or unexpected output'))
    return dict(evidence, exit=result['exit'], seconds=result['seconds'],
                structural_success=bool(structural), repository_unchanged=before == snapshot(repo), failure=failure)


def enhanced_workflow(repo, workflow, model):
    """Run enhanced JSON CLI in isolated fixtures; retain only numeric/status evidence.

    The test is structural, with separate static-pattern and AI keyword observations.
    The actual model output is not persisted.
    """
    options = {
        'structured_commit': ['commit', '--structured', '--format', 'json'],
        'static_review': ['review', '--mode', 'static', '--format', 'json'],
        'hybrid_review': ['review', '--mode', 'hybrid', '--format', 'json'],
    }
    before = snapshot(repo)
    result = execute([sys.executable, '-m', 'localgitbuddy.cli', *options[workflow], '--model', model],
                     cwd=repo, timeout=LIVE_TIMEOUT)
    structural = False
    suggestions_count = findings_count = None
    static_pattern = ai_expected = None
    component_status = None
    try:
        def unique(pairs):
            value = {}
            for key, member in pairs:
                if key in value:
                    raise ValueError('Duplicate JSON key.')
                value[key] = member
            return value

        def invalid_constant(_constant):
            raise ValueError('Invalid JSON constant.')

        document = json.loads(result['stdout'], object_pairs_hook=unique,
                              parse_constant=invalid_constant)
        if (not isinstance(document, dict) or document.get('schema_version') != 2 or
                document.get('status') != 'complete' or result['stderr']):
            raise ValueError('Unexpected CLI document.')
        if workflow == 'structured_commit':
            suggestions = document['suggestions']
            from localgitbuddy.intelligence import validate_commit_suggestions
            if not isinstance(suggestions, list):
                raise ValueError('Invalid suggestions.')
            inputs = []
            for rank, suggestion in enumerate(suggestions, 1):
                if (not isinstance(suggestion, dict) or type(suggestion.get('rank')) is not int or suggestion.get('rank') != rank or
                        suggestion.get('suitability_source') != 'model_reported'):
                    raise ValueError('Invalid rank or provenance.')
                inputs.append({k:v for k,v in suggestion.items() if k not in ('rank','suitability_source')})
            validate_commit_suggestions(inputs)
            suggestions_count = len(suggestions)
            structural = result['exit'] == 0
        else:
            expected_mode = 'static' if workflow == 'static_review' else 'hybrid'
            components = document['components']
            required_ai = 'not_requested' if expected_mode == 'static' else 'complete'
            component_status = {'static': components['static']['status'], 'ai': components['ai']['status']}
            if (document['mode'] != expected_mode or component_status != {'static':'complete','ai':required_ai}):
                raise ValueError('Incomplete review.')
            findings = document['findings']
            if not isinstance(findings, list):
                raise ValueError('Invalid findings.')
            findings_count = len(findings)
            static_pattern = False
            ai_expected = False if expected_mode == 'hybrid' else None
            for finding in findings:
                for observation in finding['observations']:
                    if observation['source'] == 'static':
                        if (finding['file'] == 'sample.py' and finding['line_start'] == 2 and
                                observation['rule'] == 'python.literal-zero-divisor' and
                                observation['verification_status'] == 'pattern_detected'):
                            static_pattern = True
                    elif observation['source'] == 'ai' and expected_mode == 'hybrid':
                        if observation['verification_status'] != 'unverified':
                            raise ValueError('Unexpected AI verification state.')
                        if finding['file'] == 'sample.py' and re.search(
                            r'division by zero|divide by zero|divid\w* by (?:0|zero)|zerodivisionerror|10\s*/\s*0|zero divisor',
                            observation['issue'].lower()):
                            ai_expected = True
                    else:
                        raise ValueError('Unexpected finding provenance.')
            structural = result['exit'] == 1 and static_pattern
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError, RecursionError):
        structural = False
    return {'exit': result['exit'], 'seconds': result['seconds'],
            'structural_success': bool(structural), 'repository_unchanged': before == snapshot(repo),
            'suggestions_count': suggestions_count, 'findings_count': findings_count,
            'static_expected_pattern': static_pattern, 'ai_expected_issue_heuristic': ai_expected,
            # Persist only fixed known statuses; never arbitrary subprocess text.
            'components_complete': bool(structural and component_status is not None),
            'failure': None if structural else 'Enhanced CLI failed, incomplete, or unexpected output.'}


def run_acceptance(args):
    evidence = {'utc': datetime.now(timezone.utc).isoformat(), 'os': platform.platform(),
                'python': platform.python_version(), 'git': None, 'model': args.model,
                'live_requested': args.live, 'enhanced_requested': getattr(args, 'enhanced', False),
                'owner_confirmed_local_only': args.confirm_local_only,
                'status': 'FAIL', 'live': {}, 'limitations': [
                    'Server process local-only configuration requires owner verification; client environment is not proof.',
                    'Structural validation is not semantic accuracy; expected issue detection is a limited keyword heuristic.',
                    'No raw prompts, model responses or subprocess diagnostics are persisted.']}
    try:
        if sys.version_info < (3, 8):
            raise RuntimeError('Python 3.8 or newer is required by the source package.')
        evidence['source'] = source_identity()
        git = execute(['git', '--version'])
        evidence['git'] = safe_version(git['stdout'].strip(), r'git version [0-9A-Za-z.+_-]{1,100}')
        imported = execute([sys.executable, '-c', 'import localgitbuddy.cli'])
        evidence['import_exit'] = imported['exit']
        if git['exit'] != 0 or evidence['git'] is None or imported['exit'] != 0:
            raise RuntimeError('Git availability or source import preflight failed.')
        if args.live and not args.confirm_local_only:
            raise RuntimeError('Live inference requires explicit confirmation of the running server local-only configuration.')
        evidence['regression'] = summarize_regression(execute(
            [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'], timeout=1200))
        evidence['compilation_exit'] = execute([sys.executable, '-m', 'compileall', '-q',
                                               'localgitbuddy', 'tests', 'scripts', 'setup.py'])['exit']
        if not evidence['regression']['passed'] or evidence['compilation_exit'] != 0:
            raise RuntimeError('Regression tests or compilation did not fully pass.')
        if not args.live:
            evidence['status'] = 'OFFLINE_PASS_LIVE_PENDING'
            return evidence
        evidence['metadata'] = preflight(args.model)
        with tempfile.TemporaryDirectory(prefix='lgb-native-fixtures-') as temp:
            for command in ('commit', 'review'):
                repo = create_repo(Path(temp)/command)
                content = (b'def ratio():\n    return 10 / 5\n' if command == 'commit' else
                           b'def ratio():\n    return 10 / 0\n')
                (repo/'sample.py').write_bytes(content)
                fixture_git(repo, 'add', '--', 'sample.py')
                evidence['live'][command] = live_workflow(repo, command, args.model)
            if getattr(args, 'enhanced', False):
                for workflow in ('structured_commit', 'static_review', 'hybrid_review'):
                    repo = create_repo(Path(temp)/workflow)
                    content = (b'def ratio():\n    return 10 / 5\n' if workflow == 'structured_commit' else
                               b'def ratio():\n    return 10 / 0\n')
                    (repo/'sample.py').write_bytes(content)
                    fixture_git(repo, 'add', '--', 'sample.py')
                    evidence['live'][workflow] = enhanced_workflow(repo, workflow, args.model)
        structural = all(v['structural_success'] and v['repository_unchanged'] for v in evidence['live'].values())
        if structural:
            expected = evidence['live']['review']['expected_issue_reported_heuristic']
            if getattr(args, 'enhanced', False):
                expected = expected and evidence['live']['hybrid_review']['ai_expected_issue_heuristic']
            evidence['status'] = ('PASS_STRUCTURAL_EXPECTED_ISSUE_HEURISTIC_MATCH' if expected else
                                  'STRUCTURAL_PASS_EXPECTED_ISSUE_NOT_CONFIRMED')
        return evidence
    except RuntimeError as exc:
        # Only fixed errors raised by this script are expected here; avoid arbitrary text.
        allowed = ('Python 3.8 or newer is required by the source package.', 'Git availability or source import preflight failed.',
                   'Live inference requires explicit confirmation of the running server local-only configuration.',
                   'Regression tests or compilation did not fully pass.',
                   'Local Ollama metadata returned an HTTP error.', 'Local Ollama metadata is incomplete or oversized.',
                   'Local Ollama metadata unavailable or invalid.', 'Local Ollama model metadata is invalid.',
                   'Requested model is not present in local Ollama metadata; no download attempted.',
                   'Requested model appears to require cloud inference; refused.', 'Synthetic Git fixture preparation failed.')
        evidence['failure'] = str(exc) if str(exc) in allowed else 'Acceptance operational failure.'
    except Exception:
        evidence['failure'] = 'Acceptance operational failure.'
    except KeyboardInterrupt:
        evidence['status'] = 'INTERRUPTED'
    return evidence


def main(argv=None):
    # Import frozen model-name validator without installing the package.
    sys.path.insert(0, str(ROOT))
    from localgitbuddy.cli import _model_name, _ArgumentParser, _emit
    parser = _ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--live', action='store_true', help='Explicitly authorize local generation (2 requests; 4 with --enhanced).')
    parser.add_argument('--enhanced', action='store_true', help='Include structured commit, static and hybrid review in live acceptance.')
    parser.add_argument('--confirm-local-only', action='store_true', help='Attest that running Ollama server has cloud disabled.')
    parser.add_argument('--model', default=DEFAULT_MODEL, type=_model_name)
    parser.add_argument('--output-dir', type=Path, help='Evidence parent directory; default is the OS temporary directory.')
    args = parser.parse_args(argv)
    try:
        parent = (args.output_dir or Path(tempfile.gettempdir())).resolve()
        for location in (ROOT, parent):
            if any((p / '.git').exists() for p in (location, *location.parents)):
                _emit('Use an extracted source directory and an evidence directory outside Git working trees.', sys.stderr)
                return 3
        parent.mkdir(parents=True, exist_ok=True)
        out = Path(tempfile.mkdtemp(prefix='lgb-acceptance-', dir=parent)) / 'evidence.json'
        evidence = run_acceptance(args)
        out.write_text(json.dumps(evidence, indent=2, ensure_ascii=True) + '\n', encoding='utf-8')
        _emit('Acceptance status: ' + evidence['status'])
        _emit('Evidence: ' + str(out))
        return 0 if evidence['status'] in ('OFFLINE_PASS_LIVE_PENDING', 'PASS_STRUCTURAL_EXPECTED_ISSUE_HEURISTIC_MATCH') else (130 if evidence['status'] == 'INTERRUPTED' else 3)
    except (OSError, UnicodeError):
        print('Acceptance evidence could not be written or displayed.', file=sys.stderr)
        return 3


if __name__ == '__main__':
    sys.exit(main())
