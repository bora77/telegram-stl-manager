"""Content proofs from the paired worker; the manager only checks file identity."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import json
from pathlib import Path
import re
import time
import uuid
import os
import io
import tempfile
import ctypes
import errno
import struct
import sys

_current=ContextVar('processing_verifier',default=None)

def current():return _current.get()

def identity(path):
    # Read authoritative NAS attributes, not CIFS's provisional write-cache
    # timestamps. Linux statx layout/flags are defined in linux/stat.h.
    if sys.platform.startswith('linux'):
        libc=ctypes.CDLL(None,use_errno=True)
        statx=getattr(libc,'statx',None)
        if statx is not None:
            data=ctypes.create_string_buffer(256)
            result=statx(-100,ctypes.c_char_p(os.fsencode(path)),0x2000,0x7ff,ctypes.byref(data))
            if result==0:
                raw=data.raw
                inode,size=struct.unpack_from('=QQ',raw,0x20)
                csec,cnano=struct.unpack_from('=qI',raw,0x60)
                msec,mnano=struct.unpack_from('=qI',raw,0x70)
                major,minor=struct.unpack_from('=II',raw,0x88)
                return (os.makedev(major,minor),inode,size,msec*1_000_000_000+mnano,csec*1_000_000_000+cnano)
            error=ctypes.get_errno()
            if error not in (errno.ENOSYS,errno.EOPNOTSUPP,errno.EINVAL):raise OSError(error,os.strerror(error),os.fspath(path))
    info=Path(path).stat()
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)

def remember(path,checksum):
    value=current()
    if value:value.cache[identity(path)]=checksum

def inspect_image_data(data,work):
    verifier=current()
    if verifier:
        fd,name=tempfile.mkstemp(prefix='image-check-',dir=work)
        path=Path(name)
        try:
            with os.fdopen(fd,'wb') as out:out.write(data)
            report=verifier.files([path],image_headers=True)[0]
            return {**report['image'],'sha256':report['sha256']}
        finally:path.unlink(missing_ok=True)
    from PIL import Image
    result={'reason':''}
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ('JPEG','PNG','WEBP') or image.width*image.height>40_000_000:raise ValueError('Unsupported image or more than 40 megapixels.')
            result.update(format=image.format,width=image.width,height=image.height);image.verify()
    except (OSError,ValueError,Image.DecompressionBombError) as error:result['reason']=str(error)
    return result

@contextmanager
def local_control_hashes():
    token=_current.set(None)
    try:yield
    finally:_current.reset(token)

class Verifier:
    def __init__(self,store,progress=None,stopped=lambda:False,cache=None):
        self.store=store;self.config=store.config();self.progress=progress or (lambda *args:None);self.stopped=stopped;self.cache=cache if cache is not None else {};self.batch=None
        from app.processing import Processing
        self.broker=Processing(store.root);self.worker=self.broker.worker(self.config['processing_device']);self.host=self.worker['name']

    def files(self,paths,expected=None,*,image_headers=False,progress=None,stopped=None):
        paths=[Path(p) for p in paths];progress=progress or self.progress
        cancelled=lambda:self.stopped() or (stopped is not None and stopped())
        if not paths:return []
        if cancelled():raise InterruptedError('Verification stopped; originals retained.')
        trusted_roots={self.store.root/'data',Path(self.config['download_directory'])}
        for path in paths:
            if '..' in path.parts or path.is_symlink() or any(p.is_symlink() and p not in trusted_roots for p in path.absolute().parents):raise ValueError('Verification path contains an unexpected link or parent traversal.')
        if expected is not None and len(expected)!=len(paths):raise ValueError('Verification receipt count differs from files.')
        unique=[];indexes={};order=[];wanted=[]
        for index,path in enumerate(paths):
            key=str(path.resolve())
            if key not in indexes:indexes[key]=len(unique);unique.append(path);wanted.append(expected[index] if expected else None)
            elif expected and expected[index]:
                previous=wanted[indexes[key]]
                if previous and previous!=expected[index]:raise ValueError('Conflicting file verification receipts.')
                wanted[indexes[key]]=expected[index]
            order.append(indexes[key])
        if len(unique)!=len(paths):
            rows=self.files(unique,wanted,image_headers=image_headers,progress=progress,stopped=cancelled)
            return [{**rows[index],'index':position} for position,index in enumerate(order)]
        snapshots=[identity(p) for p in paths]
        if not image_headers and all(s in self.cache for s in snapshots):
            result=[{'sha256':self.cache[s],'size':s[2]} for s in snapshots]
            if expected and any(want and r['sha256']!=want for want,r in zip(expected,result)):raise ValueError('File content differs from its verified receipt.')
            return result
        from app.processing import remote_repack,acknowledge
        from app.file_delivery import local_digest
        base=self.config['download_directory'];started=time.monotonic()
        while True:
            if cancelled():raise InterruptedError('Verification stopped; originals retained.')
            status=self.broker.online(base,self.worker['id'])
            if status.get('online') and not status.get('paused') and status.get('capabilities',{}).get('verify'):break
            if (not status.get('online') or status.get('paused')) and self.config.get('processing_fallback')=='local':
                rows=[]
                with local_control_hashes():
                    for index,path in enumerate(paths):
                        if cancelled():raise InterruptedError('Verification stopped.')
                        progress('local_verifying','Verifying on this machine; selected worker unavailable',index,len(paths))
                        row={'index':index,'size':snapshots[index][2],'sha256':local_digest(path)}
                        if image_headers:
                            from PIL import Image
                            row['image']={'width':None,'height':None,'format':None,'reason':''}
                            try:
                                with Image.open(path) as image:
                                    width,height=image.size
                                    if image.format not in ('JPEG','PNG','WEBP') or width*height>40_000_000:raise ValueError('Unsupported image or more than 40 megapixels.')
                                    if image.getexif().get(274) in (5,6,7,8):width,height=height,width
                                    row['image'].update(width=width,height=height,format=image.format)
                            except (OSError,ValueError,Image.DecompressionBombError) as error:row['image']['reason']=str(error)
                        if identity(path)!=snapshots[index] or (expected and expected[index] and row['sha256']!=expected[index]):raise ValueError('File changed or differs from its verified receipt.')
                        rows.append(row)
                for info,row in zip(snapshots,rows):self.cache[info]=row['sha256']
                return rows
            if time.monotonic()-started>300:raise ValueError('The selected worker must be updated and connected for content verification.')
            progress('remote_waiting','Waiting for '+self.host+' verification support',None,None);time.sleep(.5)
        work=self.store.root/'data/processing/verification'/uuid.uuid4().hex;work.mkdir(parents=True)
        receipts=[{'path':str(p),'size':s[2],'mtime_ns':s[3],'sha256':expected[i] if expected else None} for i,(p,s) in enumerate(zip(paths,snapshots))]
        with local_control_hashes():
            outputs=remote_repack(self.store.root,base,self.worker['id'],'wait',[{'path':paths[0],'folder':''}],[],receipts,work,work.name,
                {'image_headers':image_headers},progress,cancelled,action='verify')
            if outputs[0].stat().st_size>8*1024**2:raise ValueError('Oversized verification report.')
            result=json.loads(outputs[0].read_text())['files']
            if len(result)!=len(paths):raise ValueError('Worker verification result count differs.')
            for i,(path,before,row) in enumerate(zip(paths,snapshots,result)):
                if row.get('index')!=i or row.get('size')!=before[2] or not re.fullmatch('[a-f0-9]{64}',row.get('sha256','')) or identity(path)!=before:raise ValueError('File changed during remote verification.')
                if expected and expected[i] and row['sha256']!=expected[i]:raise ValueError('File content differs from its verified receipt.')
            acknowledge(self.store.root,base,work,verified_inputs=True)
        for info,row in zip(snapshots,result):self.cache[info]=row['sha256']
        return result

    def digest(self,path):return self.files([path])[0]['sha256']

@contextmanager
def scope(store,progress=None,stopped=lambda:False,cache=None):
    config=store.config()
    if config.get('processing_device','local')=='local' or current():yield current();return
    value=Verifier(store,progress,stopped,cache);token=_current.set(value)
    try:yield value
    finally:_current.reset(token)

def remote_checks(function):
    @wraps(function)
    def wrapped(self,*args,**kwargs):
        with scope(self.store,progress=getattr(self,'verification_progress',None),stopped=getattr(self,'stopped',lambda:False),cache=getattr(self,'verification_cache',None)):
            return function(self,*args,**kwargs)
    return wrapped

class DeliveryBatch:
    def __init__(self,verifier):self.verifier=verifier;self.items=[]
    def add(self,path,destination,base,mount,checksum):
        path=Path(path);self.items.append({'path':path,'destination':Path(destination),'base':base,'mount':mount,'sha':checksum,'identity':identity(path),'parent':identity(path.parent)[:2]})
    def finish(self):
        from app.file_delivery import mount_identity,rename_no_replace
        if not self.items:return
        self.verifier.files([i['path'] for i in self.items],[i['sha'] for i in self.items])
        for item in self.items:
            if self.verifier.stopped():raise InterruptedError('Saving verified images stopped.')
            if any(p.is_symlink() for p in (item['path'],*item['path'].parents)):raise ValueError('Image destination contains a link.')
            if mount_identity(item['base'])!=item['mount'] or identity(item['path'])!=item['identity']:raise ValueError('Image destination changed during verification.')
            if item['path']!=item['destination']:
                fd=os.open(item['path'].parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:
                    info=os.fstat(fd)
                    if (info.st_dev,info.st_ino)!=item['parent']:raise ValueError('Image folder changed during verification.')
                    from app.io_retry import retry
                    def check():
                        if self.verifier.stopped():raise InterruptedError('Saving verified images stopped.')
                        if mount_identity(item['base'])!=item['mount']:raise ValueError('Image destination mount changed.')
                    def publish():
                        if not item['path'].exists() and item['destination'].exists():
                            # A NAS can report EIO after completing the rename.
                            # Confirm the target through the worker before
                            # accepting that outcome; never overwrite it.
                            self.verifier.files([item['destination']],[item['sha']]);return
                        if identity(item['path'])!=item['identity']:raise ValueError('Image changed before publication.')
                        rename_no_replace(fd,item['path'].name,fd,item['destination'].name);os.fsync(fd)
                    retry(publish,check,lambda attempt,delay,error:self.verifier.progress('storage_retry',f'Saving images · storage retry {attempt}/3 in {delay}s',None,None))
                finally:os.close(fd)
            remember(item['destination'],item['sha'])
    def cleanup(self):
        from app.file_delivery import mount_identity
        for item in self.items:
            if item['path']==item['destination']:continue
            try:
                if not any(p.is_symlink() for p in (item['path'],*item['path'].parents)) and mount_identity(item['base'])==item['mount'] and identity(item['path'])==item['identity']:item['path'].unlink()
            except (OSError,ValueError):pass

@contextmanager
def image_delivery_batch():
    verifier=current()
    if not verifier:yield;return
    previous=verifier.batch;batch=DeliveryBatch(verifier);verifier.batch=batch
    try:yield;batch.finish()
    finally:verifier.batch=previous;batch.cleanup()
