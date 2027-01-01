"""Manual, durable Telegram release packages from verified MMF downloads."""
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
from subprocess import Popen, DEVNULL
import sys
import time
from app.file_delivery import deliver, digest, release_lock
from app.mmf_repack import repack, archive_name, POLICY_VERSION
from app.mmf_images import fetch_images
from app.release_images import safe_component, volume_key
from app.telegram_cli import require_release_collage, CLIError
from app.processing_verification import remote_checks,current,image_delivery_batch


def rows(manager):
    with manager.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS telegram_preparations (id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        return [p for r in db.execute('SELECT data FROM telegram_preparations') if not (p:=json.loads(r[0])).get('retired')]


def save(manager, plan):
    with manager.db() as db:
        db.execute('INSERT OR REPLACE INTO telegram_preparations VALUES (?,?)',(plan['id'],json.dumps(plan)))


@remote_checks
def cleanup_published_sources(manager,plan):
    """Remove only unchanged, packaged originals after confirmed publication."""
    from app.activity_control import cancellation
    cancelled=cancellation(manager.root,manager.stopped)
    if not plan.get('publication') or not plan.get('items') or not plan.get('outputs'):return
    try:
        with release_lock(manager.root,plan['base'],plan['folder'],plan['release_folder']):
            plan.update(next(p for p in rows(manager) if p['id']==plan['id']))
            plan['source_cleanup']={'state':'running','message':'Checking release and source archives before cleanup.'};save(manager,plan)
            source_root=Path(plan['base'])/plan['folder']/plan['release_folder']/(manager.label+' sources')
            sources={};included=set(plan['keys']);eligible=[]
            for item in plan['items']:
                manifest=item.get('repack',{})
                if not set(manifest.get('source_keys',[item['key']]))<=included:continue
                for output in manifest.get('outputs',[]):
                    path=Path(output['path'])
                    if not path.is_relative_to(source_root) or any(p.is_symlink() for p in (path,*path.parents)):
                        raise ValueError('Source cleanup refused a path outside the release source folder.')
                    sources[str(path)]=output
                eligible.append(item['key'])
            checks=[*plan['outputs'],*(r for name,r in sources.items() if Path(name).exists())]
            total=sum(r['size'] for r in checks);checked=0;started=time.monotonic();last=[0]
            progress={'state':'running','message':'Verifying files before source cleanup.','bytes':0,'total':total,'checked_files':0,'total_files':len(checks),'removed_files':0,'source_files':len(sources)}
            def report(force=False):
                if cancelled():raise ValueError('Source cleanup paused; remaining files are retained.')
                now=time.monotonic()
                if force or now-last[0]>=.25:
                    progress['speed_mbps']=round(progress['bytes']/max(now-started,.001)/1e6,2)
                    plan['source_cleanup']=dict(progress);save(manager,plan);last[0]=now
            for receipt in checks:
                progress['current_file']=Path(receipt['path']).name;report(True)
                def tick(n):progress['bytes']=checked+n;report()
                verified(receipt['path'],receipt,plan['base'],tick)
                checked+=receipt['size'];progress['bytes']=checked;progress['checked_files']+=1;report(True)
            marker={'state':'complete','preparation_id':plan['id'],'release_outputs':plan['outputs'],'completed_at':time.time()}
            # Persist intent first, so interrupted deletion is recoverable.
            progress.update(state='pending',message='Removing verified source files.',sources=list(sources.values()))
            report(True)
            for name in sources:
                path=Path(name)
                if path.exists():path.unlink()
                progress['current_file']=path.name;progress['removed_files']+=1;report(True)
            if source_root.exists():
                for directory in sorted((p for p in source_root.rglob('*') if p.is_dir() and not p.is_symlink()),key=lambda p:len(p.parts),reverse=True):
                    if not any(directory.iterdir()):directory.rmdir()
                if not any(source_root.iterdir()):source_root.rmdir()
            with manager.db() as db:
                for key in eligible:
                    row=db.execute('SELECT data FROM completed WHERE key=?',(key,)).fetchone()
                    if row:
                        record=json.loads(row[0]);record['source_cleanup']=marker
                        db.execute('UPDATE completed SET data=? WHERE key=?',(json.dumps(record),key))
            plan['source_cleanup']={**progress,**marker,'speed_mbps':0,'message':'Source cleanup complete.'};save(manager,plan)
    except Exception as error:
        plan['source_cleanup']={'state':'warning','message':str(error)};save(manager,plan)


def start_source_cleanup(manager,plan):
    if not plan.get('items') or not plan.get('outputs'):return
    plan['source_cleanup']={'state':'queued','message':'Publication saved. Source cleanup is running in the background.'};save(manager,plan)
    with (manager.directory/'cleanup.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_SH)
        log=os.open(manager.directory/'worker.log',os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
        try:
            Popen([sys.executable,'-m','app.mmf_release_prepare',str(manager.root),'cleanup:'+plan['id'],str(lock.fileno()),getattr(manager,'provider','mmf')],pass_fds=(lock.fileno(),),stdout=log,stderr=log,stdin=DEVNULL,start_new_session=True,cwd=manager.root)
        except Exception as error:
            plan['source_cleanup']={'state':'warning','message':'Publication is saved, but source cleanup could not start: '+str(error)};save(manager,plan)
        finally:os.close(log)


def downloaded(manager):
    from app.mmf_manager import releases
    with manager.db() as db:items=[json.loads(r[0]) for r in db.execute('SELECT data FROM completed')]
    latest={}
    for item in sorted(items,key=lambda i:i.get('completed_at',0)):
        latest[(item['creator_id'],item['object_id'],item['archive_id'])]=item
    items=list(latest.values());releases(items)
    return items


def preparation_status(manager):
    from app.mmf_release_upload import status
    uploads=status(manager)
    result={}
    plans=rows(manager)
    for plan in sorted(plans,key=lambda p:p['number']):
        key=plan['release_key'];summary=result.setdefault(key,{'number':-1,'keys':[],'published_keys':[]})
        summary['upload_active']=uploads['active']
        if plan['state']=='complete':
            if plan.get('manual_finish'):
                summary['number']=max(summary['number'],plan['number'])
                summary['keys']=sorted(set(summary['keys'])|set(plan['keys']))
                summary['published_keys']=sorted(set(summary['published_keys'])|set(plan['keys']))
                continue
            history=sorted((r for r in uploads['attempts'] if r['preparation_id']==plan['id'] and not r.get('parent_upload_id') and not r.get('storage_only')),key=lambda r:r['created_at'])
            last=history[-1] if history else plan.get('test_upload')
            summary.setdefault('packages',[]).append({'id':plan['id'],'title':plan['title'],'published':bool(plan.get('publication')),'upload':({k:last.get(k) for k in ('id','state','message','bytes','total','speed_mbps','current','queue_position','can_finish')}|{'files':[{k:f.get(k) for k in ('name','size','uploaded','state')} for f in last.get('files',[])]}) if last else None,'attempted':bool(last),'upload_state':last.get('state') if last else None,'upload_message':last.get('message','Test upload '+last.get('state','')) if last else ''})
            summary.update(number=plan['number'],title=plan['title'],directory=plan['directory'])
            summary['packages'][-1]['source_cleanup']=plan.get('source_cleanup')
            # Use saved delivery history, not a NAS scan, for the dialog default.
            # A later failed bot attempt must not hide a successful channel upload.
            summary['packages'][-1]['channel_uploaded']=any(
                r.get('preparation_id')==plan['id'] and r['state']=='complete'
                and not r.get('storage_only') and r.get('delivery',{}).get('mode','pad')=='pad'
                for r in uploads['attempts'])
            summary['packages'][-1]['storage']=plan.get('storage')
            storage_job=next((r for r in uploads['attempts'] if r.get('storage_only') and r['preparation_id']==plan['id'] and r['state']=='queued'),None)
            if storage_job:summary['packages'][-1]['storage']={**(plan.get('storage') or {}),'state':'queued','task_id':storage_job['id'],'message':storage_job['message']}
            elif (plan.get('storage') or {}).get('state')=='running' and not uploads['active']:
                summary['packages'][-1]['storage']={**plan['storage'],'state':'warning','message':'Storage preparation was interrupted. Retry storage only; the verified upload is retained.'}
            if summary['packages'][-1]['storage']:
                summary['packages'][-1]['storage']={k:v for k,v in summary['packages'][-1]['storage'].items() if k!='draco'}
            conversion=(plan.get('storage') or {}).get('draco') or plan.get('draco')
            if (conversion or {}).get('policy',{}).get('mode','off')!='off':summary['packages'][-1]['draco']=conversion
            summary['keys']=sorted(set(summary['keys'])|set(plan['keys']))
            summary['published_keys']=sorted(set(summary['published_keys'])|set(plan.get('publication',{}).get('keys',[])))
        else:summary['pending']=plan['title']
    for row in uploads['attempts']:
        if not row.get('workflow') or row.get('preparation_id'):continue
        key=row['workflow']['release_key'];summary=result.setdefault(key,{'number':-1,'keys':[],'published_keys':[]})
        workflow_keys=set(row['workflow'].get('keys',[]))
        resolved_keys=set(summary['published_keys'])
        # A later successful upload resolves the earlier workflow error even
        # before publication, but only for the same destination and file versions.
        choice=row.get('delivery',{})
        route=(choice.get('mode','pad'),choice.get('destination',row.get('destination')))
        if route[1]:
            successful_plans=set()
            for attempt in uploads['attempts']:
                target=attempt.get('delivery',{})
                if (attempt['state']=='complete' and attempt.get('created_at',0)>row.get('created_at',0)
                    and (target.get('mode','pad'),target.get('destination',attempt.get('destination')))==route):
                    successful_plans.add(attempt.get('preparation_id'))
            for plan in plans:
                if plan['release_key']==key and plan['state']=='complete' and plan['id'] in successful_plans:
                    resolved_keys.update(plan['keys'])
        if row['state'] in ('failed','interrupted','cancelled') and workflow_keys and workflow_keys<=resolved_keys:
            # Keep the original attempt unchanged in history, not as an open task.
            continue
        summary['upload_active']=uploads['active']
        summary.setdefault('packages',[]).append({'id':None,'title':row['title'],'published':False,'attempted':True,
            'upload':{**{k:row.get(k) for k in ('id','state','message','queue_position')},'files':[]}})
    return result


def finish_manually(manager, payload):
    """Record external publication of the exact versions the user reviewed."""
    from app.mmf_release_upload import status
    if payload.get('confirmed') is not True:raise ValueError('Confirm that this release was finished outside the tool.')
    with manager.idle():
        if status(manager)['active']:raise FileExistsError('Wait for the current release upload to finish.')
        key=payload.get('release_key')
        group=[i for i in manager.state(filesystem=False)['items'] if i['release_key']==key]
        if not group:raise ValueError('Choose an existing release.')
        keys=sorted({i['key'] for i in group})
        if payload.get('keys')!=keys:raise FileExistsError('Release files changed. Review the release and try again.')
        history=[p for p in rows(manager) if p['release_key']==key]
        published={k for p in history for k in p.get('publication',{}).get('keys',[])}
        if set(keys)<=published and all(p.get('publication') for p in history):return {'recorded':True}
        number=max((p['number'] for p in history),default=-1)
        if not any(not p.get('publication') for p in history):number+=1
        number=max(0,number)
        publication={'confirmed_at':time.time(),'method':'manual_external','keys':keys}
        plan={'id':'manual-'+hashlib.sha256((key+json.dumps(keys)).encode()).hexdigest(),
              'release_key':key,'number':number,'title':group[0]['release_folder'],
              'keys':keys,'state':'complete','manual_finish':True,'publication':publication}
        with manager.db() as db:
            db.execute('BEGIN IMMEDIATE')
            for previous in history:
                if previous.get('publication'):continue
                previous['publication']={**publication,'keys':list(previous['keys'])}
                if previous['state']!='complete':previous.update(state='complete',manual_finish=True)
                db.execute('UPDATE telegram_preparations SET data=? WHERE id=?',(json.dumps(previous),previous['id']))
            db.execute('INSERT OR REPLACE INTO telegram_preparations VALUES (?,?)',(plan['id'],json.dumps(plan)))
        return {'recorded':True}


def confirm_released(manager, payload):
    """Record a user's explicit publication confirmation, never just an upload."""
    from app.mmf_release_upload import attempts
    if payload.get('confirmed') is not True:
        raise ValueError('Confirm only after the release bot has successfully finished publishing.')
    history=attempts(manager)
    with manager.db() as db:
        db.execute('BEGIN IMMEDIATE')
        record=db.execute('SELECT data FROM telegram_preparations WHERE id=?',
                          (payload.get('preparation_id'),)).fetchone()
        if not record:raise ValueError('Choose a prepared release.')
        plan=json.loads(record[0])
        if plan.get('publication'):return {'recorded':True}
        upload=next((u for u in history if u['id']==payload.get('attempt_id')
                     and u['preparation_id']==plan['id'] and u['state']=='complete'),None)
        if plan['state']!='complete' or not upload:
            raise ValueError('A verified successful upload is required before confirming publication.')
        # A replaced/test archive must not mark the original source versions as published.
        from app.storage_conversion import upload_outputs
        expected={(Path(f['path']).name,f.get('size'),f.get('sha256')) for f in upload_outputs(plan,upload)}
        actual={(f.get('source_name',f['name']),f.get('size'),f.get('sha256')) for f in upload.get('files',[]) if f.get('kind')=='archive' or not f.get('name','').lower().endswith('.jpg')}
        if not expected or expected!=actual or any(not f[2] for f in expected):
            raise ValueError('Uploaded archives differ from the prepared release. Upload the real prepared archives first.')
        from app.collage_sets import read as read_collage_set
        collage_set=plan.get('collage_set') or (read_collage_set(plan['directory']) if plan.get('directory') else None)
        if collage_set:
            expected_images={(i['filename'],i['size'],i['sha256']) for i in collage_set['files']}
            actual_images={(i.get('source_name',i.get('name')),i.get('size'),i.get('sha256')) for i in upload.get('files',[]) if i.get('kind')=='collage' or i.get('name','').lower().endswith('.jpg')}
            if expected_images!=actual_images:raise ValueError('Uploaded collages differ from the selected collage set. Upload the saved set first.')
        plan['publication']={'confirmed_at':time.time(),'method':'user_confirmation',
                             'upload_id':upload['id'],'keys':list(plan['keys'])}
        db.execute('UPDATE telegram_preparations SET data=? WHERE id=?',(json.dumps(plan),plan['id']))
    start_source_cleanup(manager,plan)
    return {'recorded':True}


def has_release_images(directory, depth=0):
    """Look for nonempty editor-supported images; do not follow symbolic links."""
    from app.collages import SUPPORTED, BYTE_LIMIT
    if depth>8 or directory.is_symlink():return False
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_symlink():continue
                if entry.is_file(follow_symlinks=False) and Path(entry.name).suffix.lower() in SUPPORTED:
                    if 0<entry.stat(follow_symlinks=False).st_size<=BYTE_LIMIT:return True
                elif entry.is_dir(follow_symlinks=False) and has_release_images(Path(entry.path),depth+1):
                    return True
    except OSError:pass
    return False


def release_collages(items, base,validate=True):
    from app.collages import existing_collage_path, valid_release_folder
    result={}
    for item in items:
        key=item['release_key']
        if key in result:continue
        folder=item.get('folder');release=item.get('release_folder')
        if not valid_release_folder(folder) or not valid_release_folder(release):continue
        directory=Path(base)/folder/release
        try:
            if (Path(base)/folder).is_symlink() or directory.is_symlink():continue
            collage=existing_collage_path(directory,{'folder':folder,'month':release})
            images=directory/'release_images'
            try:
                if validate:require_release_collage(directory/'release.7z',action='making the release');valid=True
                else:
                    from app.collage_sets import paths
                    images_selected=paths(directory,verify_hash=False) or [collage]
                    valid=all(p.is_file() and not p.is_symlink() and 0<p.stat().st_size<=32*1024**2 for p in images_selected)
            except (CLIError,ValueError):valid=False
            result[key]={'valid':valid,'exists':valid or (collage.is_file() and not collage.is_symlink()),
                         'ready':has_release_images(images),
                         'folder':folder,'release':release}
            from app.collage_sets import read
            try:result[key]['batch']=(read(directory) or {}).get('batch')
            except ValueError:result[key]['batch']=None
        except OSError:continue
    return result


def release_lifecycle(items, prepared):
    """Exact source versions reopen a published month when old releases change."""
    result={}
    for item in items:
        key=item['release_key'];summary=prepared.get(key,{})
        state=result.setdefault(key,{'finished':True,'published':bool(summary.get('published_keys')),'new_files':0})
        if item['key'] not in summary.get('published_keys',[]):
            state['finished']=False;state['new_files']+=1
    for key,state in result.items():
        if any(not p.get('published') for p in prepared.get(key,{}).get('packages',[])):
            state['finished']=False
        if any((p.get('storage') or {}).get('state') in ('queued','running','warning') or (p.get('storage') or {}).get('cleanup_warning') for p in prepared.get(key,{}).get('packages',[])):
            state['finished']=False
    return result


def start_images(manager, payload,from_mmf=False):
    key=payload.get('release_key')
    group=[i for i in downloaded(manager) if i['release_key']==key]
    if not group:raise ValueError('Download this release first.')
    lock=(manager.directory/'worker.lock').open('a')
    try:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise FileExistsError('Wait for the current MMF task to finish.')
        manager.put('stop',False)
        manager.put('job',{'phase':'starting','action':'prepare_images','release_key':key,'message':'Preparing release images','errors':[]})
        log=os.open(manager.directory/'worker.log',os.O_WRONLY|os.O_APPEND|os.O_CREAT,0o600)
        try:Popen([sys.executable,'-m','app.mmf_release_prepare',str(manager.root),('gallery:' if from_mmf else 'images:')+key,str(lock.fileno()),getattr(manager,'provider','mmf')],pass_fds=(lock.fileno(),),stdout=log,stderr=log,stdin=DEVNULL,start_new_session=True,cwd=manager.root)
        finally:os.close(log)
    finally:lock.close()
    return {'started':True}


@remote_checks
def prepare_images(manager, key,from_mmf=False):
    from app.release_images import extract_images
    group=[i for i in downloaded(manager) if i['release_key']==key]
    if not group:raise ValueError('Downloaded release is missing.')
    from app.release_batches import batch
    current={i['key'] for i in manager.scoped_items(manager.get('items',[])) if i.get('release_key')==key}
    if current:group=[i for i in group if i['key'] in current]
    context=batch(manager,group,rows(manager))
    if not context:raise ValueError('No new or updated files need release images.')
    group=[i for i in group if i['key'] in context['keys']]
    first=group[0];base=manager.store.config()['download_directory']
    work=manager.directory/'release-images'/key;work.mkdir(parents=True,exist_ok=True)
    records=[];warnings=[];seen=set()
    previous=manager.get('prepared_images:'+key,{})
    if not from_mmf and set(previous.get('keys',[]))=={i['key'] for i in group} and previous.get('images'):
        try:
            for record in previous['images']:verified(record['path'],record,base)
        except (OSError,ValueError):pass
        else:
            manager.progress(phase='complete',message='Images ready. Create and save a collage next.',speed_mbps=0);return
    def progress(stage='verifying_images',count=0,total=None,received=0,expected=None):
        if manager.stopped():raise ValueError('Image preparation stopped.')
        labels={'verifying_images':'Verifying existing images','listing':'Reading archive contents','checking_parts':'Checking archive parts','extracting':'Extracting images','recovering':'Recovering images','fetching_images':'Fetching '+getattr(manager,'label','MMF')+' images','moving_images':'Saving release images','complete':'Images extracted'}
        manager.progress(phase='extracting',progress_stage=stage,progress_unit='percent' if stage=='checking_parts' else 'bytes',
                         message=labels.get(stage,'Preparing images')+' · '+first['release_folder'],
                         image_count=count,image_total=total,done=count,total=total or 0,bytes=received or 0,expected=expected or 0,speed_mbps=0)
    with release_lock(manager.root,base,first['folder'],first['release_folder'],manager.stopped):
        if from_mmf:
            provenance={};fetch=getattr(manager,'fetch_images',None) or fetch_images
            images=fetch(manager.client(),group,work/'gallery',manager.stopped,progress,**({'provenance':provenance,'warnings':warnings} if fetch is fetch_images else {}))
            for index,image in enumerate(images):
                dest,size,checksum=deliver(image,base,first['folder'],first['release_folder'],'gallery--'+image.name,lambda n,total:progress('moving_images',index,len(images),n,total),subdirectories=('release_images',),release_directory=first['release_folder'])
                records.append({'path':str(dest),'size':size,'sha256':checksum,**provenance.get(str(image),{})})
        for item in group:
            manifest=item.get('repack') or {};mid=manifest.get('id')
            if not mid or mid in seen:continue
            seen.add(mid);progress()
            existing=manifest.get('images',[])
            try:
                for record in existing:verified(record['path'],record,base)
            except (OSError,ValueError):existing=[]
            if existing:records.extend(existing);continue
            if from_mmf:continue
            outputs=manifest.get('outputs',[])
            images=[];provenance={}
            if outputs and not from_mmf:
                sources=[verified(r['path'],r,base) for r in outputs]
                from app.processing_tasks import context
                images=extract_images(sorted(sources)[0],work/mid,progress,manager.stopped,warnings=warnings,provenance=provenance,processing=context(manager.store,inputs=sources,base=base,status=lambda phase,message,done,total:manager.progress(phase='extracting',message=message,bytes=done or 0,expected=total or 0,progress_unit='bytes')))
            with image_delivery_batch():
                for index,image in enumerate(images):
                    progress('moving_images',index,len(images))
                    dest,size,checksum=deliver(image,base,first['folder'],first['release_folder'],mid[:8]+'-'+str(index)+'--'+image.name,lambda n,total:progress('moving_images',index,len(images),n,total),subdirectories=('release_images',),release_directory=first['release_folder'])
                    records.append({'path':str(dest),'size':size,'sha256':checksum,'member_path':provenance.get(str(image),'')})
        manager.put('prepared_images:'+key,{'images':records,'keys':[i['key'] for i in group]})
        manager.progress(phase='complete',message=('Images ready. Create and save a collage next.' if records else 'No images found in '+getattr(manager,'label','MMF')+' galleries.' if from_mmf else 'No images found in the archives. You can download images from '+getattr(manager,'label','MMF')+'.'),warnings=warnings,speed_mbps=0)


def start(manager,payload,synchronous=False):
    key=payload.get('release_key')
    if not isinstance(key,str):raise ValueError('Choose a downloaded monthly release.')
    lock=(manager.directory/'worker.lock').open('a')
    try:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise FileExistsError('Wait for the current MMF task to finish.')
        history=rows(manager);group=[i for i in downloaded(manager) if i['release_key']==key]
        current=[i for i in manager.state(release_keys={key})['items'] if i['release_key']==key]
        if any(not i['completed'] for i in current):raise ValueError('Download the available files for this release first.')
        if current:
            current_keys={i['key'] for i in current}
            group=[i for i in group if i['key'] in current_keys]
        if not group:raise ValueError('Choose a downloaded release.')
        directory=Path(manager.store.config()['download_directory'])/group[0]['folder']/group[0]['release_folder']
        from app.release_batches import batch,validate_collage
        context=batch(manager,group,history)
        collage_receipt=validate_collage(directory,context)
        require_release_collage(directory/'release.7z',action='making the release')
        # Do not silently issue a partial release while known files await downloading.
        pending=[p for p in history if p['release_key']==key and p['state']!='complete']
        if pending:
            plan=pending[0]
            issued={k for p in history if p['release_key']==key and p['state']=='complete' for k in p['keys']}
            delta=[i for i in group if i['key'] not in issued]
            if not delta:raise ValueError('No current downloaded files remain for this preparation.')
            plan.update(items=delta,keys=[i['key'] for i in delta],state='pending')
            plan.pop('error',None)
        else:
            completed=[p for p in history if p['release_key']==key and p['state']=='complete']
            issued={k for p in completed for k in p['keys']}
            delta=[i for i in group if i['key'] not in issued]
            if not delta:raise ValueError('No new or updated downloaded files to prepare.')
            number=max((p['number'] for p in completed),default=-1)+1
            title=group[0]['release_folder']+(f' Addendum {number}' if number else '')
            plan={'id':hashlib.sha256((key+':'+str(number)+':'+os.urandom(16).hex()).encode()).hexdigest(),'release_key':key,'number':number,'title':title,'keys':[i['key'] for i in delta],'items':delta,'state':'pending','base':manager.store.config()['download_directory'],'folder':group[0]['folder'],'release_folder':group[0]['release_folder']}
            save(manager,plan)
        config=manager.store.config()
        from app.release_batches import matches
        plan['batch']=context if context and (context['required'] or matches(collage_receipt,context)) else None
        if collage_receipt:plan['collage_set']=collage_receipt
        plan['delivery']=payload.get('delivery')
        plan.setdefault('compression_level',config.get('release_compression_level',7))
        plan['compression_threads']=config.get('release_compression_threads',0)
        plan.setdefault('processing_device',config.get('processing_device','local'))
        plan.setdefault('processing_fallback',config.get('processing_fallback','wait'))
        plan.setdefault('storage_mode',config.get('release_draco_mode','off'))
        plan['draco_mode']='off'
        plan['metadata_privacy']=config.get('release_metadata_privacy',True)
        plan.setdefault('volume_bytes',config.get('release_volume_mib',4000)*1024*1024)
        plan['stl_cleaner']=config.get('release_stl_cleaner','off')
        plan['cotton_level']=config.get('release_cotton_level',0)
        plan['cotton_directory']=config.get('release_cotton_directory','')
        save(manager,plan)
        manager.put('stop',False);manager.put('job',{'phase':'starting','action':'package','release_key':key,'message':'Making '+plan['title'],'errors':[]})
        if synchronous:
            try:execute(manager,plan)
            except Exception as error:
                plan.update(state='failed',error=str(error));save(manager,plan)
                manager.progress(phase='error',message=str(error),speed_mbps=0)
                raise
            return {'started':True,'preparation_id':plan['id']}
        log=os.open(manager.directory/'worker.log',os.O_WRONLY|os.O_APPEND|os.O_CREAT,0o600)
        try:Popen([sys.executable,'-m','app.mmf_release_prepare',str(manager.root),plan['id'],str(lock.fileno()),getattr(manager,'provider','mmf')],pass_fds=(lock.fileno(),),stdout=log,stderr=log,stdin=DEVNULL,start_new_session=True,cwd=manager.root)
        finally:os.close(log)
    finally:lock.close()
    return {'started':True}


def verified(path,receipt,base,progress=None,*,check_hash=True):
    path=Path(path)
    if path.is_symlink() or not path.resolve(strict=True).is_relative_to(Path(base).resolve(strict=True)):
        raise ValueError('Prepared input is outside the configured download folder.')
    if not check_hash:
        if path.stat().st_size!=receipt['size'] or not re.fullmatch('[a-f0-9]{64}',receipt.get('sha256','')):raise ValueError('Downloaded input metadata changed or has no verified checksum: '+path.name)
        if progress:progress(receipt['size'])
        return path
    if current():
        verifier=current()
        report=verifier.files([path],[receipt['sha256']],progress=(lambda phase,message,done,total:progress(done or 0)) if progress else None)
        actual=report[0]['sha256']
    elif progress:
        checksum=hashlib.sha256();count=0
        with path.open('rb') as stream:
            while chunk:=stream.read(1024*1024):
                checksum.update(chunk);count+=len(chunk);progress(count)
        actual=checksum.hexdigest()
    else:actual=digest(path)
    if path.stat().st_size!=receipt['size'] or actual!=receipt['sha256']:
        raise ValueError('Downloaded input changed or is incomplete: '+path.name)
    return path


@remote_checks
def execute(manager,plan):
    config=manager.store.config()
    remote_selected=plan.get('processing_device','local')!='local'
    compression=plan.get('compression_level',config.get('release_compression_level',7))
    threads=plan.get('compression_threads',config.get('release_compression_threads',0))
    metadata_privacy=plan.get('metadata_privacy',config.get('release_metadata_privacy',True))
    volume_bytes=plan.get('volume_bytes',config.get('release_volume_mib',4000)*1024*1024)
    cleaner=plan.get('stl_cleaner',config.get('release_stl_cleaner','off'))
    draco_mode='off' # Upload archives preserve input mesh formats; storage converts after upload.
    cotton_level=plan.get('cotton_level',config.get('release_cotton_level',0))
    cotton_directory=plan.get('cotton_directory',config.get('release_cotton_directory',''))
    work=manager.directory/'release-preparation'/plan['id'];work.mkdir(parents=True,exist_ok=True)
    def progress(phase,percent):
        if manager.stopped():raise ValueError('Preparation stopped. Use the same preparation button to resume.')
        manager.progress(phase=phase,message=plan['title'],bytes=percent,expected=100,progress_unit='percent',cleaner_file=None,cleaner_total=None,current_file=None,file_index=None,file_total=None,speed_mbps=0)
    def metadata_progress(filename,index,total):
        manager.progress(phase='processing_metadata',message='Removing timestamps · '+filename,bytes=round(100*index/max(1,total),1),expected=100,progress_unit='percent',current_file=filename,file_index=index+1,file_total=total,speed_mbps=0)
    def draco_progress(filename,index,total,seconds):
        manager.progress(phase='converting_meshes',message=('Decoding DRC to STL' if draco_mode=='decode' else 'Converting mesh to DRC')+' · '+filename,
                         bytes=index,expected=total,progress_unit='files',current_file=filename,file_index=min(index+1,total),file_total=total,
                         mesh_seconds=round(seconds,1),mesh_done=index,mesh_total=total,speed_mbps=0)
    def pdf_progress(filename,index,total,stage,page,pages,percent):
        manager.progress(phase='processing_pdfs',message=('Verifying washed PDF' if stage=='verifying' else 'Washing PDF')+' · '+filename+' · file '+str(index)+'/'+str(total)+' · page '+str(page)+'/'+str(pages),bytes=round(percent,1),expected=100,progress_unit='percent',current_file=filename,file_index=index,file_total=total,speed_mbps=0)
    last_clean=[0,None]
    cleaner_started=[time.monotonic()]
    def cleaning_progress(filename,index,total,percent):
        if manager.stopped():raise ValueError('STL cleaning stopped. Resume preparation to retry.')
        now=time.monotonic()
        if filename!=last_clean[1]:cleaner_started[0]=now
        if filename==last_clean[1] and now-last_clean[0]<.25 and percent!=100:return
        last_clean[:]=[now,filename]
        overall=100*(index+(percent or 0)/100)/total
        manager.progress(phase='cleaning_stls',message='Cleaning STL · '+filename,bytes=round(overall,1),expected=100,progress_unit='percent',
                         cleaner_file=filename,cleaner_index=index+1,cleaner_total=total,cleaner_done=index+(percent==100),cleaner_file_percent=percent,cleaner_seconds=round(now-cleaner_started[0],1))
    with release_lock(manager.root,plan['base'],plan['folder'],plan['release_folder'],manager.stopped):
        release_archive=Path(plan['base'])/plan['folder']/plan['release_folder']/'release.7z'
        from app.release_batches import validate_collage,candidate_images
        if plan.get('batch'):validate_collage(release_archive.parent,plan['batch'])
        require_release_collage(release_archive,action='making the release')
        manifests={};selected={}
        for item in plan['items']:
            manifest=item.get('repack')
            if not manifest:raise ValueError('This download has no verified repack receipt. Download it again before preparing.')
            manifests[manifest['id']]=manifest;selected.setdefault(manifest['id'],[]).append(item)
        sources=[];images={};reusable=None
        input_total=sum(r['size'] for m in manifests.values() for r in m['outputs'])
        input_files=sum(len(m['outputs']) for m in manifests.values());checked=0;index=0;started=time.monotonic();last_report=[0]
        for mid,manifest in manifests.items():
            outputs=[]
            for receipt in manifest['outputs']:
                index+=1
                def checking(n,force=False):
                    if manager.stopped():raise ValueError('Preparation stopped. Resume to retry.')
                    now=time.monotonic()
                    if force or now-last_report[0]>=.25 or n==receipt['size']:
                        manager.progress(phase='verifying_inputs',message='Checking input '+str(index)+'/'+str(input_files)+' · '+Path(receipt['path']).name,
                            bytes=checked+n,expected=input_total,progress_unit='bytes',current_file=Path(receipt['path']).name,file_index=index,file_total=input_files,
                            speed_mbps=round((checked+n)/max(now-started,.001)/1e6,2))
                        last_report[0]=now
                checking(0,True)
                outputs.append(verified(receipt['path'],receipt,plan['base'],checking,**({'check_hash':False} if remote_selected else {})));checked+=receipt['size']
            outputs.sort();prefixes=manifest.get('source_prefixes',{})
            for r in manifest.get('images',[]):images[r['path']]=r
            if manifest.get('kind')=='original_archives':
                head=selected[mid][0]
                sources.append({'path':outputs[0],'folder':safe_component(head['object_name'])+'/'+archive_name(head['filename'])[:-3]+'-'+mid[:8]})
                continue
            if cleaner=='off' and manifest.get('metadata_privacy',False)==metadata_privacy and len(manifests)==1 and manifest.get('stl_cleaner',{}).get('mode','off')=='off' and manifest.get('compression_level')==compression and manifest.get('policy_version')==POLICY_VERSION and set(manifest.get('source_keys',[]))==set(plan['keys']) and all(re.search(r'\.7z(?:\.\d{3,})?$',p.name,re.I) and p.stat().st_size<=volume_bytes for p in outputs):
                reusable=outputs
            include=[]
            for item in selected[mid]:
                # Legacy downloader used this same object/archive directory layout.
                prefix=prefixes.get(item['key']) or safe_component(item['object_name'])+'/'+archive_name(item['filename'])[:-3]
                include.append(prefix)
            sources.append({'path':outputs[0],'folder':safe_component(manifest.get('release_name') or 'Release')+'-'+mid[:8] if len(manifests)>1 else '', 'include_prefixes':sorted(set(include))})
            for r in manifest.get('images',[]):images[r['path']]=r
        for record in manager.get('prepared_images:'+plan['release_key'],{}).get('images',[]):
            images.setdefault(record['path'],record)
        if plan.get('batch'):
            images={r['path']:r for r in candidate_images(plan['items'],manager.get('prepared_images:'+plan['release_key'],{}))}
        image_paths={str(verified(r['path'],r,plan['base'])) for r in images.values()}
        image_dir=release_archive.parent/'release_images'
        if image_dir.is_symlink():raise ValueError('Release images folder must not be a symbolic link.')
        for image in ([] if plan.get('batch') else image_dir.glob('*')):
            if image.suffix.lower() in ('.jpg','.jpeg','.png','.webp'):
                if image.is_symlink() or not image.is_file():raise ValueError('Invalid release image: '+image.name)
                image_paths.add(str(image))
        if image_paths or draco_mode!='off':reusable=None
        remote_outputs=False
        if reusable:
            if remote_selected:
                for manifest in manifests.values():
                    for receipt in manifest['outputs']:verified(receipt['path'],receipt,plan['base'])
            packed=reusable
            manager.progress(phase='moving',message='Reusing verified archive · '+plan['title'],bytes=0,expected=0)
        else:
            identity=hashlib.sha256((plan['id']+json.dumps(sorted(plan['keys']))).encode()).hexdigest()
            packed=None
            if plan.get('processing_device','local')!='local':
                from app.processing import remote_repack
                cotton_options={}
                if cleaner=='cotton':
                    from app.stl_cleaner import cotton_executable
                    cotton_options={'cotton_level':cotton_level,'cotton_sha256':digest(cotton_executable(manager.root,cotton_level,cotton_directory))}
                def remote_progress(phase,message,done,total):
                    manager.progress(phase=phase,message=message,bytes=done or 0,expected=total or 0,progress_unit='bytes' if phase in ('remote_staging','remote_returning') else 'percent',speed_mbps=0)
                packed=remote_repack(manager.root,plan['base'],plan['processing_device'],plan.get('processing_fallback','wait'),sources,sorted(image_paths),
                                     [r for manifest in manifests.values() for r in manifest['outputs']],work/'packed',identity,
                                     {'compression_level':compression,'compression_threads':threads,'metadata_privacy':metadata_privacy,'volume_bytes':volume_bytes,'release_name':plan['title'],'stl_cleaner':cleaner,**cotton_options},remote_progress,manager.stopped)
                remote_outputs=packed is not None
            if packed is None:
                if remote_selected:
                    # The worker normally hashes inputs while staging. If it
                    # was offline and local fallback was explicitly permitted,
                    # perform the original local verification before packaging.
                    for manifest in manifests.values():
                        for receipt in manifest['outputs']:verified(receipt['path'],receipt,plan['base'])
                packed=repack(sources[0]['path'],work/'packed',identity,progress,manager.stopped,compression_level=compression,compression_threads=threads,metadata_privacy=metadata_privacy,metadata_progress=metadata_progress,pdf_progress=pdf_progress,volume_bytes=volume_bytes,sources=sources,release_name=plan['title'],stl_cleaner=cleaner,cotton_level=cotton_level,cotton_directory=cotton_directory,cleaner_progress=cleaning_progress,release_images=sorted(image_paths),draco_mode=draco_mode,draco_progress=draco_progress)
        if not reusable:
            plan['draco']=json.loads((work/'packed/repack.json').read_text()).get('draco')
        for record in manager.get('prepared_images:'+plan['release_key'],{}).get('images',[]):
            images.setdefault(record['path'],record)
        fallback=[]
        sub=();outputs=[]
        def moving(n,total):
            if manager.stopped():raise ValueError('Preparation stopped. Use the preparation button to resume.')
            manager.progress(phase='moving',message='Saving release · '+plan['title'],bytes=n,expected=total,progress_unit='bytes',speed_mbps=0)
        for index,path in enumerate(packed,1):
            if manager.stopped():raise ValueError('Preparation stopped. Use the preparation button to resume.')
            dest,size,checksum=deliver(path,plan['base'],plan['folder'],plan['release_folder'],plan['title']+'.7z'+(f'.{index:03}' if len(packed)>1 else ''),moving,subdirectories=sub,release_directory=plan['release_folder'],**({'prefer_link':True} if remote_outputs else {}));outputs.append({'path':str(dest),'size':size,'sha256':checksum})
        for r in images.values():
            path=verified(r['path'],r,plan['base'])
            deliver(path,plan['base'],plan['folder'],plan['release_folder'],path.name,moving,subdirectories=(*sub,'release_images'),release_directory=plan['release_folder'])
        for path in fallback:
            deliver(path,plan['base'],plan['folder'],plan['release_folder'],path.name,moving,subdirectories=('release_images',),release_directory=plan['release_folder'])
        require_release_collage(release_archive,action='making the release')
        plan.update(state='complete',metadata_privacy=metadata_privacy,stl_cleaner=cleaner,cotton_level=cotton_level,compression_level=compression,volume_bytes=volume_bytes,outputs=outputs,directory=str(Path(plan['base'])/plan['folder']/plan['release_folder']/Path(*sub)),completed_at=time.time(),collage_included=True)
        save(manager,plan)
        # deliver() has verified the final archives, and the complete plan is
        # durable. Local packed archives are now redundant; keep tiny receipts.
        from app.local_cleanup import clean_plan
        cleanup_report=[0]
        def cleanup_progress(stage,done,total):
            if manager.stopped():raise ValueError('Local cleanup paused; remaining copies are retained.')
            if time.monotonic()-cleanup_report[0]>.5 or done==total:
                manager.progress(phase='moving',message='Cleaning local package copies · '+plan['title'],bytes=done,expected=total,progress_unit='bytes')
                cleanup_report[0]=time.monotonic()
        try:
            result=clean_plan(manager.root,getattr(manager,'provider','mmf'),plan,delete=True,delivered=True,progress=cleanup_progress)
            plan['local_package_cleanup']={'state':'complete','removed_bytes':result['removed_bytes']}
        except (OSError,ValueError) as error:
            plan['local_package_cleanup']={'state':'warning','message':str(error)}
            manager.progress(warnings=['Release saved; local package cleanup needs retry: '+str(error)])
        save(manager,plan)
        manager.progress(phase='complete',message=plan['title']+' prepared',bytes=100,expected=100)
        if remote_outputs:
            from app.processing import acknowledge
            try:acknowledge(manager.root,plan['base'],work/'packed')
            except (OSError,ValueError):manager.progress(warnings=['Release saved; temporary worker output cleanup will need retry when shared storage reconnects.'])
        conversion=plan.get('draco') or {}
        if draco_mode!='off':
            warnings=[r['name']+': '+r['reason'] for r in conversion.get('skipped',[])]
            if conversion.get('nested_archives_unchanged'):warnings.append('Nested archives were retained without mesh conversion: '+str(len(conversion['nested_archives_unchanged'])))
            manager.progress(warnings=warnings,mesh_done=len(conversion.get('converted',[])),mesh_total=len(conversion.get('converted',[]))+len(conversion.get('skipped',[])))


if __name__=='__main__':
    from app.mmf_manager import MMFManager
    from app.subscription_store import SubscriptionStore
    if len(sys.argv)>4 and sys.argv[4]=='gumroad':
        from app.gumroad_manager import GumroadManager
        manager=GumroadManager(SubscriptionStore(Path(sys.argv[1])))
    else:manager=MMFManager(SubscriptionStore(Path(sys.argv[1])))
    plan=None
    try:
        if sys.argv[2].startswith('cleanup:'):
            cleanup_plan=next(p for p in rows(manager) if p['id']==sys.argv[2][8:])
            cleanup_published_sources(manager,cleanup_plan)
        elif sys.argv[2].startswith('gallery:'):prepare_images(manager,sys.argv[2][8:],from_mmf=True)
        elif sys.argv[2].startswith('images:'):prepare_images(manager,sys.argv[2][7:])
        else:
            plan=next(p for p in rows(manager) if p['id']==sys.argv[2])
            execute(manager,plan)
    except Exception as error:
        if plan and plan.get('state')!='complete':
            plan.update(state='failed',error=str(error));save(manager,plan)
        manager.progress(phase='error',message=str(error),speed_mbps=0)
    finally:
        try:
            if plan and plan.get('state')=='complete' and plan.get('delivery') and not manager.stopped():
                try:
                    from app.mmf_release_upload import start as upload
                    upload(manager,{'preparation_id':plan['id'],'delivery':plan['delivery']})
                except Exception as error:
                    manager.progress(phase='error',message='Archive ready, but release delivery could not start: '+str(error),speed_mbps=0)
        finally:os.close(int(sys.argv[3]))
