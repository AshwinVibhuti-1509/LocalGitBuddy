'use strict';
(() => {
const fixtures=window.DEMO_CASES;
function scenario(id){const v=fixtures.find(x=>x.id===id);if(!v)throw Error('Unknown synthetic scenario.');return v;}
const clone=value=>JSON.parse(JSON.stringify(value));
window.STUDIO_ADAPTER={demo:true,repos:async()=>fixtures.map(f=>({id:f.id,name:f.title,description:f.description})),snapshot:async id=>clone(scenario(id).snapshot),review:async(id,revision,mode)=>({report:clone(scenario(id).reports[mode])}),commit:async id=>({suggestions:clone(scenario(id).suggestions)})};
})();
