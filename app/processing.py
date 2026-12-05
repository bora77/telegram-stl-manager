"""Optional shared-storage packaging dispatch; local remains the default."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
from pathlib import Path
import secrets
import time
import tarfile
import uuid
import functools
from app.processing_protocol import PROTOCOL,SPACE,atomic,identifier,safe_path,signed_read,signed_write,validate_request,journal_read

ONLINE_SECONDS=45

def active_processing(function):
    @functools.wraps(function)
    def wrapped(root,*args,**kwargs):
        path=(Path(root)/'data/processing').resolve()/'active.lock';path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_SH)
            return function(root,*args,**kwargs)
    return wrapped

class Processing:
    def __init__(self,root):
        self.root=Path(root);self.directory=(self.root/'data/processing').resolve();self.directory.mkdir(parents=True,exist_ok=True)
        self.path=self.directory/'workers.json'
    @contextmanager
    def lock(self):
        with (self.directory/'settings.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX);yield
    def read(self):return json.loads(self.path.read_text()) if self.path.exists() else {'controller':None,'workers':[]}
    def worker(self,worker_id):
        identifier(worker_id)
        row=next((r for r in self.read()['workers'] if r['id']==worker_id),None)
        if not row:raise ValueError('Pair a processing worker first.')
        return row
    def add(self,name):
        if not isinstance(name,str) or not name.strip() or len(name)>60 or any(ord(c)<32 for c in name):raise ValueError('Use a worker name of 1–60 characters.')
        with self.lock():
            state=self.read();state['controller']=state['controller'] or uuid.uuid4().hex
            if len(state['workers'])>=10:raise ValueError('At most ten processing workers can be paired.')
            worker={'id':uuid.uuid4().hex,'name':name.strip(),'key':secrets.token_hex(32)}
            state['workers'].append(worker);atomic(self.path,state)
        return {'protocol':PROTOCOL,'controller':state['controller'],'worker':worker['id'],'key':worker['key'],'name':worker['name']}
    def remove(self,worker_id):
        identifier(worker_id)
        with self.lock():
            state=self.read();state['workers']=[r for r in state['workers'] if r['id']!=worker_id];atomic(self.path,state)
        return {'removed':True}
    def shared(self,base,worker_id):
        from app.file_delivery import mount_identity
        mount_identity(base)
        state=self.read();identifier(state['controller']);identifier(worker_id)
        return safe_path(base,f'{SPACE}/{state["controller"]}/{worker_id}',exists=False)
    def online(self,base,worker_id):
        worker=self.worker(worker_id);shared=self.shared(base,worker_id);rows=[]
        if shared.exists():
            from app.processing_updates import offer
            try:offer(self.root,shared,worker)
            except (OSError,ValueError,KeyError,tarfile.TarError):pass # Availability must survive an unavailable update bundle.
        if shared.exists():
            for path in shared.glob('heartbeat-*.json'):
                try:
                    row=signed_read(path,worker['key']);identifier(row['instance'])
                    if row.get('worker')==worker_id and -30<=time.time()-row.get('at',0)<ONLINE_SECONDS:rows.append(row)
                except (OSError,ValueError,TypeError,KeyError):continue
            for directory in (shared/'heartbeats').glob('*'):
                try:
                    identifier(directory.name);row=journal_read(directory,worker['key'])
                    if row and not row.get('stopped') and row.get('worker')==worker_id and row.get('instance')==directory.name and -30<=time.time()-row.get('at',0)<ONLINE_SECONDS:rows.append(row)
                except (OSError,ValueError,TypeError,KeyError):continue
        modern=[r for r in rows if r.get('protocol')==PROTOCOL]
        if modern:rows=modern
        if len(rows)>1:return {'online':False,'message':'Multiple copies of this worker are running. Stop all but one.'}
        if not rows:return {'online':False,'message':'Worker is offline.'}
        row=rows[0];version=(self.root/'VERSION').read_text().strip() if (self.root/'VERSION').exists() else 'development'
        if row.get('protocol')!=PROTOCOL or row.get('version')!=version:return {'online':False,'message':'Worker version differs. Update the worker package.'}
        return {'online':True,**{k:row.get(k) for k in ('instance','version','build','cpu_count','image_resources','extraction_slots','scratch_free','busy','paused','capabilities')},'message':'Paused' if row.get('paused') else 'Connected'}
    def view(self,base):
        # Called only by the explicit processing-settings status endpoint, never
        # from a download or organizer progress endpoint.
        rows=[]
        for row in self.read()['workers']:
            try:status=self.online(base,row['id'])
            except (OSError,ValueError,RuntimeError):status={'online':False,'message':'Shared storage is unavailable.'}
            rows.append({'id':row['id'],'name':row['name'],**status})
        return {'workers':rows}

@active_processing
def remote_repack(root,base,worker_id,fallback,sources,images,receipts,work,identity,options,progress,stopped,*,action='package',events=None):
    """Return verified worker outputs, or None for explicitly allowed fallback."""
    broker=Processing(root);worker=broker.worker(worker_id);base=Path(base).resolve(strict=True);work=Path(work).resolve()
    shared=broker.shared(base,worker_id);shared.mkdir(parents=True,exist_ok=True)
    local_inputs={}
    def rel(path):
        path=Path(path).resolve(strict=True)
        if path.is_relative_to(base):
            value=path.relative_to(base).as_posix();safe_path(base,value);return value
        value='@local/'+hashlib.sha256(str(path).encode()).hexdigest()+'/'+path.name
        local_inputs[value]=path
        return value
    supplied={rel(r['path']):{'path':rel(r['path']),'size':r['size'],'sha256':r['sha256'],**({'mtime_ns':r['mtime_ns']} if 'mtime_ns' in r else {})} for r in receipts}
    from app.file_delivery import digest
    for path in images:
        name=rel(path);supplied[name]={'path':name,'size':Path(path).stat().st_size,'sha256':digest(path)}
    encoded_sources=[{**s,'path':rel(s['path'])} for s in sources]
    state_path=work/'remote-job.json';work.mkdir(parents=True,exist_ok=True)
    version=(Path(root)/'VERSION').read_text().strip() if (Path(root)/'VERSION').exists() else 'development'
    fingerprint=hashlib.sha256(json.dumps([PROTOCOL,version,action,identity,worker_id,encoded_sources,list(supplied.values()),options],sort_keys=True).encode()).hexdigest()
    job=None
    if state_path.exists():
        previous=json.loads(state_path.read_text())
        if previous.get('fingerprint')==fingerprint:job=previous.get('request')
        if job and previous.get('state')=='complete':
            output_dir=shared/'outputs'/job['id']
            if any(not (output_dir/r['name']).is_file() or (output_dir/r['name']).stat().st_size!=r['size'] for r in previous.get('outputs',[])):job=None
    request_path=None
    resumed=job is not None
    wait_started=time.monotonic()
    try:
        while True:
            if stopped():raise ValueError('Remote packaging stopped. Source files are retained.')
            status=broker.online(base,worker_id)
            if job:
                request_path=shared/'requests'/(identifier(job['id'])+'.json')
                response=journal_read(shared/'responses'/job['id'],worker['key'])
                if response:
                    if response.get('id')!=job['id'] or response.get('instance')!=job['instance']:raise ValueError('Processing response belongs to another job.')
                    if response.get('state')=='complete':
                        output_dir=f'{SPACE}/{job["controller"]}/{worker_id}/outputs/{job["id"]}'
                        outputs=[]
                        if not isinstance(response.get('outputs'),list) or not 1<=len(response['outputs'])<=10000:raise ValueError('Invalid worker output list.')
                        for item in response['outputs']:
                            name=item.get('name','')
                            pattern=r'.+\.7z(?:\.\d{3,})?' if action=='package' else r'.+\.(?:zip|json|jpg|7z)(?:\.\d{3,})?'
                            if Path(name).name!=name or not name or not __import__('re').fullmatch(pattern,name):raise ValueError('Invalid worker output filename.')
                            if type(item.get('size')) is not int or not 0<item['size']<=options.get('volume_bytes',500*1024**3):raise ValueError('Worker output exceeds the selected size limit.')
                            path=safe_path(base,output_dir+'/'+name)
                            info=path.stat()
                            if info.st_size!=item['size'] or not __import__('re').fullmatch('[a-f0-9]{64}',item.get('sha256','')):raise ValueError('Worker output verification failed; sources retained.')
                            if path.suffix=='.json':
                                from app.file_delivery import local_digest
                                if local_digest(path)!=item['sha256']:raise ValueError('Worker control report checksum failed.')
                            if info.st_mtime_ns==item.get('mtime_ns') and info.st_ctime_ns==item.get('ctime_ns'):
                                from app.processing_verification import remember
                                remember(path,item['sha256'])
                            elif digest(path)!=item['sha256']:raise ValueError('Worker output verification failed; sources retained.')
                            outputs.append(path)
                        receipt_file=response.get('receipt')
                        if not isinstance(receipt_file,dict) or receipt_file.get('name')!='receipt.json' or type(receipt_file.get('size')) is not int or not 0<receipt_file['size']<=64*1024**2:raise ValueError('Missing worker processing receipt.')
                        receipt_path=safe_path(base,output_dir+'/receipt.json')
                        from app.file_delivery import local_digest
                        if receipt_path.stat().st_size!=receipt_file['size'] or local_digest(receipt_path)!=receipt_file.get('sha256'):raise ValueError('Worker receipt verification failed.')
                        receipt=json.loads(receipt_path.read_text())
                        if receipt.get('identity')!=job['id']:raise ValueError('Worker receipt belongs to a different job.')
                        if action=='package' and (any(receipt.get(k)!=options[k] for k in ('compression_level','volume_bytes','metadata_privacy')) or receipt.get('stl_cleaner',{}).get('mode')!=options['stl_cleaner']):raise ValueError('Worker processing settings differ from the requested settings.')
                        if action!='package' and receipt.get('action')!=action:raise ValueError('Worker returned the wrong operation result.')
                        atomic(work/'repack.json',receipt)
                        atomic(state_path,{'fingerprint':fingerprint,'request':job,'outputs':response['outputs'],'state':'complete'})
                        return outputs
                    if response.get('state') in ('failed','cancelled'):
                        if resumed:job=None;resumed=False;continue
                        raise ValueError('Processing worker: '+str(response.get('message','Packaging failed.')))
                    response={**response,'processing_host':worker['name'],'message':worker['name']+' · '+response.get('message','Processing')}
                    if events:events(response)
                    else:progress(response.get('phase','remote_processing'),response['message'],response.get('done'),response.get('total'))
                else:progress('remote_waiting','Waiting for '+worker['name']+' to accept this packaging job.',None,None)
                # Never silently launch a second copy locally after dispatch.
                if not status['online']:progress('remote_waiting','Waiting for '+worker['name']+' to reconnect. Stop/Resume can retry this job.',None,None)
                elif status['instance']!=job['instance']:
                    fence=shared/'updates'/('stopped-'+job['instance']+'.json')
                    if fence.exists():
                        from app.processing_protocol import signed_read
                        drained=signed_read(fence,worker['key'])
                        if drained.get('instance')==job['instance'] and drained.get('unaccepted_requests_safe') is True and job['id'] not in drained.get('accepted',[]):job=None;resumed=False;continue
                    if resumed:job=None;resumed=False;continue
                    raise ValueError('Worker restarted before completing the job. Resume preparation to retry; source files are retained.')
            elif status['online'] and not status.get('paused'):
                if not status.get('capabilities',{}).get(action):raise ValueError('The selected worker does not support '+action+'. Update its package or choose This machine.')
                if options.get('stl_cleaner')=='cotton' and status.get('capabilities',{}).get('cotton',{}).get(str(options.get('cotton_level')))!=options.get('cotton_sha256'):
                    if fallback=='local':return None
                    raise ValueError('Install the approved Cotton executable on this worker, or select This machine.')
                job_id=uuid.uuid4().hex;mapping={};actual=[]
                for index,item in enumerate(supplied.values()):
                    old=item['path'];value=old
                    if old in local_inputs:
                        source=local_inputs[old]
                        value=f'{SPACE}/{broker.read()["controller"]}/{worker_id}/inputs/{job_id}/{index:05d}/{source.name}'
                        target=safe_path(base,value,exists=False);target.parent.mkdir(parents=True,exist_ok=True)
                        checksum=hashlib.sha256();done=0
                        with source.open('rb') as incoming,target.open('xb') as out:
                            while block:=incoming.read(4*1024*1024):
                                if stopped():raise ValueError('Stopped while staging inputs; originals retained.')
                                out.write(block)
                                if action!='verify':checksum.update(block)
                                done+=len(block)
                                progress('remote_staging','Sending '+source.name+' to '+worker['name'],done,item['size'])
                            out.flush();__import__('os').fsync(out.fileno())
                        if done!=item['size'] or (action!='verify' and checksum.hexdigest()!=item['sha256']):raise ValueError('Local processing input changed during staging.')
                        from app.file_delivery import finalize_temporary_timestamp
                        finalize_temporary_timestamp(target)
                        if action=='verify':item={**item,'mtime_ns':target.stat().st_mtime_ns}
                    mapping[old]=value;actual.append({**item,'path':value,'filename':Path(old).name})
                job={'protocol':PROTOCOL,'action':action,'id':job_id,'controller':broker.read()['controller'],'worker':worker_id,
                     'instance':status['instance'],'version':status['version'],'created_at':time.time(),'inputs':actual,'sources':[{**s,'path':mapping[s['path']]} for s in encoded_sources],
                     'images':[mapping[rel(p)] for p in images],'options':options}
                validate_request(job);atomic(state_path,{'fingerprint':fingerprint,'request':job})
                request_path=shared/'requests'/(job['id']+'.json');signed_write(request_path,job,worker['key'])
                progress('remote_waiting',worker['name']+' · Processing job queued',0,None)
            elif fallback=='local':return None
            else:
                if action in ('analyze','render','thumbnail') and time.monotonic()-wait_started>10:raise ValueError('Image worker is unavailable. Start it or select This machine, then retry.')
                progress('remote_waiting','Waiting for '+worker['name']+'. '+status['message'],None,None)
            time.sleep(.5)
    except Exception:
        if job:
            try:signed_write(broker.shared(base,worker_id)/'cancel'/ (job['id']+'.json'),{'id':job['id'],'instance':job['instance'],'cancelled':True},worker['key'])
            except (OSError,ValueError,RuntimeError):pass
            # A fresh explicit Resume gets a new fenced ID; old completions
            # cannot publish into that attempt.
            atomic(state_path,{'fingerprint':fingerprint,'state':'interrupted'})
        raise

def acknowledge(root,base,work,*,verified_inputs=False):
    state_path=Path(work)/'remote-job.json'
    if not state_path.exists():return
    state=json.loads(state_path.read_text());job=state.get('request')
    if not job or state.get('state')!='complete':return
    broker=Processing(root);worker=broker.worker(job['worker']);shared=broker.shared(base,job['worker'])
    signed_write(shared/'ack'/(job['id']+'.json'),{'id':job['id'],'instance':job['instance'],'published':True},worker['key'])
    from app.file_delivery import digest
    prefix=f'{SPACE}/{job["controller"]}/{job["worker"]}/inputs/{job["id"]}/'
    for index,item in enumerate(job['inputs']):
        if not item['path'].startswith(prefix):continue
        path=safe_path(base,item['path'],exists=False)
        if not path.exists():continue
        info=path.stat()
        if verified_inputs and job.get('action')=='verify':
            if info.st_size!=item['size'] or info.st_mtime_ns!=item.get('mtime_ns'):raise ValueError('Temporary verified input changed; it was retained.')
        elif job.get('action') in ('analyze','render','thumbnail') and index==job.get('options',{}).get('manifest'):
            from app.file_delivery import local_digest
            if info.st_size!=item['size'] or local_digest(path)!=item['sha256']:raise ValueError('Processing control manifest changed; it was retained.')
        elif info.st_size!=item['size'] or digest(path)!=item['sha256']:raise ValueError('Temporary worker input changed; it was retained.')
        path.unlink()
        try:path.parent.rmdir()
        except OSError:pass
