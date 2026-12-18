"""Consolidated release gate: source integrity, offline build/evaluation, native acceptance."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from scripts import verify_local_inference as native, evaluate, check_package
from localgitbuddy.cli import _model_name, _emit

MANIFEST='audit/LGB-M04-M05/SOURCE_MANIFEST.json'


def verify_manifest(root=ROOT):
    path=root/MANIFEST
    raw=path.read_bytes()
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError('Duplicate manifest member.')
            result[key]=value
        return result
    data=json.loads(raw,object_pairs_hook=unique)
    if data['baseline_sha256']!=native.BASELINE_SHA256 or data['version']!=check_package.VERSION:
        raise ValueError('Manifest identity mismatch.')
    files=data['files']
    if not isinstance(files,dict) or not files:
        raise ValueError('Manifest has no members.')
    # Require all source, test and tooling files in addition to manifest entries.
    required={p.relative_to(root).as_posix() for pattern in ('localgitbuddy/*.py','tests/*.py','scripts/*.py','evaluation/*')
              for p in root.glob(pattern) if p.is_file()}
    required.update(('README.md','pyproject.toml','setup.py','MANIFEST.in','.github/workflows/ci.yml'))
    mismatches=0
    for name,digest in files.items():
        p=PurePosixPath(name)
        if (not name or p.is_absolute() or '\\' in name or ':' in name or '..' in p.parts or p.as_posix()!=name or
            name==MANIFEST or not isinstance(digest,str) or not re.fullmatch(r'[0-9a-f]{64}',digest)):
            raise ValueError('Invalid manifest member.')
        target=root/name
        if not target.resolve().is_relative_to(root.resolve()) or not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest()!=digest:
            mismatches+=1
    missing=len(required-set(files))
    return {'passed':not mismatches and not missing,'listed':len(files),'matched':len(files)-mismatches,
            'unlisted_required':missing,'manifest_sha256':hashlib.sha256(raw).hexdigest(),
            'baseline_sha256':data['baseline_sha256'],'version':data['version']}


def run(args):
    evidence={'utc':datetime.now(timezone.utc).isoformat(),'status':'FAIL','model':args.model,
              'live_requested':args.live,'semantic_status':'UNVERIFIED_NOT_RUN','generation_limit':4 if args.live else 0}
    if args.live and not args.confirm_local_only:
        evidence['failure']='Live inference requires explicit confirmation of running server local-only configuration.'
        return evidence
    try:
        if sys.version_info<(3,13):
            raise RuntimeError('Python 3.13 or newer required by release metadata.')
        evidence['source']=verify_manifest()
        if not evidence['source']['passed']:
            raise RuntimeError('Candidate source identity mismatch.')
        evidence['evaluation']=evaluate.run_offline()
        evidence['packaging']=check_package.run_package()
        if not evidence['evaluation']['passed'] or not evidence['packaging']['passed']:
            raise RuntimeError('Offline evaluation or packaging gate failed.')
        # Existing verified runner owns regression/compile and live guard; only
        # enter its live path after the extra release gates pass.
        evidence['native']=native.run_acceptance(SimpleNamespace(live=args.live,confirm_local_only=args.confirm_local_only,
                                                                 enhanced=True,model=args.model))
        status=evidence['native']['status']
        if not args.live and status=='OFFLINE_PASS_LIVE_PENDING':
            evidence['status']=status
        elif args.live and status in ('PASS_STRUCTURAL_EXPECTED_ISSUE_HEURISTIC_MATCH','STRUCTURAL_PASS_EXPECTED_ISSUE_NOT_CONFIRMED'):
            evidence['status']='LIVE_STRUCTURAL_PASS_SEMANTIC_REVIEW_PENDING'
            evidence['semantic_status']='UNVERIFIED_HUMAN_REVIEW_REQUIRED'
        elif status=='INTERRUPTED':evidence['status']='INTERRUPTED'
        else:evidence['failure']='Native acceptance did not fully pass.'
    except KeyboardInterrupt:evidence['status']='INTERRUPTED'
    except (ValueError,KeyError,OSError,TypeError,RuntimeError):
        evidence['failure']='Release acceptance prerequisite, source identity, or offline check failed.'
    return evidence


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument('--live',action='store_true');p.add_argument('--confirm-local-only',action='store_true')
    p.add_argument('--model',default=native.DEFAULT_MODEL,type=_model_name)
    p.add_argument('--output-dir',type=Path,help='Evidence parent outside Git working trees; default OS temporary directory.')
    args=p.parse_args(argv)
    try:
        parent=(args.output_dir or Path(tempfile.gettempdir())).resolve()
        if any((p/'.git').exists() for loc in (ROOT,parent) for p in (loc,*loc.parents)) or parent.is_relative_to(ROOT):
            _emit('Use an extracted source directory and evidence directory outside Git working trees and the candidate.',sys.stderr);return 3
        parent.mkdir(parents=True,exist_ok=True)
        out=Path(tempfile.mkdtemp(prefix='lgb-final-',dir=parent))/'evidence.json'
        result=run(args)
        out.write_text(json.dumps(result,indent=2,ensure_ascii=True)+'\n',encoding='utf-8')
        _emit('Acceptance status: '+result['status']);_emit('Evidence: '+str(out))
        return 0 if result['status'] in ('OFFLINE_PASS_LIVE_PENDING','LIVE_STRUCTURAL_PASS_SEMANTIC_REVIEW_PENDING') else 130 if result['status']=='INTERRUPTED' else 3
    except OSError:
        _emit('Could not write acceptance evidence.',sys.stderr);return 3

if __name__=='__main__':sys.exit(main())
