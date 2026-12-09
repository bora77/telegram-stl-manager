(()=>{
const $=id=>document.getElementById(id),dialog=$('telegram-preview-dialog');let serial=0,job=null,pending=false;
async function request(path,data){const response=await fetch(path,{cache:'no-store',...(data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{})});const value=await response.json();if(!response.ok)throw Error(value.error||'Preview request failed');return value}
function message(text,error=false){$('telegram-preview-status').textContent=text;$('telegram-preview-status').className=error?'error':''}
function selected(){return [...$('telegram-preview-grid').querySelectorAll('input:checked')].map(e=>e.value)}
function selection(){
 const boxes=[...$('telegram-preview-grid').querySelectorAll('input[type=checkbox]')],count=boxes.filter(e=>e.checked).length,all=$('telegram-preview-select-all');
 $('telegram-preview-select-all-label').hidden=!boxes.length;all.disabled=pending||!boxes.length;all.checked=!!boxes.length&&count===boxes.length;all.indeterminate=count>0&&count<boxes.length;
 for(const box of boxes)box.disabled=pending;
 $('telegram-preview-save').disabled=pending||!count;$('telegram-preview-save').textContent=count?'Save '+count+' selected image'+(count===1?'':'s'):'Save selected images';
}
$('telegram-preview-select-all').onchange=()=>{if(pending)return;for(const box of $('telegram-preview-grid').querySelectorAll('input[type=checkbox]'))box.checked=$('telegram-preview-select-all').checked;selection()};
function render(data){
 job=data;message(data.message,data.state==='failed');const progress=$('telegram-preview-progress');progress.hidden=data.state!=='searching';progress.max=data.total||1;if(data.total)progress.value=data.done||0;else progress.removeAttribute('value');
 const warnings=$('telegram-preview-warnings');warnings.hidden=!data.warnings?.length;warnings.querySelector('ul').replaceChildren();for(const warning of data.warnings||[]){const li=document.createElement('li');li.textContent=warning;warnings.querySelector('ul').append(li)}
 if(data.state!=='ready')return;
 $('telegram-preview-grid').replaceChildren();
 for(const [index,image] of data.images.entries()){
  const card=document.createElement('div');card.className='telegram-preview-card';const zoom=document.createElement('button');zoom.type='button';zoom.setAttribute('aria-label','Inspect '+image.name);const img=document.createElement('img');img.src=image.url;img.alt=image.name;zoom.append(img);zoom.onclick=()=>CollageGallery.open(data.images,index,zoom);card.append(zoom);
  const label=document.createElement('label'),check=document.createElement('input');check.type='checkbox';check.value=image.id;check.onchange=selection;label.append(check,document.createTextNode(image.name));card.append(label);
  const evidence=document.createElement('small');evidence.textContent=image.width+' × '+image.height+' · '+image.evidence;if(image.confidence==='suggested')evidence.className='suggested';card.append(evidence);$('telegram-preview-grid').append(card);
 }
 selection();
}
async function poll(id,version){try{const data=await request('/api/telegram-preview/status?job='+id);if(version!==serial||!dialog.open)return;render(data);if(data.state==='searching')setTimeout(()=>poll(id,version),800)}catch(error){if(version===serial)message(error.message,true)}}
async function open(plan,release,artist){
 const version=++serial;job=null;pending=false;$('telegram-preview-grid').replaceChildren();$('telegram-preview-warnings').hidden=true;$('telegram-preview-editor').hidden=true;$('telegram-preview-release').textContent=artist+' · '+(release.toLowerCase().startsWith(artist.toLowerCase()+' ')?release.slice(artist.length+1):release);$('telegram-preview-progress').hidden=false;$('telegram-preview-progress').removeAttribute('value');selection();message('Reading Telegram previews…');dialog.showModal();
 try{const data=await request('/api/telegram-preview/search',{plan_id:plan,release});if(version!==serial||!dialog.open)return;render(data);if(data.state==='searching')poll(data.id,version)}catch(error){if(version===serial){message(error.message,true);$('telegram-preview-progress').hidden=true}}
}
$('telegram-preview-close').onclick=()=>{if(!pending)dialog.close()};dialog.onclose=()=>{serial++};dialog.oncancel=e=>{if(pending)e.preventDefault()};dialog.onclick=e=>{if(e.target===dialog&&!pending){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close()}};
$('telegram-preview-save').onclick=async()=>{
 if(pending||!job)return;pending=true;selection();$('telegram-preview-close').disabled=true;message('Saving selected images to release_images…');
 try{const result=await request('/api/telegram-preview/save',{job:job.id,images:selected()});message(result.saved+' image'+(result.saved===1?'':'s')+' saved to release_images. Existing collages and drafts were kept.');const link=$('telegram-preview-editor');link.href='/collages?'+new URLSearchParams({folder:result.folder,month:result.release,autofill:'1'});link.hidden=false;window.dispatchEvent(new Event('download-history-changed'));window.dispatchEvent(new CustomEvent('telegram-preview-saved',{detail:{folder:result.folder,release:result.release}}))}
 catch(error){message(error.message,true)}finally{pending=false;$('telegram-preview-close').disabled=false;selection()}
};
window.TelegramPreview={open};
})();
