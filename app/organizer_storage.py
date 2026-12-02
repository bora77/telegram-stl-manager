"""Journalled final-storage conversion for explicitly applied organizer plans."""
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path
from app.file_delivery import deliver,digest
from app.storage_conversion import prepare

def annotate(plan,history):
    if not plan.get('topic_url') or not plan.get('base'):return
    stored=history.stored_files(plan['topic_url'])
    protected={}
    for provider in ('mmf','gumroad'):
        database=history.path.parent/provider/'manager.sqlite3'
        if not database.is_file():continue
        try:
            with sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True) as db:
                rows=db.execute("SELECT data FROM telegram_preparations WHERE json_extract(data,'$.folder')=?",(plan['creator_folder'],)).fetchall()
            for raw, in rows:
                release=json.loads(raw)
                if release.get('retired') or release.get('state')!='complete':continue
                for output in release.get('outputs',[]):protected[(output['path'],output.get('size'))]=provider.upper()
        except sqlite3.OperationalError:continue # Provider has not prepared any releases yet.
    for file in plan.get('files',[]):
        for key in ('storage_managed','storage_identity','storage_mode','storage_receipt','storage_origins','storage_conversion_planned','storage_protected'):file.pop(key,None)
        path=str(Path(plan['base'])/plan['creator_folder']/file['source'])
        target=str(Path(plan['base'])/plan['creator_folder']/file['destination']) if file.get('destination') else ''
        owner=protected.get((path,file['size'])) or protected.get((target,file['size']))
        if owner:file['storage_protected']=owner
        saved=stored.get((path,file['size']))
        if not saved:continue
        known_ids={mid for r in saved['origins'] for mid in r['source_message_ids']}
        if file.get('archive_version') and not set(file.get('source_message_ids',[]))<=known_ids:continue
        row=saved['image'];receipt=saved['receipt']
        file.update(storage_managed=True,storage_identity=receipt['identity'],storage_mode=receipt['mode'],
                    storage_receipt=receipt,storage_origins=saved['origins'],telegram_status='matched',already_recorded=True,would_record=False,
                    match_kind='Verified stored representation',telegram_name='Stored copy of recorded Telegram files',telegram_size='Recorded source',
                    image_status=row['image_status'],image_count=row['image_count'],images_extracted_at=row['images_extracted_at'])
    for file in plan.get('files',[]):file['storage_conversion_planned']=file.get('telegram_status')=='matched' and pending_conversion(file,plan.get('storage_mode','off'))

def pending_conversion(file,mode):
    if mode=='off' or file.get('storage_protected'):return False
    if not file.get('storage_managed'):return True
    old=file['storage_mode']
    return (old=='decode')!=(mode=='decode') or (not file['storage_receipt']['conversion']['converted'] and old!=mode)

def stored_groups(plan,include_complete=False):
    groups={};mode=plan.get('storage_mode','off')
    for record in plan.get('files',[]):
        if not record.get('storage_managed') or (not include_complete and not pending_conversion(record,mode) and record.get('image_status')):continue
        key=record['month']+'/stored:'+record['storage_identity']
        group=groups.setdefault(key,{'key':key,'month':record['month'],'release_directory':record['release_directory'],'records':[],'state':'pending','storage_only':True,'storage_origins':record['storage_origins']})
        group['records'].append(json.loads(json.dumps(record)))
    for group in groups.values():
        expected={o['destination'] for o in group['records'][0]['storage_receipt']['outputs']}
        actual={str(Path(plan['base'])/plan['creator_folder']/r['source']) for r in group['records']}
        if actual!=expected:group['storage_error']='A recorded storage archive is missing a part. Restore the complete set before applying conversion.'
    return groups

def apply(worker,group,pinned,work,images):
    mode=worker.job.get('storage_mode','off')
    if mode=='off':return
    if any(r.get('storage_protected') for r in group['records']):return
    if group.get('storage_only') and not pending_conversion(group['records'][0],mode):return
    if group.get('storage_error'):raise ValueError(group['storage_error'])
    state=group.setdefault('storage',{})
    directory=group.get('release_directory',group['month'])
    def checksum(relative,size,label):
        value=hashlib.sha256();done=0;started=time.monotonic()
        fd,name=pinned.parent(relative)
        try:source=os.open(name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=fd)
        finally:os.close(fd)
        with os.fdopen(source,'rb') as stream:
            while block:=stream.read(4*1024*1024):
                worker.check();value.update(block);done+=len(block);seconds=time.monotonic()-started
                worker.progress('storage_verifying_inputs',label+' · '+Path(relative).name,done,size,'bytes',elapsed_seconds=seconds,speed_bps=done/max(seconds,.001))
        if done!=size:raise ValueError('Archive size changed during storage verification.')
        return value.hexdigest()
    def progress(**kw):
        worker.check();worker.progress('storage_'+kw.get('phase','preparing'),kw.get('message','Preparing storage'),kw.get('bytes'),kw.get('total'),
                                       'files' if kw.get('phase')=='converting_meshes' else 'bytes' if kw.get('phase')=='moving' else 'percent',elapsed_seconds=kw.get('seconds'),speed_bps=kw.get('speed_bps'))
    def cleanup():
        for output in state['receipt']['outputs']:
            path=Path(output['destination'])
            relative=str(path.relative_to(pinned.path));info=pinned.info(relative)
            if not info or info['size']!=output['size'] or checksum(relative,output['size'],'Checking stored archive')!=output['sha256'] or pinned.info(relative)!=info:raise ValueError('Converted storage archive changed before original cleanup.')
        keep={o['destination'] for o in state['receipt']['outputs']}
        for source in state['inputs']:
            worker.check();relative=source['relative'];path=pinned.path/relative
            if str(path) in keep:continue
            current=pinned.info(relative)
            if current is None:continue
            if current['size']!=source['size'] or checksum(relative,source['size'],'Checking original before cleanup')!=source['sha256']:raise ValueError('Organized original changed during conversion; it was retained.')
            if pinned.info(relative)!=current:raise ValueError('Original changed during storage cleanup.')
            fd,name=pinned.parent(relative)
            try:os.unlink(name,dir_fd=fd);os.fsync(fd)
            finally:os.close(fd)
        state['state']='complete';worker.save()
    if state.get('committed'):
        cleanup();return
    inputs=[]
    from app.release_images import volume_key
    for record in sorted(group['records'],key=lambda r:volume_key(r['filename'])[1]):
        relative=record['destination'];current=pinned.info(relative)
        if current is None or current!=pinned.destination_identity(record):raise ValueError('Organized source changed before storage conversion.')
        path=pinned.path/relative;source_hash=checksum(relative,record['size'],'Checking archive for storage conversion')
        if pinned.info(relative)!=current:raise ValueError('Organized source changed during verification.')
        inputs.append({'relative':relative,'size':record['size'],'sha256':source_hash})
        record['storage_source_sha256']=source_hash
    identity=hashlib.sha256(json.dumps([worker.job['topic_url'],inputs,mode],sort_keys=True).encode()).hexdigest()
    outputs,report=prepare(pinned.path/inputs[0]['relative'],work/'storage',identity,mode,worker.job.get('storage_config',{}),progress,worker.stopped)
    if report['converted']:
        stored=[]
        for output in outputs:
            started=time.monotonic()
            def moving(n,total):
                seconds=time.monotonic()-started
                progress(phase='moving',message='Saving '+output.name,bytes=n,total=total,seconds=seconds,speed_bps=n/max(seconds,.001))
            path,size,output_hash=deliver(output,worker.job['base'],worker.job['creator_folder'],group['month'],output.name,
                                       moving,release_directory=directory)
            stored.append({'destination':str(path),'size':size,'sha256':output_hash})
    else:stored=[{'destination':str(pinned.path/i['relative']),'size':i['size'],'sha256':i['sha256']} for i in inputs]
    origins=group.get('storage_origins') or group['records']
    receipt={'identity':identity,'mode':mode,'outputs':stored,'conversion':report,'sources':[{'filename':r['filename'],'size':r['size'],'source_message_ids':r['source_message_ids']} for r in origins]}
    state.update(inputs=inputs,receipt=receipt,state='delivered');worker.save()
    worker.store.history.record_storage(worker.job,origins,receipt)
    if images is not None:
        image_dir=pinned.path/directory/'release_images'
        worker.store.history.record_image_extraction(worker.job['topic_url'],origins,images,image_dir,warnings=group.get('image_warnings',[]))
        worker.store.history.record_image_extraction(worker.job['topic_url'],[{'filename':Path(o['destination']).name,'size':o['size']} for o in stored],images,image_dir,warnings=group.get('image_warnings',[]))
    for record in group['records']:record['storage_destination']=str(Path(stored[0]['destination']).relative_to(pinned.path))
    state['committed']=True;worker.save()
    cleanup()
