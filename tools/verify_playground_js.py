"""Developer-only Node checks: no npm, no inference, no source execution."""
import json, subprocess, sys, shlex
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'engine'))
from localgitbuddy.cli import _build_parser
SCRIPT=r'''
require(process.argv[1]);const assert=require('node:assert/strict'), p=STUDIO_PLAYGROUND;
let checks=0;const check=(fn)=>{fn();checks++};const rules=(s,l)=>p.scan(s,l).findings.map(x=>[x.rule,x.line_start]);
check(()=>assert.deepEqual(rules('x=10/0\n# eval(text)\n','python'),[['python.literal-zero-divisor',1]]));
check(()=>assert.deepEqual(rules('try:\n    f()\nexcept:\n    pass\n','python'),[['python.bare-except',3]]));
check(()=>assert.deepEqual(rules('def f(x=[]):\n    return x\n','python'),[['python.mutable-default',1]]));
check(()=>assert.deepEqual(rules('eval(text)\nobj.eval(text)\n','python'),[['python.dynamic-execution',1]]));
check(()=>assert.deepEqual(rules('s="""\neval(text)\n1/0\n"""\n','python'),[]));
check(()=>assert.deepEqual(rules('x=1/0x10\ny=1/0.5\n','python'),[]));
check(()=>assert.deepEqual(rules('// gets(x)\nstrcpy(a,b);\n','cpp'),[['cpp.buffer-operation.strcpy',2]]));
check(()=>assert.deepEqual(rules('auto s=R"x(gets(x))x";\n/* 1/0 */\n','cpp'),[]));
check(()=>assert.deepEqual(rules('int x=10/0u;\n','cpp'),[['cpp.literal-zero-divisor',1]]));
check(()=>assert.deepEqual(rules('def f():\n    return 1\n    print(2)\n','python'),[])); // documented unsupported rule
check(()=>assert.equal(p.scan('def :','python').status,'limited')); // no syntax-valid claim
check(()=>assert.equal(p.scan(' \n','python').status,'empty'));
check(()=>assert.throws(()=>p.scan('é'.repeat(16385),'python')));
check(()=>assert.throws(()=>p.scan('x\0','python')));
check(()=>assert.throws(()=>p.scan('x\ry','python')));
check(()=>assert.throws(()=>p.scan('x','javascript')));
check(()=>assert.equal(globalThis.SNIPPET_EXECUTED,undefined));
check(()=>{p.scan('exec("globalThis.SNIPPET_EXECUTED=true")','python');assert.equal(globalThis.SNIPPET_EXECUTED,undefined)});
for(const value of ['a & echo bad','a;test','$(test)','x\ny','--x','\u2800','a|b'])check(()=>assert.throws(()=>p.command('ai','json',value)));
const commands=[];for(const action of ['summary','static','ai','hybrid','commit'])for(const format of ['text','json'])commands.push({action,format,command:p.command(action,format,'namespace/model:tag')});
console.log(JSON.stringify({checks,commands}));
'''
def main():
    result=subprocess.run(['node','-e',SCRIPT,str(ROOT/'studio/frontend/playground.js')],check=True,capture_output=True,text=True)
    evidence=json.loads(result.stdout)
    for row in evidence['commands']:
        args=_build_parser().parse_args(shlex.split(row['command'])[1:]);action=row['action'];assert args.output_format==row['format'];assert args.command==('commit' if action=='commit' else 'summary' if action=='summary' else 'review')
        if action in ('static','ai','hybrid'):assert args.mode==action
        if action=='commit':assert args.structured
        if action in ('ai','hybrid','commit'):assert args.sub_model=='namespace/model:tag'
    evidence['engine_parser_checks']=len(evidence['commands']);print(json.dumps(evidence,indent=2))
if __name__=='__main__':main()
