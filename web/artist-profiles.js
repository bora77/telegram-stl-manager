(() => {
  const el=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n};
  const url=name=>'/api/artist-profiles/image?name='+encodeURIComponent(name)+'&library=__ARTIST_LIBRARY_REVISION__';
  const cache=new Map();let current='',currentSources=[],generation=0,releaseTimer;
  async function info(name){
    if(!cache.has(name))cache.set(name,fetch('/api/artist-profiles?name='+encodeURIComponent(name)).then(async r=>{const d=await r.json();if(!r.ok)throw Error(d.error);return d}));
    return cache.get(name);
  }
  function links(data){
    const box=el('span');box.className='artist-platform-links';
    for(const [label,href] of Object.entries(data.links||{})){
      if(!href.startsWith('https://'))continue;
      const a=el('a',label);a.href=href;a.target='_blank';a.rel='noopener noreferrer';if(data.link_sources?.[label])a.title='Collected from '+data.link_sources[label];box.append(a);
    }
    return box;
  }
  const dialog=el('dialog');dialog.className='artist-profile-dialog';
  const heading=el('h2'),image=el('img');image.className='artist-profile-preview';
  const detail=el('p'),destinations=el('div'),status=el('p');status.setAttribute('role','status');
  const sources=el('section');sources.className='artist-source-details';
  const latest=el('section');latest.hidden=true;latest.className='artist-latest-release';
  const releaseHeading=el('h3','Latest posted Telegram release'),releaseStatus=el('p'),releaseDetails=el('p'),pictures=el('div'),refreshRelease=el('button','Refresh release');
  refreshRelease.type='button';pictures.style.cssText='display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px';
  latest.append(releaseHeading,releaseDetails,releaseStatus,pictures,refreshRelease);
  const input=el('input');input.type='file';input.accept='image/png,image/jpeg,image/webp';input.hidden=true;
  const buttons=el('div');buttons.className='artist-profile-actions';
  const upload=el('button','Upload replacement'),initials=el('button','Use initials'),restore=el('button','Restore collected logo'),close=el('button','Close');
  buttons.append(upload,initials,restore,close);dialog.append(heading,image,detail,destinations,sources,latest,input,buttons,status);
  document.body.append(dialog);
  dialog.addEventListener('close',()=>{if(!dialog.open){clearTimeout(releaseTimer);generation++}});
  async function releaseInfo(topic,token,check=true,force=false){
    clearTimeout(releaseTimer);
    try{
      const request=async(post=false)=>{const response=await fetch('/api/artist-release'+(post?'':'?'+new URLSearchParams({topic})),post?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({topic,refresh:force})}:{cache:'no-store'});const data=await response.json();if(!response.ok)throw Error(data.error||'Release preview unavailable.');return data};
      let data=await request();if(token!==generation||!dialog.open)return;
      const render=()=>{
        releaseDetails.replaceChildren();pictures.replaceChildren();
        if(data.release){const link=el('a',data.release.month||data.release.filename);link.href=data.release.message_url;link.target='_blank';link.rel='noopener noreferrer';releaseDetails.append(link);releaseDetails.append(el('small',' · '+data.release.filename))}
        releaseStatus.textContent=data.state==='loading'?'Checking Telegram…':data.error||(!data.release?'No release archives found.':!data.images?.length?(data.release.month?'No clearly linked release pictures found.':'The latest archive has no identifiable release month.'):'');
        if(data.checked_at&&data.state!=='loading')releaseStatus.textContent+=(releaseStatus.textContent?' · ':'')+'Cached '+new Date(data.checked_at*1000).toLocaleString();
        for(const [index,item] of (data.images||[]).entries()){
          const button=el('button'),img=el('img');button.type='button';button.title='Enlarge release picture';button.style.cssText='padding:4px;min-width:0';img.src=item.thumbnail_url;img.alt=item.name;img.loading='lazy';img.style.cssText='display:block;width:100%;height:160px;object-fit:contain';button.append(img);
          button.onclick=()=>window.CollageGallery?CollageGallery.open(data.images,index,button):window.open(item.url,'_blank','noopener');pictures.append(button);
        }
        refreshRelease.disabled=data.state==='loading';
      };
      render();
      if(window.activitiesEnabled!==false&&check&&(force||data.stale||data.state==='empty')){data=await request(true);if(token!==generation||!dialog.open)return;render()}
      if(data.state==='loading')releaseTimer=setTimeout(()=>releaseInfo(topic,token,false),1500);
    }catch(error){if(token===generation){releaseStatus.textContent=error.message;refreshRelease.disabled=false}}
  }
  dialog.addEventListener('click',event=>{
    if(event.target!==dialog)return;
    const bounds=dialog.getBoundingClientRect();
    if(event.clientX<bounds.left||event.clientX>bounds.right||event.clientY<bounds.top||event.clientY>bounds.bottom)dialog.close();
  });
  async function show(name,sourceDetails=[]){
    currentSources=sourceDetails;sources.replaceChildren();
    if(sourceDetails.length){sources.append(el('h3','Source details'));for(const entry of sourceDetails){const line=el('p');line.append(el('strong',entry.label+': '));if(entry.href&&/^(https?:|tg:)/.test(entry.href)){const link=el('a',entry.text||entry.href);link.href=entry.href;link.target='_blank';link.rel='noopener noreferrer';line.append(link)}else line.append(document.createTextNode(entry.text||''));sources.append(line)}}
    current=name;const token=++generation;heading.textContent=name;image.src=url(name)+'&v='+Date.now();image.alt=name+' logo';
    clearTimeout(releaseTimer);pictures.replaceChildren();releaseDetails.replaceChildren();releaseStatus.textContent='Loading release preview…';
    const topic=sourceDetails.find(entry=>entry.label==='Telegram topic')?.href;latest.hidden=!topic;
    detail.textContent='Loading profile…';destinations.replaceChildren();status.textContent='';restore.disabled=true;
    if(!dialog.open)dialog.showModal();
    if(topic){refreshRelease.onclick=()=>releaseInfo(topic,token,true,true);releaseInfo(topic,token)}
    try{const d=await info(name);if(token!==generation)return;
      dialog.dataset.mode=d.mode;
      detail.textContent=d.mode==='upload'?'Your uploaded logo.':d.mode==='initials'?'Initials selected.':d.has_default?'Collected creator profile image.':'No reliably matched image collected; showing initials.';
      destinations.replaceChildren(links(d));restore.disabled=d.mode==='default';
      if(d.source){const source=el('a','Image source');source.href=d.source;source.target='_blank';source.rel='noopener noreferrer';destinations.append(source)}
    }catch(e){if(token===generation){detail.textContent='Profile unavailable.';status.textContent=e.message}}
  }
  async function save(mode,data){
    const name=current;status.textContent='Saving…';buttons.querySelectorAll('button').forEach(b=>b.disabled=true);
    try{const r=await fetch('/api/artist-profiles',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,mode,image:data})});const d=await r.json();if(!r.ok)throw Error(d.error);
      cache.delete(name);document.querySelectorAll('img[data-artist-logo]').forEach(img=>{if(img.dataset.artistLogo===name)img.src=url(name)+'&v='+Date.now()});
      if(current===name){await show(name,currentSources);status.textContent='Saved.'}
    }catch(e){status.textContent=e.message}
    finally{buttons.querySelectorAll('button').forEach(b=>b.disabled=false);restore.disabled=dialog.dataset.mode==='default';input.value=''}
  }
  upload.onclick=()=>input.click();initials.onclick=()=>save('initials');restore.onclick=()=>save('default');close.onclick=()=>dialog.close();
  input.onchange=async()=>{const file=input.files[0];if(!file)return;if(file.size>5000000){status.textContent='Choose an image smaller than 5 MB.';return}
    const reader=new FileReader();reader.onload=()=>save('upload',String(reader.result).split(',')[1]);reader.readAsDataURL(file);
  };
  window.ArtistProfiles={badge(name,{compact=false,withLinks=false}={}){
    const wrap=el('span');wrap.className='artist-profile-badge'+(compact?' compact':'');
    const button=el('button');button.type='button';button.className='artist-logo-button';button.title='Logo and creator links: '+name;button.setAttribute('aria-label',button.title);
    const img=el('img');img.src=url(name);img.alt='';img.loading='lazy';img.dataset.artistLogo=name;button.append(img);button.onclick=()=>show(name);wrap.append(button);
    if(withLinks)info(name).then(d=>wrap.append(links(d))).catch(()=>{});
    return wrap;
  },infoButton(name,sourceDetails=[]){
    const button=el('button','i');button.type='button';button.className='artist-info-button';button.title='Creator information: '+name;button.setAttribute('aria-label',button.title);button.onclick=()=>show(name,sourceDetails);return button;
  },show};
})();
