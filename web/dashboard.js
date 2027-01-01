async function api(path, data) {
  const response=await fetch(path,{cache:'no-store',...(data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})});
  const body=await response.json();if(!response.ok)throw Error(body.error||'Request failed');return body;
}
function savedSummary(){document.getElementById('saved-summary').textContent=`${savedSubscriptions.length} subscriptions saved · manual downloads only`;}
function applySaved(showSaved=false){
  selected={};for(const r of savedSubscriptions)selected[r.topic_url]=SelectionRules.migrate({...r,selection_version:2},inventory);
  try{localStorage.setItem('telegram-stl-selection',JSON.stringify(selected))}catch{}
  if(showSaved){search.value='';subscriptionFilter.value='subscribed'}
  render(showSaved);renderSelections();setSaveStatus(`Loaded ${savedSubscriptions.length} saved subscriptions.`);
}
document.getElementById('save-subscriptions').onclick=async()=>{
  if(!serverReady||saving||!hasSubscriptionChanges())return;
  const entries=Object.values(selected),allowed=new Set(all.map(r=>r.topic_url));
  for(const entry of entries){if(!entry.creator_folder?.trim())entry.creator_folder=SelectionRules.defaultFolder(entry.creator)}
  const bad=entries.find(r=>SelectionRules.validate(r,allowed));
  if(bad){setSaveStatus('Not saved: '+bad.creator+': '+SelectionRules.validate(bad,allowed),true);return}
  const snapshot=JSON.stringify(selected);saving=true;renderSelections();
  setSaveStatus('Saving subscriptions…');
  try{
    const data=await api('/api/subscriptions',{revision:serverRevision,config_revision:configRevision,subscriptions:entries.map(SelectionRules.exportRecord)});
    serverRevision=data.revision;savedSubscriptions=data.subscriptions;savedSummary();render();
    setSaveStatus(JSON.stringify(selected)===snapshot?'Subscriptions saved. Press Scan for new downloads when ready.':'Subscriptions saved, but you have newer unsaved edits.');
    refreshQueue();
  }catch(error){setSaveStatus('Not saved: '+error.message,true)}
  finally{saving=false;renderSelections()}
};
function bytes(value){if(value==null)return 'Size pending';const units=['B','KiB','MiB','GiB','TiB'];let i=0;while(value>=1024&&i<units.length-1){value/=1024;i++}return value.toFixed(i?1:0)+' '+units[i]}
function duration(value){if(value==null)return 'Timing unavailable';const secs=Math.max(0,Math.round(value));return secs<60?secs+' s':Math.floor(secs/60)+' min '+secs%60+' s'}
function speed(value){return value==null?'Speed unavailable':(value/1e6).toFixed(1)+' MB/s'}
function compactTransfer(file,details){
  const row=element('div');row.className='queue-file queue-file-compact';
  const name=element('strong',file.filename),info=element('span',details);info.className='transfer-summary';
  name.title=file.filename;info.title=details;if(file.creator)info.prepend(ArtistProfiles.badge(file.creator,{compact:true}));row.append(name,info);return row;
}
function activeTransfer(file,fields,done,total,label){
  const row=element('div');row.className='queue-file active-transfer';
  const name=element('strong',file.filename);name.title=file.filename;row.append(name);
  fields.forEach((text,index)=>{const detail=element('span',text);detail.className=index===0?'transfer-creator':'transfer-detail';detail.title=text;if(index===0&&file.creator)detail.prepend(ArtistProfiles.badge(file.creator,{compact:true}));row.append(detail)});
  const bar=element('progress');bar.max=100;bar.setAttribute('aria-label',file.filename+' '+label);progress(bar,done,total);row.append(bar);return row;
}
function receivedFile(file){return Boolean(file.download_finished_at)||(file.bytes_total>0&&file.bytes_downloaded>=file.bytes_total)}
function progress(bar,done,total){if(total>0){bar.value=Math.min(100,100*done/total)}else if(total===0){bar.value=0}else{bar.removeAttribute('value')}}
function runMessage(run){
  const message=String(run.message||'');
  const missing=message.match(/^ERROR = Missing volume : ([^\r\n]+)/m);
  if(missing)return 'Image extraction stopped: missing archive part '+missing[1]+'. Downloaded files have been kept locally.';
  return message;
}
function renderRunActivity(queue){
  const run=queue.run,state=queue.worker_state,ended=['completed','needs_review'].includes(state);
  document.getElementById('run-activity').dataset.active=String(queue.active);
  const phase=ended&&queue.completed_files<queue.total_files?'Download error · run incomplete':({starting:'Starting run',scanning:'Checking Telegram files',downloading:'Downloading file',extracting:'Extracting release images',copying:'Moving file to destination',completed:'Run complete',needs_review:'Run needs attention',failed:'Run stopped with an error',interrupted:'Run interrupted',stopped:'Run stopped'})[state]||'Ready';
  document.getElementById('run-phase').textContent=run.collage_phase?'Creating release collages':phase;
  let collageProgress=document.getElementById('download-collage-progress');
  if(!collageProgress){collageProgress=document.createElement('progress');collageProgress.id='download-collage-progress';collageProgress.style.width='100%';collageProgress.setAttribute('aria-label','Automatic collage progress');document.getElementById('run-activity').append(collageProgress)}
  collageProgress.hidden=!run.collage_phase;
  if(run.collage_phase){collageProgress.max=run.collage_total||1;if(run.collage_total>0)collageProgress.value=run.collage_done||0;else collageProgress.removeAttribute('value')}
  document.getElementById('run-phase').style.color=['failed','interrupted','needs_review'].includes(state)?'#a12632':'';
  const started=run.resumed_at||run.started_at;
  const seconds=started?(Date.parse(run.finished_at||new Date().toISOString())-Date.parse(started))/1000:null;
  document.getElementById('run-elapsed').textContent=seconds==null?'':(queue.active?'Elapsed: ':'Run duration: ')+duration(seconds);
  const scanning=state==='scanning';
  document.getElementById('run-detail').textContent=scanning?`${run.creators_checked||0} / ${run.creators_total||0} artists checked · ${run.message||'Checking new messages…'}${run.files_listed?' · '+run.files_listed+' new file records':''}`:state==='completed'&&queue.total_files===0?'No matching releases were queued for download.'+(run.warnings?.length?' Some entries could not be classified; review them below.':''):runMessage(run);
  if(state==='downloading'&&run.download_server&&!queue.scheduler)document.getElementById('run-detail').textContent+=' · Server: '+run.download_server;
  document.getElementById('review-summary').textContent=`Items needing review (${run.warnings?.length||0})`;
}
let resumableRunId=null,runRequestPending=false,queueDetailsShown=false;
let historyRunWasActive=false;
function revealQueue(){queueDetailsShown=true;document.getElementById('queue-details').hidden=false}
async function corruptFileAction(runId,fileId,ignore,restart=false){
  if(runRequestPending)return;
  runRequestPending=true;
  document.querySelectorAll('#corrupt-files button,#download-all,#download-detected,#resume-downloads,#restart-unfinished').forEach(button=>button.disabled=true);
  let errorMessage='';
  try{
    await api(ignore?'/api/run/ignore':'/api/run/resume',ignore?{run_id:runId,file_ids:[fileId]}:{run_id:runId,[restart?'restart_ids':'redownload_ids']:[fileId]});
  }catch(error){errorMessage=error.message}
  finally{runRequestPending=false;await refreshQueue();if(errorMessage)document.getElementById('run-detail').textContent=errorMessage}
}
let checkingProgressActive=false,checkingProgressBusy=false;
function renderCheckingProgress(availability){
    checkingProgressActive=!!availability.checking;
    document.getElementById('availability-progress-panel').hidden=!availability.checking;
    const checkProgress=availability.progress||{};
    document.getElementById('availability-current-artist').textContent=checkProgress.creator||'Checking subscribed artists…';
    document.getElementById('availability-check-count').textContent=checkProgress.total?`${checkProgress.done} / ${checkProgress.total} artists checked`:'';
    progress(document.getElementById('availability-check-progress'),checkProgress.done||0,checkProgress.total||null);
}
setInterval(async()=>{
  if(!checkingProgressActive||checkingProgressBusy)return;
  checkingProgressBusy=true;
  try{const availability=await api('/api/availability');renderCheckingProgress(availability);if(!availability.checking)await refreshQueue()}
  catch{}finally{checkingProgressBusy=false}
},500);
let availabilityDisplayKey=null;
async function refreshQueue(){
  try{
    const [queue,availability]=await Promise.all([api('/api/queue'),api('/api/availability').catch(()=>({files:0}))]);
    const disk=queue.storage, diskWarning=document.getElementById('disk-space-warning');
    const diskMessages=[];
    if(disk?.error)diskMessages.push(`Download stopped because there was insufficient disk space. ${disk.error} Resume checks both drives again.`);
    if(disk?.low||disk?.error)diskMessages.push(`Local staging drive: ${bytes(disk.free)} free.${disk.low?' Nearly full.':''}`);
    if(disk?.destination?.error)diskMessages.push(disk.destination.error);
    else if(disk?.destination?.low||disk?.error&&disk?.destination?.free!=null)diskMessages.push(`Final destination: ${bytes(disk.destination.free)} free.${disk.destination.low?' Nearly full.':''}`);
    diskWarning.hidden=!diskMessages.length;diskWarning.textContent=diskMessages.join(' ');
    const availabilityKey=JSON.stringify([availability.checking,availability.checked_at,availability.files,availability.claimed]);
    if(availabilityKey!==availabilityDisplayKey){availabilityDisplayKey=availabilityKey;window.dispatchEvent(new Event('telegram-availability-updated'))}
    const checkButton=document.getElementById('download-all');checkButton.querySelector('.button-label').textContent=availability.checking?'Scanning…':'Scan for new downloads';checkButton.classList.toggle('checking',!!availability.checking);checkButton.setAttribute('aria-busy',String(!!availability.checking));
    renderCheckingProgress(availability);
    if(queue.active||queue.can_resume)revealQueue();
    if(historyRunWasActive&&!queue.active)window.dispatchEvent(new Event('download-history-changed'));
    historyRunWasActive=!!queue.active;
    if(!queue.active&&!queue.can_resume&&!availability.files&&queue.worker_state==='completed'&&!queue.run.warnings?.length)queueDetailsShown=false;
    document.getElementById('queue-details').hidden=availability.checking||!queueDetailsShown;
    document.getElementById('stop-downloads').hidden=false;
    document.getElementById('review-details').hidden=!(queue.run.warnings?.length);
    document.getElementById('recent-details').hidden=!(queue.recent_completed?.length);
    renderRunActivity(queue);
    const checking=['starting','scanning'].includes(queue.worker_state),emptyFinished=['completed','needs_review'].includes(queue.worker_state)&&queue.total_files===0;
    const stopped=['failed','interrupted','stopped'].includes(queue.worker_state);
    document.getElementById('download-detected').disabled=!queue.can_start||saving||runRequestPending||!availability.files;
    document.getElementById('download-all').disabled=queue.active||!queue.subscriptions_saved||availability.checking||saving||runRequestPending;document.getElementById('stop-downloads').disabled=!queue.active&&!queue.can_cancel_retry;document.getElementById('stop-downloads').title=queue.can_cancel_retry?'Cancel scheduled connection retries':'Stop this download run';
    resumableRunId=queue.can_resume?queue.run.id:null;
    const resume=document.getElementById('resume-downloads');resume.hidden=false;resume.disabled=!queue.can_resume||availability.checking||saving||runRequestPending;
    resume.textContent='Resume';
    document.getElementById('restart-unfinished').disabled=resume.disabled;
    document.getElementById('download-start-help').hidden=queue.active||(!queue.can_resume&&!!queue.subscriptions_saved);
    document.getElementById('download-start-help').textContent=queue.active?'':queue.can_resume?'Resume uses this run’s saved artists, scope and folders, without rechecking finished artists. Completed files and verified local downloads are reused.':queue.subscriptions_saved?'':'Save at least one subscription to start.';
    const total=queue.progress_total??queue.bytes_total;
    const percent=total>0?Math.min(100,100*queue.bytes_downloaded/total):null;
    document.getElementById('queue-percent').textContent=stopped?'Stopped'+(percent==null?'':' at '+Math.floor(percent)+'%'):checking?'Checking files…':emptyFinished?'No files queued':percent==null?(queue.total_files?'—':'0%'):Math.floor(percent)+'% processed';
    const overall=document.getElementById('queue-progress');overall.hidden=emptyFinished;
    progress(overall,queue.bytes_downloaded,checking?null:queue.total_files?total:0);
    document.getElementById('queue-files').textContent=`${queue.completed_files} / ${queue.total_files} files complete`;
    document.getElementById('history-summary').textContent=`${queue.history_completed||0} completed downloads in permanent history · retained when files move`;
    document.getElementById('queue-bytes').textContent=queue.total_files?bytes(queue.bytes_downloaded)+' / '+(queue.total_is_estimate?'≈ ':'')+bytes(total):checking?'Scanning before downloading':emptyFinished?'No data transferred':'No transfers yet';
    const corrupt=document.getElementById('corrupt-files'),badFiles=queue.files.filter(file=>file.corrupt_archive||['paused','failed','needs_review'].includes(file.state));
    const cleanWarning=value=>String(value||'').replace(/\x1b\[[0-?]*[ -/]*[@-~]/g,'').replace(/[\x00-\x08\x0b-\x1f\x7f]/g,'').trim();
    const otherWarnings=(queue.run.warnings||[]).filter(text=>!badFiles.some(file=>text.startsWith(file.creator+' · '+file.filename+': ')));
    const warnings=document.getElementById('run-warnings');warnings.replaceChildren();for(const text of [...new Set(otherWarnings)])warnings.append(element('li',cleanWarning(text)));
    document.getElementById('review-details').hidden=!otherWarnings.length;
    document.getElementById('review-summary').textContent=`Other items needing review (${otherWarnings.length})`;
    const expandedErrors=new Set([...corrupt.querySelectorAll('details[data-release][open]')].map(d=>d.dataset.release));
    corrupt.hidden=!badFiles.length;corrupt.replaceChildren();
    const releaseErrors=new Map();
    for(const file of badFiles){const key=JSON.stringify([file.topic_url||file.creator,file.release_month||file.filename]);if(!releaseErrors.has(key))releaseErrors.set(key,[]);releaseErrors.get(key).push(file)}
    for(const files of releaseErrors.values()){
      const row=element('div'),description=element('div');row.className='corrupt-file';
      const first=files[0];description.append(element('strong',first.creator+' · '+(first.release_month||first.filename)));
      const reasons=[...new Set(files.map(file=>cleanWarning(file.error).split('\n')[0].replace(/\s+7-Zip \d.*$/,'').replace(/(Local files retained\.|Downloaded parts were kept locally\.).*$/,'$1')||'Processing failed; inspect the file details.'))];
      for(const reason of reasons)description.append(element('p',reason));
      if(queue.active)description.append(element('small','Other releases are still running. Retry controls become available after the run finishes or you stop it.'));
      if(first.release_month){
        const broken=element('button','Mark release broken');broken.disabled=queue.active||!queue.can_resume||runRequestPending;
        broken.onclick=async()=>{
          if(!confirm('Mark '+first.creator+' · '+first.release_month+' as broken?\nAll unfinished files currently known for this release will be excluded from retries and automatic downloads. Local files are retained. Newly uploaded replacements can still be detected.'))return;
          runRequestPending=true;broken.disabled=true;
          try{await api('/api/run/ignore',{run_id:queue.run.id,mark_broken:true,topic_url:first.topic_url,release_month:first.release_month})}
          catch(error){document.getElementById('run-detail').textContent=error.message}
          finally{runRequestPending=false;await refreshQueue()}
        };description.append(broken);
      }
      const details=element('details'),summary=element('summary',files.length+' affected '+(files.length===1?'file':'files')+' · details and retry options');details.append(summary);
      details.dataset.release=JSON.stringify([first.topic_url||first.creator,first.release_month||first.filename]);details.open=expandedErrors.has(details.dataset.release);
      for(const file of files){
      const item=element('div'),actions=element('div');actions.className='corrupt-actions';item.append(element('strong',file.filename));
      const diagnostic=cleanWarning(file.error);if(diagnostic.includes('\n')){const log=element('details');log.append(element('summary','Technical details'),element('pre',diagnostic));item.append(log)}
      for(const [label,ignore] of (file.corrupt_archive?[['Redownload',false],['Ignore corrupt source',true]]:[['Restart from zero',false]])){
        const button=element('button',label);button.disabled=queue.active||!queue.can_resume||runRequestPending;
        if(queue.active)button.title='Wait for this run to finish, or stop it first.';
        button.onclick=()=>corruptFileAction(queue.run.id,file.id,ignore,!file.corrupt_archive);actions.append(button);
      }
      item.append(actions);details.append(item);
      }
      description.append(details);row.append(description);corrupt.append(row);
    }
    const ignored=queue.ignored_files||[];document.getElementById('ignored-details').hidden=!ignored.length;
    document.getElementById('ignored-summary').textContent=`Skipped uploads (${ignored.length})`;
    document.getElementById('ignored-files').replaceChildren(...ignored.map(file=>{
      const line=element('li',file.creator+' · '+file.filename+' '),restore=element('button','Allow retry');
      restore.disabled=queue.active||runRequestPending;restore.onclick=async()=>{
        runRequestPending=true;restore.disabled=true;
        try{await api('/api/run/ignore',{run_id:queue.run.id,restore:true,file_ids:[file.id]})}
        catch(error){document.getElementById('run-detail').textContent=error.message}
        finally{runRequestPending=false;await refreshQueue()}
      };line.append(restore);return line;
    }));
    const moving=queue.worker_state==='copying';document.getElementById('move-panel').hidden=!moving;
    const extracting=queue.worker_state==='extracting';document.getElementById('extraction-panel').hidden=!extracting;
    const extraction=queue.run;
    const checkingParts=extraction.extraction_stage==='checking_parts',listingArchive=extraction.extraction_stage==='listing',preparingParts=extraction.extraction_stage==='preparing_parts';
    document.getElementById('extraction-title').textContent=checkingParts?'Checking split archive integrity':listingArchive?'Reading archive contents':preparingParts?'Preparing archive parts':'Extracting release images locally';
    document.getElementById('extraction-help').textContent=checkingParts?'7-Zip checks all archive parts before extracting images. Large compressed releases can take several minutes.':listingArchive?'Reading the archive’s file list before selecting images.':'Images go into release_images inside the monthly release folder. Archive files remain intact.';
    progress(document.getElementById('extraction-progress'),extraction.extraction_bytes||0,extraction.extraction_total||null);
    document.getElementById('extraction-status').textContent=extracting?(checkingParts?`${extraction.extraction_total?Math.round(100*extraction.extraction_bytes/extraction.extraction_total)+'% checked · ':''}${duration(extraction.extraction_seconds)} elapsed`:listingArchive?`${duration(extraction.extraction_seconds)} elapsed`:`${preparingParts?'Preparing parts':`${extraction.images_done||0}${extraction.images_total!=null?' / '+extraction.images_total:''} images`} · ${duration(extraction.extraction_seconds)} elapsed${extraction.extraction_total?' · '+bytes(extraction.extraction_bytes)+' / '+bytes(extraction.extraction_total):''}`):'';
    if(extracting&&extraction.storage_progress){const s=extraction.storage_progress;document.getElementById('extraction-title').textContent='Preparing final storage copy';document.getElementById('extraction-help').textContent=s.message||'Converting and compressing before the final save.';progress(document.getElementById('extraction-progress'),s.bytes||0,s.total||null);document.getElementById('extraction-status').textContent=s.phase==='converting_meshes'?`${s.bytes||0} / ${s.total||0} meshes · ${duration(s.seconds)} on current file`:s.total?`${Math.round(100*(s.bytes||0)/s.total)}%`:'';}
    const verifying=queue.run.move_stage==='verifying';
    document.getElementById('move-title').textContent=verifying?'Verifying file at destination':'Moving to destination folder';
    progress(document.getElementById('move-progress'),queue.run.copy_bytes||0,queue.run.copy_total||null);
    document.getElementById('move-status').textContent=moving?`${bytes(queue.run.copy_bytes)} / ${bytes(queue.run.copy_total)} · ${verifying?'Checking checksum':speed(queue.run.move_speed_bps)} · ${duration(queue.run.move_seconds)} elapsed · average ${speed(queue.run.move_average_bps)}`:'';

    const downloading=queue.worker_state==='downloading'?queue.files.find(f=>f.state==='downloading'&&f.download_finished_at==null):null;
    document.getElementById('download-speed').textContent=downloading&&!queue.scheduler?`Download: ${speed(downloading.download_speed_bps)} · ${duration(downloading.download_seconds)} elapsed · average ${speed(downloading.download_average_bps)}`:'';
    const scheduler=queue.scheduler,parallel=document.getElementById('parallel-panel');parallel.hidden=!scheduler;
    if(scheduler){
      const files=document.getElementById('parallel-files');files.replaceChildren();
      for(const file of scheduler.transfers){
        if(file.phase==='verifying'||file.phase==='staged'||file.total>0&&file.bytes>=file.total){files.append(compactTransfer(file,`${file.creator} · ${file.detail||'Verifying download'} · ${bytes(file.total)}`));continue}
        files.append(activeTransfer(file,[file.creator,`${file.look_ahead?'Look-ahead':'Queue download'} · DC ${file.dc_id}`,`${bytes(file.bytes)} / ${bytes(file.total)}`,file.phase==='downloading'?speed(file.speed_bps):file.detail||file.phase.replaceAll('_',' ')],file.bytes,file.total,'live download progress'))
      }
      if(!scheduler.transfers.length)files.append(element('small',scheduler.message));
    }
    const bandwidth=queue.bandwidth,bandwidthPanel=document.getElementById('bandwidth-panel');
    bandwidthPanel.hidden=!bandwidth;
    if(bandwidth){const rate=bandwidth.active_files?bandwidth.speed_bps:0,target=bandwidth.target_mbps,usage=rate==null?0:Math.min(100,Math.max(0,100*rate/(target*1e6)));document.getElementById('bandwidth-value').textContent=rate==null?'—':(rate/1e6).toFixed(1);document.getElementById('bandwidth-scale').textContent=target;document.getElementById('bandwidth-status').textContent=`${target} MB/s target`;document.getElementById('bandwidth-arc').setAttribute('stroke-dasharray',`${usage} 100`);document.getElementById('bandwidth-needle').style.transform=`rotate(${-90+1.8*usage}deg)`;document.getElementById('bandwidth-gauge').setAttribute('aria-label',`Combined download speed: ${speed(rate)}; target ${target} MB/s`)}
    const list=document.getElementById('queue-list'),queueExpanded=!!list.querySelector('details[open]');list.replaceChildren();
    const activeIds=new Set((scheduler?.transfers||[]).map(file=>file.id));
    for(const file of queue.files){
      if(activeIds.has(file.id))continue;
      if(receivedFile(file)){const status=['paused','failed','needs_review'].includes(file.state)?'Needs review':file.state==='downloading'?'Verifying download':'Downloaded';const details=[status,bytes(file.bytes_total)];if(file.download_seconds!=null)details.push(duration(file.download_seconds),speed(file.download_average_bps));list.append(compactTransfer(file,details.join(' · ')));continue}
      if(scheduler||file.state!=='downloading'||!queue.active){
        const amount=(file.bytes_downloaded>0?bytes(file.bytes_downloaded)+' / ':'')+(file.total_is_estimate?'≈ ':'')+bytes(file.progress_total??file.bytes_total);
        const details=[file.creator,file.state.replaceAll('_',' '),amount];
        if(file.download_started_at)details.push(duration(file.download_seconds),speed(file.download_average_bps));
        list.append(compactTransfer(file,details.join(' · ')));continue;
      }
      list.append(activeTransfer(file,[file.creator,file.state.replaceAll('_',' '),`${bytes(file.bytes_downloaded)} / ${file.total_is_estimate?'≈ ':''}${bytes(file.progress_total??file.bytes_total)}`,file.download_started_at?`${duration(file.download_seconds)} · average ${speed(file.download_average_bps)}`:speed(file.download_speed_bps)],file.bytes_downloaded,file.progress_total??file.bytes_total,'download progress'))
    }
    const queuedRows=[...list.children].filter(row=>!row.classList.contains('active-transfer'));
    if(queuedRows.length>3){
      const more=element('details'),summary=element('summary',`Show remaining ${queuedRows.length-3} queued files`);
      more.className='queue-overflow';more.open=queueExpanded;more.append(summary,...queuedRows.slice(3));list.append(more);
      more.ontoggle=()=>{summary.textContent=more.open?'Show only the first 3 queued files':`Show remaining ${queuedRows.length-3} queued files`};
    }
    const recent=document.getElementById('recent-transfers');recent.replaceChildren();for(const file of queue.recent_completed||[]){const details=['Moved to destination',bytes(file.bytes_total)];if(file.download_finished_at)details.push(`Download ${duration(file.download_seconds)} at ${speed(file.download_average_bps)}`);if(file.move_seconds!=null)details.push(`Move ${duration(file.move_seconds)} at ${speed(file.move_average_bps)}`);if(file.storage_summary)details.push('Stored archive set '+bytes(file.storage_summary.bytes));if(file.image_count!=null)details.push(`${file.image_count} images`);recent.append(compactTransfer(file,details.join(' · ')))}
  }catch{document.getElementById('run-detail').textContent='Cannot reach the local service. Last displayed progress may be out of date.'}
}
async function initialize(){
  try{
    const [config,data]=await Promise.all([api('/api/config'),api('/api/subscriptions')]);
    configRevision=config.revision;
    inventory.folders=config.folders;const list=document.getElementById('incoming-folders');list.replaceChildren();for(const name of inventory.folders)list.append(new Option(name,name));
    serverRevision=data.revision;savedSubscriptions=data.subscriptions;serverReady=true;
    let hasDraft=false;try{hasDraft=localStorage.getItem('telegram-stl-selection')!==null}catch{}
    if(!hasDraft)applySaved();else {render();renderSelections()}
    subscriptionFilter.disabled=false;
    savedSummary();
    if(!config.available)setSaveStatus('The configured download folder is currently unavailable. You can save settings, but downloads must wait.');
  }catch(error){setSaveStatus('Cannot load saved settings: '+error.message,true)}
}
initialize();refreshQueue();setInterval(refreshQueue,3000);

async function startDownload(mode){
  if(runRequestPending)return;
  const button=document.getElementById(mode==='detected'?'download-detected':'download-all');button.disabled=true;runRequestPending=true;
  document.getElementById('download-all').disabled=true;document.getElementById('download-detected').disabled=true;
  document.getElementById('resume-downloads').disabled=true;
  revealQueue();
  document.getElementById('run-phase').textContent='Starting run…';document.getElementById('run-detail').textContent='Sending your manual download request.';document.getElementById('run-activity').dataset.active='true';
  try{await api('/api/run',{revision:serverRevision,config_revision:configRevision,mode});window.dispatchEvent(new Event('download-started'));await refreshQueue()}
  catch(error){document.getElementById('run-phase').textContent='Could not start';document.getElementById('run-detail').textContent=error.message;document.getElementById('run-activity').dataset.active='false';button.disabled=false}
  finally{runRequestPending=false}
};
document.getElementById('download-all').onclick=async()=>{
  if(runRequestPending)return;
  runRequestPending=true;document.getElementById('download-all').disabled=true;document.getElementById('download-all').textContent='Checking…';
  const help=document.getElementById('download-start-help');
  try{const result=await api('/api/availability/check',{force:true});renderCheckingProgress(result);help.hidden=!result.deferred;help.textContent=result.deferred?'Wait for the active task to finish, then check again.':'';window.dispatchEvent(new Event('availability-config-saved'))}
  catch(error){help.hidden=false;help.textContent=error.message}
  finally{runRequestPending=false}
};
document.getElementById('download-detected').onclick=()=>startDownload('detected');
document.getElementById('resume-downloads').onclick=async()=>{
  if(!resumableRunId||runRequestPending)return;
  const button=document.getElementById('resume-downloads');button.disabled=true;runRequestPending=true;
  document.getElementById('download-all').disabled=true;
  revealQueue();
  document.getElementById('run-phase').textContent='Resuming queue…';document.getElementById('run-detail').textContent='Loading saved checks and pending files.';
  try{await api('/api/run/resume',{run_id:resumableRunId});await refreshQueue()}
  catch(error){document.getElementById('run-phase').textContent='Could not resume';document.getElementById('run-detail').textContent=error.message;button.disabled=false}
  finally{runRequestPending=false}
};
document.getElementById('restart-unfinished').onclick=async()=>{
  if(!resumableRunId||runRequestPending)return;
  runRequestPending=true;
  document.querySelectorAll('#restart-unfinished,#resume-downloads,#download-all,#download-detected').forEach(b=>b.disabled=true);
  revealQueue();
  let errorMessage='';
  try{await api('/api/run/resume',{run_id:resumableRunId,restart_unfinished:true})}
  catch(error){errorMessage=error.message}
  finally{runRequestPending=false;await refreshQueue();if(errorMessage)document.getElementById('run-detail').textContent=errorMessage}
};
document.getElementById('stop-downloads').onclick=async()=>{
  try{const result=await api('/api/stop',{});document.getElementById('run-detail').textContent=result.message}catch(error){document.getElementById('run-detail').textContent=error.message}
};
