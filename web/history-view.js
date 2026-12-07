(()=>{
const $=id=>document.getElementById(id),node=(tag,value)=>{const n=document.createElement(tag);if(value!==undefined)n.textContent=value;return n};
let page=0,sequence=0,timer,images=[],imageIndex=0,opener;
const bytes=n=>n>=1e9?(n/1e9).toFixed(2)+' GB':n>=1e6?(n/1e6).toFixed(1)+' MB':n.toLocaleString()+' bytes';
function showImage(){const image=images[imageIndex];$('history-image-title').textContent=image.name;$('history-image').alt=image.name;$('history-image').src=image.url;$('history-image-count').textContent=(imageIndex+1)+' / '+images.length;$('history-image-previous').disabled=imageIndex===0;$('history-image-next').disabled=imageIndex===images.length-1;}
function openGallery(list,index,button){images=list;imageIndex=index;opener=button;showImage();$('history-modal').showModal();}
$('history-close').onclick=()=>$('history-modal').close();$('history-modal').onclose=()=>opener?.focus();
$('history-modal').onclick=e=>{if(e.target===$('history-modal')){const r=e.target.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)e.target.close()}};
$('history-image-previous').onclick=()=>{if(imageIndex>0){imageIndex--;showImage()}};$('history-image-next').onclick=()=>{if(imageIndex<images.length-1){imageIndex++;showImage()}};
$('history-modal').onkeydown=e=>{if(e.key==='ArrowLeft')$('history-image-previous').click();if(e.key==='ArrowRight')$('history-image-next').click()};
async function load(){
 const current=++sequence;$('history-status').className='';$('history-status').textContent='Loading download history…';
 const params=new URLSearchParams({page,q:$('history-search').value,month:$('history-month').value,source:$('download-history').dataset.source});
 try{
  const response=await fetch('/api/history?'+params,{cache:'no-store'}),data=await response.json();if(!response.ok)throw Error(data.error||'Could not load history.');if(sequence!==current)return;
  page=data.page;$('history-results').replaceChildren();
  $('history-status').textContent=`${data.total} latest releases · Newest downloads first`+(data.storage_available?'':' · Storage unavailable; history is still available.');
  let artist=null,grid;
  for(const release of data.groups){
   if(release.artist!==artist){artist=release.artist;const section=node('section');section.append(node('h2',artist));section.firstChild.className='history-artist';grid=node('div');grid.className='history-grid';section.append(grid);$('history-results').append(section)}
   const card=node('article');card.className='history-card';card.append(node('h3',release.release));
   const meta=node('div',`${release.files.length} recorded files · ${bytes(release.bytes)} · ${release.sources.join(' / ')}`);meta.className='history-meta';card.append(meta);
   const completed=node('div',release.completed_at?'Completed '+new Date(release.completed_at*1000).toLocaleString():'Completion date not recorded');completed.className='history-meta';card.append(completed);
   if(release.collages.length){const thumbs=node('div');thumbs.className='history-thumbs';release.collages.forEach((image,index)=>{const button=node('button');button.className='history-thumb';button.title=image.name;button.setAttribute('aria-label','Open '+image.name);const img=node('img');img.src=image.url;img.alt=image.name;img.loading='lazy';button.append(img);button.onclick=()=>openGallery(release.collages,index,button);thumbs.append(button)});card.append(thumbs)}
   else{const empty=node('p',release.image_status);empty.className='history-meta';card.append(empty)}
   const details=node('details');details.append(node('summary','Recorded files'));const files=node('ul');files.className='history-files';for(const file of release.files)files.append(node('li',file.name+' · '+bytes(file.bytes)));details.append(files);card.append(details);grid.append(card);
  }
  if(!data.groups.length){const empty=node('p','No completed releases match these filters.');empty.className='history-empty';$('history-results').append(empty)}
  $('history-page').textContent=(page+1)+' / '+data.pages;$('history-previous').disabled=page===0;$('history-next').disabled=page+1>=data.pages;
 }catch(error){if(sequence===current){$('history-status').className='error';$('history-status').textContent=error.message}}
}
$('history-filters').onsubmit=e=>{e.preventDefault();page=0;load()};$('history-search').oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>{page=0;load()},250)};
 $('history-month').onchange=()=>{page=0;load()};
$('history-previous').onclick=()=>{if(page){page--;load()}};$('history-next').onclick=()=>{page++;load()};
window.addEventListener('download-history-changed',()=>{clearTimeout(timer);timer=setTimeout(()=>{if(location.hash!=='#artists')load()},500)});
window.addEventListener('hashchange',()=>{if(location.hash!=='#artists')load()});
if(location.hash!=='#artists')load();
})();
