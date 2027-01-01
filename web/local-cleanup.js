(()=>{
const el=id=>document.getElementById(id);let snapshot=null,timer;
const size=n=>n>=1024**3?(n/1024**3).toFixed(2)+' GiB':(n/1024**2).toFixed(1)+' MiB';
function render(data){
 snapshot=data;const busy=['checking','removing'].includes(data.phase),rows=data.releases||[],bytes=rows.filter(r=>r.verified).reduce((n,r)=>n+(r.bytes||0),0);
 el('cleanup-preview').disabled=busy;el('cleanup-apply').disabled=busy||data.phase!=='ready'||!bytes;
 el('cleanup-status').textContent=data.message+(data.phase==='ready'?' '+size(bytes)+' can be reclaimed.':data.phase==='complete'?' '+size(data.freed_bytes||0)+' removed.':'');
 const progress=el('cleanup-progress');progress.hidden=!busy;progress.max=data.total||1;if(data.total)progress.value=data.bytes||0;else progress.removeAttribute('value');
 el('cleanup-results').replaceChildren();
 for(const row of rows){const li=document.createElement('li');li.textContent=row.title+' · '+(row.verified?(data.phase==='complete'?'Removed ':'Verified ')+size(row.removed_bytes||row.bytes||0):'Kept: '+row.message);el('cleanup-results').append(li)}
 clearTimeout(timer);if(busy)timer=setTimeout(refresh,1000);
}
async function refresh(){try{const response=await fetch('/api/local-cleanup',{cache:'no-store'});if(!response.ok)throw Error('Restart the manager to enable local package cleanup.');render(await response.json())}catch(error){el('cleanup-status').textContent=error.message}}
async function start(action){
 if(action==='apply'&&!confirm('Remove the verified duplicate local package archives? Final destination files, site caches and recovery backups will be kept.'))return;
 el('cleanup-preview').disabled=true;el('cleanup-apply').disabled=true;
 try{const response=await fetch('/api/local-cleanup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,id:snapshot?.id})});const data=await response.json();if(!response.ok)throw Error(data.error||'Cleanup could not start.');render(data)}
 catch(error){el('cleanup-status').textContent=error.message;el('cleanup-preview').disabled=false}
}
el('cleanup-preview').onclick=()=>start('preview');el('cleanup-apply').onclick=()=>start('apply');refresh();
})();
