const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('web/collage-view.js','utf8'),key='a'.repeat(64);
async function trial(provider,{fail=false,edit=false,folder='Artist'}={}){
 const navigations=[],calls=[];
 const c={release:{id:'release',folder,month:'2026-11'},draft:{cards:[{enabled:true,name:'Model',draft:{images:['image']}}]},exports:[]};
 const ctx=vm.createContext({context:c,URLSearchParams,structuredClone,signature:JSON.stringify,
  location:{search:'?'+new URLSearchParams({folder:'Artist',month:'2026-11',return_queue:provider,return_release:key,return_filter:'pending'}),assign:url=>navigations.push(url)},
  syncCard(){},renderExports(){},error(){},el:()=>({}),queueDraft:async()=>{},cardKind:()=> 'model',activeExport:()=>false,
  api:async(path)=>{calls.push(path);if(path.endsWith('/preview'))return {id:'preview',filename:'model.jpg'};
   if(path.endsWith('/export'))return {id:'export',state:fail?'failed':'completed',message:'test failure'};
   if(edit)c.draft.changed=true;return {};}});
 vm.runInContext(source.slice(source.indexOf('const collageOrigin='),source.indexOf('async function api(')),ctx);
 vm.runInContext(source.slice(source.indexOf('async function saveCollageSet()'),source.indexOf("el('folder-search').oninput")),ctx);
 await vm.runInContext('saveCollageSet()',ctx);return {navigations,calls};
}
(async()=>{
 for(const provider of ['mmf','gumroad']){
  const result=await trial(provider);assert.equal(result.navigations[0],'/'+provider+'?release='+key+'&filter=pending');
  assert.equal(result.calls.at(-1),'/api/collages/set');
 }
 for(const options of [{fail:true},{edit:true},{folder:'Other artist'}])assert.deepEqual((await trial('mmf',options)).navigations,[]);
 assert.deepEqual((await trial('https://outside.invalid')).navigations,[]);
 console.log('Passed: return after saved set, both providers, failure/edit/folder guards and local-only navigation.');
})().catch(e=>{console.error(e);process.exitCode=1});
