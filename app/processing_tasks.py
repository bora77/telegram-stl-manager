"""Controller adapters for CPU tasks; file ownership and history stay local."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid
import zipfile
import fcntl
import time
from app.file_delivery import digest
from app.processing import remote_repack,acknowledge
from app.processing_protocol import atomic,relative

def context(store,*,inputs=None,config=None,base=None,status=None,location=None):
    settings=dict(config or store.config());current=store.config()
    for key in ('processing_device','processing_fallback'):settings[key]=current.get(key,'local' if key=='processing_device' else 'wait')
    return {'root':store.root,'base':base or settings.get('download_directory',current['download_directory']),'config':settings,'inputs':inputs,'status':status,'location':location}

def enabled(ctx):return ctx and ctx['config'].get('processing_device','local')!='local'

def run(ctx,action,inputs,work,options,progress,stopped,*,events=None,hashes=None):
    if ctx is None:return None
    from app.activity_control import cancellation,require_enabled
    require_enabled(ctx['root']);stopped=cancellation(ctx['root'],stopped)
    if not enabled(ctx):return None
    inputs=[Path(p) for p in inputs];work=Path(work).resolve();work.mkdir(parents=True,exist_ok=True)
    if hashes is None:
        from app.processing_verification import current,Verifier
        from app.subscription_store import SubscriptionStore
        verifier=current() or Verifier(SubscriptionStore(ctx['root']),stopped=stopped)
        def checking(phase,message,done,total):
            if ctx.get('location'):ctx['location'](None if phase.startswith('local_') else verifier.host)
            progress('remote_input_check',message,done,total)
        hashes=[r['sha256'] for r in verifier.files(inputs,progress=checking,stopped=stopped)]
    if ctx.get('location'):ctx['location'](None)
    receipts=[];sizes=[p.stat().st_size for p in inputs];checked=0;last=0
    for index,p in enumerate(inputs):
        if hashes:checksum=hashes[index]
        else:
            value=hashlib.sha256();read=0
            with p.open('rb') as source:
                while block:=source.read(4*1024**2):
                    if stopped():raise InterruptedError('Processing input check stopped; originals retained.')
                    value.update(block);read+=len(block);now=time.monotonic()
                    if now-last>.5:progress('remote_preparing','Checking processing inputs',checked+read,sum(sizes));last=now
            if read!=sizes[index]:raise ValueError('Processing input changed while checking it.')
            checksum=value.hexdigest()
        receipts.append({'path':str(p),'size':sizes[index],'sha256':checksum});checked+=sizes[index]
    from app.processing import Processing
    host=Processing(ctx['root']).worker(ctx['config']['processing_device'])['name']
    def report(phase,message,done,total):
        if ctx.get('location'):ctx['location'](host)
        progress(phase,message,done,total)
    def event(value):
        if ctx.get('location'):ctx['location'](value.get('processing_host',host))
        events(value)
    identity=hashlib.sha256(json.dumps([action,receipts,options],sort_keys=True).encode()).hexdigest()
    outputs=remote_repack(ctx['root'],ctx['base'],ctx['config']['processing_device'],ctx['config'].get('processing_fallback','wait'),
                          [{'path':inputs[0],'folder':''}],[],receipts,work,identity,options,report,stopped,action=action,events=event if events else None)
    if ctx.get('location'):ctx['location'](None)
    if outputs is None:return None
    return outputs,json.loads((work/'repack.json').read_text())

def unpack_verified(bundle,entries,destination):
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    expected={e['path']:e for e in entries}
    if len(expected)!=len(entries):raise ValueError('Worker returned duplicate image paths.')
    result=[]
    with zipfile.ZipFile(bundle) as archive:
        infos=archive.infolist()
        if len(infos)!=len(entries) or {i.filename for i in infos}!=set(expected):raise ValueError('Worker image bundle differs from its manifest.')
        for info in infos:
            relative(info.filename)
            if info.is_dir() or (info.external_attr>>16)&0o170000==0o120000:raise ValueError('Worker returned an unsafe image entry.')
            entry=expected[info.filename]
            if info.file_size!=entry['size'] or info.file_size>256*1024**2:raise ValueError('Worker image size differs from its manifest.')
            target=destination.joinpath(*relative(info.filename).parts)
            if any(p.is_symlink() for p in (target,*target.parents)):raise ValueError('Image destination contains a symbolic link.')
            target.parent.mkdir(parents=True,exist_ok=True);temporary=target.with_name('.'+target.name+'.'+uuid.uuid4().hex)
            try:
                from app.processing_verification import current,remember,identity
                trusted=current() is not None and identity(bundle) in current().cache
                if current() and not trusted:raise ValueError('Worker image bundle changed before delivery.')
                checksum=hashlib.sha256()
                with archive.open(info) as source,temporary.open('xb') as out:
                    while block:=source.read(1024*1024):
                        if not trusted:checksum.update(block)
                        out.write(block)
                if not trusted and checksum.hexdigest()!=entry['sha256']:raise ValueError('Worker image checksum differs.')
                os.replace(temporary,target);result.append(target)
                if trusted:remember(target,entry['sha256'])
            finally:temporary.unlink(missing_ok=True)
    return result

def extract(ctx,archive,work,progress,stopped,warnings,changes,provenance):
    inputs=[Path(p) for p in (ctx.get('inputs') or [archive])]
    head=next((i for i,p in enumerate(inputs) if p.name==Path(archive).name),0)
    remote=Path(work)/'remote-extraction'
    def events(event):
        if event.get('phase') in ('remote_waiting','remote_staging','remote_returning') and ctx.get('status'):
            ctx['status'](event['phase'],event.get('message','Processing on worker'),event.get('done'),event.get('total'));return
        detail=event.get('details',{})
        progress(detail.get('stage','extracting'),detail.get('count',0),detail.get('count_total'),event.get('done'),event.get('total'))
        if ctx.get('status'):ctx['status'](event.get('phase','extracting'),event.get('message','Processing on worker'),event.get('done'),event.get('total'))
    def waiting(phase,message,done,total):
        if ctx.get('status'):ctx['status'](phase,message,done,total)
        else:progress('listing',0,None,done,total)
    result=run(ctx,'extract',inputs,remote,{'head':head},waiting,stopped,events=events)
    if result is None:return None
    outputs,receipt=result;files=unpack_verified(outputs[0],receipt['files'],Path(work)/'output')
    if warnings is not None:warnings.extend(receipt.get('warnings',[]))
    if changes is not None:changes.extend(receipt.get('name_changes',[]))
    if provenance is not None:
        for p in files:provenance[str(p)]=receipt.get('provenance',{}).get(p.relative_to(Path(work)/'output').as_posix(),'')
    acknowledge(ctx['root'],ctx['base'],remote)
    progress('complete',len(files),len(files),sum(p.stat().st_size for p in files),sum(p.stat().st_size for p in files))
    return files

def convert(ctx,source,work,mode,config,progress,stopped):
    inputs=[Path(p) for p in (ctx.get('inputs') or [source])]
    head=next((i for i,p in enumerate(inputs) if p.name==Path(source).name),0)
    remote=Path(work)/'remote-conversion'
    options={'head':head,'mode':mode,'compression_level':config.get('release_compression_level',7),'compression_threads':config.get('release_compression_threads',0),'volume_bytes':config.get('release_volume_mib',4000)*1024**2}
    result=run(ctx,'convert',inputs,remote,options,lambda phase,message,done,total:progress(state='running',phase=phase,message=message,bytes=done,total=total),stopped)
    if result is None:return None
    outputs,receipt=result
    if receipt['unchanged']:local=[Path(source)]
    else:
        local=[]
        for path in outputs:
            target=Path(work)/path.name;shutil.copyfile(path,target)
            from app.processing_verification import current,remember
            if current():remember(target,digest(path))
            elif digest(target)!=digest(path):raise ValueError('Stored mesh archive failed verification.')
            local.append(target)
    acknowledge(ctx['root'],ctx['base'],remote)
    return local,receipt['conversion']

def image_job(ctx,action,manifest,images,work,progress,stopped,hashes=None):
    work=Path(work).resolve();work.mkdir(parents=True,exist_ok=True);path=work/'image-task.json';atomic(path,manifest)
    started=time.monotonic()
    def cancelled():
        if time.monotonic()-started>(1800 if action=='analyze' else 180):raise TimeoutError('Remote image processing timed out. Retry after checking the worker.')
        return stopped()
    from app.file_delivery import local_digest
    return run(ctx,action,[path,*images],work/'remote',{'manifest':0},progress,cancelled,hashes=[local_digest(path),*hashes] if hashes is not None else None)

def render(collages,records,settings,output,*,preview=False,snapshot=None,progress=lambda *args:None):
    collages.processing_host=None
    ctx=context(collages.store,location=lambda host:setattr(collages,'processing_host',host))
    if not enabled(ctx):return None
    release=collages.release(records[0]['release_id']);images=[];items=[];hashes=[]
    from app.processing_verification import current,Verifier
    verifier=current() or Verifier(collages.store)
    image_paths=[Path(release['base'])/release['folder']/release['month']/'release_images'/r['relative'] for r in records]
    proofs=verifier.files(image_paths,[i['sha256'] for i in snapshot] if snapshot else None)
    for index,record in enumerate(records):
        with collages.pinned(release) as pinned:
            if pinned.info(release['month']+'/release_images/'+record['relative'])!=json.loads(record['identity']):raise ValueError('Image changed; refresh the release.')
        checksum=proofs[index]['sha256']
        record['sha256']=checksum
        hashes.append(checksum)
        images.append(Path(release['base'])/release['folder']/release['month']/'release_images'/record['relative'])
        items.append({'id':record['id'],'name':record['name'],'input':index+1})
    work=Path(output).with_name(Path(output).name+'-remote')
    result=image_job(ctx,'render',{'records':items,'settings':settings,'preview':preview},images,work,progress,lambda:False,hashes)
    if result is None:return None
    paths,receipt=result;temporary=Path(output).with_name(Path(output).name+'.'+uuid.uuid4().hex)
    try:
        shutil.copyfile(paths[0],temporary)
        from app.processing_verification import current,remember
        if current():remember(temporary,digest(paths[0]))
        elif digest(temporary)!=digest(paths[0]):raise ValueError('Rendered collage failed verification.')
        os.replace(temporary,output)
    finally:temporary.unlink(missing_ok=True)
    acknowledge(ctx['root'],ctx['base'],work/'remote')
    return receipt['report']

def thumbnail(collages,record,output,large):
    ctx=context(collages.store)
    if not enabled(ctx):return False
    release=collages.release(record['release_id'])
    image=Path(release['base'])/release['folder']/release['month']/'release_images'/record['relative']
    from app.processing_verification import current,Verifier
    checksum=(current() or Verifier(collages.store)).files([image])[0]['sha256']
    work=Path(output).with_name(Path(output).name+'-remote')
    with Path(str(output)+'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if Path(output).exists():return True
        result=image_job(ctx,'thumbnail',{'record':{'input':1},'large':large},[image],work,lambda *args:None,lambda:False,[checksum])
        if result is None:return False
        paths,_=result;temporary=Path(str(output)+'.'+uuid.uuid4().hex)
        try:
            shutil.copyfile(paths[0],temporary)
            from app.processing_verification import current,remember
            if current():remember(temporary,digest(paths[0]))
            elif digest(temporary)!=digest(paths[0]):raise ValueError('Thumbnail failed verification.')
            os.replace(temporary,output)
        finally:temporary.unlink(missing_ok=True)
        acknowledge(ctx['root'],ctx['base'],work/'remote');return True

def analyze(collages,release,records,job,origin,models,stopped,save):
    ctx=context(collages.store,location=lambda host:job.update(processing_host=host))
    if not enabled(ctx):return False
    from app.collage_auto import grouping,FEATURE_VERSION
    images=[];hashes=[];items=[];errors=[]
    for record in records:
        try:
            with collages.pinned(release) as pinned:
                if pinned.info(release['month']+'/release_images/'+record['relative'])!=json.loads(record['identity']):raise ValueError('Image changed; reopen the release.')
            with collages.db() as db:cached=db.execute('SELECT data FROM auto_features WHERE id=?',(record['id'],)).fetchone()
            feature=json.loads(cached[0]) if cached else None
            group,confidence,reason,uncertain=grouping(record,origin[record['relative']],models,release)
            item={k:record[k] for k in ('id','name')};item.update(group=group,confidence=confidence,reason=reason,uncertain=uncertain,
                ranking_name=next((s['original_name'] for s in origin[record['relative']] if s.get('original_name')),record['name'].split('--')[-1]))
            if feature and feature.get('version')==FEATURE_VERSION:item['feature']=feature
            else:
                images.append(Path(release['base'])/release['folder']/release['month']/'release_images'/record['relative']);item['input']=len(images)
            items.append(item)
        except (OSError,ValueError) as error:errors.append(record['name']+': '+str(error))
    work=collages.cache/('analysis-'+job['id'])
    if not items:raise ValueError('No readable images remain. Reopen the release.')
    from app.processing_verification import current,Verifier
    if images:hashes=[r['sha256'] for r in (current() or Verifier(collages.store,stopped=stopped)).files(images)]
    def progress(phase,message,done,total):job.update(message=message,done=done or 0,total=total or len(items));save()
    result=image_job(ctx,'analyze',{'records':items,'seed':job['seed']},images,work,progress,stopped,hashes)
    if result is None:return False
    paths,_=result
    if paths[0].stat().st_size>128*1024**2:raise ValueError('Worker analysis report is too large.')
    report=json.loads(paths[0].read_text())
    with collages.db() as db:
        for image_id,feature in report['features'].items():
            if image_id not in {r['id'] for r in records}:raise ValueError('Worker returned an unknown image.')
            db.execute('INSERT OR REPLACE INTO auto_features VALUES (?,?)',(image_id,json.dumps(feature)))
    job.update(state='complete',message='Suggestion ready. Review the grid before saving.',done=len(records),total=len(records),result=report['result'],warnings=errors+report['warnings']);save()
    acknowledge(ctx['root'],ctx['base'],work/'remote');return True
