"""Copy the dependency-free frontend into isolated Local and Web distributions."""
from pathlib import Path
import shutil
ROOT=Path(__file__).resolve().parents[1]
source=ROOT/'studio/frontend'
for name in ('local','web'):
    output=ROOT/name
    output.mkdir(exist_ok=True)
    for file in ('style.css','evidence.js'):
        shutil.copyfile(source/file,output/file)
    (output/'app.js').write_text((source/'playground.js').read_text(encoding='utf-8')+'\n'+(source/'app.js').read_text(encoding='utf-8'),encoding='utf-8',newline='\n')
    shutil.copyfile(source/('local-adapter.js' if name=='local' else 'demo-adapter.js'),output/'adapter.js')
    html=(source/'index.template.html').read_text(encoding='utf-8')
    if name=='web':
        html=html.replace('<!-- POLICY -->', '''<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">''').replace('<!-- DATA -->','<script defer src="demo-data.js"></script>')
        shutil.copyfile(source/'demo-data.js',output/'demo-data.js')
    else:
        html=html.replace('<!-- POLICY -->','').replace('<!-- DATA -->','')
    (output/'index.html').write_text(html,encoding='utf-8',newline='\n')
