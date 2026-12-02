"""Journalled collage filename changes, preserving pixels and saved-set receipts."""
from contextlib import ExitStack
from pathlib import Path
import json
import fcntl
import os
import sqlite3
import time
from app.collages import collage_filename
from app.collage_sets import read,FORMAT,MANIFEST
from app.file_delivery import digest,release_lock
from app.release_rules import release_month
from app.storage_naming import filename,deliver_stored

def candidates(plan,month):
    template=plan.get('storage_config',{}).get('storage_naming_template','')
    if not template:return []
    directory=Path(plan['base'])/plan['creator_folder']/month
    if directory.is_symlink():raise ValueError('Collage directory is a symbolic link.')
    saved=read(directory)
    if saved:items=saved['files']
    else:
        stems=[Path(collage_filename({'folder':plan['creator_folder'],'month':month},legacy=old)).stem for old in (False,True)]
        items=[{'filename':p.name,'size':p.stat().st_size} for p in directory.iterdir()
               if p.is_file() and not p.is_symlink() and p.suffix.lower()=='.jpg' and
               any(p.stem.casefold()==s.casefold() or p.stem.casefold().startswith((s.casefold()+'-',s.casefold()+' - ')) for s in stems)] if directory.is_dir() else []
    result=[]
    for item in items:
        name=item['filename'];target=filename(name[:-4]+'.zip',plan['creator_folder'],release_month(month),plan['storage_config'],release=month)[:-4]+'.jpg'
        result.append({**item,'target':target})
    return result

def preview(plan,months):
    result=plan.setdefault('collage_name_plan',{})
    for month in months:
        try:result[month]=[r for r in candidates(plan,month) if r['filename']!=r['target']]
        except (ValueError,OSError) as error:result[month]=[{'error':str(error)}]
    return result

def referenced_by_release(root,directory):
    # Prepared batches pin their collage receipts. Do not invalidate an upload
    # or publication already in progress merely to change a stored filename.
    for provider in ('mmf','gumroad'):
        path=Path(root)/'data'/provider/'manager.sqlite3'
        if not path.exists():continue
        try:
            with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as db:
                for raw, in db.execute('SELECT data FROM telegram_preparations'):
                    plan=json.loads(raw)
                    if plan.get('directory')==str(directory) and plan.get('collage_set') and not plan.get('retired'):return True
        except sqlite3.OperationalError:continue
    return False

def rename_month(worker,month):
    plan=worker.job;folder=plan['creator_folder'];directory=Path(plan['base'])/folder/month
    jobs=plan.setdefault('collage_name_jobs',{});job=jobs.get(month)
    with release_lock(worker.store.root,plan['base'],folder,month,worker.stopped):
        if any(p.is_symlink() for p in (directory,*directory.parents)):raise ValueError('Collage directory contains a symbolic link.')
        if referenced_by_release(worker.store.root,directory):
            jobs[month]={'state':'protected','message':'Collages are pinned by a prepared release; names retained.'};worker.save();return
        with ExitStack() as stack:
            (worker.store.root/'data/collages').mkdir(exist_ok=True,parents=True)
            for name in ('operation.lock','worker.lock'):
                lock=stack.enter_context((worker.store.root/'data/collages'/name).open('a'))
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise ValueError('Collage editor is saving; retry collage naming later.')
            if not job or job.get('state')=='complete':
                items=candidates(plan,month)
                if not any(r['filename']!=r['target'] for r in items):return
                job={'state':'planned','items':items,'manifest':read(directory)};jobs[month]=job;worker.save()
            worker.check()
            # Verify all sources/targets before changing the selected-set receipt.
            for item in job['items']:
                path=directory/item['filename']
                if not path.exists() and job.get('committed'):path=directory/item['target']
                if path.is_symlink() or not path.is_file() or path.stat().st_size!=item['size']:raise ValueError('Collage changed or disappeared: '+item['filename'])
                checksum=digest(path)
                if item.get('sha256') and item['sha256']!=checksum:raise ValueError('Collage changed: '+item['filename'])
                item['sha256']=checksum
                target=directory/item['target']
                if target.exists() and (target.is_symlink() or target.stat().st_size!=item['size'] or digest(target)!=checksum):raise ValueError('A different collage already uses '+item['target'])
            by_target={}
            for item in job['items']:
                key=item['target'].casefold()
                if key in by_target and by_target[key]['sha256']!=item['sha256']:raise ValueError('Collage naming template gives different pictures the same filename.')
                by_target[key]=item
            worker.save()
            for item in job['items']:
                worker.check();source=directory/item['filename'];target=directory/item['target']
                if not source.exists() and job.get('committed'):continue
                worker.progress('collage_naming','Renaming collage · '+item['target'],None,None,'files')
                _,size,checksum=deliver_stored(source,plan['base'],folder,None,item['target'],release_directory=month)
                if size!=item['size'] or checksum!=item['sha256']:raise ValueError('Renamed collage verification failed.')
            # New filenames are durable before the manifest/DB changes; old
            # names stay available until both references have been committed.
            manifest={**(job['manifest'] or {'format':FORMAT,'created_at':time.time()}),'files':[]}
            for item in by_target.values():
                manifest['files'].append({k:v for k,v in {**item,'filename':item['target']}.items() if k!='target'})
            worker.store.atomic_write(directory/MANIFEST,manifest)
            dbpath=worker.store.root/'data/collages.sqlite3'
            if dbpath.exists():
                with sqlite3.connect(dbpath) as db:
                    for item in job['items']:
                        db.execute('''UPDATE exports SET filename=? WHERE filename=? AND sha256=? AND state='completed'
                            AND release_id IN (SELECT id FROM releases WHERE base=? AND folder=? AND month=?)''',
                            (item['target'],item['filename'],item['sha256'],plan['base'],folder,month))
            job['committed']=True;worker.save()
            keep={r['target'] for r in job['items']}
            for item in job['items']:
                worker.check();old=directory/item['filename']
                if item['filename'] in keep or not old.exists():continue
                if old.is_symlink() or digest(old)!=item['sha256'] or digest(directory/item['target'])!=item['sha256']:raise ValueError('Collage changed before old-name cleanup.')
                old.unlink()
            job.update(state='complete',renamed=sum(r['filename']!=r['target'] for r in job['items']));worker.save()
