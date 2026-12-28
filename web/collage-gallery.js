(()=>{
const $=id=>document.getElementById(id);let images=[],imageIndex=0,opener;
// Shared by artist info and queue/organizer views. A hidden tab ancestor also
// hides a modal dialog, even after showModal() places it in the top layer.
document.body.append($('history-modal'));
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
$('history-close').onclick=()=>$('history-modal').close();$('history-modal').onclose=()=>{opener?.focus();window.dispatchEvent(new Event('collage-gallery-closed'))};
$('history-modal').onclick=e=>{if(e.target===$('history-modal')){const r=e.target.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)e.target.close()}};
$('history-image-previous').onclick=()=>{if(imageIndex>0){imageIndex--;showImage()}};$('history-image-next').onclick=()=>{if(imageIndex<images.length-1){imageIndex++;showImage()}};
$('history-modal').onkeydown=e=>{if(e.key==='ArrowLeft')$('history-image-previous').click();if(e.key==='ArrowRight')$('history-image-next').click();if(['+','=','-','0'].includes(e.key)){e.preventDefault();if(e.key==='0')resetZoom();else zoomTo(e.key==='-'?zoom/1.5:zoom*1.5)}};
window.CollageGallery={open:openGallery};
})();
