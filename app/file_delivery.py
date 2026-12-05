"""Bounded, verified delivery; leave staged input intact on every failure."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid
import fcntl
import time
import ctypes
import errno
from contextlib import contextmanager

class DeliveryError(RuntimeError):pass

def finalize_temporary_timestamp(path):
    """Set an explicit server timestamp after closing an owned temporary copy.

    SMB may initially return a client write timestamp, then replace it with the
    server close timestamp. An explicit SET_INFO avoids snapshotting that
    provisional value. This applies only to newly-created temporary copies.
    """
    stamp=int(time.time())*1_000_000_000
    os.utime(path,ns=(stamp,stamp),follow_symlinks=False)

MOUNT_GUARDS=Path(__file__).resolve().parent.parent/'data/mount-guards.json'

def verify_configured_mount(base,mount):
    """Optional private destination constraints; never ship machine-specific mounts."""
    try:raw=MOUNT_GUARDS.read_text()
    except FileNotFoundError:return
    except OSError as error:raise DeliveryError('Private mount constraints could not be read; local files retained.') from error
    try:
        guards=json.loads(raw)
        if not isinstance(guards,list):raise ValueError()
        for guard in guards:
            path=Path(guard['path']);sources=guard['sources'];fstype=guard['fstype']
            if not path.is_absolute() or '..' in path.parts or not isinstance(sources,list) or not sources or not all(isinstance(s,str) for s in sources) or not isinstance(fstype,str):raise ValueError()
            if base==path or base.is_relative_to(path):
                if mount['fstype']!=fstype or mount['source'].lower() not in {s.lower() for s in sources}:raise DeliveryError('Configured network storage is not mounted; staged files were kept locally.')
    except (OSError,ValueError,TypeError,KeyError) as error:raise DeliveryError('Private mount constraints could not be verified; local files retained.') from error

def rename_no_replace(sourcefd, source, targetfd, target):
    """Publish without overwriting, including WSL drives lacking RENAME_NOREPLACE."""
    libc=ctypes.CDLL(None,use_errno=True)
    rename=getattr(libc,'renameat2',None)
    if rename is not None:
        if rename(sourcefd,os.fsencode(source),targetfd,os.fsencode(target),1)==0:return
        error=ctypes.get_errno()
        if error not in (errno.EINVAL,errno.ENOSYS,errno.EOPNOTSUPP):
            raise OSError(error,'Could not publish verified file without overwriting')
    # Creating a hard link fails atomically if the target already exists. Never
    # fall back to an ordinary rename, which could replace another user's file.
    os.link(source,target,src_dir_fd=sourcefd,dst_dir_fd=targetfd,follow_symlinks=False)
    os.fsync(targetfd)
    os.unlink(source,dir_fd=sourcefd)

@contextmanager
def release_lock(root, base, folder, month, stopped=lambda:False, waiting=lambda:None, *, blocking=True):
    """Serialize work on one destination month, across independent workers."""
    from app.release_rules import release_month
    lock_month=release_month(str(month)) or month
    identity=json.dumps([str(Path(base).resolve()).casefold(),folder.casefold(),lock_month])
    directory=Path(root)/'data/release-locks';directory.mkdir(parents=True,exist_ok=True)
    with (directory/(hashlib.sha256(identity.encode()).hexdigest()+'.lock')).open('a') as lock:
        last=0
        while True:
            if stopped():raise DeliveryError('Stopped while waiting for another operation on this release.')
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);break
            except BlockingIOError:
                if not blocking:raise
                now=time.monotonic()
                if now-last>=1:waiting();last=now
                time.sleep(.2)
        try:yield
        finally:fcntl.flock(lock,fcntl.LOCK_UN)

def digest(path):
    from app.processing_verification import current
    verifier=current()
    if verifier:return verifier.digest(path)
    return local_digest(path)

def local_digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block:=stream.read(4*1024*1024):h.update(block)
    return h.hexdigest()

def mount_identity(base):
    try:base=Path(base).resolve(strict=True)
    except OSError as error:raise DeliveryError('Download destination is unavailable or disconnected; local files retained.') from error
    # stat triggers automounts; match the actual device, not the autofs wrapper.
    device=base.stat().st_dev
    number=f'{os.major(device)}:{os.minor(device)}'
    mounts=json.loads(subprocess.check_output(['findmnt','-J','-T',str(base),'-o','TARGET,SOURCE,FSTYPE,MAJ:MIN'],text=True,timeout=15))['filesystems']
    matches=[entry for entry in mounts if entry.get('maj:min')==number and entry['fstype']!='autofs']
    if not matches or base.stat().st_dev!=device:raise DeliveryError('Destination mount could not be verified; local files retained.')
    data=max(matches,key=lambda entry:len(Path(entry['target']).parts))
    verify_configured_mount(base,data)
    if str(base).startswith('/mnt/telegram-stl-share/') or base==Path('/mnt/telegram-stl-share'):
        if data['fstype']!='cifs' or data['target']!='/mnt/telegram-stl-share':raise DeliveryError('Network share is disconnected; staged files were kept locally.')
    return (data['target'],data['source'],data['fstype'],device)


def deliver(source,base,folder,month,filename,progress=lambda done,total:None,phase=lambda state:None,*,subdirectories=(),release_directory=None,prefer_link=False):
    import re
    if any(not isinstance(v,str) or not v or v in ('.','..') or re.search(r'[\\/<>:"|?*\x00-\x1f]',v) or v.strip()!=v for v in (folder,filename,*subdirectories)):raise DeliveryError('Unsafe destination filename.')
    if release_directory is None and not re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])',month or ''):raise DeliveryError('Release month needs review.')
    if release_directory is not None:
        if not isinstance(release_directory,str) or not release_directory or release_directory in ('.','..') or re.search(r'[\\/<>:"|?*\x00-\x1f]',release_directory) or release_directory.strip()!=release_directory:raise DeliveryError('Unsafe release folder.')
        month=release_directory
    try:base=Path(base).resolve(strict=True)
    except OSError as error:raise DeliveryError('Download destination is unavailable or disconnected; local files retained.') from error
    identity=mount_identity(base)
    source=Path(source);size=source.stat().st_size
    free=shutil.disk_usage(base).free
    if free<size+64*1024*1024:
        from app.disk_space import space_error
        raise DeliveryError(space_error(free,size,64*1024*1024,filename,'final destination drive'))
    destination=base.joinpath(folder,month,*subdirectories,filename)
    # Refuse symlinks both before creating and immediately before opening.
    for part in (*destination.relative_to(base).parents,):
        part=base/part
        if part.is_symlink():raise DeliveryError('Destination contains a symbolic link.')
    if destination.is_symlink():raise DeliveryError('Destination contains a symbolic link.')
    # Pin the mounted base before creating any children. Even a disconnect or
    # unmount between these operations cannot redirect writes onto the local SSD.
    basefd=os.open(base,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    dirfd=None
    try:
        if os.fstat(basefd).st_dev!=identity[-1]:raise DeliveryError('Destination mount changed.')
        dirfd=os.dup(basefd)
        for component in (folder,month,*subdirectories):
            try:os.mkdir(component,dir_fd=dirfd)
            except FileExistsError:pass
            childfd=os.open(component,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=dirfd)
            os.close(dirfd);dirfd=childfd
    except BaseException:
        if dirfd is not None:os.close(dirfd)
        raise
    finally:
        os.close(basefd)
    temporary=destination.with_name('.'+filename+'.'+uuid.uuid4().hex+'.partial');deferred=False
    from app.processing_verification import current
    verifier=current();batch=verifier.batch if verifier else None
    try:
        if mount_identity(base)!=identity:raise DeliveryError('Destination mount changed.')
        phase('preparing')
        checksum=digest(source)
        if destination.exists():
            if batch and destination.stat().st_size==size:
                batch.add(destination,destination,base,identity,checksum);return destination,size,checksum
            if destination.stat().st_size==size and digest(destination)==checksum:return destination,size,checksum
            raise DeliveryError('A different file already exists at the destination; nothing was overwritten.')
        if prefer_link and source.is_relative_to(base) and not any(p.is_symlink() for p in (source,*source.parents)):
            sourcefd=os.open(source.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW);linked=False
            try:
                before=os.stat(source.name,dir_fd=sourcefd,follow_symlinks=False)
                try:os.link(source.name,destination.name,src_dir_fd=sourcefd,dst_dir_fd=dirfd,follow_symlinks=False);linked=True
                except OSError as error:
                    if error.errno not in (errno.EXDEV,errno.EPERM,errno.EACCES,errno.EOPNOTSUPP,errno.ENOSYS):raise
                if linked:
                    after=os.stat(destination.name,dir_fd=dirfd,follow_symlinks=False)
                    if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns) or source.is_symlink() or mount_identity(base)!=identity or digest(destination)!=checksum:raise DeliveryError('Worker output changed during publication.')
                    os.fsync(dirfd);progress(size,size);phase('verifying')
                    return destination,size,checksum
            except Exception:
                if linked:os.unlink(destination.name,dir_fd=dirfd)
                raise
            finally:os.close(sourcefd)
        phase('transferring')
        fd=os.open(temporary.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dirfd)
        with os.fdopen(fd,'wb') as out,source.open('rb') as incoming:
            done=0
            while block:=incoming.read(4*1024*1024):
                out.write(block);done+=len(block);progress(done,size)
            out.flush();os.fsync(out.fileno())
        finalize_temporary_timestamp(temporary)
        phase('verifying')
        if batch:
            batch.add(temporary,destination,base,identity,checksum);deferred=True
            return destination,size,checksum
        if digest(temporary)!=checksum:raise DeliveryError('Destination checksum mismatch; local file retained.')
        if mount_identity(base)!=identity:raise DeliveryError('Destination mount changed; local file retained.')
        rename_no_replace(dirfd,temporary.name,dirfd,destination.name)
        os.fsync(dirfd)
        return destination,size,checksum
    finally:
        try:
            if not deferred:os.unlink(temporary.name,dir_fd=dirfd)
        except OSError:pass # A disconnected NAS may prevent partial cleanup; retain the original error.
        finally:os.close(dirfd)
