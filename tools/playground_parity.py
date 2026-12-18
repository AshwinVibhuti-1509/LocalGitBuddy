"""Compare original synthetic snippets on frozen Python engine vs JS subset."""
import json, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from studio.backend import analyze_snippet
CASES=[('python','x = 10 / 0\n'),('python','try:\n    x = int(s)\nexcept:\n    x = 0\n'),('python','def f(x=[]):\n    return x\n'),('python','eval(text)\n'),('python','# eval(s)\ns="10 / 0"\n'),('python','def f():\n    return 1\n    print(2)\n'),('python','x = 10 / (0)\n'),('python','x = (10 /\n    0)\n'),('python','x = 10 / 2\n'),('cpp','strcpy(a,b);\n'),('cpp','// strcpy(a,b);\nconst char* s="1 / 0";\n'),('cpp','int x=10/0;\n'),('cpp','auto s=R"abc(gets(x))abc";\n'),('cpp','memcpy(a,b,n);\n'),('python','def :\n')]
def main():
    js="require(process.argv[1]);let d='';process.stdin.on('data',x=>d+=x);process.stdin.on('end',()=>console.log(JSON.stringify(JSON.parse(d).map(([l,s])=>STUDIO_PLAYGROUND.scan(s,l)))));"
    out=subprocess.run(['node','-e',js,str(ROOT/'studio/frontend/playground.js')],input=json.dumps(CASES),text=True,capture_output=True,check=True)
    results=[]
    for (language,source),web in zip(CASES,json.loads(out.stdout),strict=True):
        local=analyze_snippet(language,source)
        keys=lambda r:sorted((x['rule'],x['line_start']) for x in r['findings'])
        results.append({'language':language,'source':source,'engine_status':local['status'],'browser_status':web['status'],'engine':keys(local),'browser':keys(web),'same_findings':keys(local)==keys(web)})
    print(json.dumps({'fixtures':len(results),'matching_findings':sum(x['same_findings'] for x in results),'results':results},indent=2))
if __name__=='__main__':main()
