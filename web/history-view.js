(()=>{
const $=id=>document.getElementById(id),node=(tag,value)=>{const n=document.createElement(tag);if(value!==undefined)n.textContent=value;return n};
let page=0,sequence=0,timer,backfillTimer,galleryTimer;
const bytes=n=>n>=1e9?(n/1e9).toFixed(2)+' GB':n>=1e6?(n/1e6).toFixed(1)+' MB':n.toLocaleString()+' bytes';
window.addEventListener('collage-gallery-closed',()=>load());
async function load(refresh=false){
 clearTimeout(galleryTimer);
 const current=++sequence;$('history-status').className='';$('history-status').textContent='Loading download history…';
 const params=new URLSearchParams({page,q:$('history-search').value,month:$('history-month').value,source:$('download-history').dataset.source});
 if(refresh)params.set('refresh','1');
 try{
  const response=await fetch('/api/history?'+params,{cache:'no-store'}),data=await response.json();if(!response.ok)throw Error(data.error||'Could not load history.');if(sequence!==current)return;
  page=data.page;$('history-results').replaceChildren();
  const backfill=data.backfill;$('history-backfill').hidden=!backfill||backfill.state==='completed';
  clearTimeout(backfillTimer);
  if(backfill){
   const running=backfill.state==='running';$('history-backfill-stop').hidden=!running;
   $('history-backfill-message').textContent=`${backfill.done||0} / ${backfill.total||0} releases · ${backfill.collages||0} collages created · ${backfill.state}`+(backfill.failed?` · ${backfill.failed} need review`:'')+(backfill.draft?` · ${backfill.draft} manual drafts kept`:'')+(backfill.current&&running?' · '+backfill.current:'')+(backfill.message?' · '+backfill.message:'');
   $('history-backfill-progress').max=backfill.total||1;$('history-backfill-progress').value=backfill.done||0;
   if(running)backfillTimer=setTimeout(()=>{if(location.hash!=='#artists'&&!$('history-modal').open)load()},5000);
  }
  $('history-status').textContent=`${data.total} artists · `+(data.window_days===30?'Last 30 days · ':'')+'Latest download per artist'+(data.storage_available?'':' · Storage unavailable; history is still available.');
  for(const release of data.groups){
   const card=node('article');card.className='history-card';const body=node('div');body.className='history-body';
   const line=node('div');line.className='history-headline';const artist=node('strong',release.artist);artist.title=release.artist;
   const month=node('span',release.release);month.className='history-release';month.title=release.release;
   const size=node('span',bytes(release.bytes));size.className='history-size';line.append(artist,month,size);body.append(line);
   const completed=release.completed_at?new Date(release.completed_at*1000).toLocaleString():'Date not recorded';
   const details=node('details');details.append(node('summary',`${release.files.length} files · ${completed}`));details.title=release.sources.join(' / ');
   const files=node('ul');files.className='history-files';for(const file of release.files)files.append(node('li',file.name+' · '+bytes(file.bytes)));details.append(files);body.append(details);card.append(body);
   if(release.collages.length){const image=release.collages[0],button=node('button');button.className='history-thumb';button.title=image.name;button.setAttribute('aria-label','Open collages for '+release.artist+' '+release.release);if(image.thumbnail_url){const img=node('img');img.src=image.thumbnail_url;img.alt=image.name;img.loading='lazy';button.append(img)}else button.textContent='View collage';if(release.collages.length>1){const badge=node('span','+'+(release.collages.length-1));badge.className='history-image-badge';button.append(badge)}button.onclick=()=>CollageGallery.open(release.collages,0,button);card.append(button)}
   else{const empty=node('span',release.gallery_pending?'Loading collage…':release.no_release?'No release':'No collage');empty.className='history-no-image';empty.title=release.image_status;card.append(empty)}
   $('history-results').append(card);
  }
  if(!data.groups.length){const empty=node('p','No completed releases match these filters.');empty.className='history-empty';$('history-results').append(empty)}
  $('history-page').textContent=(page+1)+' / '+data.pages;$('history-previous').disabled=page===0;$('history-next').disabled=page+1>=data.pages;
  if(data.gallery_pending)galleryTimer=setTimeout(()=>{if(!document.hidden&&location.hash!=='#artists')load()},2000);
 }catch(error){if(sequence===current){$('history-status').className='error';$('history-status').textContent=error.message}}
}
$('history-filters').onsubmit=e=>{e.preventDefault();page=0;load()};$('history-search').oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>{page=0;load()},250)};
$('history-backfill-stop').onclick=async()=>{try{const r=await fetch('/api/history/backfill/stop',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});if(!r.ok)throw Error('Could not request Stop.');$('history-backfill-stop').disabled=true;$('history-backfill-message').textContent='Stopping safely; existing files are preserved.'}catch(e){$('history-status').textContent=e.message}};
 $('history-month').onchange=()=>{page=0;load()};
$('history-previous').onclick=()=>{if(page){page--;load()}};$('history-next').onclick=()=>{page++;load()};
window.addEventListener('download-history-changed',()=>{clearTimeout(timer);timer=setTimeout(()=>{if(location.hash!=='#artists')load(true)},500)});
window.addEventListener('hashchange',()=>{if(location.hash!=='#artists')load()});
if(location.hash!=='#artists')load();
})();
