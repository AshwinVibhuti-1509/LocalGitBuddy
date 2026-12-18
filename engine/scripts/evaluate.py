"""Reproducible synthetic evaluation; default execution never reaches Ollama."""
import argparse
from collections import Counter
from contextlib import contextmanager
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import verify_local_inference as native
from localgitbuddy import analysis, git_client, intelligence, ollama_client, staged
from localgitbuddy.cli import _model_name


def load(name):
    return json.loads((ROOT/'evaluation'/name).read_text(encoding='utf-8'))


def elapsed(start):
    return round(time.perf_counter() - start, 6)


def stage(repo, path, content):
    target = repo/path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
    native.fixture_git(repo, 'add', '--', ':(literal)'+path)


def counts(expected, actual):
    expected, actual = Counter(expected), Counter(actual)
    return dict(tp=sum((expected & actual).values()), fp=sum((actual-expected).values()), fn=sum((expected-actual).values()))


def metrics(rows):
    totals = {key:sum(row[key] for row in rows) for key in ('tp','fp','fn')}
    tp, fp, fn = (totals[key] for key in ('tp','fp','fn'))
    return dict(totals, precision=tp/(tp+fp) if tp+fp else None,
                recall=tp/(tp+fn) if tp+fn else None,
                f1=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None)


def deterministic_case(case, repo):
    path = case['path']
    if case['before'] is not None:
        stage(repo, path, case['before'])
        native.fixture_git(repo, 'commit', '--quiet', '-m', 'Synthetic baseline extension')
    stage(repo, path, bytes.fromhex(case['binary_hex']) if 'binary_hex' in case else case['after'])
    if case['unstaged'] is not None:
        (repo/path).write_bytes(case['unstaged'].encode('utf-8'))
    before = native.snapshot(repo)
    start = time.perf_counter()
    try:
        snap = staged.read_snapshot(cwd=repo)
        findings, coverage = analysis.analyze(snap)
        status = coverage['status']
        indicators = analysis.snapshot_indicators(snap)
        actual = [(f['rule'],f['line_start']) for f in findings]
    except git_client.GitClientError:
        status, indicators, actual = 'rejected', [], []
    duration = elapsed(start)
    row = counts(map(tuple,case['expected']),actual)
    unchanged = before == native.snapshot(repo)
    return dict(row, id=case['id'], status=status, expected_status=case['status'],
                indicators=indicators, expected_indicators=case['indicators'], seconds=duration,
                repository_unchanged=unchanged, actual_findings=[list(x) for x in actual],
                passed=(row['fp']==row['fn']==0 and status==case['status'] and
                        set(indicators)==set(case['indicators']) and unchanged))


@contextmanager
def synthetic_http(body, status=200):
    """Use real HTTP; redirect only constructor destination to ephemeral IPv4."""
    hits = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            hits.append(self.path)
            self.send_response(status)
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    with HTTPServer(('127.0.0.1',0),Handler) as srv:
        thread=threading.Thread(target=srv.serve_forever,kwargs={'poll_interval':0.01},daemon=True)
        thread.start()
        original=http.client.HTTPConnection
        def connect(host,port,*,timeout):
            if (host,port,timeout)!=('127.0.0.1',11434,120):
                raise AssertionError('Unexpected transport destination or timeout')
            return original(host,srv.server_port,timeout=timeout)
        try:
            with patch.object(ollama_client.http.client,'HTTPConnection',side_effect=connect):
                yield hits
        finally:
            srv.shutdown()
            thread.join(3)


def response_bytes(generated):
    return json.dumps({'response':generated,'done':True}).encode('utf-8')


def structural_case(case,snap):
    start=time.perf_counter()
    accepted=False
    error=None
    with synthetic_http(response_bytes(case['generated']),case['http_status']) as hits:
        try:
            if case['workflow']=='commit':
                intelligence.get_commit_suggestions_v2(snap)
            else:
                items=intelligence.run_structured_review_v2(snap)
                if any(i['source']!='ai' or i['verification_status']!='unverified' for i in items):
                    raise AssertionError('AI provenance violation')
            accepted=True
        except ollama_client.OllamaTransportError:
            error='transport'
        except ollama_client.OllamaGeneratedResponseError:
            error='schema'
    observed='accept' if accepted else 'reject'
    return {'id':case['id'],'expected':case['expected'],'observed':observed,
            'failure_kind':error,'requests':len(hits),'seconds':elapsed(start),
            'passed':observed==case['expected'] and len(hits)==1 and
                      (accepted or error==('transport' if case['transport'] else 'schema'))}


def performance(parent):
    rows=[]
    workloads=(('small-staged',1,1,'py'),('multiple-files',12,30,'py'),
               ('larger-source',1,3000,'py'),('static-python',1,200,'py'),('static-cpp',1,200,'cpp'))
    for name,nfiles,nlines,ext in workloads:
        repo=native.create_repo(parent/name)
        for i in range(nfiles):
            body=('x = 1 / 0\n' if ext=='py' else 'int x = 1 / 0;\n')*nlines
            stage(repo,f'fixture{i}.{ext}',body)
        before=native.snapshot(repo)
        samples=[]
        for _ in range(3):
            start=time.perf_counter(); snap=staged.read_snapshot(cwd=repo); retrieval=elapsed(start)
            start=time.perf_counter(); findings,coverage=analysis.analyze(snap); static=elapsed(start)
            samples.append({'snapshot_seconds':retrieval,'static_seconds':static})
        rows.append({'workload':name,'files':nfiles,'added_lines':nfiles*nlines,'patch_bytes':len(snap.patch.encode()),
                     'samples':samples,'finding_count':len(findings),'coverage':coverage['status'],
                     'passed':before==native.snapshot(repo) and coverage['status']=='complete' and len(findings)==nfiles*nlines})
    repo=native.create_repo(parent/'hybrid');stage(repo,'sample.py','def ratio():\n    return 10 / 0\n')
    before=native.snapshot(repo);snap=staged.read_snapshot(cwd=repo);samples=[]
    for _ in range(3):
        with synthetic_http(response_bytes('[]')) as hits:
            start=time.perf_counter(); report,code=intelligence.review(snap,'hybrid'); samples.append(elapsed(start))
        if code!=1 or report['status']!='complete' or len(hits)!=1:
            raise RuntimeError('Synthetic hybrid workload did not complete.')
    rows.append({'workload':'hybrid-synthetic','files':1,'added_lines':1,'samples_seconds':samples,
                 'passed':before==native.snapshot(repo),'note':'Includes real loopback request, not model inference.'})
    return rows


def run_offline():
    with tempfile.TemporaryDirectory(prefix='lgb-evaluation-') as temp, patch.dict(os.environ,native.isolated_env(),clear=True):
        parent=Path(temp)
        det=[deterministic_case(c,native.create_repo(parent/c['id'])) for c in load('deterministic.json')]
        repo=native.create_repo(parent/'structural');stage(repo,'sample.py','def ratio():\n    return 10 / 0\n')
        before=native.snapshot(repo);snap=staged.read_snapshot(cwd=repo)
        structural=[structural_case(c,snap) for c in load('ai_structural.json')]
        integrity=before==native.snapshot(repo)
        perf=performance(parent)
    # Accuracy denominator consists only of eligible completed pattern-analysis fixtures.
    eligible=[r for r in det if r['expected_status']=='complete']
    accepted=[r for r in structural if r['expected']=='accept']; rejected=[r for r in structural if r['expected']=='reject']
    return {'environment':{'os':platform.platform(),'python':platform.python_version(),'git':native.execute(['git','--version'])['stdout'].strip()},
            'deterministic':{'fixtures':det,'eligible_pattern_fixtures':len(eligible),'metrics':metrics(eligible),'passed':all(r['passed'] for r in det)},
            'ai_structural':{'fixtures':structural,'valid_accepted':sum(r['passed'] for r in accepted),'valid_total':len(accepted),
                             'invalid_rejected':sum(r['passed'] for r in rejected),'invalid_total':len(rejected),'repository_unchanged':integrity,
                             'passed':integrity and all(r['passed'] for r in structural)},
            'performance':perf,'semantic':{'status':'UNVERIFIED_NOT_RUN','rubric':'evaluation/SEMANTIC_RUBRIC.md'},
            'passed':all(r['passed'] for r in det+structural+perf) and integrity}


def run_live(model):
    # Optional independent evaluation; two generation requests at most.
    metadata=native.preflight(model)
    results={}
    with tempfile.TemporaryDirectory(prefix='lgb-model-eval-') as temp:
        for workflow in ('structured_commit','hybrid_review'):
            repo=native.create_repo(Path(temp)/workflow)
            stage(repo,'sample.py','def ratio():\n    return 10 / '+('5' if workflow=='structured_commit' else '0')+'\n')
            results[workflow]=native.enhanced_workflow(repo,workflow,model)
    return {'metadata':metadata,'workflows':results,'semantic_status':'UNVERIFIED_HUMAN_REVIEW_REQUIRED','generation_limit':2,
            'passed_structurally':all(r['structural_success'] and r['repository_unchanged'] for r in results.values())}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,help='Write synthetic aggregate evidence to a new file.')
    p.add_argument('--live',action='store_true');p.add_argument('--confirm-local-only',action='store_true')
    p.add_argument('--model',type=_model_name,default=native.DEFAULT_MODEL)
    args=p.parse_args(argv)
    if args.live and not args.confirm_local_only:
        print('Live evaluation requires confirmation of running server local-only configuration.',file=sys.stderr);return 3
    try:
        report=run_offline()
        if args.live and report['passed']:
            report['live']=run_live(args.model)
            report['passed']=report['passed'] and report['live']['passed_structurally']
        text=json.dumps(report,indent=2,ensure_ascii=True)+'\n'
        if args.output:
            with args.output.open('x',encoding='utf-8') as f: f.write(text)
        else: print(text,end='')
        return 0 if report['passed'] else 3
    except (RuntimeError,OSError,ValueError):
        print('Evaluation could not complete; inspect the local prerequisites.',file=sys.stderr);return 3

if __name__=='__main__':
    sys.exit(main())
