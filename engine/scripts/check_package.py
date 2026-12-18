"""Offline PEP 517 build, artifact inspection and isolated installed CLI checks."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from email.parser import BytesParser

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import verify_local_inference as native

VERSION='1.0.0rc1'
SDIST="from setuptools.build_meta import build_sdist; import sys; print(build_sdist(sys.argv[1]))"
REBUILD="from setuptools.build_meta import build_wheel; import sys; print(build_wheel(sys.argv[1]))"


def check_wheel(path):
    with zipfile.ZipFile(path) as wheel:
        if wheel.testzip() is not None:
            raise RuntimeError('Wheel CRC verification failed.')
        names=wheel.namelist()
        if len(names)!=len(set(names)) or not names:
            raise RuntimeError('Invalid wheel member list.')
        metadata=[n for n in names if n.endswith('.dist-info/METADATA')]
        entries=[n for n in names if n.endswith('.dist-info/entry_points.txt')]
        if len(metadata)!=1 or len(entries)!=1:
            raise RuntimeError('Required wheel metadata is missing.')
        meta=BytesParser().parsebytes(wheel.read(metadata[0]))
        if meta['Name'].lower()!='localgitbuddy' or meta['Version']!=VERSION or meta.get_all('Requires-Dist'):
            raise RuntimeError('Unexpected package identity or runtime dependencies.')
        if meta['Requires-Python']!='>=3.13' or 'gitbuddy = localgitbuddy.cli:main' not in wheel.read(entries[0]).decode():
            raise RuntimeError('Unexpected Python requirement or entry point.')
        allowed={p.name for p in (ROOT/'localgitbuddy').glob('*.py')}
        actual={n.removeprefix('localgitbuddy/') for n in names if n.startswith('localgitbuddy/')}
        if allowed!=actual or any(not n.startswith(('localgitbuddy/','localgitbuddy-'+VERSION+'.dist-info/')) for n in names):
            raise RuntimeError('Wheel contains unexpected package files.')
        if any(wheel.read('localgitbuddy/'+name)!=(ROOT/'localgitbuddy'/name).read_bytes() for name in allowed):
            raise RuntimeError('Wheel source bytes differ from candidate.')
        return {'members':names,'version':meta['Version'],'requires_python':meta['Requires-Python'],'runtime_dependencies':[]}


def check_sdist(path):
    with tarfile.open(path,'r:gz') as archive:
        members=archive.getmembers()
        prefix='localgitbuddy-'+VERSION+'/'
        names=[m.name for m in members if m.isfile()]
        if any(not (m.isdir() or m.isfile()) for m in members) or len(names)!=len(set(names)):
            raise RuntimeError('Unexpected source distribution member types.')
        if any(not n.startswith(prefix) or '..' in n.split('/') for n in names):
            raise RuntimeError('Unexpected source distribution paths.')
        if any(n.removeprefix(prefix).split('/')[0] not in {'README.md','pyproject.toml','setup.py','MANIFEST.in','setup.cfg','PKG-INFO','localgitbuddy','localgitbuddy.egg-info'} for n in names):
            raise RuntimeError('Unexpected files in source distribution.')
        return names


def run_package(output=None):
    report={'passed':False,'steps':[],'artifacts':{},'blocker':None}
    env=native.isolated_env()
    for key in ('PYTHONPATH','PYTHONHOME','VIRTUAL_ENV','PIP_INDEX_URL','PIP_EXTRA_INDEX_URL','PIP_FIND_LINKS'):
        env.pop(key,None)
    env.update(PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1',PIP_CONFIG_FILE=os.devnull,PYTHONNOUSERSITE='1')
    def run(label,args,cwd,expected=0,timeout=120):
        start=time.perf_counter()
        try:
            p=subprocess.run(args,cwd=cwd,env=env,shell=False,stdin=subprocess.DEVNULL,
                             capture_output=True,timeout=timeout)
            code=p.returncode
        except (OSError,subprocess.TimeoutExpired):
            report['steps'].append({'step':label,'exit':None,'seconds':round(time.perf_counter()-start,3)})
            raise RuntimeError(label+' unavailable or timed out.') from None
        report['steps'].append({'step':label,'exit':code,'expected_exit':expected,'seconds':round(time.perf_counter()-start,3)})
        if code!=expected:
            raise RuntimeError(label+' failed (exit '+str(code)+').')
        return p.stdout.decode('utf-8','strict')
    try:
        report['setuptools']=importlib.metadata.version('setuptools')
        # Build backend must be available locally; never fetch dependencies.
        with tempfile.TemporaryDirectory(prefix='lgb-package-') as temp:
            root=Path(temp); src=root/'source';src.mkdir(); dist=root/'dist';dist.mkdir()
            shutil.copytree(ROOT,src,dirs_exist_ok=True,ignore=shutil.ignore_patterns(
                '__pycache__','*.pyc','.git','.venv','build','dist','*.egg-info','release_artifacts'))
            run('build wheel',[sys.executable,'-c',REBUILD,str(dist)],src)
            run('build sdist',[sys.executable,'-c',SDIST,str(dist)],src)
            wheels=list(dist.glob('*.whl')); sdists=list(dist.glob('*.tar.gz'))
            if len(wheels)!=1 or len(sdists)!=1:
                raise RuntimeError('Build did not yield exactly one wheel and sdist.')
            wheel,sdist=wheels[0],sdists[0]
            report['wheel']=check_wheel(wheel);report['sdist_members']=check_sdist(sdist)
            unpack=root/'sdist';unpack.mkdir()
            with tarfile.open(sdist,'r:gz') as a:
                a.extractall(unpack,filter='data')
            rebuilt=root/'rebuilt';rebuilt.mkdir()
            run('rebuild wheel from sdist',[sys.executable,'-c',REBUILD,str(rebuilt)],unpack/('localgitbuddy-'+VERSION))
            second=list(rebuilt.glob('*.whl'))
            if len(second)!=1:
                raise RuntimeError('Source distribution did not rebuild exactly one wheel.')
            check_wheel(second[0])
            with zipfile.ZipFile(wheel) as one, zipfile.ZipFile(second[0]) as two:
                report['sdist_wheel_code_identical']=all(one.read(n)==two.read(n) for n in one.namelist() if n.startswith('localgitbuddy/'))
            if not report['sdist_wheel_code_identical']:
                raise RuntimeError('Rebuilt wheel code differs.')
            venv=root/'venv'
            run('create isolated virtual environment',[sys.executable,'-m','venv',str(venv)],root)
            bindir=venv/('Scripts' if os.name=='nt' else 'bin')
            py=bindir/('python.exe' if os.name=='nt' else 'python')
            cli=bindir/('gitbuddy.exe' if os.name=='nt' else 'gitbuddy')
            run('install local wheel',[str(py),'-m','pip','--isolated','--disable-pip-version-check','install','--no-index','--no-deps',str(wheel)],root)
            installed=json.loads(run('installed identity',[str(py),'-c',
                'import importlib.metadata as m,localgitbuddy as p,json;print(json.dumps([m.version("localgitbuddy"),p.__file__,m.requires("localgitbuddy")]))'],root))
            if installed[0]!=VERSION or not Path(installed[1]).resolve().is_relative_to(venv.resolve()) or installed[2]:
                raise RuntimeError('Installed package identity incorrect.')
            for command in ([],['commit'],['review'],['summary']):
                if 'usage:' not in run('installed help '+(' '.join(command) or 'root'),[str(cli),*command,'--help'],root).lower():
                    raise RuntimeError('Installed help is invalid.')
            repo=native.create_repo(root/'repo'); before=native.snapshot(repo)
            if 'No staged changes' not in run('installed offline no-op',[str(cli),'commit'],repo):
                raise RuntimeError('Installed no-op output is invalid.')
            if before!=native.snapshot(repo):raise RuntimeError('Installed no-op modified fixture.')
            (repo/'sample.py').write_bytes(b'def ratio():\n    return 10 / 0\n');native.fixture_git(repo,'add','--','sample.py')
            before=native.snapshot(repo)
            static=json.loads(run('installed static review',[str(cli),'review','--mode','static','--format','json'],repo,expected=1))
            summary=json.loads(run('installed summary',[str(cli),'summary','--format','json'],repo))
            if static['status']!='complete' or not any(o['rule']=='python.literal-zero-divisor' for f in static['findings'] for o in f['observations']) or summary['summary']['file_count']!=1:
                raise RuntimeError('Installed static or summary contract invalid.')
            report['repository_unchanged']=before==native.snapshot(repo)
            if not report['repository_unchanged']:raise RuntimeError('Installed CLI modified fixture.')
            for artifact in (wheel,sdist):
                report['artifacts'][artifact.name]={'sha256':hashlib.sha256(artifact.read_bytes()).hexdigest(),'bytes':artifact.stat().st_size}
            if output is not None:
                output.mkdir(parents=True,exist_ok=True)
                for artifact in (wheel,sdist):
                    target=output/artifact.name
                    with target.open('xb') as f: f.write(artifact.read_bytes())
            report['passed']=True
    except importlib.metadata.PackageNotFoundError:
        report['blocker']='Offline setuptools build backend is not installed.'
    except (RuntimeError,OSError,ValueError,subprocess.SubprocessError,zipfile.BadZipFile,tarfile.TarError) as exc:
        # No arbitrary subprocess output; fixed messages for expected failures.
        report['blocker']=str(exc) if isinstance(exc,RuntimeError) else 'Artifact inspection, local build or evidence write failed.'
    return report


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts',type=Path,help='Optional directory for the two newly built artifacts.')
    parser.add_argument('--output',type=Path,help='Write evidence to a new file.')
    args=parser.parse_args(argv);report=run_package(args.artifacts)
    text=json.dumps(report,indent=2)+'\n'
    if args.output:
        with args.output.open('x',encoding='utf-8') as f:f.write(text)
    else:print(text,end='')
    return 0 if report['passed'] else 3

if __name__=='__main__':sys.exit(main())
