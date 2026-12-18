"""Optional developer-only Chromium DOM checks. No external URLs or network.

In-memory rendering is a fallback for environments that block navigation to
local HTTP/file pages; it does not verify delivered CSP or browser/API transport.
"""
import json, re, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'evidence'; OUT.mkdir(exist_ok=True)

def load(page, edition='web', local_fixture=None):
    directory=ROOT/edition
    html=(directory/'index.html').read_text(encoding='utf-8')
    html=re.sub(r'<meta http-equiv="Content-Security-Policy"[^>]*>','',html)
    html=re.sub(r'<link rel="stylesheet" href="style.css">','',html)
    html=re.sub(r'<script defer src="[^"]+"></script>','',html)
    page.set_content(html);page.add_style_tag(content=(directory/'style.css').read_text())
    page.add_script_tag(content=(directory/'evidence.js').read_text())
    if edition=='web':
        for f in ('demo-data.js','adapter.js'):page.add_script_tag(content=(directory/f).read_text())
    else:
        # Local adapter consumes real HTTP responses captured by the Python test harness.
        # Fetch is substituted only inside this in-memory render, not in production assets.
        page.add_script_tag(content='window.TEST_LOCAL = '+json.dumps(local_fixture)+'; window.STUDIO_ADAPTER={demo:false,repos:async()=>TEST_LOCAL.repos,snapshot:async()=>TEST_LOCAL.snapshot,review:async()=>({report:TEST_LOCAL.snapshot.report}),commit:async()=>({suggestions:[]}),model:async()=>({available:false,note:"Test only"})};')
    page.add_script_tag(content=(directory/'app.js').read_text());expect(page.locator('#repoSelect')).not_to_be_disabled(timeout=5000)

def click(page,name):page.locator('#nav').get_by_role('button',name=re.compile(name)).click()
def fit(page):
    return page.evaluate('''()=>({viewport:[innerWidth,innerHeight],body:[document.documentElement.scrollWidth,document.documentElement.scrollHeight],content:[document.querySelector('#content').clientWidth,document.querySelector('#content').scrollWidth,document.querySelector('#content').clientHeight,document.querySelector('#content').scrollHeight]})''')

def main():
    checks=[]; errors=[]; requests=[]
    with sync_playwright() as p:
        b=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox']); context=b.new_context(viewport={'width':1366,'height':768},accept_downloads=True)
        page=context.new_page();page.set_default_timeout(5000);page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:requests.append(r.url));load(page)
        page.screenshot(path=str(OUT/'demo-landing-1366.png'));page.get_by_role('button',name='Open interactive demo').click();expect(page.locator('.metrics')).to_be_visible();page.screenshot(path=str(OUT/'demo-overview-1366.png'));checks.append('Landing, overview, initial synthetic snapshot')
        assert fit(page)['content'][2:]==[fit(page)['content'][2]]*2,fit(page);checks.append('1366x768 overview screen-fit')
        click(page,'Staged diff');expect(page.locator('.diff-table')).to_be_visible();expect(page.locator('.line-badge').first).to_be_visible();page.screenshot(path=str(OUT/'demo-diff-1366.png'));page.get_by_role('button',name='Side by side').click();expect(page.locator('.diff-table.split')).to_be_visible();page.get_by_role('searchbox',name='Search changed files').fill('README');expect(page.locator('.file-entry')).to_have_count(1);page.get_by_role('searchbox',name='Search changed files').fill('');page.get_by_role('button',name='Next →').click();expect(page.locator('.focus-line')).to_be_visible();checks.append('Unified/split rendering, search, next finding and annotated line')
        click(page,'Code review');page.get_by_role('button',name='Hybrid',exact=True).click();page.get_by_role('button',name='Run hybrid review').click();expect(page.locator('.finding-card').first).to_be_visible();page.locator('.finding-card').filter(has_text='ai + static').click();expect(page.locator('#content')).to_contain_text('SIMULATED AI');page.screenshot(path=str(OUT/'demo-review-1366.png'));checks.append('Hybrid review and labelled simulated evidence')
        with page.expect_download(timeout=5000) as dl:page.get_by_role('button',name='Export JSON').click()
        path=dl.value.path();data=json.loads(path.read_text());assert data['edition']=='synthetic_demo' and data['report']['mode']=='hybrid';checks.append('Actual JSON browser download')
        click(page,'Commit intelligence');page.get_by_role('button',name='Load sample suggestions').click();expect(page.locator('.commit-card')).to_have_count(2);page.evaluate('''()=>{window.COPIED='';document.execCommand=(cmd)=>{if(cmd==='copy'){window.COPIED=document.activeElement.value;return true;}return false;};}''');page.get_by_role('button',name='Copy',exact=True).first.click();assert 'fix(ratio):' in page.evaluate('window.COPIED');checks.append('Copy payload verified at clipboard fallback boundary (not OS clipboard)');page.screenshot(path=str(OUT/'demo-commit-1366.png'))
        page.locator('#repoSelect').select_option('credential');expect(page.locator('#banner')).to_contain_text('inference blocked');click(page,'Code review');page.get_by_role('button',name='Hybrid',exact=True).click();page.get_by_role('button',name='Run hybrid review').click();expect(page.locator('#content')).to_contain_text('Incomplete');checks.append('Credential scenario and incomplete hybrid status')
        page.locator('#repoSelect').select_option('safe');click(page,'Code review');expect(page.locator('#content')).to_contain_text('No matching findings');checks.append('Safe fixture empty findings state')
        click(page,'Evaluation');expect(page.locator('#content')).to_contain_text('Windows source rebuild');page.screenshot(path=str(OUT/'demo-evaluation-1366.png'));click(page,'Architecture');page.get_by_role('button',name=re.compile('Credential screening')).click();expect(page.locator('#content')).to_contain_text('Gate inference');checks.append('Evaluation and interactive architecture')
        page.get_by_role('button',name='Toggle sidebar').click();expect(page.locator('#shell')).to_have_class(re.compile('collapsed'));page.get_by_role('button',name='Toggle sidebar').click();checks.append('Collapsible sidebar')
        page.set_viewport_size({'width':1920,'height':1080});page.locator('#repoSelect').select_option('mixed');click(page,'Overview');assert fit(page)['content'][2:]==[fit(page)['content'][2]]*2,fit(page);page.screenshot(path=str(OUT/'demo-overview-1920.png'));checks.append('1920x1080 overview screen-fit')
        # Source containing markup must stay text, not become a DOM element.
        page.evaluate('''()=>{const f=DEMO_CASES.find(x=>x.id==='mixed').snapshot.files[0];f.patch='@@ -1 +1 @@\\n-old\\n+<img src=x onerror=alert(1)>\\n';}''');page.get_by_role('button',name='Refresh').click();click(page,'Staged diff');page.locator('.file-entry').first.click();expect(page.locator('.diff-table')).to_contain_text('<img src=x onerror=alert(1)>');assert page.locator('.diff-table img').count()==0;checks.append('Hostile markup rendered as literal source text')
        mobile=context.new_page(viewport={'width':390,'height':844}) if False else b.new_page(viewport={'width':390,'height':844});mobile.set_default_timeout(5000);mobile.on('pageerror',lambda e:errors.append(str(e)));mobile.on('request',lambda r:requests.append(r.url));load(mobile);mobile.get_by_role('button',name='Open interactive demo').click();expect(mobile.locator('.metrics')).to_be_visible();assert fit(mobile)['body']==[390,844],fit(mobile);mobile.screenshot(path=str(OUT/'demo-mobile-390.png'));mobile.get_by_role('button',name='Toggle sidebar').click();click(mobile,'Staged diff');expect(mobile.locator('.diff-table')).to_be_visible();mobile.screenshot(path=str(OUT/'demo-mobile-diff-390.png'));checks.append('390x844 responsive navigation and no outer scroll')
        # Capture real backend JSON through its real loopback HTTP API for a local edition render.
        sys.path.insert(0,str(ROOT));from tests.test_studio import StudioTests
        t=StudioTests();t.setUp()
        try:
            fixture={'repos':t.data('/api/repos')[1]['repos'],'snapshot':t.snap()};local=b.new_page(viewport={'width':1366,'height':768});local.set_default_timeout(5000);local.on('pageerror',lambda e:errors.append(str(e)));load(local,'local',fixture);expect(local.locator('#edition')).to_contain_text('PRIVATE SESSION');expect(local.locator('#content')).to_contain_text('Literal zero divisor') if False else None;local.screenshot(path=str(OUT/'local-overview-1366.png'));click(local,'Code review');expect(local.locator('#content')).to_contain_text('Literal zero divisor');local.screenshot(path=str(OUT/'local-review-1366.png'));checks.append('Local edition render using real backend snapshot; browser adapter mocked for rendering only')
        finally:t.doCleanups()
        assert not errors,errors;assert not requests,requests;checks.append('No outgoing network requests or page errors in in-memory demo interaction')
        b.close()
    report={'passed':True,'checks':checks,'browser':'Chromium (Playwright)','mode':'in-memory DOM; delivered URL navigation blocked by environment policy, CSP/real browser HTTP integration not verified','errors':errors,'requests':requests}
    (OUT/'browser-results.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
if __name__=='__main__':main()
