"""Remove only verified duplicate local release-package outputs."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time
import uuid
from contextlib import contextmanager
from app.file_delivery import release_lock


@contextmanager
def opened(base,relative):
    parts=Path(relative).parts
    if not parts or Path(relative).is_absolute() or any(p in ('.','..') for p in parts):raise ValueError('Unsafe cleanup path.')
    parent=os.open(base,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent);os.close(parent);parent=child
        fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW,dir_fd=parent)
        with os.fdopen(fd,'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):raise ValueError('Cleanup requires regular files.')
            yield stream,parent,parts[-1]
    finally:os.close(parent)


def identity(info):return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def verify(stream,expected,progress):
    before=identity(os.fstat(stream.fileno()))
    if before[2]!=expected['size']:raise ValueError('File size differs from the saved package.')
    digest=hashlib.sha256();done=0
    while block:=stream.read(4*1024**2):
        digest.update(block);done+=len(block);progress(done,expected['size'])
    if identity(os.fstat(stream.fileno()))!=before or digest.hexdigest()!=expected['sha256']:raise ValueError('Package verification failed; local copy retained.')
    return before


def candidates(root,provider,plan):
    if provider not in ('mmf','gumroad') or plan.get('state')!='complete' or plan.get('retired'):return []
    id=plan.get('id','')
    if not re.fullmatch('[a-f0-9]{64}',id):return []
    directory=Path('data')/provider/'release-preparation'/id/'packed'
    try:
        with opened(root,directory/'repack.json') as (stream,_,__):receipt=json.load(stream)
    except FileNotFoundError:return []
    outputs=plan.get('outputs',[]);result=[]
    for item in receipt.get('outputs',[]):
        name=item.get('name','')
        if not re.fullmatch(r'[^/\\\x00-\x1f]+\.7z(?:\.\d{3,})?',name):raise ValueError('Invalid local package receipt.')
        if type(item.get('size')) is not int or item['size']<=0 or not re.fullmatch('[a-f0-9]{64}',item.get('sha256','')):raise ValueError('Invalid package checksum receipt.')
        matches=[o for o in outputs if o.get('size')==item['size'] and o.get('sha256')==item['sha256']]
        if not matches:continue
        base=Path(plan['base']).absolute();folder=plan['folder'];release=plan['release_folder']
        if any(not isinstance(v,str) or not v or v in ('.','..') or '/' in v or '\\' in v for v in (folder,release)):raise ValueError('Invalid release destination.')
        destination=Path(matches[0]['path'])
        if destination.parent!=base/folder/release:raise ValueError('Package destination differs from the saved release.')
        try:
            with opened(root,directory/name) as (stream,_,__):info=identity(os.fstat(stream.fileno()))
        except FileNotFoundError:continue
        result.append({'local':str(directory/name),'destination':str(destination.relative_to(base)),
                       'size':item['size'],'sha256':item['sha256'],'identity':info})
    return result


def clean_plan(root,provider,plan,*,delete=False,delivered=False,progress=lambda *args:None):
    """The packaging worker may reuse the destination proof from deliver()."""
    entries=candidates(root,provider,plan);removed=0
    for entry in entries:
        with opened(root,entry['local']) as (local,parent,name):
            if identity(os.fstat(local.fileno()))!=entry['identity']:raise ValueError('Local package changed; retained.')
            verify(local,entry,lambda done,total:progress('Checking local copy',done,total))
            with opened(plan['base'],entry['destination']) as (destination,remote_parent,remote_name):
                if delivered:
                    remote_identity=identity(os.fstat(destination.fileno()))
                    if remote_identity[2]!=entry['size']:raise ValueError('Saved destination changed; local copy retained.')
                else:remote_identity=verify(destination,entry,lambda done,total:progress('Checking saved release',done,total))
                if delete:
                    if identity(os.stat(remote_name,dir_fd=remote_parent,follow_symlinks=False))!=remote_identity:raise ValueError('Saved release changed; local copy retained.')
                    if identity(os.stat(name,dir_fd=parent,follow_symlinks=False))!=entry['identity']:raise ValueError('Local package changed; retained.')
                    os.unlink(name,dir_fd=parent);os.fsync(parent);removed+=entry['size']
                    progress('Removed verified local copy',entry['size'],entry['size'])
    return {'files':len(entries),'bytes':sum(e['size'] for e in entries),'removed_bytes':removed}


class LocalCleanup:
    def __init__(self,store,busy):
        self.store=store;self.root=store.root;self.busy=busy;self.guard=threading.Lock()
        self.path=self.root/'data/local-cleanup.json';self.state={'phase':'idle','message':'Check for completed local package copies.'}

    def status(self):
        with self.guard:return json.loads(json.dumps(self.state))

    def update(self,**values):
        with self.guard:
            self.state.update(values);self.store.atomic_write(self.path,self.state)

    def plans(self):
        for provider in ('mmf','gumroad'):
            path=self.root/'data'/provider/'manager.sqlite3'
            if not path.exists():continue
            db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
            try:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='telegram_preparations'").fetchone():continue
                saved=[raw for raw, in db.execute('SELECT data FROM telegram_preparations')]
            finally:db.close()
            for raw in saved:
                plan=json.loads(raw)
                if plan.get('state')=='complete':yield provider,plan

    def start(self,payload):
        from app.activity_control import require_enabled
        require_enabled(self.root)
        action=payload.get('action')
        if action not in ('preview','apply'):raise ValueError('Choose Preview or Remove verified copies.')
        with self.guard:
            if self.state['phase'] in ('checking','removing'):raise ValueError('Cleanup is already running.')
            if action=='apply' and (payload.get('id')!=self.state.get('id') or self.state['phase']!='ready'):raise ValueError('Run a fresh cleanup preview first.')
            approved={(r['provider'],r['id']):r['signature'] for r in self.state.get('releases',[]) if r.get('verified')}
            if action=='apply' and not approved:raise ValueError('No verified copies are ready for cleanup.')
            if self.busy():raise ValueError('Wait for active work to finish before checking cleanup.')
            locks=[]
            try:
                for name in ('local-cleanup.lock','mmf/worker.lock','mmf/upload.lock','mmf/cleanup.lock','gumroad/worker.lock','gumroad/upload.lock','gumroad/cleanup.lock','release-upload-worker.lock'):
                    p=self.root/'data'/name;p.parent.mkdir(parents=True,exist_ok=True)
                    f=p.open('a');locks.append(f);fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.state={'id':uuid.uuid4().hex,'phase':'checking' if action=='preview' else 'removing','message':'Starting cleanup check…','releases':[],'freed_bytes':0,'bytes':0,'total':0}
                threading.Thread(target=self.run,args=(action,approved,locks),daemon=True,name='local-cleanup').start()
            except Exception:
                for f in locks:f.close()
                raise
        return self.status()

    def run(self,action,approved,locks):
        from app.activity_control import cancellation
        cancelled=cancellation(self.root)
        releases=[];freed=0;last=0
        try:
            for provider,plan in self.plans():
                if cancelled():raise ValueError('Cleanup paused by the master activity switch.')
                if action=='apply' and (provider,plan['id']) not in approved:continue
                row={'provider':provider,'id':plan['id'],'title':plan.get('title','Release'),'verified':False}
                try:
                    if plan.get('base')!=self.store.config()['download_directory']:continue
                    entries=candidates(self.root,provider,plan)
                    if not entries:continue
                    signature=hashlib.sha256(json.dumps(entries,sort_keys=True).encode()).hexdigest()
                    if action=='apply' and signature!=approved[provider,plan['id']]:raise ValueError('Package changed since preview; retained. Check again.')
                    row['signature']=signature
                    def progress(stage,done,total):
                        nonlocal last,freed
                        if cancelled():raise ValueError('Cleanup paused by the master activity switch.')
                        if self.store.config()['download_directory']!=plan['base']:raise ValueError('Storage setting changed; remaining copies kept.')
                        if stage=='Removed verified local copy':
                            freed+=done;row['removed_bytes']=row.get('removed_bytes',0)+done
                        if time.monotonic()-last>.25 or done==total:
                            self.update(message=stage+' · '+row['title'],bytes=done,total=total);last=time.monotonic()
                    with release_lock(self.root,plan['base'],plan['folder'],plan['release_folder'],blocking=False):
                        result=clean_plan(self.root,provider,plan,delete=action=='apply',progress=progress)
                    row.update(result,verified=True)
                except Exception as error:row['message']=str(error)
                releases.append(row);self.update(releases=releases,freed_bytes=freed)
            self.update(phase='ready' if action=='preview' else 'complete',message='Preview complete. Only verified duplicate package files can be removed.' if action=='preview' else 'Cleanup complete. Useful site caches and recovery files were kept.',bytes=0,total=0)
        except Exception as error:self.update(phase='error',message=str(error))
        finally:
            for f in locks:f.close()
