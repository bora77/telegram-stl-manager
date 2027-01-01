"""Validated local subscription settings; saving never starts a transfer."""
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
from datetime import datetime, timezone
from app.download_history import DownloadHistory
from app.release_rules import baseline_month, default_creator_folder
from app.run_manager import RunManager, normalize_run_warnings, current_run_warnings, update_run_outcome
from app.release_images import image_warnings
from app.source_scope import load_source
from app.processing_protocol import SPACE as PROCESSING_FOLDER

INCOMING = '!! 3D STLs - INCOMING'

class SubscriptionStore:
    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / 'data/subscriptions.json'
        self.config_path = self.root / 'data/settings.json'
        self.lock = threading.Lock()
        self.history=DownloadHistory(self.root / 'data/download-history.sqlite3')
        self.runs=RunManager(self)

    def config(self):
        data=json.loads(self.config_path.read_text()) if self.config_path.exists() else {'revision':0,'download_directory':str(self.root/'downloads')}
        data.setdefault('download_storage','network' if str(data.get('download_directory','')).startswith(('/mnt/telegram-stl-share/',)) else 'local')
        data.setdefault('mmf_beta_enabled',False)
        data.setdefault('gumroad_beta_enabled',False)
        data.setdefault('gumroad_availability_interval_hours',4)
        data.setdefault('release_pad_destination','')
        data.setdefault('download_servers',{})
        data.setdefault('server_check_frequency','cached')
        data.setdefault('server_speed_threshold_mbps',0)
        data.setdefault('download_bandwidth_target_mbps',28)
        data.setdefault('adaptive_downloads',True)
        data.setdefault('availability_interval_hours',4)
        data.setdefault('mmf_availability_interval_hours',4)
        data.setdefault('release_compression_level',7)
        data.setdefault('release_compression_threads',0)
        data.setdefault('release_draco_mode','off')
        data.setdefault('storage_naming_template','')
        data.setdefault('processing_device','local')
        data.setdefault('processing_fallback','wait')
        data.setdefault('release_metadata_privacy',True)
        data.setdefault('release_volume_mib',4000)
        data.setdefault('release_stl_cleaner','off')
        data.setdefault('release_cotton_level',0)
        data.setdefault('release_cotton_directory','')
        return data

    def atomic_write(self, path, data):
        path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        fd,name=tempfile.mkstemp(dir=path.parent,prefix='.'+path.stem+'-')
        try:
            with os.fdopen(fd,'w') as stream:
                json.dump(data,stream,ensure_ascii=False,indent=2)
                stream.flush();os.fsync(stream.fileno())
            os.replace(name,path)
        finally:
            if os.path.exists(name):os.unlink(name)

    def save_config(self,payload):
        if not isinstance(payload,dict):raise ValueError('Invalid settings.')
        value=payload.get('download_directory')
        if isinstance(value,str) and Path('/etc/telegram-stl-managed').exists() and re.match(r'^[A-Za-z]:[\\/]',value):
            value='/mnt/'+value[0].lower()+'/'+value[3:].replace('\\','/')
        if not isinstance(value,str) or not value or '\x00' in value or not Path(value).is_absolute():
            raise ValueError('Enter an absolute folder path on this machine.')
        directory=Path(value).resolve()
        if not directory.is_dir() or not os.access(directory,os.R_OK|os.W_OK|os.X_OK):
            if isinstance(payload.get('download_directory'),str) and Path('/etc/telegram-stl-managed').exists() and re.match(r'^[A-Za-z]:[\\/]',payload['download_directory']):
                raise ValueError('This Windows folder is not accessible to the manager. If it is a mapped NAS or shared drive, choose Network share and enter its full network path instead of the drive letter. Otherwise, choose an existing local folder with read and write access.')
            raise ValueError('Choose an existing folder that your account can read and write.')
        with self.lock:
            current=self.config()
            if payload.get('revision')!=current['revision']:raise FileExistsError('Settings changed in another tab. Reload before saving.')
            gumroad_beta=payload.get('gumroad_beta_enabled',current['gumroad_beta_enabled'])
            if type(gumroad_beta) is not bool:raise ValueError('Choose whether to show the Gumroad beta.')
            gumroad_interval=payload.get('gumroad_availability_interval_hours',current['gumroad_availability_interval_hours'])
            if type(gumroad_interval) not in (int,float) or not math.isfinite(gumroad_interval) or not .25<=gumroad_interval<=168:raise ValueError('Choose a Gumroad check interval between 0.25 and 168 hours.')
            mmf_beta=payload.get('mmf_beta_enabled',current['mmf_beta_enabled'])
            if type(mmf_beta) is not bool:raise ValueError('Choose whether to show MyMiniFactory.')
            release_pad=payload.get('release_pad_destination',current['release_pad_destination'])
            if not isinstance(release_pad,str):raise ValueError('Enter a Release Pad username or numeric chat ID.')
            release_pad=release_pad.strip()
            if release_pad.startswith('https://t.me/'):
                release_pad='@'+release_pad[len('https://t.me/'):].rstrip('/')
            if release_pad and not re.fullmatch(r'(?:@[A-Za-z][A-Za-z0-9_]{3,31}|-?[1-9][0-9]{0,18})',release_pad):
                raise ValueError('Use @username, https://t.me/username, or a numeric chat ID for a private Release Pad. Invite and message links are not destinations.')
            storage=payload.get('download_storage',current['download_storage'])
            if storage not in ('local','network'):raise ValueError('Choose local storage or a network share.')
            from app.telegram_cli import validate_servers
            servers=validate_servers(payload.get('download_servers',current['download_servers']),self.root)
            frequency=payload.get('server_check_frequency',current['server_check_frequency'])
            if frequency not in ('cached','release'):raise ValueError('Choose a valid server comparison frequency.')
            threshold=payload.get('server_speed_threshold_mbps',current['server_speed_threshold_mbps'])
            if type(threshold) not in (int,float) or not 0<=threshold<=1000 or not math.isfinite(threshold):
                raise ValueError('Enter a speed threshold between 0 and 1000 MB/s. Zero disables slowdown checks.')
            target=payload.get('download_bandwidth_target_mbps',current['download_bandwidth_target_mbps'])
            if type(target) not in (int,float) or not 0<target<=1000 or not math.isfinite(target):
                raise ValueError('Enter a total download bandwidth target greater than 0 and at most 1000 MB/s.')
            interval=payload.get('availability_interval_hours',current['availability_interval_hours'])
            if type(interval) not in (int,float) or not math.isfinite(interval) or not .25<=interval<=168:
                raise ValueError('Choose an availability check interval between 0.25 and 168 hours.')
            mmf_interval=payload.get('mmf_availability_interval_hours',current['mmf_availability_interval_hours'])
            if type(mmf_interval) not in (int,float) or not math.isfinite(mmf_interval) or not .25<=mmf_interval<=168:
                raise ValueError('Choose an MMF check interval between 0.25 and 168 hours.')
            cleaner=payload.get('release_stl_cleaner',current['release_stl_cleaner'])
            cotton_level=payload.get('release_cotton_level',current['release_cotton_level'])
            cotton_directory=payload.get('release_cotton_directory',current['release_cotton_directory'])
            if cleaner not in ('off','delicates','cotton'):raise ValueError('Choose Off, Delicates or Cotton for STL cleaning.')
            if type(cotton_level) is not int or cotton_level not in range(6):raise ValueError('Choose Cotton a0 through a5.')
            if not isinstance(cotton_directory,str) or '\x00' in cotton_directory:raise ValueError('Invalid Cotton folder.')
            if cleaner=='cotton':
                from app.stl_cleaner import cotton_executable
                cotton_executable(self.root,cotton_level,cotton_directory)
            compression=payload.get('release_compression_level',current['release_compression_level'])
            draco=payload.get('release_draco_mode',current['release_draco_mode'])
            from app.storage_naming import validate as validate_naming
            naming=validate_naming(payload.get('storage_naming_template',current['storage_naming_template']))
            device=payload.get('processing_device',current['processing_device'])
            fallback=payload.get('processing_fallback',current['processing_fallback'])
            if device!='local':
                from app.processing import Processing
                Processing(self.root).worker(device)
            if fallback not in ('wait','local'):raise ValueError('Choose Wait or Process locally if the worker is offline.')
            from app.draco_conversion import MODES,policy
            if draco not in MODES:raise ValueError('Choose a supported Draco conversion mode.')
            if draco!='off':policy(draco,self.root)
            threads=payload.get('release_compression_threads',current['release_compression_threads'])
            privacy=payload.get('release_metadata_privacy',current['release_metadata_privacy'])
            if type(privacy) is not bool:raise ValueError('Choose whether timestamp privacy is enabled.')
            if type(threads) is not int or not 0<=threads<=256:raise ValueError('Choose Auto or between 1 and 256 compression threads.')
            volume=payload.get('release_volume_mib',current['release_volume_mib'])
            if type(compression) is not int or compression not in (0,1,3,5,7,9):
                raise ValueError('Choose a compression level of 0, 1, 3, 5, 7 or 9.')
            if type(volume) is not int or not 1<=volume<=65536:
                raise ValueError('Choose a release part size between 1 and 65536 MiB.')
            adaptive=payload.get('adaptive_downloads',current['adaptive_downloads'])
            if type(adaptive) is not bool:raise ValueError('Choose whether adaptive parallel downloads are enabled.')
            data={'revision':current['revision']+1,'download_storage':storage,'mmf_beta_enabled':mmf_beta,'gumroad_beta_enabled':gumroad_beta,'gumroad_availability_interval_hours':gumroad_interval,'release_pad_destination':release_pad,'download_directory':str(directory),'download_servers':servers,'server_check_frequency':frequency,'server_speed_threshold_mbps':threshold,'download_bandwidth_target_mbps':target,'adaptive_downloads':adaptive,'availability_interval_hours':interval,'mmf_availability_interval_hours':mmf_interval,'release_compression_level':compression,'release_compression_threads':threads,'release_metadata_privacy':privacy,'release_volume_mib':volume,'release_stl_cleaner':cleaner,'release_cotton_level':cotton_level,'release_cotton_directory':cotton_directory}
            data['release_draco_mode']=draco
            data['storage_naming_template']=naming
            data.update(processing_device=device,processing_fallback=fallback)
            self.atomic_write(self.config_path,data)
            return data

    def config_view(self):
        data=self.config()
        try:
            destinations=json.loads((self.root/'data/release-pad-destinations.json').read_text()).get('destinations',[])
            data['release_pad_title']=next((r['title'] for r in destinations if r['id']==data['release_pad_destination']),'')
        except (OSError,ValueError,KeyError,TypeError):data['release_pad_title']=''
        data['local_download_directory']=str(self.root/'downloads')
        from app.telegram_cli import server_view
        data.update(telegram_servers=server_view(self.root),download_backend='cli')
        from app.activity_control import enabled
        if not enabled(self.root):
            data.update(folders=sorted({s['creator_folder'] for s in self.read()['subscriptions'] if s.get('creator_folder')}),available=False,activities_paused=True)
            return data
        try:
            with os.scandir(data['download_directory']) as entries:
                data['folders']=sorted((e.name for e in entries if e.is_dir(follow_symlinks=False) and not e.name.startswith('- !') and e.name.casefold()!=PROCESSING_FOLDER),key=str.casefold)
            data['available']=True
        except OSError:
            data['folders']=[];data['available']=False
        return data

    def read(self):
        if self.path.exists():
            data=json.loads(self.path.read_text())
            for record in data['subscriptions']:
                record.setdefault('subscribed_at',data['saved_at'])
                record.setdefault('start_month',baseline_month(record['subscribed_at']))
                if record.get('download_scope') == 'future':record['download_scope'] = 'from_month'
            return data
        return {'version':2, 'revision':0, 'subscriptions':[], 'saved_at':None}

    def save(self, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get('subscriptions'), list):
            raise ValueError('Expected a subscriptions list.')
        catalog = json.loads((self.root / 'data/creators.json').read_text())
        source = load_source(self.root)
        allowed = {r['topic_url']:r for r in catalog['creators'] if r['within_approved_group']}
        if len(payload['subscriptions']) > len(allowed):
            raise ValueError('Too many subscriptions.')
        records, seen = [], set()
        for entry in payload['subscriptions']:
            if not isinstance(entry, dict):
                raise ValueError('Invalid subscription.')
            url = entry.get('topic_url')
            if not isinstance(url,str) or url not in allowed or source.topic_id(url) is None:
                raise ValueError('A creator is outside the approved catalog.')
            if url in seen:
                raise ValueError('The same topic was selected more than once.')
            seen.add(url)
            folder = entry.get('creator_folder')
            if folder is None or isinstance(folder,str) and not folder.strip():folder=default_creator_folder(allowed[url]['name'])
            if not isinstance(folder,str):raise ValueError('Choose a creator folder below the configured download folder.')
            if folder.casefold()==PROCESSING_FOLDER:raise ValueError('The processing workspace cannot be used as a creator folder.')
            if not folder or folder.strip()!=folder or folder in ('.','..') or re.search(r'[\\/<>:"|?*\x00-\x1f]',folder) or folder.endswith(('.', ' ')) or folder.startswith('- !'):
                raise ValueError('Invalid creator folder.')
            if entry.get('layout') != 'monthly' or entry.get('month_basis') != 'release':
                raise ValueError('Monthly folders must use the release month.')
            if entry.get('download_scope') not in ('from_month','all_and_future'):
                raise ValueError('Choose a download scope for each creator.')
            if entry['download_scope']=='from_month' and not re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])',str(entry.get('start_month',''))):
                raise ValueError('Choose the starting month and year.')
            records.append({'start_month':entry.get('start_month') if entry['download_scope']=='from_month' else None,'creator':allowed[url]['name'],'topic_url':url,'creator_folder':folder,
                'layout':'monthly','month_basis':'release','month_format':'YYYY-MM','unknown_month':'needs_review',
                'download_scope':entry['download_scope'],'state':'awaiting_downloader'})
        with self.lock:
            current = self.read()
            if payload.get('config_revision')!=self.config()['revision']:
                raise FileExistsError('The download folder changed. Reload settings before saving subscriptions.')
            if payload.get('revision') != current['revision']:
                raise FileExistsError('Subscriptions changed in another tab. Reload saved settings before saving.')
            previous={r['topic_url']:r for r in current['subscriptions']}
            now=datetime.now(timezone.utc).isoformat()
            for record in records:
                old=previous.get(record['topic_url'],{})
                record['subscribed_at']=old.get('subscribed_at',current.get('saved_at') if old else now) or now
                if record['download_scope']=='all_and_future':record['start_month']=old.get('start_month') or baseline_month(record['subscribed_at'])
                record['state']='saved'
            data = {'version':2,'revision':current['revision']+1,'saved_at':datetime.now(timezone.utc).isoformat(),
                'subscriptions':records}
            self.atomic_write(self.path,data)
            return data

    def task_status(self):
        """Small, read-only completion snapshots; no catalog scans or NAS access."""
        tasks={}
        for kind,name in (('download','run.json'),('organize_preview','organizer-plan.json'),('organize_apply','organizer-apply.json')):
            path=self.root/'data'/name
            try:
                with path.open() as stream:
                    data=json.load(stream);version=str(os.fstat(stream.fileno()).st_mtime_ns)
            except FileNotFoundError:data={};version='0'
            if kind=='download':
                current_run_warnings(data,self.history)
                normalize_run_warnings(data)
                update_run_outcome(data,self.history)
            tasks[kind]={key:data.get(key) for key in ('id','state','started_at','finished_at','creator')}
            tasks[kind]['state']=data.get('state','idle')
            tasks[kind]['version']=version
            tasks[kind]['needs_review']=bool(data.get('state')=='needs_review' or image_warnings(data.get('warnings')) or data.get('releases_review')
                or any(image_warnings(group.get('image_warnings')) or group.get('error') for group in data.get('groups',[])))
        return {'tasks':tasks}

    def queue(self):
        from app.folder_organizer import worker_busy
        run=self.runs.status()
        active=run['state'] in ('starting','scanning','downloading','extracting','copying','stopping')
        organizer_active=worker_busy(self)
        count=len(self.read()['subscriptions'])
        queue=self.history.queue(run.get('id'),progress_ids=run.get('restart_progress_ids'))
        from app.run_manager import corrupt_download, connection_retry_eligible
        for file in queue['files']:file['corrupt_archive']=corrupt_download(file)
        transferring=[f for f in queue['files'] if f['state']=='downloading' and f.get('download_finished_at') is None] if active and run['state']=='downloading' else []
        measured=[f['download_speed_bps'] for f in transferring if type(f.get('download_speed_bps')) in (int,float) and math.isfinite(f['download_speed_bps']) and f['download_speed_bps']>=0]
        target=self.config()['download_bandwidth_target_mbps']
        bandwidth={'target_mbps':target,'speed_bps':sum(measured) if measured else None,'active_files':len(transferring)}
        scheduler=None
        if active and run.get('adaptive_scheduler'):
            try:
                saved=json.loads((self.root/'data/download-scheduler.json').read_text())
                if saved.get('batch_id')==run.get('id') and saved.get('active'):
                    scheduler=saved
                    live=[t for t in saved['transfers'] if t['phase']=='downloading']
                    bandwidth.update(speed_bps=sum(t['speed_bps'] for t in live),active_files=len(live),target_mbps=saved['target_mbps'])
            except (OSError,ValueError,KeyError,TypeError):pass
        from app.disk_space import local_status, destination_status, is_space_error
        from app.telegram_cli import CLI_STATE
        storage=local_status(CLI_STATE)
        from app.activity_control import enabled
        storage['destination']=destination_status(run.get('download_directory') or self.config()['download_directory'],allow_check=enabled(self.root))
        storage['error']=next((m for m in [run.get('message',''),*run.get('warnings',[])] if is_space_error(m)),None) if run['state'] in ('failed','stopped','interrupted','needs_review') else None
        retry_waiting=not active and connection_retry_eligible(run,self.history) and not (self.root/'data/stop-request').exists()
        return {**queue,'can_cancel_retry':retry_waiting,'storage':storage,'bandwidth':bandwidth,'scheduler':scheduler,'worker_state':run['state'],
                'trigger_mode':'manual','can_start':not active and count>0,'active':active,'organizer_active':organizer_active,
                'can_resume':not active and (run['state'] in ('failed','stopped','interrupted') or run['state']=='needs_review' and run.get('unfinished_files',0)>0) and bool(run.get('id') and run.get('subscriptions')),
                'run':run,'subscriptions_saved':count}
