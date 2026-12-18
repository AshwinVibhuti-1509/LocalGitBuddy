'use strict';
(() => {
let token='';
try{const fragment=new URLSearchParams(location.hash.slice(1));const fresh=fragment.get('session');if(fresh){token=fresh;sessionStorage.setItem('lgbSession',fresh);history.replaceState(null,'',location.pathname);}else token=sessionStorage.getItem('lgbSession')||'';}catch{ /* Launch URL token required if storage is disabled. */ }
async function request(path,body){if(!token)throw Error('Session authorization missing. Open the private launcher URL.');const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer '+token},credentials:'omit',cache:'no-store',redirect:'error',body:JSON.stringify(body)});let data;try{data=await r.json();}catch{throw Error('Local Studio returned an invalid response.');}if(!r.ok)throw Error(typeof data.error==='string'?data.error:'Local operation failed.');return data;}
window.STUDIO_ADAPTER={demo:false,playground:(language,source)=>request('/api/playground',{language,source}),repos:async()=>(await request('/api/repos',{})).repos,snapshot:repo=>request('/api/snapshot',{repo}),review:(repo,revision,mode,model,confirm)=>request('/api/review',{repo,revision,mode,model,confirm}),commit:(repo,revision,model,confirm)=>request('/api/commit',{repo,revision,model,confirm}),model:(model,confirm)=>request('/api/model',{model,confirm})};
})();
