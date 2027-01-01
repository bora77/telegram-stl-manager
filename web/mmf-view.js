(()=>{
const $=id=>document.getElementById(id);let data=null,draft=[],dirty=false,page=0,inFlight=false;
let artistPage=0,creatorsRefreshing=false;
async function refreshCreators(){
 if(location.hash!=='#artists'||!data?.connected||creatorsRefreshing)return;
 creatorsRefreshing=true;const status=$('creator-refresh-status');status.textContent='Refreshing artists from MMF…';status.className='';
 try{const [result,folders]=await Promise.all([request('creators',{}),request('folders')]);data.creators=result.creators;data.folders=folders.folders;artists();status.textContent='Artists up to date.'}
 catch(e){status.textContent='Could not refresh artists: '+e.message+' Saved artists are still shown.';status.className='error'}
 finally{creatorsRefreshing=false}
}
window.addEventListener('hashchange',refreshCreators);
const expandedReleases=new Set();let queueSignature='';
const queueReturn=new URLSearchParams(location.search);let returnRelease=queueReturn.get('release');
function showMMFView(){
 const artists=location.hash==='#artists';
 $('availability').hidden=artists;$('subscriptions').hidden=!artists;$('mmf-download-controls').hidden=artists;$('mmf-releases').hidden=artists;
 $('download-history').hidden=artists;
 for(const [id,active] of [['mmf-artists-tab',artists],['mmf-tab',!artists]]){const link=$(id);if(active)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current')}
 document.title='Telegram STL manager · MMF '+(artists?'Artists':'Queue');
}
window.addEventListener('hashchange',showMMFView);showMMFView();

const text=(tag,value)=>{const n=document.createElement(tag);n.textContent=value;return n};
async function request(action,payload,options={}){const r=await fetch('/api/mmf'+(action?'/'+action:''),{cache:'no-store',...options,...(payload!==undefined?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}:{})});const value=await r.json();if(!r.ok)throw Error(value.error||'Request failed');return value}
function notice(value,error=false){$('notice').textContent=value;$('notice').className=error?'error':''}
function changed(){
 const canonical=rows=>JSON.stringify([...rows].sort((a,b)=>String(a.id).localeCompare(String(b.id))).map(s=>[s.id,s.folder,s.start_month]));
 dirty=canonical(draft)!==canonical(data.settings.subscriptions);$('save').disabled=!dirty||data.active;
 $('selected-count').textContent=`${draft.length} creators selected`;
 $('sub-count').textContent=`${data.settings.subscriptions.length} subscriptions saved · manual downloads only`;
 const status=$('artist-save-status');status.hidden=!dirty;status.textContent=dirty?'Unsaved changes. Press Save subscriptions to apply them.':'';
}
function artists(){const body=$('artists');body.replaceChildren();const search=$('search').value.toLowerCase(),mode=$('subscription-filter').value;
 const saved=new Set(data.settings.subscriptions.map(s=>s.id));
 const matches=data.creators.filter(c=>c.name.toLowerCase().includes(search)&&(!mode||(mode==='subscribed'?saved.has(c.id):!saved.has(c.id)))).sort((a,b)=>a.name.localeCompare(b.name));
 artistPage=Math.min(artistPage,Math.max(0,Math.ceil(matches.length/50)-1));
 $('artist-count').textContent=`${matches.length} matching creators · subscription filter uses saved subscriptions`;
 $('artists-page').textContent=matches.length?`${artistPage*50+1}–${Math.min((artistPage+1)*50,matches.length)}`:'No matches';
 $('artists-previous').disabled=artistPage===0;$('artists-next').disabled=(artistPage+1)*50>=matches.length;
 changed();
 for(const creator of matches.slice(artistPage*50,artistPage*50+50)){let sub=draft.find(s=>s.id===creator.id),defaults=sub||data.settings.subscriptions.find(s=>s.id===creator.id);const row=document.createElement('tr'),toggle=document.createElement('input');toggle.type='checkbox';toggle.className='toggle';toggle.checked=!!sub;toggle.setAttribute('role','switch');toggle.setAttribute('aria-label','Subscribe to '+creator.name);toggle.disabled=data.active;
 const folder=document.createElement('input');folder.setAttribute('list','folders');folder.placeholder='Default: '+creator.name;folder.setAttribute('aria-label',creator.name+' folder');folder.value=defaults?defaults.folder:data.folders.find(f=>f.replace(/^[-\s]+/,'').toLowerCase()===creator.name.toLowerCase())||creator.name;
 const scope=document.createElement('select');scope.setAttribute('aria-label',creator.name+' scope');scope.append(new Option('From month/year','month'),new Option('All (archiving)','all'));scope.value=defaults&&defaults.start_month===''?'all':'month';const month=document.createElement('input');month.type='month';month.setAttribute('aria-label',creator.name+' starting month');const now=new Date();now.setDate(1);now.setMonth(now.getMonth()-1);month.value=defaults?.start_month||`${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,'0')}`;
 const enable=()=>{folder.disabled=scope.disabled=month.disabled=!toggle.checked||data.active;month.hidden=scope.value==='all'};enable();
 const membership=text('small','');membership.className='changed';const updateMembership=()=>{membership.textContent=toggle.checked!==saved.has(creator.id)?(saved.has(creator.id)?'Removal pending':'Not saved yet'):''};updateMembership();
 const update=()=>{if(toggle.checked){const old=draft.findIndex(s=>s.id===creator.id);const entry={id:creator.id,name:creator.name,folder:folder.value,start_month:scope.value==='all'?'':month.value};if(old<0)draft.push(entry);else draft[old]=entry}else draft=draft.filter(s=>s.id!==creator.id);enable();changed();updateMembership()};toggle.onchange=folder.oninput=scope.onchange=month.oninput=update;
 const identity=text('span',creator.name);identity.prepend(ArtistProfiles.badge(creator.name));
 for(const node of [toggle,identity,folder]){const td=document.createElement('td');td.append(node);if(node===toggle)td.append(membership);row.append(td)}const td=document.createElement('td');const scopeRow=document.createElement('div');scopeRow.className='artist-scope-row';scopeRow.append(scope,month);td.append(scopeRow);row.append(td);const infoCell=document.createElement('td');infoCell.className='artist-info-cell';infoCell.append(ArtistProfiles.infoButton(creator.name,[{label:'Source',text:'MyMiniFactory · Shared with me, Tribes and Frontiers',href:'https://www.myminifactory.com/library'},{label:'MMF creator ID',text:String(creator.id)}]));row.append(infoCell);body.append(row);
 }}
function releaseGroups(){
 const groups=new Map();
 for(const item of data.items){const key=item.release_key||JSON.stringify([item.creator_id,item.release_month?['month',item.release_month]:item.release_id?['id',String(item.release_id)]:item.release?['label',item.release]:['object',item.object_id]]);let group=groups.get(key);if(!group){group={key,creator:item.creator,name:item.release_display_name||item.release||item.object_name,items:[]};groups.set(key,group)}group.items.push(item)}
 return [...groups.values()].map(g=>({...g,size:g.items.reduce((sum,i)=>sum+i.size,0),recorded:g.items.filter(i=>i.completed).length,review:g.items.filter(i=>!i.completed&&!i.month).length,months:[...new Set(g.items.map(i=>i.release_month).filter(Boolean))].sort()})).sort((a,b)=>a.creator.localeCompare(b.creator)||(b.months.at(-1)||'').localeCompare(a.months.at(-1)||'')||a.name.localeCompare(b.name));
}
function sizeLabel(bytes){return bytes>=1e9?(bytes/1e9).toFixed(2)+' GB':(bytes/1e6).toFixed(1)+' MB'}
function releaseSizeSummary(group,scope){
 const full=`${group.items.length} ${group.items.length===1?'file':'files'} · ${sizeLabel(group.size)} source size`;
 if(!scope?.number)return {primary:full};
 const keys=new Set(scope.keys),items=group.items.filter(item=>keys.has(item.key));
 return {primary:`Addendum ${scope.number} · ${items.length} new/updated ${items.length===1?'file':'files'} · ${sizeLabel(items.reduce((total,item)=>total+(item.size||0),0))} source size`,secondary:'Full release: '+full};
}
const closedUploadPanels=new Set();
function uploadPanel(pack){
 const job=pack.upload;if(!job)return null;
 const preparation=data.active&&job.state==='preparing'&&data.job?.action==='package'&&(data.preparations?.[data.job.release_key]?.packages||[]).includes(pack)?data.job:null;
 const panel=document.createElement('details');panel.className='upload-panel';panel.open=!closedUploadPanels.has(job.id);
 panel.ontoggle=()=>{if(!panel.isConnected)return;if(panel.open)closedUploadPanels.delete(job.id);else closedUploadPanels.add(job.id)};
 const live=['queued','preparing','uploading','verifying','conversation'].includes(job.state);
 const stage=preparation?(preparation.phase==='repacking'?'Compressing archive':String(preparation.phase||'Preparing archive').replaceAll('_',' ')):job.state;
 const heading=document.createElement('summary'),icon=text('span',live?'':job.state==='complete'?'✓':'!');if(live)icon.className='upload-spinner';heading.append(icon,text('strong',(preparation?'Release preparation · ':'Release upload · ')+(stage||'unknown')));panel.append(heading);
 const body=document.createElement('div');body.className='upload-body';body.append(text('p',(preparation?.message||job.message)||''));
 if(preparation){const bar=document.createElement('progress');bar.max=preparation.expected||1;if(preparation.expected)bar.value=preparation.bytes||0;bar.setAttribute('aria-label','Release preparation progress');const percent=preparation.expected?Math.min(100,Math.floor(100*(preparation.bytes||0)/preparation.expected)):null;body.append(bar,text('strong',percent===null?'Preparing…':percent+'%'));}
 if(preparation?.progress_unit==='bytes'){body.append(text('small',`${sizeLabel(preparation.bytes||0)} / ${sizeLabel(preparation.expected||0)} · ${(preparation.speed_mbps||0).toFixed(1)} MB/s`));if(preparation.file_total)body.append(text('small',`File ${preparation.file_index} of ${preparation.file_total}`));}
 if(job.can_finish){const finish=text('button','Retry completion');finish.onclick=()=>act('upload',{retry_completion:job.id});body.append(text('p','Files are already delivered. Retry only the bot’s final confirmation.'),finish);}
 if(job.state==='queued'){
  const remove=text('button','Remove from queue');remove.className='secondary';remove.onclick=()=>act('upload',{cancel_queued:job.id});body.append(remove);
  if(!Object.values(data.preparations||{}).some(p=>p.upload_active)){const resume=text('button','Resume upload queue');resume.onclick=()=>act('upload',{resume_queue:true});body.append(resume)}
 }
 if(live&&job.state!=='queued'&&!preparation){const metrics=document.createElement('div');metrics.className='upload-metrics';const bar=document.createElement('progress');bar.max=job.total||1;if(job.total)bar.value=job.bytes||0;bar.setAttribute('aria-label','Total upload progress');metrics.append(bar,text('strong',(job.speed_mbps||0).toFixed(1)+' MB/s'));body.append(metrics,text('small',sizeLabel(job.bytes||0)+' / '+sizeLabel(job.total||0)+' uploaded'));}
 for(const f of job.files||[]){const row=document.createElement('div');row.className='upload-file';row.append(text('span',f.name||''),text('small',sizeLabel(f.size||0)+' · '+f.state));if(['uploading','verifying'].includes(f.state)){const bar=document.createElement('progress');bar.max=f.size||1;bar.value=f.uploaded||0;bar.setAttribute('aria-label',(f.name||'File')+' upload progress');row.append(bar)}body.append(row)}
 panel.append(body);return panel;
}
function storagePanel(pack){
 const job=pack.storage;if(!job)return null;
 const panel=document.createElement('div');panel.className='upload-panel storage-panel';panel.append(text('strong','Storage preparation'),text('p',job.message||job.state));
 if(job.stored_bytes!=null)panel.append(text('small',`Archive size: ${sizeLabel(job.upload_bytes)} → ${sizeLabel(job.stored_bytes)}`));
 if(job.state==='queued'&&job.task_id){const cancel=text('button','Remove storage retry from queue');cancel.className='secondary';cancel.onclick=()=>act('upload',{cancel_queued:job.task_id});panel.append(cancel);}
 if(job.state==='running'){const bar=document.createElement('progress');bar.setAttribute('aria-label','Storage preparation progress');bar.max=job.total||100;if(job.total)bar.value=job.bytes||0;else bar.removeAttribute('value');panel.append(bar,text('small',job.phase==='converting_meshes'?`${job.bytes||0} / ${job.total||0} meshes · ${job.seconds||0}s on current file`:job.total?`${Math.round(100*(job.bytes||0)/job.total)}%`:''));const stop=text('button','Stop storage');stop.className='secondary';stop.onclick=()=>act('upload',{stop_storage:pack.id});panel.append(stop);}
 if(job.state==='warning'||job.cleanup_warning){const retry=text('button','Retry storage only');retry.className='secondary';retry.onclick=()=>act('upload',{retry_storage:pack.id});panel.append(retry);if(job.cleanup_warning)panel.append(text('small',job.cleanup_warning));}
 return panel;
}
function workflowStep(button,number,state,label){
 const step=document.createElement('div');step.className='workflow-step';step.dataset.state=state;
 const heading=document.createElement('div');heading.className='workflow-heading';
 const marker=text('span',state==='done'?'✓':state==='blocked'?'—':String(number));marker.className='workflow-marker';marker.setAttribute('aria-hidden','true');
 heading.append(marker,text('strong',state==='done'?'Done':state==='running'?'In progress':state==='blocked'?'Blocked':number===1?button.textContent:'Ready'));
 step.title=label;step.append(heading,button);return step;
}
function releaseStatus(group){
 const lifecycle=data.release_lifecycle?.[group.key],prep=data.preparations?.[group.key],collage=data.collages?.[group.key];
 if(group.items.some(i=>i.storage_unavailable))return 'Storage unavailable';
 if(!data.active&&group.items.some(i=>i.missing_files?.length))return 'Files missing · Re-download release';
 if(lifecycle?.finished)return 'Released';
 const percent=(done,total)=>total>0?' · '+Math.min(100,Math.floor(100*(done||0)/total))+'%':'';
 const packages=prep?.packages||[],uploading=packages.find(p=>['queued','preparing','uploading','verifying','conversation'].includes(p.upload?.state));
 const storing=packages.find(p=>p.storage?.state==='running');if(storing)return 'Preparing storage copy'+percent(storing.storage.bytes,storing.storage.total);
 if(packages.some(p=>p.storage?.state==='warning'||p.storage?.cleanup_warning))return 'Storage needs attention · Upload retained';
 if(uploading){if(uploading.upload.state==='preparing'&&data.active&&data.job?.action==='package'&&data.job.release_key===group.key)return (data.job.phase==='repacking'?'Compressing archive':'Preparing archive')+percent(data.job.bytes,data.job.expected);return uploading.upload.state==='queued'?(uploading.upload.message||'Queued'):uploading.upload.state==='conversation'?'Bot conversation · '+(uploading.upload.message||'Waiting for reply'):uploading.upload.state==='preparing'?'Preparing upload':(uploading.upload.state==='verifying'?'Verifying upload':'Uploading')+percent(uploading.upload.bytes,uploading.upload.total);}
 if(data.active&&data.job?.release_key===group.key){
  const job=data.job,phase={remote_waiting:'Waiting for processing worker',remote_staging:'Staging on processing worker',remote_returning:'Returning worker output',remote_processing:'Processing on worker',starting:'Starting',downloading:'Downloading',unpacking:'Unpacking archives',cleaning_stls:'Cleaning STLs',processing_pdfs:'Cleaning PDFs',processing_metadata:'Removing timestamp metadata',converting_meshes:'Converting meshes',repacking:'Compressing archive',verifying_archive:'Verifying archive',verifying_inputs:'Verifying files',extracting:'Extracting images',moving:'Moving files'}[job.phase]||(job.action==='prepare_images'?'Preparing images':job.action==='package'?'Making release':'Processing release');
  return phase+(job.cleaner_total?` · ${job.cleaner_done||0}/${job.cleaner_total} files`:'')+percent(job.bytes,job.expected)+(job.image_total!=null?` · ${job.image_count||0}/${job.image_total} images`:'');
 }
 if(group.recorded<group.items.length&&data.existing_releases?.[group.key]?.recorded)return `${data.existing_releases[group.key].recorded} recorded · ${group.items.length-group.recorded} new/updated`;
 if(group.recorded<group.items.length&&data.managed_releases?.[group.key]?.available)return 'Managed release · '+data.managed_releases[group.key].archives.length+' existing archive(s)';
 if(group.recorded<group.items.length)return `${group.recorded}/${group.items.length} downloaded`;
 const issued=new Set(prep?.keys||[]),fresh=group.items.some(i=>i.completed&&!issued.has(i.key));
 const made=prep?.number>=0&&!fresh&&!prep.pending;
 if(made){
  const pending=packages.filter(p=>!p.published);
  if(pending.length&&pending.every(p=>p.upload?.state==='complete'))return 'Awaiting publication';
  if(pending.some(p=>['failed','error','stopped','interrupted'].includes(p.upload?.state)))return 'Upload incomplete · Retry upload';
  return 'Archive ready · Upload release';
 }
 if(!collage?.ready)return group.items.every(i=>i.images_checked)?'No images · Download from MMF':'Extract images';
 if(!collage?.valid)return 'Images ready · Create collage';
 return prep?.pending?'Archive incomplete · Retry packaging':lifecycle?.published?'Collage ready · Make addendum':'Collage ready · Make release';
}
function confirmReleasedModal(pack){
 const dialog=document.createElement('dialog');dialog.className='release-dialog';dialog.setAttribute('aria-labelledby','confirm-release-title');
 const title=text('h2','Confirm publication');title.id='confirm-release-title';
 dialog.append(title,text('p',pack.title),text('p','Confirm only after the bot has successfully published this release. An upload to your release channel alone is not publication.'),text('p','This marks the prepared release as finished and removes its unchanged source archives. The final release archive, collage, images and download history are kept.'));
 const error=text('p','');error.className='error';error.setAttribute('role','alert');error.hidden=true;dialog.append(error);
 const actions=document.createElement('div');actions.className='actions';const cancel=text('button','Cancel');cancel.className='secondary';const confirm=text('button','Confirm published');actions.append(cancel,confirm);dialog.append(actions);document.body.append(dialog);
 let pending=false;cancel.onclick=()=>dialog.close();dialog.onclose=()=>dialog.remove();
 dialog.onclick=e=>{if(e.target===dialog){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close()}};
 confirm.onclick=async()=>{if(pending)return;pending=true;confirm.disabled=true;confirm.textContent='Saving confirmation…';cancel.textContent='Close';error.hidden=true;const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),20000);try{await request('released',{preparation_id:pack.id,attempt_id:pack.upload.id,confirmed:true},{signal:controller.signal});dialog.close();await refresh(false,true);}catch(e){error.textContent=e.name==='AbortError'?'The server did not respond in time. Your confirmation may already be saved. Close this dialog and refresh the release status before retrying.':e.message;error.hidden=false;}finally{clearTimeout(timer);pending=false;confirm.disabled=false;confirm.textContent='Confirm published';}};
 dialog.showModal();cancel.focus();
}
function defaultReleaseMode(group,pack=null){
 const prep=data.preparations?.[group.key];
 const current=pack||(!prep?.pending&&group.items.every(i=>(prep?.keys||[]).includes(i.key))?(prep?.packages||[]).filter(p=>p.id).at(-1):null);
 return current?.channel_uploaded?'bot':'pad';
}
function releaseModal(group,pack=null){
 const dialog=document.createElement('dialog');dialog.className='release-dialog';dialog.setAttribute('aria-labelledby','release-dialog-title');
 const title=text('h2','Make release');title.id='release-dialog-title';dialog.append(title,text('p',group.creator+' · '+(pack?.title||group.name)));
 if(pack?.storage?.state==='complete'&&pack.draco?.converted?.length)dialog.append(text('p','The local archive has been converted for storage. A direct re-upload sends that stored version. Releasing through the bot reuses a verified release-channel upload when available.'));
 const form=document.createElement('form');form.method='dialog';
 const label=(caption,node)=>{const l=text('label',caption);if(!node.hasAttribute('aria-label'))node.setAttribute('aria-label',caption);l.append(node);return l};
 const mode=document.createElement('select');mode.setAttribute('aria-label','Release action');mode.append(new Option('Upload to my release channel','pad'),new Option('Release through a bot','bot'),new Option('Just mark as finished','finished'));form.append(label('What would you like to do?',mode));
 mode.value=defaultReleaseMode(group,pack);
 const botFields=document.createElement('div'),saved=data.release_bot_settings||{};
 const bot=document.createElement('input');bot.value=saved.destination||'';bot.placeholder='@your_release_bot';
 const creator=document.createElement('input');creator.value=group.creator;
 const profile=document.createElement('select');profile.append(new Option('Eve · monthly / Welcome Pack / Loyalty','eve'),new Option('Custom conversation','custom'));profile.value=saved.profile||'eve';
 const namedCollection=group.items[0]?.release_type==='collection';
 if(namedCollection){profile.options[0].disabled=true;profile.value='custom';botFields.append(text('p','This ongoing collection has no monthly release target. Configure its exact bot category using Custom conversation, or upload to your release channel.'));}
 if(group.items[0]?.release_type==='loyalty')botFields.append(text('p','Eve selects the creator’s Loyalty category and appends to an existing release. Older channel uploads with incompatible filenames are replaced once with correctly named uploads; correctly named uploads are reused. Local archives remain unchanged.'));
 botFields.append(label('Bot username',bot),label('Creator name in the bot',creator),label('Conversation',profile));
 const custom=document.createElement('div'),before=document.createElement('textarea'),after=document.createElement('textarea'),success=document.createElement('input');
 before.rows=4;after.rows=3;before.value=(saved.before||[]).join('\n');after.value=(saved.after||[]).join('\n');success.value=saved.success||'';
 before.placeholder='send: /start\nclick: {creator}\nclick: {month}\nwait: Upload files';after.placeholder='click: Complete';success.placeholder='Upload done and saved.';
 custom.append(text('p','Use one step per line: send: message, click: exact button text, or wait: reply text. Placeholders: {creator}, {month}, {title}. Configure the exact sequence used by your bot.'),label('Before sending files',before),label('After sending files',after),label('Final success reply',success));botFields.append(custom);form.append(botFields);
 const explanation=text('p',''),error=text('p','');error.className='error';error.setAttribute('role','alert');form.append(explanation,error);
 const actions=document.createElement('div');actions.className='actions';const cancel=text('button','Cancel');cancel.type='button';cancel.className='secondary';cancel.onclick=()=>dialog.close();const submit=text('button','Continue');submit.type='submit';actions.append(cancel,submit);form.append(actions);dialog.append(form);document.body.append(dialog);
 const update=()=>{botFields.hidden=mode.value!=='bot';custom.hidden=profile.value!=='custom';const blocked=mode.value!=='finished'&&(!pack&&(!data.collages?.[group.key]?.valid||group.recorded!==group.items.length));submit.disabled=blocked;explanation.textContent=blocked?'Download all release files and save a collage before uploading. You can still mark an externally published release as finished.':mode.value==='finished'?'Records these file versions as finished. New or updated files reopen the release. Files are retained.':mode.value==='bot'?'Uploads to Your Telegram Release Channel first, then forwards the collage and archives anonymously to the bot. Reuses an existing verified channel upload. Runs the bot conversation and marks the release finished only after confirmation.':'Builds the archive if needed, then uploads the collage and archives to Your Telegram Release Channel. Publication is confirmed separately.';submit.textContent=mode.value==='finished'?'Mark as finished':mode.value==='bot'?'Release through bot':'Build and upload';};mode.onchange=profile.onchange=update;update();
 let pending=false;dialog.oncancel=e=>{if(pending)e.preventDefault()};dialog.onclick=e=>{if(e.target===dialog&&!pending){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close()}};dialog.onclose=()=>dialog.remove();
 form.onsubmit=async e=>{e.preventDefault();if(pending||submit.disabled)return;pending=true;submit.disabled=cancel.disabled=true;error.textContent='';try{await request('release',{release_key:group.key,preparation_id:pack?.id,keys:[...new Set(group.items.map(i=>i.key))].sort(),mode:mode.value,confirmed:mode.value==='finished',bot:bot.value,creator:creator.value,profile:profile.value,before:before.value,after:after.value,success:success.value});dialog.close();expandedReleases.add(group.key);await refresh(false,true);}catch(e){error.textContent=e.message;}finally{pending=false;cancel.disabled=false;update();}};
 dialog.showModal();
}
function cleanupPanel(pack){
 const job=pack.source_cleanup,panel=document.createElement('section');panel.className='upload-panel';
 panel.append(text('strong',pack.title+' · Source cleanup'));
 const body=document.createElement('div');body.className='upload-body';body.append(text('p',job.message||'Source cleanup queued.'));
 const bar=document.createElement('progress');bar.max=job.total||1;if(job.total)bar.value=job.bytes||0;bar.setAttribute('aria-label','Source verification progress');body.append(bar);
 body.append(text('p',job.current_file||'Waiting to start'),text('small',`${sizeLabel(job.bytes||0)} / ${sizeLabel(job.total||0)} checked · ${(job.speed_mbps||0).toFixed(1)} MB/s`),text('p',`${job.checked_files||0} / ${job.total_files||0} files checked · ${job.removed_files||0} / ${job.source_files||0} sources removed`));panel.append(body);return panel;
}
function queue(){
 const groups=releaseGroups();let scrollToRelease=null;
 if(returnRelease&&groups.some(g=>g.key===returnRelease)){
  const filter=queueReturn.get('filter');if(['all','done','pending'].includes(filter))$('filter').value=filter;
  const finished=!!data.release_lifecycle?.[returnRelease]?.finished;
  if(($('filter').value==='done'&&!finished)||($('filter').value!=='all'&&$('filter').value!=='done'&&finished))$('filter').value='all';
 }
 const rows=groups.filter(g=>$('filter').value==='all'||($('filter').value==='done'?data.release_lifecycle?.[g.key]?.finished:!data.release_lifecycle?.[g.key]?.finished));
 if(returnRelease){const index=rows.findIndex(g=>g.key===returnRelease);if(index>=0){page=Math.floor(index/20);expandedReleases.add(returnRelease);scrollToRelease=returnRelease;returnRelease=null;}}
 page=Math.min(page,Math.max(0,Math.ceil(rows.length/20)-1));
 refreshVisibleFiles(rows.slice(page*20,page*20+20).filter(g=>!data.release_lifecycle?.[g.key]?.finished).map(g=>g.key));
 const signature=JSON.stringify([data.existing_releases,data.managed_releases,data.items,data.preparations,data.collages,data.release_lifecycle,data.active,data.job?.action,data.job?.release_key,data.job?.phase,data.job?.bytes,data.job?.expected,data.job?.image_count,data.job?.image_total,data.job?.cleaner_file,data.job?.cleaner_done,$('filter').value,page]);if(signature===queueSignature)return;queueSignature=signature;$('queue').replaceChildren();
 for(const prep of Object.values(data.preparations||{}))for(const pack of prep.packages||[])if(['queued','running','pending'].includes(pack.source_cleanup?.state))$('queue').append(cleanupPanel(pack));
 for(const group of rows.slice(page*20,page*20+20)){
  const details=document.createElement('details');details.id='release-'+group.key;details.style.scrollMarginTop='16px';details.className='release-row'+(group.items.some(i=>i.missing_files?.length)?' missing-files':'');details.open=expandedReleases.has(group.key);details.ontoggle=()=>{if(!details.isConnected)return;if(details.open)expandedReleases.add(group.key);else expandedReleases.delete(group.key)};
  const summary=document.createElement('summary'),heading=document.createElement('span');heading.className='release-heading';const creatorLabel=text('small',group.creator);creatorLabel.prepend(ArtistProfiles.badge(group.creator,{compact:true}));heading.append(text('strong',group.name),creatorLabel);
  const info=document.createElement('span');info.className='release-info';const sizeSummary=releaseSizeSummary(group,data.collages?.[group.key]?.scope);info.append(text('span',sizeSummary.primary));if(sizeSummary.secondary)info.append(text('small',sizeSummary.secondary));
  const first=group.items[0];const folderLabel=text('small',(first.release_folder||group.name)+(first.release_month_basis==='created_at'?' · from MMF creation date':first.release_month_basis==='delivery_at'?' · from MMF delivery date':first.release_month_basis==='published_at'?' · from publication date':''));folderLabel.title=folderLabel.textContent;info.append(folderLabel);
  info.append(text('small',({monthly:'Monthly release',welcome_pack:'Welcome pack',loyalty:'Ongoing loyalty collection',collection:'Named collection'})[first.release_type]||'Release'));
  const lifecycle=data.release_lifecycle?.[group.key];const status=text('span',releaseStatus(group));status.className='release-status '+(group.items.some(i=>i.missing_files?.length)?'missing':lifecycle?.finished?'recorded':'');summary.append(heading,info,status);details.append(summary);
  if(first.release_folder){
   const prep=data.preparations?.[group.key],issued=new Set(prep?.keys||[]),fresh=group.items.filter(i=>i.completed&&!issued.has(i.key));
   const actions=document.createElement('div');actions.className='actions';actions.style.padding='12px 18px';
   const offerGallery=group.recorded===group.items.length&&group.items.every(i=>i.images_checked)&&!data.collages?.[group.key]?.ready;
   const prepare=text('button',offerGallery?'Download images from MMF':'Extract images');prepare.disabled=data.active||!group.recorded;prepare.title=offerGallery?'Download gallery images from MMF for this release.':'Extract release images without creating an archive.';prepare.onclick=()=>act(offerGallery?'images':'prepare',{release_key:group.key});
   const additionalImages=text('button','Get additional images from MMF');additionalImages.className='secondary';additionalImages.disabled=data.active||!group.recorded;additionalImages.onclick=()=>act('images',{release_key:group.key});
   const button=text('button',prep?.pending?'Retry '+prep.pending:prep&&prep.number>=0?`Make Addendum ${prep.number+1}`:'Make release');
   button.disabled=(prep?.packages||[]).some(p=>['queued','preparing','uploading','verifying','conversation'].includes(p.upload?.state));
   button.onclick=()=>releaseModal(group);
   const collage=data.collages?.[group.key];
   button.title='Choose channel delivery, a bot conversation, or mark this release as finished.';
   const collageButton=text('button',collage?.pending?'Checking saved images…':collage?.exists?'Edit collage':'Create collage');collageButton.className='secondary';collageButton.disabled=!collage?.ready||collage?.pending;
   collageButton.title=collage?.ready?'Open this release in the collage editor.':'The release_images folder must contain images. Download and extract release images first.';
   collageButton.onclick=()=>{location.href='/collages?'+new URLSearchParams({folder:collage.folder,month:collage.release,return_queue:'mmf',return_release:group.key,return_filter:$('filter').value,...(collage.scope?{batch:collage.scope.id,provider:collage.scope.provider}:{}),...(!collage.exists?{autofill:'1'}:{})})};
   if(collage?.scope){actions.append(text('small',`${collage.scope.number?'Addendum '+collage.scope.number:'First package'} · ${collage.scope.keys.length} new or updated files · Select images for this batch only.`));}
   const jobHere=data.active&&data.job?.release_key===group.key;
   const preparing=jobHere&&data.job?.action==='prepare_images',packaging=jobHere&&data.job?.action==='package';
   const made=prep?.number>=0&&!fresh.length&&!prep.pending&&group.recorded===group.items.length;
   const workflow=document.createElement('div');workflow.className='release-workflow';workflow.setAttribute('role','group');workflow.setAttribute('aria-label','Release workflow');
   const managed=data.managed_releases?.[group.key];
   const downloaded=group.recorded===group.items.length&&!group.items.some(i=>i.missing_files?.length);
   const downloading=jobHere&&['download','redownload','resume'].includes(data.job?.action);
   const download=text('button',downloaded?'Downloaded':managed?.available?'Download MMF sources':'Download');download.disabled=data.active||!data.connected||downloaded||group.items.some(i=>i.storage_unavailable);
   download.onclick=()=>{expandedReleases.add(group.key);act(group.items.some(i=>i.missing_files?.length)?'redownload':'download',{release_key:group.key})};
   const steps=[workflowStep(download,1,downloading?'running':downloaded||managed?.available?'done':download.disabled?'blocked':'ready',downloading?'Downloading this release…':downloaded?'Release files downloaded':managed?.available?'Already recorded by the organizer. Download MMF sources only if needed; their file versions are tracked separately.':'Download files for this release only'),
    workflowStep(prepare,2,preparing?'running':collage?.ready?'done':prepare.disabled?'blocked':'ready',preparing?'Extracting release images…':collage?.ready?'Release images available':!group.recorded?'Download release files first':data.active?'Wait for the current MMF task':'Extract images for the collage'),
    workflowStep(collageButton,3,collage?.valid?'done':collageButton.disabled?'blocked':'ready',collage?.valid?'Saved collage available':!collage?.ready?'Prepare release images first':'Choose images and save the collage')];
   if(first.release_folder){
    if(made)button.textContent='Make release';
    steps.push(workflowStep(button,4,packaging?'running':made?'done':button.disabled?'blocked':'ready',packaging?'Building the archive…':made?'Release archive ready':group.recorded!==group.items.length?'Download remaining files first':!collage?.valid?'Save a valid collage first':data.active?'Wait for the current MMF task':'Build the release archive'));
   }
   if(managed?.available){const note=text('small',`Managed archive${managed.archives.length===1?'':'s'}: ${managed.archives.map(a=>a.filename).join(', ')}${managed.images_checked?' · Images extracted':''}`);steps[0].append(note);}
   const existing=data.existing_releases?.[group.key];
   if(existing?.recorded){const note=text('small',`${existing.recorded} files already recorded in existing archives`);note.title=(existing.directories||[]).join('\n');steps[0].append(note);}
   if(!offerGallery)steps[1].append(additionalImages);
   steps.forEach((step,index)=>{if(index){const arrow=text('span','→');arrow.className='workflow-arrow';arrow.setAttribute('aria-hidden','true');workflow.append(arrow)}workflow.append(step)});actions.append(workflow);
   if(prep?.directory)actions.append(text('small','Prepared: '+prep.title+' · '+prep.directory));
   else if(first.release_folder)actions.append(text('small','Creates a 7-Zip set using your configured compression and part size. Later additions get numbered addenda.'));
   for(const pack of prep?.packages||[]){
    const stored=storagePanel(pack);if(stored)actions.append(stored);
    if(pack.draco){
     const report=pack.draco,box=document.createElement('details');box.append(text('summary',`Mesh conversion · ${report.converted.length} converted · ${report.skipped.length} kept · ${sizeLabel(report.input_bytes)} → ${sizeLabel(report.output_bytes)} (mesh files)`));
     if(report.already_target)box.append(text('p',`${report.already_target} files already in the target format were kept unchanged.`));
     for(const item of report.converted){const precision=item.position_bits===0?'Preserve geometry':item.position_bits?`${item.position_bits} bits`:'Decoded to STL';box.append(text('p',`${item.output}: ${precision}${item.support?' · '+item.support.reason:''}`));}
     for(const item of report.skipped)box.append(text('p',item.name+': '+item.reason));
     if(report.nested_archives_unchanged?.length)box.append(text('p',`${report.nested_archives_unchanged.length} nested archives left unchanged.`));
     actions.append(box);
    }
    const upload=text('button',pack.attempted&&pack.upload?.state!=='needs_review'?'Re-upload':'Upload release');
    upload.disabled=['queued','preparing','uploading','verifying','conversation'].includes(pack.upload?.state);upload.title=pack.title;
    upload.onclick=()=>releaseModal(group,pack);
    actions.append(upload);
    if(pack.published)actions.append(text('small','✓ Released · '+pack.title));
    else if(pack.upload?.state==='complete'){
     const finish=text('button','Confirm released');finish.className='secondary';finish.title='Record completion after the release bot confirms publication.';
     finish.onclick=()=>confirmReleasedModal(pack);actions.append(finish);
    }
    if(pack.source_cleanup&&['queued','running','warning'].includes(pack.source_cleanup.state)){const note=text('small',pack.source_cleanup.message||'Source cleanup is running in the background.');if(pack.source_cleanup.state==='warning')note.className='error';actions.append(note);}
   }
   details.append(actions);
   for(const pack of prep?.packages||[]){const progress=uploadPanel(pack);if(progress)details.append(progress);}
  }
  const box=document.createElement('div');box.className='release-files table';const table=document.createElement('table'),head=document.createElement('thead'),header=document.createElement('tr');for(const label of ['File','Size','Status'])header.append(text('th',label));head.append(header);table.append(head);const body=document.createElement('tbody');
  for(const item of group.items){
   const row=document.createElement('tr'),name=document.createElement('td');if(item.missing_files?.length)row.className='missing-file';name.append(text('span',item.filename));if(item.object_name&&item.object_name!==group.name)name.append(text('small',item.object_name));row.append(name,text('td',sizeLabel(item.size)));row.append(text('td',item.missing_files?.length?'Archive missing':item.completed?'Downloaded':'Ready'));body.append(row)
  }
  table.append(body);box.append(table);details.append(box);
  const retryActions=document.createElement('div');retryActions.className='actions';retryActions.style.padding='12px 18px';
  const retry=text('button','Re-download release');retry.className='secondary';retry.disabled=data.active||!data.connected;retry.title='Download fresh copies of this release. Existing history, images and collage are retained.';
  retry.onclick=()=>{expandedReleases.add(group.key);act('redownload',{release_key:group.key})};retryActions.append(retry);details.append(retryActions);
$('queue').append(details)
 }
 $('page').textContent=rows.length?`${page+1} / ${Math.ceil(rows.length/20)} · ${rows.length} releases`:'No releases to show';$('previous').disabled=page===0;$('next').disabled=(page+1)*20>=rows.length;
 if(scrollToRelease)requestAnimationFrame(()=>document.getElementById('release-'+scrollToRelease)?.scrollIntoView({block:'start'}));
}
function render(reset=false){$('connection').hidden=data.connected;$('sub-count').textContent=`${data.settings.subscriptions.length} subscribed · ${data.creators.length} artists`;
 $('folders').replaceChildren(...data.folders.map(f=>new Option(f,f)));if(reset||!draft.length&&!dirty){draft=structuredClone(data.settings.subscriptions);artists()}
 for(const id of ['check','download','resume'])$(id).disabled=data.active||!data.connected||dirty;
 $('check-older').hidden=!data.check_window;$('check-older').disabled=data.active||!data.connected||dirty;
 $('check-window').hidden=!data.check_window;
 if(data.check_window)$('check-window').textContent=`Routine scans cover ${data.check_window.from_month} onwards and ongoing or undated collections. Check older releases manually for earlier additions.`;
 $('resume').disabled ||= !data.resumable;
 $('download').disabled ||= !data.counts.available||!data.checked_at;$('stop').disabled=!data.active;$('save').disabled=!dirty||data.active;changed();
 const checking=data.active&&data.job.action==='check';
 const diskMessages=[],disk=data.storage;
 if(disk?.low)diskMessages.push(`Local staging drive nearly full: ${(disk.free/1024**3).toFixed(1)} GiB free.`);
 if(disk?.destination?.error)diskMessages.push(disk.destination.error);
 else if(disk?.destination?.low)diskMessages.push(`Final destination nearly full: ${(disk.destination.free/1024**3).toFixed(1)} GiB free.`);
 if(/not enough (?:space|local|destination)|no space left/i.test(data.job?.message||''))diskMessages.push(data.job.message);
 $('disk-space-warning').hidden=!diskMessages.length||document.documentElement.dataset.artistView==='true';$('disk-space-warning').textContent=diskMessages.join(' ');
 const pending=data.availability_claimed?[]:data.items.filter(i=>!i.completed);
 window.renderDownloadAvailability($('availability'),{
  files:pending.length,releases:new Set(pending.map(i=>i.release_key)).size,creators:new Set(pending.map(i=>i.creator_id)).size,
  checked_at:data.checked_at,next_check_at:data.next_check_at,interval_seconds:data.interval_hours*3600,
  checking,deferred:data.active&&!checking&&Date.now()/1000>=data.next_check_at,claimed:data.availability_claimed,
  subscribed:data.settings.subscriptions.length,errors:data.job.action==='check'&&['error','interrupted'].includes(data.job.phase)?(data.job.errors?.length?data.job.errors:['Incomplete check']):[],
  connection_message:!data.connected?'Connect your MMF account to check for downloads.':''
 });

 const job=data.job;const completedCheck=!data.active&&job.action==='check'&&job.phase==='complete'&&!job.errors?.length&&!job.warnings?.length;$('job').hidden=!job.phase||completedCheck;$('job-message').textContent=job.message||'';$('job-message').classList.toggle('error',['error','interrupted'].includes(job.phase));$('progress').hidden=!data.active;if(job.expected>0)$('progress').value=Math.min(100,100*(job.bytes||0)/job.expected);else if(job.total>0)$('progress').value=Math.min(100,100*(job.done||0)/job.total);else $('progress').removeAttribute('value');$('metrics').textContent=[job.phase==='converting_meshes'?`Meshes ${job.mesh_done||0} / ${job.mesh_total||0} · ${job.mesh_seconds||0}s on current file`:job.phase==='cleaning_stls'?`Cleaning STL ${job.cleaner_index||0} of ${job.cleaner_total||0}`:job.phase==='processing_pdfs'?'Processing PDF footer stamps':job.phase==='processing_metadata'?`Removing timestamps · ${job.file_index||0} of ${job.file_total||0} files`:job.phase,job.phase==='cleaning_stls'?`${job.cleaner_done||0} completed · ${job.cleaner_seconds||0}s on current file`:'',job.image_total!=null?`${job.image_count||0} / ${job.image_total} images`:'',data.active&&job.expected&&job.progress_unit!=='files'?((job.progress_unit==='percent'||['unpacking','repacking','verifying_archive'].includes(job.phase))?`${job.bytes||0}%`:`${((job.bytes||0)/1e6).toFixed(1)} / ${(job.expected/1e6).toFixed(1)} MB`):'',data.active&&job.speed_mbps?`${job.speed_mbps} MB/s`:''].filter(Boolean).join(' · ');$('errors').replaceChildren(...(job.errors||[]).map(e=>{const p=text('p',`${e.creator} · ${e.release}: ${e.error}`);p.className='error';return p}));for(const warning of job.warnings||[])$('errors').append(text('p','Warning: '+warning));queue();
}
let stateRequest=0,progressApplied=0;
async function refresh(reset=false,afterAction=false){
 if(inFlight){if(afterAction){await inFlight;return refresh(reset,true)}return inFlight}
 const sequence=++stateRequest;
 const task=(async()=>{try{
  const next=await request(''),oldActive=data?.active,oldCreators=JSON.stringify(data?.creators);
  // A slow full-state response must not restore an older upload/button state.
  if(data&&progressApplied>sequence)for(const key of ['job','active','preparations'])next[key]=data[key];
  progressApplied=Math.max(progressApplied,sequence);
  data=next;render(reset||oldActive!==data.active&&!dirty);if(oldCreators!==JSON.stringify(data.creators))artists();
  if(oldActive&&!data.active)window.dispatchEvent(new Event('download-history-changed'));
 }catch(e){notice(e.message,true)}})();
 inFlight=task;try{await task}finally{if(inFlight===task)inFlight=false}
}
let fileStatusPending=false,lastFileStatus=0,lastVisibleFiles='';
async function refreshVisibleFiles(keys){if(window.activitiesEnabled===false)return;const signature=JSON.stringify(keys);if(!keys.length||fileStatusPending||(signature===lastVisibleFiles&&Date.now()-lastFileStatus<10000))return;fileStatusPending=true;lastFileStatus=Date.now();lastVisibleFiles=signature;try{await request('file-status',{release_keys:keys})}catch{}finally{fileStatusPending=false}}
let progressInFlight=false;
async function refreshProgress(){if(!data||progressInFlight)return;progressInFlight=true;const sequence=++stateRequest;try{const update=await request('progress',undefined,{signal:AbortSignal.timeout(5000)});if(sequence>=progressApplied){const wasActive=data.active;progressApplied=sequence;Object.assign(data,update);render(false);if(wasActive&&!data.active)window.dispatchEvent(new Event('download-history-changed'));}}catch(e){/* Full refresh reports connection errors; keep the last known progress. */}finally{progressInFlight=false}}
async function act(action,payload={}){try{notice('Working…');await request(action,payload);notice(action==='save'?'Subscriptions saved.':'');if(action==='save'){dirty=false}await refresh(action==='save'||action==='login',true)}catch(e){notice(e.message,true)}}
$('save').onclick=()=>act('save',{revision:data.settings.revision,subscriptions:draft});for(const action of ['check','download','resume','stop'])$(action).onclick=()=>act(action);
 $('check-older').onclick=()=>act('check',{check_scope:'older'});
$('search').oninput=()=>{artistPage=0;artists()};$('subscription-filter').onchange=()=>{artistPage=0;artists()};$('artists-previous').onclick=()=>{artistPage--;artists()};$('artists-next').onclick=()=>{artistPage++;artists()};$('filter').onchange=()=>{page=0;queue()};$('previous').onclick=()=>{page--;queue()};$('next').onclick=()=>{page++;queue()};refresh(true).then(refreshCreators);let lastRefresh=0;setInterval(()=>{const now=Date.now();if(now-lastRefresh>=(data?.active?10000:3000)){lastRefresh=now;refresh()}refreshProgress()},500);
})();
