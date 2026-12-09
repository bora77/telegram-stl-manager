(()=>{
let plan=null;const cache=new Map();
const observer=new IntersectionObserver(entries=>{for(const entry of entries)if(entry.isIntersecting){observer.unobserve(entry.target);entry.target.loadCollage()}},{rootMargin:'150px'});
function begin(id){observer.disconnect();if(plan!==id){plan=id;cache.clear()}}
function attach(id,release,label,token,onLoaded=()=>{}){
 const slot=document.createElement('span');slot.className='organizer-gallery-slot';slot.textContent='…';
 let requestSequence=0;
 slot.dataset.release=release;
 slot.loadCollage=async()=>{
  const sequence=++requestSequence;
  const key=JSON.stringify([id,release,token]);let saved=cache.get(key);
  if(!saved||Date.now()-saved.at>60000){
   const promise=fetch('/api/organizer/collages?'+new URLSearchParams({plan:id,release}),{cache:'no-store'}).then(async response=>{const data=await response.json();if(!response.ok)throw Error(data.error||'Collages unavailable');return data});
   saved={at:Date.now(),promise};cache.set(key,saved);
  }
  try{
   const data=await saved.promise;if(!slot.isConnected||plan!==id||sequence!==requestSequence)return;
   onLoaded(data);
   if(!data.collages.length){slot.textContent=data.no_release?'No release':'No collage';slot.title=data.message||'No saved collage';return}
   const button=document.createElement('button');button.type='button';button.className='organizer-gallery-thumb';button.setAttribute('aria-label','Open collages for '+label);button.title=label;
   const image=document.createElement('img');image.src=data.collages[0].url;image.alt=data.collages[0].name;image.loading='lazy';button.append(image);
   if(data.collages.length>1){const badge=document.createElement('span');badge.className='organizer-gallery-count';badge.textContent='+'+(data.collages.length-1);button.append(badge)}
   button.onclick=event=>{event.stopPropagation();CollageGallery.open(data.collages,0,button)};slot.replaceChildren(button);
  }catch(error){if(slot.isConnected){slot.textContent='Unavailable';slot.title=error.message}}
 };
 observer.observe(slot);return slot;
}
window.OrganizerGallery={begin,attach};
window.addEventListener('telegram-preview-saved',event=>{cache.clear();for(const slot of document.querySelectorAll('.organizer-gallery-slot'))if(slot.dataset.release===event.detail.release)slot.loadCollage()});
})();
