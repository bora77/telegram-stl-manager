"""Paired, authenticated code-only worker updates. No remote commands or sudo."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time
import uuid
import fcntl
from app.processing_protocol import atomic,canonical,signed_write,signed_read,safe_path

RUNTIME_ABI=1
EXTRA={'VERSION','windows/Worker-Tray.ps1','windows/Worker-Start.ps1','windows/worker.ico'}
MAX_ARCHIVE=32*1024**2
_published={}

def allowed(name):
    return name in EXTRA or bool(re.fullmatch(r'app/[A-Za-z0-9_]+\.py',name))

def managed(root):
    marker=Path(root)/'.worker-managed.json'
    return marker.is_file() and not (Path(root)/'.git').exists() and json.loads(marker.read_text()).get('role')=='processing-worker'

def build(root,output,files):
    root=Path(root);output=Path(output)
    names=sorted(str(p) for p in files if allowed(str(p)))
    contents={name:(root/name).read_bytes() for name in names}
    manifest={'schema':1,'runtime_abi':RUNTIME_ABI,'version':(root/'VERSION').read_text().strip(),
              'built_at':time.time_ns(),'files':{n:{'size':len(b),'sha256':hashlib.sha256(b).hexdigest()} for n,b in contents.items()}}
    manifest['id']=hashlib.sha256(canonical(manifest)).hexdigest()
    output.parent.mkdir(parents=True,exist_ok=True)
    temporary=output.with_name(output.name+'.'+uuid.uuid4().hex)
    try:
        with tarfile.open(temporary,'w:gz') as archive:
            for name,data in {**contents,'worker-build.json':canonical(manifest)}.items():
                info=tarfile.TarInfo(name);info.size=len(data);info.mode=0o644;archive.addfile(info,io.BytesIO(data))
        os.replace(temporary,output)
    finally:temporary.unlink(missing_ok=True)
    return manifest

def read_bundle(path):
    if path.stat().st_size>MAX_ARCHIVE:raise ValueError('Worker update is too large.')
    with tarfile.open(path,'r:gz') as archive:
        members=archive.getmembers();names=[m.name for m in members]
        if len(names)!=len(set(names)) or len(names)>1000:raise ValueError('Duplicate or excessive update files.')
        if any(not m.isfile() or not (allowed(m.name) or m.name=='worker-build.json') or not 0<=m.size<=16*1024**2 for m in members):raise ValueError('Unsafe worker update member.')
        if sum(m.size for m in members)>256*1024**2:raise ValueError('Unpacked update is too large.')
        manifest=json.load(archive.extractfile('worker-build.json'))
        identity=manifest.get('id');unsigned={k:v for k,v in manifest.items() if k!='id'}
        if identity!=hashlib.sha256(canonical(unsigned)).hexdigest():raise ValueError('Worker manifest checksum failed.')
        if manifest.get('schema')!=1 or type(manifest.get('built_at')) is not int or not re.fullmatch(r'\d+\.\d+\.\d+',manifest.get('version','')):raise ValueError('Invalid worker update manifest.')
        if set(names)!={*manifest['files'],'worker-build.json'}:raise ValueError('Worker update manifest differs from archive.')
        if not {'app/processing_worker.py','app/processing_updates.py','VERSION'}<=set(names):raise ValueError('Incomplete worker update.')
        data={}
        for name,record in manifest['files'].items():
            value=archive.extractfile(name).read()
            if len(value)!=record['size'] or hashlib.sha256(value).hexdigest()!=record['sha256']:raise ValueError('Worker update file checksum failed.')
            data[name]=value
        if data['VERSION'].decode().strip()!=manifest['version']:raise ValueError('Worker update version differs.')
    return manifest,data

def offer(root,shared,worker):
    """Publish only a deliberately built bundle, never arbitrary working-tree code."""
    root=Path(root)
    candidates=[root/'tools/worker-update.tar.gz',root/'data/processing/worker-update.tar.gz']
    source=next((p for p in candidates if p.is_file()),None)
    if source is None:return
    stamp=(source.stat().st_mtime_ns,source.stat().st_size);cache_key=(str(root),str(shared),worker['id'])
    if _published.get(cache_key)==stamp:return
    manifest,_=read_bundle(source)
    if manifest['version']!=(root/'VERSION').read_text().strip():return
    digest=hashlib.sha256(source.read_bytes()).hexdigest();directory=safe_path(shared,'updates',exists=False);directory.mkdir(exist_ok=True)
    target=directory/(digest+'.tar.gz')
    if not target.exists():
        temp=directory/('.'+uuid.uuid4().hex)
        try:
            shutil.copyfile(source,temp)
            if hashlib.sha256(temp.read_bytes()).hexdigest()!=digest:raise ValueError('Worker update copy failed verification.')
            os.replace(temp,target)
        finally:temp.unlink(missing_ok=True)
    value={'schema':1,'worker':worker['id'],'sha256':digest,'size':target.stat().st_size,
           'build':manifest['id'],'built_at':manifest['built_at'],'version':manifest['version'],'runtime_abi':manifest['runtime_abi']}
    current=directory/'offer.json'
    if not current.exists() or signed_read(current,worker['key'])!=value:signed_write(current,value,worker['key'])
    _published[cache_key]=stamp

def pending(worker):
    if not managed(worker.root) or (worker.scratch/'updates-disabled').exists():return None
    path=worker.shared/'updates/offer.json'
    if not path.exists():return None
    value=signed_read(path,worker.config['key'])
    if value.get('schema')!=1 or value.get('worker')!=worker.config['worker'] or not re.fullmatch('[a-f0-9]{64}',value.get('sha256','')) or type(value.get('size')) is not int or not 0<value['size']<=MAX_ARCHIVE:raise ValueError('Invalid paired worker update.')
    current=json.loads((worker.root/'worker-build.json').read_text())
    failed=worker.scratch/'update-failed.json'
    if failed.exists() and json.loads(failed.read_text()).get('build')==value.get('build'):return None
    if value.get('build')==current['id'] or value.get('built_at',0)<=current['built_at']:return None
    if value.get('runtime_abi')!=RUNTIME_ABI:raise ValueError('This worker update needs the installer for new runtime dependencies.')
    if not re.fullmatch(r'\d+\.\d+\.\d+',value.get('version','')):raise ValueError('Invalid update version.')
    if tuple(map(int,value['version'].split('.')))<tuple(map(int,current['version'].split('.'))):return None
    return value

def install(worker,value):
    """Called after processing stops; keep worker and updater locks through swap."""
    root=worker.root.resolve();stage=root/('.worker-update-stage-'+uuid.uuid4().hex);backup=root/('.worker-update-backup-'+uuid.uuid4().hex)
    if not managed(root):raise ValueError('Updates require an installed worker.')
    with (worker.scratch/'worker.lock').open('a') as worker_lock,(root/'.worker-update.lock').open('a') as update_lock:
        fcntl.flock(worker_lock,fcntl.LOCK_EX|fcntl.LOCK_NB);fcntl.flock(update_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        source=safe_path(worker.shared,'updates/'+value['sha256']+'.tar.gz')
        if source.stat().st_size!=value['size']:raise ValueError('Worker update size changed.')
        stage.mkdir();backup.mkdir();local=stage/'bundle.tar.gz'
        shutil.copyfile(source,local)
        if hashlib.sha256(local.read_bytes()).hexdigest()!=value['sha256']:raise ValueError('Worker update checksum failed.')
        manifest,data=read_bundle(local)
        if manifest['id']!=value['build'] or manifest['runtime_abi']!=RUNTIME_ABI:raise ValueError('Worker update identity differs.')
        previous_journal=root/'.worker-update-state.json'
        previous=json.loads(previous_journal.read_text()) if previous_journal.exists() else {}
        for name,content in {**data,'worker-build.json':canonical(manifest)}.items():
            path=stage/name;path.parent.mkdir(parents=True,exist_ok=True)
            with path.open('wb') as stream:stream.write(content);stream.flush();os.fsync(stream.fileno())
        # No shell commands from the offer. Import the fixed worker modules only.
        subprocess.run([sys.executable,'-E','-s','-c','import app.processing_worker,app.processing_updates,app.processing_operations,app.image_parallel'],cwd=stage,check=True,timeout=30,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        entries=['app','VERSION','worker-build.json',*sorted(n for n in data if n.startswith('windows/'))]
        journal={'schema':1,'stage':stage.name,'backup':backup.name,'entries':entries,
                 'existed':[n for n in entries if (root/n).exists()],'phase':'installing'}
        atomic(root/'.worker-update-state.json',journal)
        try:
            for name in entries:
                target=root/name;old=backup/name;replacement=stage/name
                if target.is_symlink():raise ValueError('Worker update target is a symbolic link.')
                old.parent.mkdir(parents=True,exist_ok=True);target.parent.mkdir(parents=True,exist_ok=True)
                if target.exists():os.replace(target,old)
                os.replace(replacement,target)
                for directory in (target.parent,old.parent):
                    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
                    try:os.fsync(fd)
                    finally:os.close(fd)
            subprocess.run([sys.executable,'-E','-s','-c','import app.processing_worker,app.processing_updates,app.processing_operations,app.image_parallel'],cwd=root,check=True,timeout=30,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            atomic(root/'.worker-update-state.json',{**journal,'phase':'complete','build':manifest['id']})
        except BaseException:
            # The fixed recovery helper also handles interrupted updates at startup.
            subprocess.run([sys.executable,str(root/'tools/worker-update-recover.py'),'--already-locked'],check=True)
            raise
        shutil.rmtree(stage)
        old_backup=previous.get('backup','')
        if previous.get('phase') in ('complete','rolled_back') and re.fullmatch(r'\.worker-update-backup-[a-f0-9]{32}',old_backup):
            old_path=root/old_backup
            if old_path.is_dir() and not old_path.is_symlink():shutil.rmtree(old_path)
        return manifest['id']
