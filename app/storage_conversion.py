"""Final storage artifacts, distinct from source/download and upload receipts."""
import hashlib
import json
import re
from pathlib import Path
import shutil
import time
from app.file_delivery import deliver,digest,mount_identity,release_lock
from app.processing_verification import remote_checks

def save_storage(manager,plan):
    # Publication may be confirmed while conversion runs. Merge only storage
    # fields under the DB write lock instead of overwriting newer publication.
    with manager.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT data FROM telegram_preparations WHERE id=?',(plan['id'],)).fetchone()
        latest=json.loads(row[0])
        for key in ('storage','outputs','upload_outputs'):
            if key in plan:latest[key]=plan[key]
        db.execute('UPDATE telegram_preparations SET data=? WHERE id=?',(json.dumps(latest),plan['id']))
    plan.update(latest)

def prepare(source,work,identity,mode,config,progress=lambda **kw:None,stopped=lambda:False,*,processing=None):
    from app.processing_tasks import enabled
    if enabled(processing):
        from app.processing_tasks import convert
        result=convert(processing,source,work,mode,config,progress,stopped)
        if result is not None:return result
    from app.mmf_repack import repack,archive_name
    from app.release_images import is_archive,listing
    from app.draco_conversion import policy
    Path(work).mkdir(parents=True,exist_ok=True)
    progress(state='running',phase='listing',message='Checking archive for storage conversion',bytes=0,total=0)
    entries=listing(source,work,stopped)[1] if is_archive(Path(source).name) else [{'name':Path(source).name}]
    eligible={'.drc'} if mode=='decode' else {'.stl','.obj','.3mf'}
    if not any(Path(e['name']).suffix.lower() in eligible for e in entries):
        return [Path(source)],{'policy':policy(mode,Path(__file__).resolve().parent.parent),'converted':[],'skipped':[],'input_bytes':0,'output_bytes':0,
                              'already_target':sum(Path(e['name']).suffix.lower()==('.stl' if mode=='decode' else '.drc') for e in entries),
                              'nested_archives_unchanged':[e['name'] for e in entries if is_archive(e['name'])]}
    title=re.sub(r'\s+\[(?:DRC|STL)\]$','',archive_name(Path(source).name)[:-3],flags=re.I)+(' [STL]' if mode=='decode' else ' [DRC]')
    def stage(phase,percent):progress(state='running',phase=phase,message='Preparing stored archive',bytes=percent,total=100)
    def mesh(name,index,total,seconds):progress(state='running',phase='converting_meshes',message='Converting '+name,bytes=index,total=total,current_file=name,seconds=round(seconds,1))
    outputs=repack(source,work,identity,stage,stopped,release_name=title,draco_mode=mode,draco_progress=mesh,
                   volume_bytes=config.get('release_volume_mib',4000)*1024*1024,
                   compression_level=config.get('release_compression_level',7),compression_threads=config.get('release_compression_threads',0),
                   metadata_privacy=False,storage_only=True)
    receipt=json.loads((Path(work)/'repack.json').read_text())
    return outputs,receipt['draco']

def upload_outputs(plan,upload=None):
    if upload and upload.get('representation')=='storage':return plan.get('outputs',[])
    return plan.get('upload_outputs',plan.get('outputs',[]))

def clean_uploaded_copies(manager,plan):
    """Only remove unchanged originals after the stored artifacts are committed."""
    from app.mmf_release_prepare import verified
    state=plan['storage'];base=Path(plan['base']);identity=mount_identity(base)
    directory=base/plan['folder']/plan['release_folder']
    for output in plan['outputs']:verified(output['path'],output,base)
    targets={r['path'] for r in plan['outputs']}
    for old in plan.get('upload_outputs',[]):
        path=Path(old['path'])
        if str(path) in targets or not path.exists():continue
        if path.parent!=directory or any(p.is_symlink() for p in (path,*path.parents)):raise ValueError('Uploaded archive cleanup refused an unexpected path.')
        verified(path,old,base)
        if mount_identity(base)!=identity:raise ValueError('Storage mount changed before cleanup.')
        path.unlink()
    state['originals_removed']=True;state.pop('cleanup_warning',None);save_storage(manager,plan)

@remote_checks
def after_upload(manager,plan,upload):
    """Called only after verified delivery. Storage failure never undoes upload."""
    from app.mmf_release_prepare import rows,verified
    plan=next((p for p in rows(manager) if p['id']==plan['id']),plan)
    config={**manager.store.config(),**upload.get('storage_config',{})};mode=upload.get('storage_mode',plan.get('storage_mode',config.get('release_draco_mode','off')))
    config['storage_naming_template']=upload.get('storage_config',{}).get('storage_naming_template','')
    upload.pop('storage_warning',None)
    naming=config.get('storage_naming_template','')
    if (mode=='off' and not naming) or upload.get('state')!='complete':return
    stop_key='storage_stop:'+plan['id'];manager.put(stop_key,False)
    from app.activity_control import cancellation
    stopped=cancellation(manager.root,lambda:manager.get(stop_key,False))
    work=manager.directory/'storage'/plan['id'];work.mkdir(parents=True,exist_ok=True)
    def progress(**kw):
        if stopped():raise ValueError('Storage preparation stopped; uploaded archive retained.')
        state=plan.setdefault('storage',{});state.update(kw);save_storage(manager,plan)
    try:
        with release_lock(manager.root,plan['base'],plan['folder'],plan['release_folder'],stopped):
            if plan.get('storage',{}).get('state')=='complete':
                if plan.get('upload_outputs') and not plan['storage'].get('originals_removed'):clean_uploaded_copies(manager,plan)
                shutil.rmtree(work);plan['storage'].pop('cleanup_warning',None);save_storage(manager,plan)
                return
            originals=upload_outputs(plan)
            if not originals:raise ValueError('No verified archive is available for storage conversion.')
            progress(state='running',phase='verifying_inputs',message='Checking uploaded archive before storage conversion',bytes=0,total=sum(r['size'] for r in originals))
            done=0
            for record in originals:
                verified(record['path'],record,plan['base'],lambda n:progress(bytes=done+n))
                done+=record['size']
            identity=hashlib.sha256(json.dumps([plan['id'],originals,mode,naming],sort_keys=True).encode()).hexdigest()
            if mode!='off':
                from app.processing_tasks import context
                outputs,report=prepare(Path(originals[0]['path']),work,identity,mode,config,progress,stopped,processing=context(manager.store,inputs=[Path(r['path']) for r in originals],config=config,base=plan['base']))
            else:outputs=[];report={'converted':[],'skipped':[]}
            if not report['converted']:outputs=[Path(r['path']) for r in originals]
            from app.storage_naming import names as storage_names
            from app.release_rules import release_month
            target_names=storage_names(outputs,plan['folder'],release_month(plan['release_folder']),config,release=plan['release_folder'])
            if not report['converted'] and all(p.name==name for p,name in zip(outputs,target_names)):
                plan['storage']={'state':'complete','mode':mode,'message':'No mesh files needed conversion; original archive retained.','draco':report,'outputs':originals}
                save_storage(manager,plan);shutil.rmtree(work);return
            stored=[]
            for output,target_name in zip(outputs,target_names):
                progress(phase='moving',message='Saving '+output.name,bytes=0,total=output.stat().st_size)
                from app.storage_naming import deliver_stored
                delivery=deliver if report['converted'] else deliver_stored
                path,size,checksum=delivery(output,plan['base'],plan['folder'],None,target_name,
                                           lambda n,total:progress(bytes=n,total=total),release_directory=plan['release_folder'])
                stored.append({'path':str(path),'size':size,'sha256':checksum})
            # Persist both representations before removing any uploaded archive.
            plan.setdefault('upload_outputs',originals)
            plan['outputs']=stored
            plan['storage']={'state':'complete','mode':mode,'naming_template':naming,'message':'Stored archive prepared and verified.','draco':report,'outputs':stored,
                             'upload_bytes':sum(r['size'] for r in originals),'stored_bytes':sum(r['size'] for r in stored),'completed_at':time.time()}
            save_storage(manager,plan)
            clean_uploaded_copies(manager,plan)
        shutil.rmtree(work)
    except Exception as error:
        state=plan.setdefault('storage',{})
        # A committed stored copy remains authoritative if only old-file cleanup failed.
        if state.get('state')=='complete':state['cleanup_warning']=str(error)
        else:state.update(state='warning',message='Upload succeeded; storage conversion needs attention: '+str(error))
        save_storage(manager,plan)
        upload['storage_warning']=str(error)
