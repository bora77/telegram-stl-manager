"""Optional CPU worker. No accounts, manager DB or remote shell."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
import time
import uuid
import subprocess
import getpass
import re
from concurrent.futures import ThreadPoolExecutor
from app.processing_protocol import PROTOCOL,SPACE,atomic,identifier,relative,safe_path,signed_read,signed_write,validate_request,journal_write

ROOT=Path(__file__).resolve().parent.parent

def local_path(value):
    value=str(value).strip().strip('"')
    if re.match(r'^[A-Za-z]:[\\/]',value):
        result=subprocess.run(['wslpath','-u',value],capture_output=True,text=True,check=True)
        value=result.stdout.strip()
    return Path(value).expanduser()

def share_request(payload):
    helper=Path('/usr/local/lib/telegram-stl/share-helper.py')
    if not helper.is_file():raise ValueError('Mount this shared folder first, then enter its Linux path.')
    result=subprocess.run(['sudo','-n','python3',str(helper)],input=json.dumps(payload).encode(),capture_output=True,timeout=60)
    data=json.loads(result.stdout)
    if result.returncode or data.get('error'):raise ValueError(data.get('error','Could not connect shared storage.'))
    return data

def shared_folder(value):
    value=str(value).strip().strip('"')
    if not value.startswith('\\\\'):return local_path(value)
    value=value.rstrip('\\')
    parts=value[2:].split('\\')
    if len(parts)<2 or any(p in ('','..','.') for p in parts):raise ValueError('Enter the full network path including server and share.')
    print('Connect the same download base folder used by the manager. Credentials stay in this worker installation.')
    credentials={'action':'connect','server':parts[0],'share':parts[1],'username':input('NAS username: ').strip(),'password':getpass.getpass('NAS password: '),'domain':input('Domain (optional): ').strip()}
    try:mounted=share_request(credentials)
    except ValueError as error:
        if 'resolved' not in str(error):raise
        credentials['server']=input('NAS LAN IPv4 address: ').strip();mounted=share_request(credentials)
    return Path(mounted['mount']).joinpath(*parts[2:])

class Worker:
    def __init__(self,config,storage,scratch,*,root=ROOT,host_storage=None,cotton_directory=''):
        self.config=config;self.root=Path(root);self.storage=Path(storage).resolve(strict=True);self.scratch=Path(scratch).resolve()
        for name in ('controller','worker'):identifier(config[name])
        if not __import__('re').fullmatch('[a-f0-9]{64}',config.get('key','')):raise ValueError('Invalid worker pairing key.')
        if self.scratch==self.storage or self.scratch.is_relative_to(self.storage):raise ValueError('Choose local SSD scratch space outside shared storage.')
        self.scratch.mkdir(parents=True,exist_ok=True)
        self.host_storage=Path(host_storage).resolve(strict=True) if host_storage else None
        from app.file_delivery import mount_identity
        self.storage_identity=mount_identity(self.storage)
        self.shared=safe_path(self.storage,f'{SPACE}/{config["controller"]}/{config["worker"]}',exists=False);self.shared.mkdir(parents=True,exist_ok=True)
        self.instance=uuid.uuid4().hex;self.busy=None;self.closing=threading.Event();self.version=(self.root/'VERSION').read_text().strip() if (self.root/'VERSION').exists() else 'development'
        self.build=json.loads((self.root/'worker-build.json').read_text()).get('id','') if (self.root/'worker-build.json').exists() else ''
        self.state_lock=threading.Lock();self.sequences={};self.active={};self.cotton_directory=cotton_directory
        self.update_offer=None;self.update_message='';self.update_checked=0
        from app.image_parallel import hardware
        capacity=hardware()
        self.extraction_slots=max(1,min(capacity['image_cpu_target']//2,max(0,capacity['available_memory_bytes']-2*1024**3)*2//(3*2*1024**3)))
        failure=self.scratch/'update-failed.json'
        if failure.exists():self.update_message='Update failed; previous code retained. '+str(json.loads(failure.read_text()).get('message',''))
        self.capabilities={'package':True,'extract':True,'analyze':True,'thumbnail':True,'render':True,'verify':True,'convert':False,'cotton':{}}
        from app.draco_conversion import policy
        try:policy('geometry',self.root);self.capabilities['convert']=True
        except (OSError,ValueError,RuntimeError):pass
        from app.stl_cleaner import cotton_executable
        from app.file_delivery import digest
        for level in range(6):
            try:self.capabilities['cotton'][str(level)]=digest(cotton_executable(self.root,level,cotton_directory))
            except (OSError,ValueError,RuntimeError):pass
    def paused(self):return (self.scratch/'pause').exists()
    def local_status(self):
        # Serialize snapshots so a heartbeat cannot overwrite a just-finished job.
        with self.state_lock:
            atomic(self.scratch/'status.json',{'running':True,'configured':True,'at':time.time(),
                   'jobs':dict(self.active),'paused':self.paused(),'updating':bool(self.update_offer),'update_message':self.update_message})
    def emit(self,directory,payload):
        with self.state_lock:
            key=str(directory)
            previous=self.sequences.get(key)
            if previous is None:previous=max((int(p.stem) for p in Path(directory).glob('*.json') if re.fullmatch(r'\d{20}',p.stem)),default=0)
            sequence=max(time.time_ns(),previous+1);self.sequences[key]=sequence
        journal_write(directory,payload,self.config['key'],sequence)
    def free_space(self):
        return min(shutil.disk_usage(self.scratch).free,shutil.disk_usage(self.host_storage).free) if self.host_storage else shutil.disk_usage(self.scratch).free
    def heartbeat(self):
        self.check_storage()
        from app.image_parallel import hardware
        with self.state_lock:active=dict(self.active)
        state={'protocol':PROTOCOL,'worker':self.config['worker'],'instance':self.instance,'version':self.version,'build':self.build,'at':time.time(),
               'cpu_count':os.cpu_count(),'image_resources':hardware(),'extraction_slots':self.extraction_slots,'scratch_free':self.free_space(),'busy':list(active),'jobs':active,'paused':self.paused(),'capabilities':self.capabilities}
        self.emit(self.shared/'heartbeats'/self.instance,state)
        self.local_status()
    def pulses(self):
        while not self.closing.is_set():
            try:self.heartbeat()
            except (OSError,ValueError,RuntimeError):pass
            self.closing.wait(3)
    def cancelled(self,job):
        if self.closing.is_set() or (self.scratch/'stop').exists():return True
        path=self.shared/'cancel'/(job['id']+'.json')
        if not path.exists():return False
        value=signed_read(path,self.config['key'])
        return value.get('id')==job['id'] and value.get('instance')==self.instance and value.get('cancelled') is True
    def check_storage(self):
        from app.file_delivery import mount_identity
        if mount_identity(self.storage)!=self.storage_identity:raise ValueError('Shared storage mount changed. Restart the worker after restoring the correct share.')
    def respond(self,job,**values):
        self.check_storage()
        self.emit(self.shared/'responses'/job['id'],{'id':job['id'],'instance':self.instance,'at':time.time(),**values})
    def package(self,job):
        validate_request(job)
        if job['worker']!=self.config['worker'] or job['controller']!=self.config['controller'] or job['instance']!=self.instance:raise ValueError('Job is assigned to another worker.')
        if job.get('version')!=self.version:raise ValueError('Worker and manager versions differ.')
        work=self.scratch/'jobs'/job['id']
        if any(p.is_symlink() for p in (work,*work.parents)):raise ValueError('Worker scratch path contains a symbolic link.')
        work.mkdir(parents=True,exist_ok=True)
        if any(work.iterdir()) and ((not (work/'request.json').is_file()) or json.loads((work/'request.json').read_text())!=job):raise ValueError('Worker scratch job already belongs to different data.')
        atomic(work/'request.json',job)
        self.busy=job['id']
        with self.state_lock:self.active[job['id']]={'action':job['action'],'phase':'starting'}
        self.local_status()
        last=[0]
        def progress(phase,message,done=None,total=None,force=False,details=None):
            if self.cancelled(job):raise InterruptedError('Packaging cancelled; originals retained.')
            if self.free_space()<1024**3:raise ValueError('Worker SSD is nearly full; packaging stopped and original files retained.')
            now=time.monotonic()
            if force or now-last[0]>.5:
                self.check_storage()
                with self.state_lock:self.active[job['id']]={'action':job['action'],'phase':phase,'message':message}
                self.local_status()
                self.respond(job,state='running',phase=phase,message=message,done=done,total=total,details=details or {});last[0]=now
        try:
            if self.cancelled(job):raise InterruptedError('Packaging cancelled; originals retained.')
            operation_started=time.monotonic()
            total=sum(i['size'] for i in job['inputs'])
            if job['action']!='verify' and self.free_space()<total+1024**3:raise ValueError('Worker SSD has insufficient staging space.')
            staged=self.storage if job['action']=='verify' else work/'inputs';staged.mkdir(exist_ok=True);done=0
            for item in ([] if job['action']=='verify' else job['inputs']):
                source=safe_path(self.storage,item['path']);target=safe_path(staged,item['path'],exists=False);target.parent.mkdir(parents=True,exist_ok=True)
                if not source.is_file() or source.stat().st_size!=item['size']:raise ValueError('A source archive changed or is missing.')
                checksum=hashlib.sha256();copied=0
                with source.open('rb') as incoming,target.open('wb') as out:
                    while block:=incoming.read(4*1024*1024):
                        copied+=len(block)
                        if copied>item['size']:raise ValueError('Input size changed while staging.')
                        checksum.update(block);out.write(block);progress('remote_staging','Staging '+source.name+' on the worker SSD',done+copied,total)
                    out.flush();os.fsync(out.fileno())
                if copied!=item['size'] or checksum.hexdigest()!=item['sha256']:raise ValueError('Input checksum differs; packaging stopped.')
                done+=copied
            staging_finished=time.monotonic()
            sources=[{**s,'path':safe_path(staged,s['path'])} for s in job['sources']]
            options=dict(job['options'])
            def percentage(phase,percent):progress(phase,'Processing on worker: '+phase.replace('_',' '),percent,100)
            if job['action']=='package':
                from app.mmf_repack import repack
                if options.get('stl_cleaner')=='cotton':
                    from app.stl_cleaner import cotton_executable
                    from app.file_delivery import digest
                    if digest(cotton_executable(self.root,options['cotton_level'],self.cotton_directory))!=options.pop('cotton_sha256'):raise ValueError('Worker Cotton executable differs from the approved version.')
                    options['cotton_directory']=self.cotton_directory
                outputs=repack(sources[0]['path'],work/'packed',job['id'],percentage,lambda:self.cancelled(job),sources=sources,
                               release_images=[safe_path(staged,p) for p in job['images']],capacity_path=self.host_storage,**options)
                receipt=json.loads((work/'packed/repack.json').read_text())
            else:
                from app.processing_operations import execute
                outputs,receipt=execute(job,[safe_path(staged,i['path']) for i in job['inputs']],work,self.root,progress,lambda:self.cancelled(job))
            compute_finished=time.monotonic()
            result=[]
            output_dir=safe_path(self.storage,f'{SPACE}/{job["controller"]}/{job["worker"]}/outputs/{job["id"]}',exists=False);output_dir.mkdir(parents=True,exist_ok=True)
            total=sum(p.stat().st_size for p in outputs);done=0
            for output in outputs:
                target=output_dir/output.name;partial=output_dir/('.'+output.name+'.partial');checksum=hashlib.sha256();copied=0
                with output.open('rb') as incoming,partial.open('xb') as out:
                    while block:=incoming.read(4*1024*1024):
                        copied+=len(block);checksum.update(block);out.write(block);progress('remote_returning','Returning '+output.name+' to shared storage',done+copied,total)
                    out.flush();os.fsync(out.fileno())
                from app.file_delivery import digest
                if digest(partial)!=checksum.hexdigest():raise ValueError('Returned archive checksum verification failed.')
                if self.cancelled(job):raise InterruptedError('Packaging cancelled before publishing worker outputs.')
                partial.rename(target);done+=copied
                info=target.stat()
                result.append({'name':output.name,'size':copied,'sha256':checksum.hexdigest(),'mtime_ns':info.st_mtime_ns,'ctime_ns':info.st_ctime_ns})
            receipt['worker_metrics']={'staging_seconds':round(staging_finished-operation_started,3),'compute_seconds':round(compute_finished-staging_finished,3),'return_seconds':round(time.monotonic()-compute_finished,3),'total_seconds':round(time.monotonic()-operation_started,3)}
            audit=output_dir/'receipt.json';atomic(audit,receipt)
            audit_record={'name':audit.name,'size':audit.stat().st_size,'sha256':digest(audit)}
            self.respond(job,state='complete',phase='complete',message='Worker outputs verified.',outputs=result,receipt=audit_record)
            atomic(work/'completed.json',{'outputs':result,'receipt':audit_record})
        except (Exception,KeyboardInterrupt) as error:
            state='cancelled' if isinstance(error,(InterruptedError,KeyboardInterrupt)) else 'failed'
            report={'id':job['id'],'instance':self.instance,'at':time.time(),'state':state,'message':str(error) or 'Worker stopped.'}
            atomic(self.scratch/'failure-reports'/(job['id']+'.json'),report)
            try:self.respond(job,state=state,message=report['message'])
            except (OSError,ValueError,RuntimeError):pass
            # These are worker-created copies, never the originals on storage.
            # A retry starts packaging again, so do not accumulate failed input
            # copies on the local SSD.
            if (work/'request.json').is_file() and json.loads((work/'request.json').read_text())==job:shutil.rmtree(work)
            if isinstance(error,KeyboardInterrupt):self.closing.set()
        finally:
            self.busy=None
            with self.state_lock:self.active.pop(job['id'],None)
            self.local_status()
    def flush_failures(self):
        self.check_storage();directory=self.scratch/'failure-reports'
        if not directory.exists():return
        for path in directory.glob('*.json'):
            if path.is_symlink():raise ValueError('Invalid worker failure journal.')
            report=json.loads(path.read_text());identifier(report['id']);identifier(report['instance'])
            if path.stem!=report['id']:raise ValueError('Unexpected worker failure journal identity.')
            self.emit(self.shared/'responses'/report['id'],report);path.unlink()
    def maintenance(self):
        while not self.closing.is_set():
            try:
                self.cleanup()
                with self.state_lock:directories=list(self.sequences)
                for name in directories:
                    paths=sorted(Path(name).glob('*.json'))
                    for path in paths[:-64]:
                        try:
                            value=signed_read(path,self.config['key'])
                            if value.get('instance')==self.instance and time.time()-value.get('at',0)>300:path.unlink()
                        except FileNotFoundError:pass
            except (OSError,ValueError,RuntimeError) as error:
                print('Temporary worker cleanup deferred: '+str(error),flush=True)
            self.closing.wait(2)
    def cleanup(self):
        # A manager acknowledgement arrives only after final delivery commits.
        self.check_storage()
        jobs=self.scratch/'jobs'
        if not jobs.exists():return
        for directory in jobs.iterdir():
            if not directory.is_dir() or directory.is_symlink() or not (directory/'completed.json').exists():continue
            with self.state_lock:
                if directory.name in self.active:continue
            job=json.loads((directory/'request.json').read_text());identifier(job['id'])
            if directory.name!=job['id'] or job['controller']!=self.config['controller'] or job['worker']!=self.config['worker']:raise ValueError('Unexpected worker cache identity; cleanup stopped.')
            ack=self.shared/'ack'/(job['id']+'.json')
            if not ack.exists():continue
            value=signed_read(ack,self.config['key'])
            if value.get('id')!=job['id'] or value.get('instance')!=job['instance'] or value.get('published') is not True:continue
            from app.file_delivery import digest
            completed=json.loads((directory/'completed.json').read_text());outputs=completed['outputs']+([completed['receipt']] if completed.get('receipt') else [])
            parent=safe_path(self.storage,f'{SPACE}/{job["controller"]}/{job["worker"]}/outputs/{job["id"]}',exists=False)
            for item in outputs:
                if not parent.exists():break
                path=safe_path(parent,item['name'],exists=False)
                if not path.exists():continue
                if path.stat().st_size!=item['size'] or digest(path)!=item['sha256']:raise ValueError('Worker output changed; automatic cleanup stopped.')
            self.check_storage()
            for item in outputs:(parent/item['name']).unlink(missing_ok=True)
            try:parent.rmdir()
            except OSError:pass # Never remove unknown files in a shared folder.
            shutil.rmtree(directory)
    def run(self,once=False):
        with (self.scratch/'worker.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            (self.scratch/'stop').unlink(missing_ok=True)
            self.heartbeat();thread=threading.Thread(target=self.pulses,daemon=True);thread.start()
            cleaner=threading.Thread(target=self.maintenance,daemon=True);cleaner.start()
            from app.image_parallel import hardware
            image_slots=hardware()['image_cpu_target']
            handled=set();ignored=set();running={};pool=ThreadPoolExecutor(max_workers=image_slots+self.extraction_slots+3)
            lane=lambda job:'interactive' if job['action'] in ('render','thumbnail') else 'analysis' if job['action']=='analyze' else 'extract' if job['action']=='extract' else 'archive'
            try:
                while not self.closing.is_set():
                    if (self.scratch/'stop').exists():self.closing.set();break
                    self.flush_failures()
                    for job_id,(future,_) in list(running.items()):
                        if future.done():future.result();running.pop(job_id)
                    if not running and time.monotonic()-self.update_checked>30:
                        self.update_checked=time.monotonic()
                        try:
                            from app.processing_updates import pending
                            candidate=pending(self)
                            queued=any(p.stem not in handled and p.stem not in ignored and signed_read(p,self.config['key']).get('instance')==self.instance for p in (self.shared/'requests').glob('*.json'))
                            if candidate and not queued:
                                self.update_offer=candidate;self.update_message='Installing matching manager update';self.local_status()
                                signed_write(self.shared/'updates'/('stopped-'+self.instance+'.json'),{'instance':self.instance,'unaccepted_requests_safe':True,'accepted':sorted(handled)},self.config['key'])
                                break
                        except (OSError,ValueError,KeyError) as error:self.update_message='Worker update: '+str(error);self.local_status()
                    pending_paths=(p for p in (self.shared/'requests').glob('*.json') if p.stem not in handled and p.stem not in ignored)
                    for path in sorted(pending_paths,key=lambda p:p.stat().st_mtime):
                        if self.closing.is_set():break
                        if self.paused():break
                        if path.stem in handled:continue
                        job=signed_read(path,self.config['key'])
                        if job.get('instance')!=self.instance:ignored.add(path.stem);continue
                        if job.get('id')!=path.stem:ignored.add(path.stem);continue
                        validate_request(job)
                        group=lane(job)
                        if sum(slot==group for _,slot in running.values()) >= (2 if group=='archive' else self.extraction_slots if group=='extract' else image_slots if group=='interactive' else 1):continue
                        if group in ('archive','extract'):
                            used=sum(self.extraction_slots/2 if slot=='archive' else 1 if slot=='extract' else 0 for _,slot in running.values())
                            cost=self.extraction_slots/2 if group=='archive' else 1
                            if used+cost>self.extraction_slots:continue
                        if once:self.package(job);return
                        running[job['id']]=(pool.submit(self.package,job),group);handled.add(path.stem)
                    self.closing.wait(.5)
            finally:
                self.closing.set();pool.shutdown(wait=True);thread.join(timeout=5);cleaner.join(timeout=5)
                atomic(self.scratch/'status.json',{'configured':True,'running':False,'at':time.time(),'jobs':{},'updating':bool(self.update_offer),'update_message':self.update_message})
                try:self.check_storage();self.emit(self.shared/'heartbeats'/self.instance,{'protocol':PROTOCOL,'worker':self.config['worker'],'instance':self.instance,'at':time.time(),'stopped':True})
                except (OSError,ValueError,RuntimeError):pass

def main():
    parser=argparse.ArgumentParser(description='Optional CPU worker; keep this console open or use the Windows tray launcher.')
    parser.add_argument('--config',type=Path,default=Path.home()/'.config/telegram-stl-worker/settings.json')
    parser.add_argument('--check-idle',action='store_true',help='Check the saved worker lock without starting or configuring anything')
    parser.add_argument('--status',action='store_true')
    parser.add_argument('--pause',action='store_true')
    parser.add_argument('--resume-worker',action='store_true')
    parser.add_argument('--stop-worker',action='store_true')
    parser.add_argument('--configure-only',action='store_true')
    parser.add_argument('--updates-on',action='store_true')
    parser.add_argument('--updates-off',action='store_true')
    parser.add_argument('--cotton-directory',default=None,help='Trusted local Cotton executables; never provided by a remote job')
    parser.add_argument('--pairing-file',type=Path,help='Private pairing JSON downloaded from the manager')
    parser.add_argument('--storage',type=Path,help='Same download base folder as seen on this machine')
    parser.add_argument('--scratch',type=Path,help='Local SSD folder outside shared storage')
    parser.add_argument('--host-storage',type=Path,help='Windows host drive containing the WSL disk, for physical free-space checks')
    args=parser.parse_args()
    saved=json.loads(args.config.read_text()) if args.config.exists() else {}
    scratch=Path(saved.get('scratch',Path.home()/'.local/share/telegram-stl-worker/scratch'))
    configuration_lock=None
    if args.configure_only and (scratch/'worker.lock').exists():
        configuration_lock=(scratch/'worker.lock').open('a')
        try:fcntl.flock(configuration_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise SystemExit('Stop the worker before changing configuration.')
    if args.status or args.pause or args.resume_worker or args.stop_worker or args.updates_on or args.updates_off:
        if args.updates_off:scratch.mkdir(parents=True,exist_ok=True);(scratch/'updates-disabled').touch()
        if args.updates_on:(scratch/'updates-disabled').unlink(missing_ok=True);(scratch/'update-failed.json').unlink(missing_ok=True)
        if args.pause or args.stop_worker:
            scratch.mkdir(parents=True,exist_ok=True);(scratch/('pause' if args.pause else 'stop')).touch()
        if args.resume_worker:(scratch/'pause').unlink(missing_ok=True)
        running=False
        if (scratch/'worker.lock').exists():
            with (scratch/'worker.lock').open('a') as lock:
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:running=True
        status=json.loads((scratch/'status.json').read_text()) if (scratch/'status.json').exists() else {}
        build=json.loads((ROOT/'worker-build.json').read_text()).get('id','') if (ROOT/'worker-build.json').exists() else ''
        print(json.dumps({**status,'build':build,'auto_updates':not (scratch/'updates-disabled').exists(),'configured':bool(saved),'running':running,'paused':(scratch/'pause').exists()}));return
    if args.check_idle:
        scratch=Path(saved.get('scratch',Path.home()/'.local/share/telegram-stl-worker/scratch'))
        if (scratch/'worker.lock').exists():
            with (scratch/'worker.lock').open('a') as lock:
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise SystemExit('Stop the processing worker before updating its installation.')
        print('Processing worker is idle.');return
    pairing=local_path(args.pairing_file) if args.pairing_file else None
    if not saved.get('pairing') and pairing is None:
        pairing=local_path(input('Private pairing JSON file (Windows or Linux path): '))
    config=json.loads(pairing.read_text()) if pairing else saved['pairing']
    storage=args.storage or saved.get('storage') or input('Shared download base folder (network path or Linux mount): ').strip()
    if saved.get('storage') and str(storage).startswith('/mnt/telegram-stl-share') and Path('/usr/local/lib/telegram-stl/share-helper.py').exists():share_request({'action':'restore'})
    scratch=args.scratch or saved.get('scratch') or input('Local SSD scratch folder [~/.local/share/telegram-stl-worker/scratch]: ').strip() or '~/.local/share/telegram-stl-worker/scratch'
    worker=Worker(config,shared_folder(storage),local_path(scratch),host_storage=args.host_storage or saved.get('host_storage'),cotton_directory=args.cotton_directory if args.cotton_directory is not None else saved.get('cotton_directory',''))
    if args.config.resolve().is_relative_to(worker.storage) or (pairing and pairing.resolve().is_relative_to(worker.storage)):raise ValueError('Keep pairing and configuration files outside the shared download storage.')
    atomic(args.config,{'pairing':config,'storage':str(worker.storage),'scratch':str(worker.scratch),'host_storage':str(worker.host_storage) if worker.host_storage else None,'cotton_directory':worker.cotton_directory})
    if args.configure_only:print('Worker configured. The tray launcher will start it in the background.');return
    print('Processing worker running. Keep this console open, or use the Windows tray launcher.',flush=True)
    from app.image_parallel import background_priority
    background_priority()
    try:
        worker.run()
        if worker.update_offer:
            try:
                from app.processing_updates import install
                build=install(worker,worker.update_offer)
                (worker.scratch/'update-failed.json').unlink(missing_ok=True)
                print('Worker updated successfully: '+build[:12],flush=True)
            except Exception as error:
                atomic(worker.scratch/'update-failed.json',{'build':worker.update_offer['build'],'message':str(error)})
                print('Worker update failed; previous version retained: '+str(error),flush=True)
            raise SystemExit(75)
    except KeyboardInterrupt:worker.closing.set();print('Worker stopped; original downloads retained.')

if __name__=='__main__':main()
