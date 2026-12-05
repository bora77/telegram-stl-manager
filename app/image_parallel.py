"""Bounded parallel image work; archive compression has its own settings."""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import contextmanager
import math
import multiprocessing
import os
from pathlib import Path
import threading

IMAGE_MEMORY = 640*1024**2
_condition = threading.Condition()
_reserved = 0

def background_priority():
    """Keep compute workers below interactive tasks without reserving idle cores."""
    try:
        current=os.getpriority(os.PRIO_PROCESS,0)
        if current<10:os.nice(10-current)
    except (AttributeError,OSError):pass

def hardware():
    try:cpus=len(os.sched_getaffinity(0))
    except (AttributeError,OSError):cpus=os.cpu_count() or 1
    memory=2*1024**3
    try:
        info=dict(line.split(':',1) for line in Path('/proc/meminfo').read_text().splitlines())
        memory=int(info['MemAvailable'].split()[0])*1024
    except (OSError,ValueError,KeyError):pass
    # Respect container quotas as well as affinity and WSL's visible resources.
    roots=[Path('/sys/fs/cgroup')]
    try:
        group=next(line[3:] for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::'))
        if '..' not in Path(group).parts:
            path=roots[0]/group.lstrip('/')
            roots=list(dict.fromkeys([path,*[p for p in path.parents if p.is_relative_to(roots[0])],roots[0]]))
    except (OSError,StopIteration):pass
    for path in roots:
        try:
            quota,period=(path/'cpu.max').read_text().split()
            if quota!='max':cpus=min(cpus,max(1,math.floor(int(quota)/int(period))))
        except (OSError,ValueError,ZeroDivisionError):pass
        for limit_name in ('memory.max','memory.high'):
            try:
                limit=(path/limit_name).read_text().strip()
                if limit!='max':memory=min(memory,max(0,int(limit)-int((path/'memory.current').read_text())))
            except (OSError,ValueError):pass
    return {'available_cpus':cpus,'available_memory_bytes':memory,'image_cpu_target':max(1,cpus),
            'image_memory_slots':max(1,max(0,memory-2*1024**3)//(3*IMAGE_MEMORY))}

@contextmanager
def slots(wanted,stopped=lambda:False):
    global _reserved
    with _condition:
        while True:
            if stopped():raise InterruptedError('Image processing stopped.')
            limits=hardware();available=min(limits['image_cpu_target'],limits['image_memory_slots'])-_reserved
            if available>0:break
            _condition.wait(.1)
        count=min(wanted,available);_reserved+=count
    try:yield count
    finally:
        with _condition:_reserved-=count;_condition.notify_all()

def ordered_map(function,items,stopped=lambda:False,progress=lambda done,total:None,*,processes=False,cleanup=lambda value:None):
    """Bound in-flight images, keep deterministic order and report completions."""
    if not items:return []
    # Starting one process per image wastes time on short batches; each process
    # should normally handle at least two images. Threads can fill individual tiles.
    wanted=max(1,(len(items)+1)//2) if processes else len(items)
    with slots(wanted,stopped) as count:
        if count==1:
            result=[]
            try:
                for item in items:
                    if stopped():raise InterruptedError('Image processing stopped.')
                    result.append(function(item));progress(len(result),len(items))
            except BaseException:
                for value in result:cleanup(value)
                raise
            return result
        executor=ProcessPoolExecutor(max_workers=count,mp_context=multiprocessing.get_context('spawn'),initializer=background_priority) if processes else ThreadPoolExecutor(max_workers=count)
        pending={};results=[None]*len(items);submitted=done=0;success=False
        try:
            while done<len(items):
                if stopped():raise InterruptedError('Image processing stopped.')
                while submitted<len(items) and len(pending)<count:
                    pending[executor.submit(function,items[submitted])]=submitted;submitted+=1
                ready,_=wait(pending,timeout=.1,return_when=FIRST_COMPLETED)
                for future in ready:
                    index=pending.pop(future);results[index]=future.result();done+=1;progress(done,len(items))
            success=True;return results
        finally:
            for future in pending:future.cancel()
            # Each child handles one bounded image; finish it before staging cleanup.
            executor.shutdown(wait=True,cancel_futures=True)
            if not success:
                for value in results:
                    if value is not None:cleanup(value)
                for future in pending:
                    if not future.cancelled() and future.exception() is None:cleanup(future.result())

def measure_image(item):
    """Spawn-safe image analysis; return per-image errors without losing a batch."""
    from app.collage_auto import features
    import hashlib
    from PIL import Image
    path,expected=item
    try:
        path=Path(path)
        if path.stat().st_size>64*1024**2:raise ValueError('Image exceeds 64 MiB.')
        with Image.open(path) as image:
            if image.width*image.height>40_000_000:raise ValueError('Image exceeds 40 megapixels.')
        data=path.read_bytes();checksum=hashlib.sha256(data).hexdigest()
        if expected and checksum!=expected:raise ValueError('Image changed during analysis.')
        return {'feature':{**features(data),'sha256':checksum}}
    except (OSError,ValueError) as error:return {'error':str(error)}
