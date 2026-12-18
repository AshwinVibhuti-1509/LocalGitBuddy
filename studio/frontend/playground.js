'use strict';
// Deliberately limited lexical scanner. No evaluation, interpreter, network or storage.
(() => {
const rules={
 'python.literal-zero-divisor':['high','Literal zero divisor','Use a nonzero divisor or guard the zero case.','def ratio():\n    return 10 / 0','def ratio(divisor):\n    if divisor == 0:\n        raise ValueError("zero divisor")\n    return 10 / divisor'],
 'python.bare-except':['medium','Bare exception handler','Catch specific exceptions appropriate to the operation.','try:\n    value = int(text)\nexcept:\n    value = 0','try:\n    value = int(text)\nexcept ValueError:\n    value = 0'],
 'python.dynamic-execution':['medium','Potential dynamic code execution','Use a dedicated parser rather than evaluating data.','value = eval(text)','import json\nvalue = json.loads(text)'],
 'python.mutable-default':['medium','Mutable default argument','Use a sentinel and allocate per call.','def collect(item, values=[]):\n    values.append(item)\n    return values','def collect(item, values=None):\n    if values is None:\n        values = []\n    values.append(item)\n    return values'],
 'python.after-return':['low','Statement after unconditional return','Remove or move unreachable statements.','def value():\n    return 1\n    print("unreachable")','def value():\n    return 1'],
 'cpp.literal-zero-divisor':['high','Potential literal zero divisor','Check the divisor before division.','int ratio() { return 10 / 0; }','int ratio(int d) {\n    if (d == 0) throw std::invalid_argument("zero");\n    return 10 / d;\n}']
};
for(const name of ['gets','strcpy','strcat','sprintf','vsprintf','memcpy']) rules['cpp.buffer-operation.'+name]=[name==='memcpy'?'low':'medium','Potential unsafe buffer operation: '+name,'Check bounds and use a size-aware interface.'];
rules['cpp.buffer-operation.gets'].push('char buffer[32];\ngets(buffer);','std::string buffer;\nstd::getline(std::cin, buffer);');
rules['cpp.buffer-operation.strcpy'].push('char buffer[8];\nstrcpy(buffer, input);','std::string buffer(input);');
const examples={python:[['Correctness patterns','def ratio():\n    return 10 / 0\n\ntry:\n    value = int(text)\nexcept:\n    value = 0\n'],['Mutable defaults','def collect(item, values=[]):\n    values.append(item)\n    return values\n'],['Safe code','def ratio(a, b):\n    if b == 0:\n        raise ValueError("zero divisor")\n    return a / b\n']],cpp:[['Buffer operations','void copy(const char* input) {\n    char buffer[8];\n    strcpy(buffer, input);\n}\n'],['Literal divisor','int ratio() {\n    return 10 / 0;\n}\n'],['Safe code','// strcpy(buffer, input);\nconst char* message = "10 / 0";\nint ratio() { return 10 / 2; }\n']]};
function mask(text,lang){let out='',i=0,lineStart=true;const blank=s=>s.replace(/[^\n]/g,' ');function lineEnd(start){let end=text.indexOf('\n',start);while(lang==='cpp'&&end>=0&&text.slice(start,end).replace(/\r$/,'').endsWith('\\')){start=end+1;end=text.indexOf('\n',start);}return end<0?text.length:end;}
while(i<text.length){const c=text[i];let end=-1;
if(lang==='python'&&c==='#'||lang==='cpp'&&(text.startsWith('//',i)||lineStart&&c==='#'))end=lineEnd(i);
else if(lang==='cpp'&&text.startsWith('/*',i)){const j=text.indexOf('*/',i+2);end=j<0?text.length:j+2;}
else if(lang==='cpp'&&/[uULR]/.test(c)){const m=/^(?:u8|u|U|L)?R"([^\s()\\]{0,16})\(/.exec(text.slice(i,i+24));if(m){const stop=')'+m[1]+'"';const j=text.indexOf(stop,i+m[0].length);end=j<0?text.length:j+stop.length;}}
if(end<0&&(c==='"'||c==="'")&&!(lang==='cpp'&&c==="'"&&/\d/.test(text[i-1]||'')&&/[a-z0-9]/i.test(text[i+1]||''))){const quote=lang==='python'&&text.startsWith(c.repeat(3),i)?c.repeat(3):c;let j=i+quote.length;while(j<text.length){if(text[j]==='\\'){j+=2;continue;}if(text.startsWith(quote,j)){j+=quote.length;break;}if(quote.length===1&&text[j]==='\n')break;j++;}end=Math.min(j,text.length);}
if(end>i){const chunk=text.slice(i,end);out+=blank(chunk);if(chunk.includes('\n'))lineStart=true;i=end;continue;}out+=c;if(c==='\n')lineStart=true;else if(!/\s/.test(c))lineStart=false;i++;}return out;}
function scan(source,language){if(!['python','cpp'].includes(language)||typeof source!=='string'||new TextEncoder().encode(source).length>32768||source.includes('\0')||/\r(?!\n)/.test(source))throw Error('Use Python or C/C++ text up to 32 KiB, without NUL or lone CR.');source=source.replace(/\r\n/g,'\n');const masked=mask(source,language);const findings=[];const lines=masked.split('\n');function add(rule,line){const [severity,issue,suggestion]=rules[rule];findings.push({rule,severity,issue,suggestion,line_start:line,line_end:line,source:'browser_lexical',verification_status:'lexical_pattern_only',evidence:'Recognizable token pattern in submitted text; syntax, binding and reachability are not established.'});}
for(let i=0;i<lines.length;i++){const line=lines[i];if(language==='python'){
for(const m of line.matchAll(/(?:\/\/|\/|%)\s*[+-]?0(?![\w.])/g))if(!/[=]/.test(m[0]))add('python.literal-zero-divisor',i+1);
if(/^\s*except\s*:/.test(line))add('python.bare-except',i+1);
for(const m of line.matchAll(/(?<![\w.])(?:eval|exec)\s*\(/g))if(!/\bdef\s*$/.test(line.slice(0,m.index)))add('python.dynamic-execution',i+1);
// Only obvious single-line def defaults. Comprehensions, lambdas and control flow intentionally omitted.
if(/^\s*(?:async\s+)?def\s+\w+\s*\([^\n]*=\s*(?:\[|\{)/.test(line))add('python.mutable-default',i+1);
}else{for(const m of line.matchAll(/(?<!\/)\/(?![\/=])\s*0[uUlL]{0,3}(?![\w.'])/g))add('cpp.literal-zero-divisor',i+1);for(const m of line.matchAll(/\b(gets|strcpy|strcat|sprintf|vsprintf|memcpy)\s*\(/g))add('cpp.buffer-operation.'+m[1],i+1);}}
return {engine:'browser_lexical',status:source.trim()?'limited':'empty',language,findings,limitations:'Single-line lexical subset; not an AST or compiler. No Python reachability, complex defaults, multiline operands or complete syntax checking. All pasted lines are eligible; no Git context. No source execution.'};}
function command(action,format,model){if(!['summary','static','ai','hybrid','commit'].includes(action)||!['text','json'].includes(format))throw Error('Invalid command option.');const usesModel=['ai','hybrid','commit'].includes(action);if(usesModel&&(!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/.test(model)))throw Error('Use a model identifier with letters, numbers, dots, underscores, colons, slashes or hyphens.');return 'gitbuddy '+(action==='summary'?'summary':action==='commit'?'commit --structured':'review --mode '+action)+(usesModel?' --model '+model:'')+(format==='json'?' --format json':'');}
globalThis.STUDIO_PLAYGROUND={scan,mask,examples,rules,command};
})();
