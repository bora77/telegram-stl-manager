"""Opt-in Auto-fill collage sets; existing images and drafts are preserved."""
from contextlib import ExitStack
import fcntl
import json
import re
from pathlib import Path
import time
import uuid
from app.collages import CollageStore,collage_filename,collage_title
from app.collage_auto import execute as suggest
from app.file_delivery import deliver,release_lock,digest
from app.no_release import release_is_empty,MESSAGE as NO_RELEASE_MESSAGE

class MissingCollageStore(CollageStore):
    def deliver_export(self,output,release,job,progress,phase):
        # Organizer automation never replaces even a previously known collage.
        with self.db() as db:row=db.execute('SELECT revision FROM selections WHERE release_id=?',(release['id'],)).fetchone()
        if not row or row[0]!=self.organizer_revision:raise ValueError('The manual collage draft changed; automatic save was skipped.')
        return deliver(output,release['base'],release['folder'],release['month'],job['filename'],progress,phase,release_directory=release['month'])

def existing(directory,folder,month):
    if directory.is_symlink():raise ValueError('Collage release directory is a symbolic link.')
    if (directory/'.collage-set.json').exists():return True
    if not directory.is_dir():return False
    # A user collage may have any filename. Treat all images beside the
    # archives conservatively as intentional; extracted images live below.
    return any(p.suffix.lower() in ('.jpg','.jpeg','.png','.webp')
               for p in directory.iterdir() if p.is_file() or p.is_symlink())

def coverage(plan, months=None):
    """Snapshot directory metadata during work, never rescan the NAS on polling."""
    from app.collage_sets import read
    folder=plan['creator_folder'];base=Path(plan['base'])/folder
    if months is None:
        records=plan.get('files',[]) or [r for g in plan.get('groups',[]) for r in g['records']]
        months={r.get('release_directory') or r.get('month') for r in records if r.get('month')}
    result=plan.setdefault('collage_coverage',{})
    for month in months:
        if release_is_empty(plan,month):result[month]={'state':'not_applicable','count':0};continue
        try:
            directory=base/month
            if directory.is_symlink():raise ValueError('Symbolic link')
            manifest=read(directory)
            if manifest:
                count=sum((directory/f['filename']).is_file() and not (directory/f['filename']).is_symlink() and (directory/f['filename']).stat().st_size==f['size'] for f in manifest['files'])
                state='present' if count==len(manifest['files']) else 'missing'
            else:
                stems=[Path(collage_filename({'folder':folder,'month':month},legacy=old)).stem.casefold() for old in (False,True)]
                count=sum(p.is_file() and not p.is_symlink() and p.suffix.lower() in ('.jpg','.jpeg','.png','.webp') and
                          (any(p.stem.casefold()==stem or p.stem.casefold().startswith((stem+'-',stem+' - ')) for stem in stems) or 'collage' in p.stem.casefold())
                          for p in directory.iterdir()) if directory.is_dir() else 0
                state='present' if count else 'missing'
            result[month]={'state':state,'count':count}
        except (OSError,ValueError,TypeError,KeyError):result[month]={'state':'unknown','count':0}
    from app.collage_naming import preview
    preview(plan,months)
    return result

def create_missing(worker,month):
    worker.check();folder=worker.job['creator_folder'];base=Path(worker.job['base'])
    if Path(worker.store.config()['download_directory']).resolve()!=base.resolve():raise ValueError('Storage folder changed; collage creation deferred.')
    directory=base/folder/month
    results=worker.job.setdefault('collage_results',{});entry=results.setdefault(month,{})
    if release_is_empty(worker.job,month):entry.update(state='not_applicable',message=NO_RELEASE_MESSAGE);worker.save();return
    collages=MissingCollageStore(worker.store)
    with release_lock(worker.store.root,base,folder,month,worker.stopped):
        # A partial set owned by this job may be continued; never replace user work.
        owned=entry.get('exports',{})
        partial=bool(owned) and entry.get('state')!='created' and not (directory/'.collage-set.json').exists()
        if partial:
            own_names={collages.export_status(export_id)['filename'] for export_id in owned.values()}
            if any(p.suffix.lower() in ('.jpg','.jpeg','.png','.webp') and p.name not in own_names for p in directory.iterdir()):
                entry.update(state='existing',message='User image added beside the archives; automatic collage retry skipped.');worker.save();return
        if existing(directory,folder,month) and not partial:
            own=None
            if entry.get('export_id'):
                try:own=collages.export_status(entry['export_id'])
                except ValueError:pass
            if own and own['state']=='completed' and (directory/own['filename']).is_file() and digest(directory/own['filename'])==own['sha256']:
                entry.update(state='created',filename=own['filename'],message='Automatic collage already saved.')
            else:entry.update(state='existing',message='Existing collage or saved collage set kept.')
            worker.save();return
        images=directory/'release_images'
        if not images.is_dir() or images.is_symlink():entry.update(state='no_images',message='No extracted images are available; collage skipped.');worker.save();return
        worker.image_begin(month,['analyze','render'],reuse=True)
        worker.progress('collage_indexing','Reading release images · '+month,None,None,'images')
        opened=collages.index(folder,month);ids=[r['id'] for r in opened['images'] if not r['reason']]
        if not ids:entry.update(state='no_images',message='No readable extracted images are available; collage skipped.');worker.save();return
        # Do not silently finish or replace someone else's manual editor draft.
        with collages.db() as db:
            drafts=db.execute('SELECT r.id,s.revision FROM releases r JOIN selections s ON s.release_id=r.id WHERE r.base=? AND r.folder=? AND r.month=? AND s.revision>0',
                              (str(base.resolve()),folder,month)).fetchall()
        if any(r['id']!=opened['release']['id'] or r['revision']!=entry.get('draft_revision') for r in drafts):
            entry.update(state='draft',message='Existing manual collage draft kept; finish it in the editor.');worker.save();return
        with (collages.cache/'auto-worker.lock').open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise ValueError('Auto-fill is busy; retry missing collages later.')
            job={'id':uuid.uuid4().hex,'release_id':opened['release']['id'],'image_ids':ids,'seed':0,'state':'running','done':0,'total':len(ids),'message':'Reading image sources…'}
            def analysis_progress(j):
                worker.image_advance('analyze',j['done'],j['total'])
                worker.progress('collage_analysis',j['message']+' · '+month,j['done'],j['total'],'images',processing_host=j.get('processing_host'))
            suggest(collages,job,worker.stopped,analysis_progress)
        worker.check()
        if job['state']!='complete':raise ValueError(job['message'])
        cards=entry.get('cards') or job['result']['cards']
        if not cards:raise ValueError('Auto-fill could not select an image.')
        drafts=[];used=set()
        for card in cards:
            name=re.sub(r'[\x00-\x1f\x7f]',' ',card['name'])[:70]
            base_name=name;counter=2
            while name.casefold() in used:name=base_name+' '+str(counter);counter+=1
            used.add(name.casefold())
            draft={'images':card['images'],'labels':card['labels'],'layout':card['layout'],'shape':'square','theme':'dark',
                   'title':(collage_title(folder,month)+' · '+name)[:120]}
            drafts.append({**card,'name':name,'draft':draft})
        entry['cards']=cards
        payload={**drafts[0]['draft'],'release_id':opened['release']['id'],'revision':opened['revision'],
                 'cards':drafts,'active_card':drafts[0]['id']}
        with ExitStack() as stack:
            operation=stack.enter_context((collages.cache/'operation.lock').open('a'));fcntl.flock(operation,fcntl.LOCK_EX)
            with collages.db() as db:active=[r[0] for r in db.execute("SELECT id FROM exports WHERE state IN ('queued','rendering','saving')")]
            for export_id in active:
                status=collages.export_status(export_id)
                if export_id not in {entry.get('export_id'),*owned.values()} and status['state'] in ('queued','rendering','saving'):raise ValueError('A collage export is active; retry missing collages later.')
            lock=stack.enter_context((collages.cache/'worker.lock').open('a'))
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise ValueError('A collage export is active; retry missing collages later.')
            if existing(directory,folder,month) and not partial:entry.update(state='existing',message='Existing collage kept.');worker.save();return
            entry['draft_revision']=collages.save_selection(payload)['revision'];collages.organizer_revision=entry['draft_revision'];worker.save()
            update=collages.update_export
            def progress(export_id,**values):
                update(export_id,**values)
                fraction=.75+.25*min(1,(values.get('done') or 0)/values['total']) if values.get('state')=='saving' and values.get('total') else .25
                worker.image_advance('render',index+fraction,len(drafts))
                if values.get('state')!='failed':worker.progress('collage_saving',values.get('message','Saving collage')+' · '+month,values.get('done'),values.get('total'),'bytes',processing_host=getattr(collages,'processing_host',None))
            collages.update_export=progress
            export_ids=[]
            for index,card in enumerate(drafts):
                worker.check()
                worker.image_advance('render',index,len(drafts))
                worker.progress('collage_rendering',f'Collage {index+1}/{len(drafts)} · '+card['name']+' · '+month,index,len(drafts),'collages')
                previous=owned.get(card['id'])
                if previous:
                    saved=collages.export_status(previous)
                    if saved['state']=='completed':
                        target=directory/saved['filename']
                        if not target.is_file() or digest(target)!=saved['sha256']:raise ValueError('A previously generated collage changed; review it in the editor.')
                        export_ids.append(previous);continue
                options={**card['draft'],'release_id':opened['release']['id']}
                if len(drafts)>1 or card['kind']=='model':options.update(card_name=card['name'],card_kind=card['kind'])
                preview=collages.preview(options);worker.check()
                export_id=uuid.uuid4().hex
                with collages.db() as db:
                    if previous:db.execute("UPDATE exports SET state='interrupted',message='Replaced by organizer retry.' WHERE id=? AND state IN ('queued','rendering','saving')",(previous,))
                    db.execute('INSERT INTO exports(id,release_id,preview_id,filename,state,message,phase,done,heartbeat,created) VALUES(?,?,?,?,?,?,?,?,?,?)',
                               (export_id,opened['release']['id'],preview['id'],preview['filename'],'queued','Creating missing organizer collage.','preparing',0,time.time(),time.time()))
                owned[card['id']]=export_id
                entry.update(exports=owned,export_id=export_id,state='saving',selected_images=len({i for c in cards for i in c['images']}),review_suggested=bool(job['result']['uncertain']));worker.save()
                collages.run_export(export_id);worker.check()
                exported=collages.export_status(export_id)
                if exported['state']!='completed':raise ValueError(exported['message'])
                export_ids.append(export_id)
                worker.image_advance('render',index+1,len(drafts))
            from app.collage_sets import finalize
            if (directory/'.collage-set.json').exists():
                entry.update(state='existing',message='A saved collage set appeared during processing; it was preserved.');worker.save();return
            finalize(collages,{'release_id':opened['release']['id'],'export_ids':export_ids},release_locked=True)
            entry.update(state='created',collage_count=len(export_ids),message=f'{len(export_ids)} square collage(s) created.')
            worker.image_advance('render',1,1)
            worker.save()

def generate_ready(worker):
    if not worker.job.get('create_collages') and not worker.job.get('storage_config',{}).get('storage_naming_template'):return
    groups={}
    for group in worker.job['groups']:groups.setdefault(group.get('release_directory',group['month']),[]).append(group)
    seen=getattr(worker,'_collage_seen',set());worker._collage_seen=seen
    for month,archives in sorted(groups.items()):
        if month in seen or any(g['state']!='completed' for g in archives):continue
        worker.check();seen.add(month)
        try:
            if worker.job.get('create_collages'):create_missing(worker,month)
            if worker.job.get('storage_config',{}).get('storage_naming_template'):
                from app.collage_naming import rename_month
                rename_month(worker,month)
                naming=worker.job.get('collage_name_jobs',{}).get(month,{})
                if naming.get('state')=='protected':
                    worker.job.setdefault('collage_results',{}).setdefault(month,{}).update(state='existing',message=naming['message'],naming_protected=True)
            if not worker.job.get('create_collages') and worker.job.get('collage_results',{}).get(month,{}).get('state')=='failed':
                worker.job['collage_results'].pop(month,None)
        except Exception as error:
            worker.check() # Stop/mount loss must pause the operation.
            worker.job.setdefault('collage_results',{}).setdefault(month,{}).update(state='failed',message=str(error))
            worker.save()
        coverage(worker.job,[month])
    values=list(worker.job.get('collage_results',{}).values())
    summary={name:sum(v.get('state')==name for v in values) for name in ('created','existing','draft','no_images','failed')}
    summary['created']=sum(v.get('collage_count',1) for v in values if v.get('state')=='created')
    worker.job['collage_summary']=summary
    worker.job['collage_failed']=summary['failed']
    worker.job['collage_warnings']=[month+': '+entry['message'] for month,entry in worker.job.get('collage_results',{}).items() if entry.get('state') in ('failed','draft','no_images') or entry.get('naming_protected')]
    worker.save()
