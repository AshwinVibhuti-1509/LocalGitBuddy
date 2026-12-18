"""Generate public fixtures from synthetic temporary Git indexes, never personal source."""
import json, os, sys, tempfile, subprocess, statistics
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'engine'))
sys.path.insert(0,str(ROOT))
from studio.backend import view
from localgitbuddy import staged, intelligence, analysis

CASES=[
('python','Python correctness','A changed calculation and mutable default.', {'src/ratio.py':'def ratio():\n    return 10 / 2\n\ndef cache(items=None):\n    return items\n','README.md':'# Ratio lab\n'}, {'src/ratio.py':'def ratio():\n    return 10 / 0\n\ndef cache(items=[]):\n    return items\n','README.md':'# Ratio lab\n\nA synthetic calculation example.\n'}, 'fix','ratio','Correct ratio and cache behavior'),
('cpp','C++ buffer patterns','Recognizable lexical patterns, not compiler-level proof.', {'src/buffer.cpp':'#include <cstring>\nvoid copy(char* dst, const char* src) {\n    // Copy is not implemented yet.\n}\n'}, {'src/buffer.cpp':'#include <cstring>\nvoid copy(char* dst, const char* src) {\n    strcpy(dst, src);\n}\n'}, 'feat','buffer','Add buffer copy operation'),
('docs','Documentation update','Documentation-only changes; static analyzer not applicable.', {'README.md':'# Synthetic project\n'}, {'README.md':'# Synthetic project\n\n## Quick start\nRun the local application from its repository root.\n'}, 'docs',None,'Document the quick start'),
('safe','Safe source changes','No selected deterministic pattern found; not proof of correctness.', {'src/math.py':'def double(n):\n    return n + n\n'}, {'src/math.py':'def double(n):\n    return n * 2\n'}, 'refactor','math','Simplify doubling expression'),
('mixed','Mixed-severity changes','Multiple files, languages and independent pattern observations.', {'src/service.py':'def ratio():\n    return 12 / 3\n\ndef status():\n    return "ready"\n','src/buffer.cpp':'void copy(char* dst, const char* src) {\n    // pending\n}\n','docs/notes.md':'# Notes\n'}, {'src/service.py':'def ratio():\n    return 12 / 0\n\ndef status():\n    return "ready"\n    print("unreachable")\n','src/buffer.cpp':'void copy(char* dst, const char* src) {\n    strcpy(dst, src);\n}\n','docs/notes.md':'# Notes\n\nUpdate the service behavior.\n'}, 'feat','service','Update service and buffer implementation'),
('credential','Credential screening','Synthetic marker only. AI requests are withheld by the real privacy gate.', {'src/config.py':'def ratio():\n    return 1 / 1\n'}, {'src/config.py':'API_KEY = "SYNTHETIC_TEST_VALUE_123"\ndef ratio():\n    return 1 / 0\n'}, 'fix',None,'Update configuration'),
]

def git(repo,*args):
    env={k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_SYSTEM=os.devnull,GIT_ALLOW_PROTOCOL='',GIT_TERMINAL_PROMPT='0',GIT_OPTIONAL_LOCKS='0')
    subprocess.run(['git','-c','core.hooksPath='+str(repo/'.git'/'disabled-hooks'),*args],cwd=repo,env=env,check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)

def write(repo,files):
    for name,value in files.items():
        p=repo/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(value.encode())

def generate():
    results=[]
    with tempfile.TemporaryDirectory(prefix='lgb-demo-') as directory:
        for key,title,description,old,new,kind,scope,subject in CASES:
            repo=Path(directory)/key;repo.mkdir();git(repo,'init','-q','--template=','-b','main')
            git(repo,'config','user.name','Synthetic Fixture');git(repo,'config','user.email','fixture@example.invalid');git(repo,'config','core.autocrlf','false');git(repo,'config','commit.gpgsign','false')
            write(repo,old);git(repo,'add','--','.');git(repo,'commit','-qm','Synthetic baseline','--no-gpg-sign');write(repo,new);git(repo,'add','--','.')
            snap=staged.read_snapshot(cwd=repo); data=view(snap,'synthetic/'+key,'main'); static=data['report']; blocked=bool(data['summary']['secret_indicators'])
            static_findings, _=analysis.analyze(snap)
            ai_raw=[]
            if static_findings and not blocked:
                f=static_findings[0]; ai_raw=[{k:f[k] for k in ('file','line_start','line_end','severity','category','issue','evidence','suggestion')}]
                ai_raw[0]['evidence']='Illustrative model explanation: '+f['evidence']
            ai=intelligence.validate_review_findings(ai_raw,snap)
            reports={'static':static}
            for mode in ('ai','hybrid'):
                if blocked:
                    report,_=intelligence.review(snap,mode)
                else:
                    report={'schema_version':2,'mode':mode,'status':'complete','summary':data['summary'],'components':{'static':static['components']['static'] if mode=='hybrid' else {'status':'not_requested'},'ai':{'status':'complete','verification':'model_claims_unverified'}},'findings':intelligence.group_findings((static_findings if mode=='hybrid' else [])+ai),'warnings':list(static['warnings'] if mode=='hybrid' else [])}
                    if mode=='hybrid' and report['components']['static']['status']=='partial': report['status']='incomplete'
                reports[mode]=report
            suggestions=[] if blocked else intelligence.validate_commit_suggestions([{'type':kind,'scope':scope,'subject':subject,'body':None,'rationale':'Illustrative suggestion based on this synthetic staged change.','suitability':'high'},{'type':'chore' if kind!='chore' else 'refactor','scope':None,'subject':'Update staged project files','body':None,'rationale':'Alternative broad description for demonstration.','suitability':'low'}])
            results.append({'id':key,'title':title,'description':description,'snapshot':data,'reports':reports,'suggestions':suggestions})
    ev=json.loads((ROOT/'engine/audit/LGB-M04-M05/EVALUATION_RESULTS.json').read_text())
    d=ev['deterministic']; a=ev['ai_structural']
    evidence={'regression':[47,66,119,128,169,188,218,230,276,285], 'milestones':['M01A.1','Transport R1','M01A.2','Responses R1','M01B','Git R1','M01C','Acceptance R1','M02–03','RC1'], 'deterministic':{'passed':sum(x['passed'] for x in d['fixtures']),'total':len(d['fixtures']),'tp':sum(x.get('tp',0) for x in d['fixtures']),'fp':sum(x.get('fp',0) for x in d['fixtures']),'fn':sum(x.get('fn',0) for x in d['fixtures'])}, 'structural':{'valid':sum(x['passed'] for x in a['fixtures'] if x['expected']=='accept'),'valid_total':sum(x['expected']=='accept' for x in a['fixtures']),'invalid':sum(x['passed'] for x in a['fixtures'] if x['expected']=='reject'),'invalid_total':sum(x['expected']=='reject' for x in a['fixtures'])},  'performance':[]}
    for x in ev['performance']:
        if 'samples' in x:
            sm=x['samples']; snapshot_ms=round(statistics.median(s['snapshot_seconds'] for s in sm)*1000,2); analysis_ms=round(statistics.median(s['static_seconds'] for s in sm)*1000,2)
        else:
            snapshot_ms=None; analysis_ms=round(statistics.median(x['samples_seconds'])*1000,2)
        evidence['performance'].append({'name':x['workload'],'files':x['files'],'lines':x['added_lines'],'snapshot_ms':snapshot_ms,'analysis_ms':analysis_ms})
    (ROOT/'studio/frontend/demo-data.js').write_text('window.DEMO_CASES = '+json.dumps(results,ensure_ascii=True,allow_nan=False)+';\n',encoding='utf-8')
    (ROOT/'studio/frontend/evidence.js').write_text('window.ENGINE_EVIDENCE = '+json.dumps(evidence,ensure_ascii=True,allow_nan=False)+';\n',encoding='utf-8')
    print(f'Generated {len(results)} real synthetic staged snapshots and historical evidence.')

if __name__=='__main__': generate()
