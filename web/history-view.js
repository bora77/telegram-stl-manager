(()=>{
const $=id=>document.getElementById(id),node=(tag,value)=>{const n=document.createElement(tag);if(value!==undefined)n.textContent=value;return n};
let page=0,sequence=0,timer,backfillTimer,images=[],imageIndex=0,opener;
const bytes=n=>n>=1e9?(n/1e9).toFixed(2)+' GB':n>=1e6?(n/1e6).toFixed(1)+' MB':n.toLocaleString()+' bytes';
const viewport=$('history-image-viewport'),pointers=new Map();let zoom=1,panX=0,panY=0;
function paintZoom(){
 const image=$('history-image'),w=viewport.clientWidth,h=viewport.clientHeight,fit=Math.min(w/(image.naturalWidth||w||1),h/(image.naturalHeight||h||1));
 const maxX=Math.max(0,((image.naturalWidth||w)*fit*zoom-w)/2),maxY=Math.max(0,((image.naturalHeight||h)*fit*zoom-h)/2);
 panX=Math.max(-maxX,Math.min(maxX,panX));panY=Math.max(-maxY,Math.min(maxY,panY));
 image.style.transform=`translate(${panX}px,${panY}px) scale(${zoom})`;$('history-zoom-value').textContent=Math.round(zoom*100)+'%';
 $('history-zoom-out').disabled=zoom<=1;$('history-zoom-in').disabled=zoom>=8;viewport.classList.toggle('zoomed',zoom>1);
}
function zoomTo(value,x=0,y=0){const next=Math.max(1,Math.min(8,value)),ratio=next/zoom;panX=x-(x-panX)*ratio;panY=y-(y-panY)*ratio;zoom=next;paintZoom()}
function resetZoom(){zoom=1;panX=panY=0;pointers.clear();viewport.classList.remove('dragging');paintZoom()}
function point(event){const r=viewport.getBoundingClientRect();return {x:event.clientX-r.left-r.width/2,y:event.clientY-r.top-r.height/2}}
$('history-zoom-in').onclick=()=>zoomTo(zoom*1.5);$('history-zoom-out').onclick=()=>zoomTo(zoom/1.5);$('history-zoom-fit').onclick=resetZoom;
$('history-image').onload=paintZoom;new ResizeObserver(paintZoom).observe(viewport);
viewport.addEventListener('wheel',event=>{event.preventDefault();const p=point(event);zoomTo(zoom*Math.exp(-Math.max(-200,Math.min(200,event.deltaY))*.003),p.x,p.y)},{passive:false});
viewport.ondblclick=event=>{const p=point(event);if(zoom>1)resetZoom();else zoomTo(2,p.x,p.y)};
viewport.onpointerdown=event=>{if(event.button!==0||pointers.size>=2)return;viewport.focus();pointers.set(event.pointerId,point(event));viewport.setPointerCapture(event.pointerId);viewport.classList.add('dragging')};
viewport.onpointermove=event=>{
 if(!pointers.has(event.pointerId))return;const before=[...pointers.values()],old=pointers.get(event.pointerId),p=point(event);pointers.set(event.pointerId,p);
 if(pointers.size===2){const after=[...pointers.values()],distance=v=>Math.hypot(v[0].x-v[1].x,v[0].y-v[1].y),middle=v=>({x:(v[0].x+v[1].x)/2,y:(v[0].y+v[1].y)/2});const a=middle(before),b=middle(after),d=distance(before);if(d>0)zoomTo(zoom*distance(after)/d,a.x,a.y);panX+=b.x-a.x;panY+=b.y-a.y;paintZoom()}
 else if(zoom>1){panX+=p.x-old.x;panY+=p.y-old.y;paintZoom()}
};
const endPointer=event=>{pointers.delete(event.pointerId);if(!pointers.size)viewport.classList.remove('dragging')};viewport.onpointerup=viewport.onpointercancel=viewport.onlostpointercapture=endPointer;
function showImage(){resetZoom();const image=images[imageIndex];$('history-image-title').textContent=image.name;$('history-image').alt=image.name;$('history-image').src=image.url;$('history-image-count').textContent=(imageIndex+1)+' / '+images.length;$('history-image-previous').disabled=imageIndex===0;$('history-image-next').disabled=imageIndex===images.length-1;}
function openGallery(list,index,button){images=list;imageIndex=index;opener=button;showImage();$('history-modal').showModal();}
$('history-close').onclick=()=>$('history-modal').close();$('history-modal').onclose=()=>{opener?.focus();load()};
$('history-modal').onclick=e=>{if(e.target===$('history-modal')){const r=e.target.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)e.target.close()}};
$('history-image-previous').onclick=()=>{if(imageIndex>0){imageIndex--;showImage()}};$('history-image-next').onclick=()=>{if(imageIndex<images.length-1){imageIndex++;showImage()}};
$('history-modal').onkeydown=e=>{if(e.key==='ArrowLeft')$('history-image-previous').click();if(e.key==='ArrowRight')$('history-image-next').click();if(['+','=','-','0'].includes(e.key)){e.preventDefault();if(e.key==='0')resetZoom();else zoomTo(e.key==='-'?zoom/1.5:zoom*1.5)}};
async function load(){
 const current=++sequence;$('history-status').className='';$('history-status').textContent='Loading download history…';
 const params=new URLSearchParams({page,q:$('history-search').value,month:$('history-month').value,source:$('download-history').dataset.source});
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
  $('history-status').textContent=`${data.total} releases · `+(data.window_days===30?'Last 30 days · ':'')+'Newest downloads first'+(data.storage_available?'':' · Storage unavailable; history is still available.');
  for(const release of data.groups){
   const card=node('article');card.className='history-card';const body=node('div');body.className='history-body';
   const line=node('div');line.className='history-headline';const artist=node('strong',release.artist);artist.title=release.artist;
   const month=node('span',release.release);month.className='history-release';month.title=release.release;
   const size=node('span',bytes(release.bytes));size.className='history-size';line.append(artist,month,size);body.append(line);
   const completed=release.completed_at?new Date(release.completed_at*1000).toLocaleString():'Date not recorded';
   const details=node('details');details.append(node('summary',`${release.files.length} files · ${completed}`));details.title=release.sources.join(' / ');
   const files=node('ul');files.className='history-files';for(const file of release.files)files.append(node('li',file.name+' · '+bytes(file.bytes)));details.append(files);body.append(details);card.append(body);
   if(release.collages.length){const image=release.collages[0],button=node('button');button.className='history-thumb';button.title=image.name;button.setAttribute('aria-label','Open collages for '+release.artist+' '+release.release);const img=node('img');img.src=image.url;img.alt=image.name;img.loading='lazy';button.append(img);if(release.collages.length>1){const badge=node('span','+'+(release.collages.length-1));badge.className='history-image-badge';button.append(badge)}button.onclick=()=>openGallery(release.collages,0,button);card.append(button)}
   else{const empty=node('span','No collage');empty.className='history-no-image';empty.title=release.image_status;card.append(empty)}
   $('history-results').append(card);
  }
  if(!data.groups.length){const empty=node('p','No completed releases match these filters.');empty.className='history-empty';$('history-results').append(empty)}
  $('history-page').textContent=(page+1)+' / '+data.pages;$('history-previous').disabled=page===0;$('history-next').disabled=page+1>=data.pages;
 }catch(error){if(sequence===current){$('history-status').className='error';$('history-status').textContent=error.message}}
}
$('history-filters').onsubmit=e=>{e.preventDefault();page=0;load()};$('history-search').oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>{page=0;load()},250)};
$('history-backfill-stop').onclick=async()=>{try{const r=await fetch('/api/history/backfill/stop',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});if(!r.ok)throw Error('Could not request Stop.');$('history-backfill-stop').disabled=true;$('history-backfill-message').textContent='Stopping safely; existing files are preserved.'}catch(e){$('history-status').textContent=e.message}};
 $('history-month').onchange=()=>{page=0;load()};
$('history-previous').onclick=()=>{if(page){page--;load()}};$('history-next').onclick=()=>{page++;load()};
window.addEventListener('download-history-changed',()=>{clearTimeout(timer);timer=setTimeout(()=>{if(location.hash!=='#artists')load()},500)});
window.addEventListener('hashchange',()=>{if(location.hash!=='#artists')load()});
if(location.hash!=='#artists')load();
})();
