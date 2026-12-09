"""Read-only extraction ahead of organization; only the main worker publishes."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import threading
import time
from app.file_delivery import digest
from app.processing_tasks import context,enabled
from app.processing_protocol import atomic
from app.release_images import extract_images,volume_key
from app.processing_verification import remote_checks,current

class ImagePrefetch:
    def __init__(self,worker):
        self.worker=worker;self.store=worker.store;self.verification_cache=current().cache if current() else None;self.closed=threading.Event();self.lock=threading.Lock();self.futures={};self.states={};self.items={};self.pool=None
        ctx=context(worker.store,base=worker.job['base'])
        if not worker.job.get('extract_images') or not enabled(ctx):return
        self.context=ctx
        from app.processing import Processing
        state=Processing(worker.store.root).online(worker.job['base'],ctx['config']['processing_device'])
        if not state.get('online'):return
        self.host=next((r['name'] for r in Processing(worker.store.root).read()['workers'] if r['id']==ctx['config']['processing_device']),'worker')
        slots=max(1,int(state.get('extraction_slots') or 2))
        self.depth=min(slots,max(1,(shutil.disk_usage(worker.work).free-1024**3)//(2*1024**3)))
        from app.organizer_apply import PinnedFolder,check_parts
        pinned=PinnedFolder(worker.job['base'],worker.job['creator_folder'])
        try:
            for index,group in enumerate(worker.job['groups']):
                if group['state']=='completed' or group.get('images') is not None or any(group.get(k) for k in ('version','repairs','storage_error')):continue
                destination=pinned.path/group.get('release_directory',group['month'])/'release_images'
                if worker.store.history.image_extraction(worker.job['topic_url'],group.get('storage_origins') or group['records'],destination):continue
                if group.get('storage_origins') and worker.store.history.image_extraction(worker.job['topic_url'],group['records'],destination):continue
                try:
                    records=json.loads(json.dumps(group['records']))
                    inputs=[{'relative':pinned.locate(r),'identity':None} for r in records]
                    for item in inputs:item['identity']=pinned.info(item['relative'])
                    paths=[pinned.path/i['relative'] for i in inputs]
                    if not paths or len({p.parent for p in paths})!=1:continue
                    paths.sort(key=lambda p:volume_key(p.name)[1])
                    if volume_key(paths[0].name)[1]>1:continue
                    if not group.get('storage_only'):check_parts(group)
                except (OSError,ValueError):continue # Normal organizer review handles these cases.
                directory=(worker.work/'prefetch'/str(group.get('work_index',index))).resolve()
                self.items[group['key']]={'inputs':inputs,'paths':paths,'directory':directory,'base':str(pinned.path),'cancel':threading.Event()}
        finally:pinned.close()
        if self.items:self.pool=ThreadPoolExecutor(max_workers=self.depth);self.fill()

    def stopped(self):return self.closed.is_set() or self.worker.stopped()

    def fill(self):
        if not self.pool or self.stopped():return
        # Keep only a window ahead, not an unbounded completed-image cache.
        for key,item in self.items.items():
            if len(self.futures)>=self.depth:break
            if key in self.futures or item.get('consumed'):continue
            self.futures[key]=self.pool.submit(self.extract,key,item)

    @remote_checks
    def extract(self,key,item):
        from app.organizer_apply import PinnedFolder
        pinned=PinnedFolder(self.worker.job['base'],self.worker.job['creator_folder'])
        directory=item['directory'];directory.mkdir(parents=True,exist_ok=True);receipt=directory/'prefetch.json'
        stopped=lambda:self.stopped() or item['cancel'].is_set()
        def verify_inputs():
            if stopped():raise InterruptedError('Image preparation stopped.')
            if list(pinned.mount)!=self.worker.job['mount']:raise ValueError('Storage mount changed during image preparation.')
            if any(pinned.info(i['relative'])!=i['identity'] for i in item['inputs']):raise ValueError('Archive changed during image preparation.')
        try:
            verify_inputs()
            if receipt.exists() and receipt.stat().st_size<=8*1024**2:
                saved=json.loads(receipt.read_text())
                if saved.get('inputs')==item['inputs']:
                    paths=[directory/'images/output'/r['path'] for r in saved['files']]
                    safe=all(Path(r['path']).as_posix()==r['path'] and not Path(r['path']).is_absolute() and '..' not in Path(r['path']).parts for r in saved['files']) and all(not any(a.is_symlink() for a in (p,*p.parents)) and p.is_file() and p.stat().st_size==r['size'] for p,r in zip(paths,saved['files']))
                    if safe and current():current().files(paths,[r['sha256'] for r in saved['files']])
                    elif safe:safe=all(digest(p)==r['sha256'] for p,r in zip(paths,saved['files']))
                    if safe:
                        with self.lock:self.states[key]={'complete':True}
                        return saved
            previous=directory/'images/output'
            if previous.exists():shutil.rmtree(previous)
            def progress(stage,count,total,done,expected):
                verify_inputs()
                with self.lock:self.states[key]={'stage':stage,'done':done,'total':expected}
            def status(stage,message,done,total):
                with self.lock:self.states[key]={'stage':stage,'done':done,'total':total}
            warnings=[]
            paths=extract_images(item['paths'][0],directory/'images',progress,stopped,warnings=warnings,
                processing={**self.context,'inputs':item['paths'],'status':status})
            verify_inputs()
            saved={'inputs':item['inputs'],'warnings':warnings,'files':[{'path':p.relative_to(directory/'images/output').as_posix(),'size':p.stat().st_size,'sha256':digest(p)} for p in paths]}
            atomic(receipt,saved)
            with self.lock:self.states[key]={'complete':True}
            return saved
        finally:pinned.close()

    def take(self,group,pinned,images_work):
        key=group['key'];future=self.futures.get(key)
        if future is None:return None
        try:
            while not future.done():
                self.worker.check()
                with self.lock:state=dict(self.states.get(key,{}))
                local=state.get('stage') in (None,'remote_preparing')
                stage='input_check' if state.get('stage') in (None,'remote_preparing','remote_input_check') else 'prepare' if state.get('stage') in ('listing','remote_staging','remote_waiting') else 'extract'
                self.worker.image_advance(stage,state.get('done'),state.get('total'))
                self.worker.progress('extracting','Processing images',state.get('done'),state.get('total'),'bytes',processing_host=None if local else self.host)
                time.sleep(.2)
            saved=future.result();self.worker.check()
            if any(pinned.info(i['relative'])!=i['identity'] for i in saved['inputs']):raise ValueError('Archive changed after image preparation; files retained.')
            if images_work.exists():shutil.rmtree(images_work)
            images_work.mkdir(parents=True)
            source=self.items[key]['directory']/'images/output'
            os.replace(source,images_work/'output')
            return {'files':[images_work/'output'/r['path'] for r in saved['files']],'warnings':saved['warnings']}
        finally:
            self.items[key]['consumed']=True;self.futures.pop(key,None);self.fill()

    def close(self):
        self.closed.set()
        if self.pool:self.pool.shutdown(wait=True,cancel_futures=True);self.pool=None

    def advance(self,group):
        key=group['key'];item=self.items.get(key)
        if item and not item.get('consumed'):
            item['consumed']=True;item['cancel'].set()
            future=self.futures.pop(key,None)
            if future:future.cancel()
            self.fill()
