"""MMF subscriptions, checks, durable queue and isolated manual download worker."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import threading
from app.check_schedule import next_check_at
from datetime import datetime, timezone
from app.mmf_client import MMFClient, MMFError, LoginRequired
from app.release_rules import release_month, baseline_month, default_creator_folder
from app.release_images import extract_images, is_archive, safe_component, volume_key
from app.file_delivery import deliver, release_lock, digest, DeliveryError
from app.mmf_repack import repack, archive_name, VOLUME_BYTES, POLICY_VERSION, COMPRESSION_LEVEL
from app.release_images import ExtractionError
from app.mmf_source_layout import source_units, source_directory
from app.processing_verification import remote_checks,image_delivery_batch


def month_for(filename,label):
    # MMF creators commonly concatenate month/year, e.g. August2025Reward.zip.
    def parse(text):
        text=re.sub(r'(January|February|March|April|May|June|July|August|September|October|November|December)(20\d{2})',r'\1 \2 ',text,flags=re.I)
        return release_month(text)
    return parse(filename) or parse(label)


def version_key(item):
    return hashlib.sha256(json.dumps([item['object_id'],item['archive_id'],item['size'],item['updated_at']],separators=(',',':')).encode()).hexdigest()


def file_in_scope(item, start_month):
    """MMF's archive updatedAt is independent of its collection's release month."""
    if not start_month:return True
    try:
        date=datetime.fromisoformat(item['updated_at'].replace('Z','+00:00'))
        if date.tzinfo is None:return False
        return date.astimezone(timezone.utc).strftime('%Y-%m')>=start_month
    except (KeyError,ValueError,TypeError,AttributeError):return False


def recent_check_month(now=None):
    now=now or datetime.now()
    year,month=divmod(now.year*12+now.month-1-5,12)
    return f'{year:04}-{month+1:02}'


def check_release_month(obj,release):
    label=release.get('label') or release.get('name') or ''
    explicit=month_for('',label)
    if explicit:return explicit
    # Ongoing collections can receive deliveries for years. Their creation
    # timestamp must not age them out of routine checks.
    if re.search(r'\b(welcome|loyalty|bonus|rewards?)\b|\b\d+\s*(months?|years?)\b',label,re.I):return None
    dates=[release.get('createdAt')]
    if obj.get('source')=='TRIBE':dates.append(obj.get('libraryAddedAt'))
    dates.extend([obj.get('publishedAt'),obj.get('createdAt'),obj.get('libraryAddedAt')])
    for date in dates:
        month,_=release_date_month('',date)
        if month:return month
    return month_for('',obj.get('name',''))


def release_key(item):
    name=item.get('release') or item.get('object_name') or 'Unnamed release'
    month,_=release_date_month(name,item.get('release_created_at'))
    # Preserve existing collection identities when correcting monthly reward folders.
    if month and not re.search(r'\brewards?\b',name,re.I):
        return hashlib.sha256(json.dumps([item['creator_id'],['month',month]]).encode()).hexdigest()
    source=['id',str(item['release_id'])] if item.get('release_id') else ['label',item['release']] if item.get('release') else ['object',item['object_id']]
    return hashlib.sha256(json.dumps([item['creator_id'],source]).encode()).hexdigest()


def release_date_month(name, created_at):
    # Special collections remain named even when MMF gives them a creation date.
    if re.search(r'\b(welcome|loyalty|bonus)\b|\b\d+\s*(months?|years?)\b',name,re.I):return None, None
    explicit=month_for('',name)
    if explicit:return explicit,'name'
    if re.search(r'\brewards?\b',name,re.I):return None,None
    try:
        date=datetime.fromisoformat(created_at.replace('Z','+00:00'))
        if not 2000<=date.year<=2099:return None,None
        return date.strftime('%Y-%m'),'created_at'
    except (ValueError,TypeError,AttributeError):return None,None


def releases(items, base=None):
    groups={}
    for item in items:groups.setdefault(release_key(item),[]).append(item)
    for key,group in groups.items():
        name=group[0].get('release') or group[0].get('object_name') or 'Unnamed release'
        month,basis=release_date_month(name,group[0].get('release_created_at'))
        from app.release_rules import release_directory_name
        artist=group[0].get('folder') or group[0].get('creator') or ''
        folder=safe_component(release_directory_name(artist,month,safe_component(name)))
        for item in group:
            item['release_key']=key;item['release_folder']=folder
            item['release_month']=month
            from app.release_batches import release_type
            item['release_type']=release_type(name,month)
            _,item['release_month_basis']=release_date_month(item.get('release') or item.get('object_name') or 'Unnamed release',item.get('release_created_at'))
            if item['release_month_basis']=='created_at' and item.get('release_date_basis') in ('delivery_at','published_at'):item['release_month_basis']=item['release_date_basis']
            item['release_display_name']=folder if month else name
    # Distinct source releases with identical/sanitized names must not merge on disk.
    folders={}
    for key,group in groups.items():
        if not group[0].get('release_month'):folders.setdefault((str(group[0]['creator_id']),group[0]['release_folder'].casefold()),[]).append(key)
    for keys in folders.values():
        if len(keys)>1:
            for key in keys:
                for item in groups[key]:item['release_folder']+='__'+key[:8]
    return groups


class MMFManager:
    provider = "mmf"
    id_type = int
    label = 'MMF'

    def __init__(self,store):
        self.store=store;self.root=store.root;self.directory=self.root/'data'/self.provider
        self.directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.directory.chmod(0o700)
        self.session=self.directory/'session.cookies';self.database=self.directory/'manager.sqlite3'
        self._view_lock=threading.Lock();self._view_pending=set();self._view_inflight=set();self._view_running=False
        with self.db() as db:
            db.executescript('CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY,value TEXT NOT NULL); CREATE TABLE IF NOT EXISTS completed (key TEXT PRIMARY KEY, data TEXT NOT NULL);')
    def db(self):
        db=sqlite3.connect(self.database,timeout=20);db.execute('PRAGMA journal_mode=WAL');return db
    def get(self,key,default=None):
        with self.db() as db:r=db.execute('SELECT value FROM state WHERE key=?',(key,)).fetchone()
        return json.loads(r[0]) if r else default
    def put(self,key,value):
        with self.db() as db:db.execute('INSERT OR REPLACE INTO state VALUES (?,?)',(key,json.dumps(value)))
    def client(self):return MMFClient(self.session)
    def network(self,operation,label):
        from app.network_recovery import retry_network
        def reconnect(attempt,total,seconds):
            self.progress(phase='reconnecting',message=f'Connection interrupted · {label} · retry {attempt}/{total} in {seconds}s',speed_mbps=0)
        return retry_network(operation,self.stopped,reconnect)
    def completed(self):
        with self.db() as db:return {r[0] for r in db.execute('SELECT key FROM completed')}
    def scoped_items(self,items):
        if self.provider!='mmf':return items
        scopes={str(s['id']):s.get('start_month','') for s in self.get('settings',{}).get('subscriptions',[])}
        return [i for i in items if file_in_scope(i,scopes.get(str(i['creator_id']),i.get('start_month','')))]
    def pending_redownload_keys(self):
        run=self.get('redownload',{})
        if not run:return set()
        with self.db() as db:
            done={key for key,value in db.execute('SELECT key,data FROM completed') if json.loads(value).get('redownload_id')==run['id']}
        return set(run['keys'])-done

    def busy(self):
        with (self.directory/'worker.lock').open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return True
        return False
    @contextlib.contextmanager
    def idle(self):
        with (self.directory/'worker.lock').open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise FileExistsError('Wait for the current '+self.label+' task to finish.')
            yield
    def progress_state(self):
        # No destination probing: progress must stay responsive while NAS I/O is busy.
        from app.mmf_release_prepare import preparation_status
        return {'job':self.get('job',{}),'active':self.busy(),'preparations':preparation_status(self)}

    def refresh_visible_files(self,keys):
        if not isinstance(keys,list) or len(keys)>20 or any(not isinstance(k,str) or not re.fullmatch('[a-f0-9]{64}',k) for k in keys):raise ValueError('Choose at most 20 visible releases.')
        state=self.state(filesystem=False);cache=self.get('queue_file_status',{})
        if cache.get('base')!=self.store.config()['download_directory']:cache={}
        entries=cache.get('entries',{});needed=[]
        for key in keys:
            if key not in state['release_lifecycle'] or state['release_lifecycle'][key]['finished']:continue
            entry=entries.get(key,{})
            if entry.get('token')!=state['file_status_tokens'].get(key) or time.time()-entry.get('checked_at',0)>60:needed.append(key)
        with self._view_lock:
            self._view_pending.update(set(needed)-self._view_inflight)
            if self._view_running or not self._view_pending:return {'refreshing':self._view_running}
            self._view_running=True
        def refresh():
            try:
                while True:
                    with self._view_lock:
                        if not self._view_pending:self._view_running=False;return
                        selected=set(self._view_pending);self._view_pending.clear();self._view_inflight=set(selected)
                    self.state(filesystem=True,release_keys=selected,validate_collages=False)
                    with self._view_lock:self._view_inflight.clear()
            except Exception:
                # A failed NAS read must not replace previously known status or
                # block the list. The next browser request can retry it.
                with self._view_lock:self._view_running=False;self._view_inflight.clear()
        threading.Thread(target=refresh,daemon=True).start()
        return {'refreshing':True}

    def state(self,filesystem=True,release_keys=None,validate_collages=True):
        settings=self.get('settings',{'revision':0,'subscriptions':[]})
        job=self.get('job',{});active=self.busy()
        if not active and job.get('phase') in ('remote_waiting','remote_staging','remote_returning','remote_processing','reconnecting','checking','downloading','extracting','moving','starting','unpacking','repacking','verifying_archive','processing_pdfs','processing_metadata','converting_meshes','cleaning_stls'):
            job={**job,'phase':'interrupted','message':'Task interrupted. Resume the saved queue.'}
        checked=self.get('checked_at',0);attempt=self.get('attempted_at',0);interval=self.store.config()[self.provider+'_availability_interval_hours']*3600
        known=self.completed()-self.pending_redownload_keys();items=self.get('items',[]);releases(items,self.store.config()['download_directory'])
        from app.mmf_release_prepare import downloaded
        history=downloaded(self)
        subscribed={str(s['id']) for s in settings.get('subscriptions',[])}
        current_objects={(i['creator_id'],i['object_id']) for i in items}
        items.extend(i for i in history if str(i['creator_id']) in subscribed and (i['creator_id'],i['object_id']) not in current_objects)
        items=self.scoped_items(items)
        records={i['key']:i for i in history};path_exists={}
        from app.mmf_release_prepare import preparation_status, release_lifecycle, release_collages
        prepared=preparation_status(self);lifecycle=release_lifecycle(items,prepared)
        base=self.store.config()['download_directory'];cache=self.get('queue_file_status',{})
        if cache.get('base')!=base:cache={'base':base,'entries':{}}
        entries=cache.get('entries',{});tokens={}
        collage_tokens={};collage_db=self.root/'data/collages.sqlite3'
        if collage_db.exists():
            with sqlite3.connect(collage_db.as_uri()+'?mode=ro',uri=True) as db:
                for folder,month,created,finished in db.execute('SELECT r.folder,r.month,max(e.created),max(e.finished) FROM releases r JOIN exports e ON e.release_id=r.id GROUP BY r.folder,r.month'):
                    collage_tokens[(folder,month)]=(created,finished)
        with self.db() as db:gallery_tokens={k.removeprefix('prepared_images:'):hashlib.sha256(v.encode()).hexdigest() for k,v in db.execute("SELECT key,value FROM state WHERE key LIKE 'prepared_images:%'")}
        for key in lifecycle:
            token_items=[(i['key'],records.get(i['key'],{}).get('completed_at'),records.get(i['key'],{}).get('source_cleanup',{}).get('state')) for i in items if i['release_key']==key]
            first=next(i for i in items if i['release_key']==key)
            tokens[key]=hashlib.sha256(json.dumps([token_items,collage_tokens.get((first.get('folder'),first.get('release_folder'))),gallery_tokens.get(key)],sort_keys=True).encode()).hexdigest()
        wanted={key for key in lifecycle if not lifecycle[key]['finished'] and (release_keys is None or key in release_keys)} if filesystem else set()
        existing_releases={}
        visible={i['release_key'] for i in items}
        current_versions={(i['creator_id'],i['object_id'],i['archive_id']):i['key'] for i in items}
        for record in records.values():
            key=record['release_key']
            if key not in visible:continue
            identity=(record['creator_id'],record['object_id'],record['archive_id'])
            if current_versions.get(identity,record['key'])!=record['key']:continue
            summary=existing_releases.setdefault(key,{'recorded':0,'directories':[]})
            summary['recorded']+=1
            if record.get('destination'):
                directory=str(Path(record['destination']).parent)
                if directory not in summary['directories']:summary['directories'].append(directory)
        storage_available=Path(base).is_dir() if wanted else None
        for item in items:
            record=records.get(item['key'],{});outputs=(record.get('repack') or {}).get('outputs',[])
            cleanup=record.get('source_cleanup',{})
            if cleanup.get('state')=='complete' and cleanup.get('release_outputs'):outputs=cleanup['release_outputs']
            paths=[r['path'] for r in outputs] or ([record['destination']] if record.get('destination') else [])
            key=item['release_key'];cached=entries.get(key,{}).get('items',{}).get(item['key'],{})
            missing=[] if lifecycle[key]['finished'] or key in wanted else cached.get('missing_files',[])
            if key in wanted and storage_available:
                for path in paths:
                    if path not in path_exists:
                        try:path_exists[path]=Path(path).is_file()
                        except OSError:path_exists[path]=True
                    if not path_exists[path]:missing.append(Path(path).name)
            item['images_checked']=record.get('images_extracted',False)
            item['missing_files']=missing;item['storage_unavailable']=False if lifecycle[key]['finished'] else (not storage_available) if key in wanted else cached.get('storage_unavailable',False)
        counts={'available':0,'review':0,'completed':0}
        for item in items:counts['completed' if item['key'] in known else 'available']+=1
        resumable=any(i['key'] not in known for i in self.scoped_items(self.get('queue',[])))
        if wanted:
            subset=[i for i in items if i['release_key'] in wanted]
            collages=release_collages(subset,base,validate=validate_collages)
            managed=self.store.history.managed_releases({i['release_key']:Path(base)/i['folder']/i['release_folder'] for i in subset if i.get('folder') and i.get('release_folder')})
            for key in wanted:entries[key]={'token':tokens[key],'checked_at':time.time(),'collage':collages.get(key),'managed':managed.get(key),'items':{i['key']:{'missing_files':i['missing_files'],'storage_unavailable':i['storage_unavailable']} for i in subset if i['release_key']==key}}
            self.put('queue_file_status',{'base':base,'entries':entries})
        collages={};managed={}
        for item in items:
            key=item['release_key'];entry=entries.get(key,{})
            exported=collage_tokens.get((item.get('folder'),item.get('release_folder')),(None,None))[1]
            saved_collage=bool(exported) or any(p.get('id') for p in prepared.get(key,{}).get('packages',[]))
            checked_entry=bool(entry.get('checked_at')) and entry.get('token')==tokens[key]
            collages[key]=entry.get('collage') or {'valid':saved_collage if not checked_entry else False,'exists':saved_collage if not checked_entry else False,'ready':bool(item.get('images_checked')) if not checked_entry else False,'folder':item.get('folder'),'release':item.get('release_folder'),'pending':not lifecycle[key]['finished'] and not checked_entry}
            if entry.get('collage') and entry.get('token')!=tokens[key] and not lifecycle[key]['finished']:collages[key]={**collages[key],'pending':True}
            if entry.get('managed'):managed[key]=entry['managed']
        from app.release_batches import batch,candidate_images
        from app.mmf_release_prepare import rows as preparation_rows
        plans=preparation_rows(self)
        for key,group in releases(items).items():
            context=batch(self,group,plans)
            if not context:continue
            collage=collages.get(key)
            if not collage:continue
            fresh=[records[i['key']] for i in group if i['key'] in context['keys'] and i['key'] in records]
            candidates=candidate_images(fresh,self.get('prepared_images:'+key,{}))
            if context['required'] or candidates:collage['scope']=context
            if context['required']:
                collage['valid']=bool(collage.get('valid') and (collage.get('batch') or {}).get('id')==context['id'])
                collage['exists']=collage['valid']
                collage['ready']=bool(candidates)
        folders_cache=self.get('view_folders',{})
        folders=folders_cache.get('folders',[]) if folders_cache.get('base')==base else sorted({i['folder'] for i in history if i.get('folder')}|{s['folder'] for s in settings.get('subscriptions',[]) if s.get('folder')})
        from app.disk_space import local_status, destination_status
        from app.activity_control import enabled
        storage={**local_status(self.directory),'destination':destination_status(base,allow_check=enabled(self.root))}
        check_window={'from_month':recent_check_month(),'months':6,'older_checked_at':self.get('older_checked_at',0)} if self.provider=='mmf' else None
        return {'check_window':check_window,'storage':storage,'file_status_tokens':tokens,'existing_releases':existing_releases,'managed_releases':managed,'release_bot_settings':self.get('release_bot_settings',{}),'availability_claimed':bool(checked and self.get('download_checked_at',0)==checked),'collages':collages,'release_lifecycle':lifecycle,'preparations':prepared,'resumable':resumable,'connected':self.session.exists() and not self.get('auth_required',False),'settings':settings,'creators':self.get('creators',[]),'active':active,'job':job,'counts':counts,'checked_at':checked,'next_check_at':next_check_at(max(checked,attempt),interval),'interval_hours':interval/3600,'items':[{**i,'completed':i['key'] in known} for i in items],'folders':folders}
    def login(self,payload):
        with self.idle():
            groups=self.client().login(payload.get('username'),payload.get('password'))
            self.put('creators',[{'id':int(g['id']),'name':g['name']} for g in groups]);self.put('checked_at',0);self.put('auth_required',False)
        return self.state()
    def refresh_creators(self):
        if not self.session.exists():raise LoginRequired('Connect your '+self.label+' account first.')
        # Independent of the transfer lock: discovery reads metadata only and
        # must never replace subscriptions, availability or the running queue.
        with (self.directory/'creators.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            creators=self.client().groups()
            self.put('creators',creators)
        return {'creators':creators}
    def save(self,payload):
        with self.idle():
            previous=self.get('settings',{'revision':0,'subscriptions':[]})
            if payload.get('revision')!=previous['revision']:raise FileExistsError(self.label+' settings changed in another tab. Reload first.')
            subs=payload.get('subscriptions');creators={str(g['id']):g for g in self.get('creators',[])}
            if not isinstance(subs,list) or len(subs)>1000:raise MMFError('Invalid subscriptions.')
            rows=[];seen=set();base=Path(self.store.config()['download_directory']).resolve()
            for sub in subs:
                if not isinstance(sub,dict):raise MMFError('Invalid subscription.')
                cid=str(sub.get('id'));folder=sub.get('folder');start=sub.get('start_month','')
                if cid not in creators or cid in seen:raise MMFError('Select each '+self.label+' creator only once.')
                if folder is None or isinstance(folder,str) and not folder.strip():folder=default_creator_folder(creators[cid]['name'])
                from app.processing_protocol import SPACE
                if isinstance(folder,str) and folder.casefold()==SPACE:raise MMFError('The processing workspace cannot be used as a creator folder.')
                if not isinstance(folder,str) or not folder or folder in ('.','..') or re.search(r'[\\/<>:"|?*\x00-\x1f]',folder) or folder.strip()!=folder or (base/folder).is_symlink():raise MMFError('Choose a creator folder directly inside the download folder.')
                if not isinstance(start,str) or (start and not re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])',start)):raise MMFError('Choose a starting month or All (archiving).')
                seen.add(cid);rows.append({'id':self.id_type(cid),'name':creators[cid]['name'],'folder':folder,'start_month':start})
            self.put('settings',{'revision':previous['revision']+1,'subscriptions':rows});self.put('checked_at',0);self.put('items',[]);self.put('queue',[]);self.put('attempted_at',0)
        return self.state()
    def start(self,action,due=False,release=None,check_scope='recent',recent_only=False):
        if action not in ('check','download','resume','redownload'):raise MMFError('Unknown MMF task.')
        if check_scope not in ('recent','older'):raise MMFError('Choose recent or older releases to check.')
        if action=='check' and due and check_scope=='older':raise MMFError('Older release checks must be started manually.')
        lock=(self.directory/'worker.lock').open('a')
        try:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise FileExistsError('A '+self.label+' task is already running.')
            if not self.session.exists():raise LoginRequired('Connect your '+self.label+' account first.')
            if due and (self.get('auth_required',False) or time.time()<next_check_at(max(self.get('checked_at',0),self.get('attempted_at',0)),self.store.config()[self.provider+'_availability_interval_hours']*3600)):return {'started':False}
            settings=self.get('settings',{})
            if not settings.get('subscriptions') and action!='check':return {'started':False}
            if action=='download':
                if not self.get('checked_at',0):raise MMFError('Check availability before starting downloads.')
                known=self.completed();available_items=self.scoped_items(self.get('items',[]))
                if recent_only and self.provider=='mmf':available_items=[i for i in available_items if i.get('auto_check_recent') is True]
                groups=releases(available_items,self.store.config()['download_directory'])
                if release is not None:
                    if not isinstance(release,str) or not re.fullmatch(r'[a-f0-9]{64}',release) or release not in groups:
                        raise MMFError('Choose an available release to download.')
                    group=groups[release]
                    subscribed={str(s['id']) for s in settings['subscriptions']}
                    if any(str(i['creator_id']) not in subscribed for i in group):raise MMFError('This release is not available for a subscribed artist.')
                    groups={release:group}
                queue=[i for group in groups.values() if any(i['key'] not in known for i in group) for i in group]
                if not queue:raise MMFError('No files are available in the selected scope.')
                self.put('redownload',{})
                self.put('download_checked_at',self.get('checked_at',0) if release is None else 0);self.put('queue',queue);self.put('run_base',self.store.config()['download_directory'])
            if action=='redownload':
                if not isinstance(release,str) or not re.fullmatch(r'[a-f0-9]{64}',release):raise MMFError('Choose a valid release to re-download.')
                from app.mmf_release_prepare import downloaded
                items=self.get('items',[]);current={(i['creator_id'],i['object_id']) for i in items}
                items.extend(i for i in downloaded(self) if (i['creator_id'],i['object_id']) not in current)
                group=releases(items,self.store.config()['download_directory']).get(release,[])
                subscribed={str(s['id']):s for s in settings['subscriptions']}
                if not group or any(str(i['creator_id']) not in subscribed for i in group):raise MMFError('This release is not available for a subscribed artist.')
                for item in group:item['folder']=subscribed[str(item['creator_id'])]['folder']
                releases(group,self.store.config()['download_directory'])
                run={'id':os.urandom(16).hex(),'keys':[i['key'] for i in group],'release_key':release}
                with self.db() as db:previous=[json.loads(value) for key,value in db.execute('SELECT key,data FROM completed') if key in run['keys']]
                self.put('redownload_history:'+run['id'],previous)
                self.put('redownload',run);self.put('queue',group);self.put('run_base',self.store.config()['download_directory'])
            if action=='resume':
                queue=self.get('queue',[])
                if not self.get('redownload',{}):queue=self.scoped_items(queue)
                if not queue:raise MMFError('No saved queue in the selected scope to resume.')
                self.put('queue',queue)
            if action=='check':self.put('attempted_at',time.time())
            self.put('stop',False);self.put('job',{'phase':'starting','action':action,'release_key':release,'message':'Starting '+self.label+' task…','errors':[]})
            if action=='check':self.progress(check_scope=check_scope)
            log=os.open(self.directory/'worker.log',os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
            try:subprocess.Popen([sys.executable,'-m','app.'+self.provider+'_manager',str(self.root),action,str(lock.fileno())],pass_fds=(lock.fileno(),),stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True,cwd=self.root)
            finally:os.close(log)
        finally:lock.close()
        return {'started':True}
    def stop(self):self.put('stop',True);return {'stopping':True}
    def stopped(self):
        from app.activity_control import enabled
        return self.get('stop',False) or not enabled(self.root)
    def verification_progress(self,phase,message,done,total):
        self.progress(phase='verifying_inputs',message=message,bytes=done or 0,expected=total or 0,progress_unit='bytes',speed_mbps=0)
    def progress(self,**values):
        state=self.get('job',{});state.update(values);self.put('job',state)
    def check(self,scope=None):
        started=time.monotonic()
        scope=scope or self.get('job',{}).get('check_scope','recent')
        if scope not in ('recent','older','all'):raise MMFError('Invalid check scope.')
        cutoff=recent_check_month()
        previous=self.get('items',[])
        self.progress(phase='checking',message='Loading MMF library…',done=0,total=0,check_scope=scope,check_from_month=cutoff)
        client=self.client()
        client.reconnecting=lambda attempt,total,seconds:self.progress(phase='reconnecting',message=f'Connection interrupted while checking files · retry {attempt}/{total} in {seconds}s',speed_mbps=0)
        groups=self.network(client.groups,'checking artists');self.put('creators',[{'id':int(g['id']),'name':g['name']} for g in groups])
        tribe_creators={str(g['id']) for g in groups if 'TRIBE' in g.get('sources',[])}
        objects=getattr(client,'library_objects',None)
        if objects is None:objects=self.network(lambda:client.metadata('/api/data-library/objectPreviews'),'checking library')
        if not isinstance(objects,list):raise MMFError('Unexpected MMF library response.')
        subs={str(s['id']):s for s in self.get('settings',{}).get('subscriptions',[])};overrides=self.get('months',{});items=[]
        labels={};metadata_keys=set()
        selected=[o for o in objects if str(o.get('creatorId')) in subs and o.get('source') in ('USER_GROUP','TRIBE','FRONTIER') and o.get('type')=='object']
        for obj in selected:
            if self.stopped():raise MMFError('Check stopped. Previous availability results retained.')
            source=obj['source'];cid=str(obj['creatorId']);owner=str(obj.get('campaignId')) if source=='FRONTIER' else cid
            key=(source,owner)
            if key in metadata_keys:continue
            metadata_keys.add(key)
            if not owner.isdecimal():raise MMFError('MMF returned an invalid release owner.')
            endpoint={'USER_GROUP':'userGroup','TRIBE':'tribe','FRONTIER':'frontier'}[source]
            remote_releases=self.network(lambda:client.metadata('/api/data-library/'+endpoint+'_releases_metadata/'+owner),'checking releases')
            if source=='FRONTIER':
                if not isinstance(remote_releases,dict):raise MMFError('Unexpected MMF Frontier releases response.')
                remote_releases=[*remote_releases.get('pledges',[]),*remote_releases.get('addons',[]),*([remote_releases['signup']] if remote_releases.get('signup') else [])]
            if not isinstance(remote_releases,list):raise MMFError('Unexpected MMF releases response.')
            for release in remote_releases:labels[(source,owner,str(release['id']))]=release
        # Keep every entitlement until scope filtering: an old shared entry
        # must not hide the same model in a current Tribe release.
        selected.sort(key=lambda o:({'USER_GROUP':0,'FRONTIER':1,'TRIBE':2}[o['source']],str(o.get('release',''))))
        recent_models=set()
        for obj in selected:
            source=obj['source'];owner=str(obj.get('campaignId')) if source=='FRONTIER' else str(obj['creatorId'])
            release=labels.get((source,owner,str(obj.get('release'))),{})
            month=check_release_month(obj,release)
            if month is None or month>=cutoff:recent_models.add(int(obj['originalId']))
        all_models={int(obj['originalId']):obj for obj in selected}
        models={oid:obj for oid,obj in all_models.items() if scope=='all' or (oid in recent_models)==(scope=='recent')}
        downloadables={};warnings=[]
        ignored_metadata_warnings=set(self.get('ignored_metadata_warnings',[]))
        self.progress(phase='checking',message=f'Checking {len(models)} MMF models…',done=0,total=len(models))
        fetch_many=getattr(client,'downloadables_many',None)
        responses=fetch_many(models,self.stopped) if callable(fetch_many) else ((oid,client.downloadables(oid)) for oid in models)
        try:
            for number,(oid,response) in enumerate(responses,1):
                if self.stopped():raise MMFError('Check stopped. Previous availability results retained.')
                downloadables[oid]=response['archives']
                obj=models[oid];sub=subs[str(obj['creatorId'])]
                self.progress(phase='checking',message=f"Checked {sub['name']} · {obj['name']}",done=number,total=len(models))
        finally:
            close=getattr(responses,'close',None)
            if close:close()
        for obj in selected:
            if self.stopped():raise MMFError('Check stopped. Previous availability results retained.')
            source=obj['source'];cid=str(obj['creatorId']);owner=str(obj.get('campaignId')) if source=='FRONTIER' else cid
            sub=subs[cid];release=labels.get((source,owner,str(obj.get('release'))),{});label=release.get('label') or release.get('name') or ''
            oid=int(obj['originalId'])
            if oid not in downloadables:continue
            for archive in downloadables[oid]:
                try:
                    if not isinstance(archive,dict):raise ValueError('invalid file metadata')
                    filename=archive.get('name')
                    if not isinstance(filename,str) or not filename.strip():raise ValueError('missing filename')
                    if not re.fullmatch(r'[0-9]+',str(archive.get('id',''))) or int(archive['id'])<=0:
                        raise ValueError('missing or invalid download ID')
                    if not re.fullmatch(r'[0-9]+',str(archive.get('size',''))) or int(archive['size'])<=0:
                        raise ValueError('missing or invalid file size')
                    archive_id=int(archive['id']);size=int(archive['size'])
                except ValueError as error:
                    name=archive.get('name') if isinstance(archive,dict) else None
                    warning=f"{sub['name']} · {obj['name']} · {name if isinstance(name,str) else 'Unnamed file'}: skipped because MMF returned {error}. This file was not queued; check it on MMF."
                    if warning not in ignored_metadata_warnings and warning not in warnings:warnings.append(warning)
                    continue
                item={'object_id':int(obj['originalId']),'archive_id':archive_id,'size':size,'filename':filename,'updated_at':archive.get('updatedAt',''),'creator':sub['name'],'creator_id':sub['id'],'folder':sub['folder'],'object_name':obj['name'],'release':label,'release_created_at':release.get('createdAt'),'release_id':str(obj['release']) if obj.get('release') is not None else None,'month':month_for(filename,label),'start_month':sub['start_month']}
                item['library_source']=source
                if source!='USER_GROUP':
                    item['release_id']=f'{source}:{owner}:{obj.get("release",obj["originalId"])}'
                    # Tribe delivery may be backed by a campaign-tier entitlement
                    # with no release metadata. Model creation can predate that
                    # subscription delivery by months; do not use it as its date.
                    item['release_created_at']=None if source=='FRONTIER' else release.get('createdAt') or obj.get('libraryAddedAt') or obj.get('publishedAt') or obj.get('createdAt')
                    if source=='TRIBE' and not release.get('createdAt') and obj.get('libraryAddedAt'):item['release_date_basis']='delivery_at'
                item['key']=version_key(item);item['month']=overrides.get(item['key'],item['month'])
                item['auto_check_recent']=oid in recent_models
                items.append(item)
        # Keep the last known file versions for releases outside this scan.
        # Replace checked objects wholesale so removed/revised archives cannot linger.
        for old in previous:
            cid=str(old['creator_id']);oid=int(old['object_id'])
            if cid in subs and oid not in models:
                items.append({**old,'folder':subs[cid]['folder'],'start_month':subs[cid]['start_month'],
                              'library_source':old.get('library_source') or 'USER_GROUP',
                              'auto_check_recent':oid in recent_models})
        groups=releases(items,self.store.config()['download_directory'])
        from app.mmf_release_prepare import downloaded
        records=downloaded(self)
        included=[i for i in items if file_in_scope(i,i['start_month'])]
        undated=sum(bool(i['start_month']) and not file_in_scope(i,'0001-01') for i in items)
        if undated:warnings.append(f'{undated} files have no usable MMF file update date and were not queued. Select All (archiving) to include undated files.')
        excluded=len(groups)-len({i['release_key'] for i in included})
        # Prefer a previously recorded destination, including for revised
        # archive versions, then a deterministic source. Fetch each file once.
        recorded_releases={(i['object_id'],i['archive_id']):i['release_key'] for i in records}
        def source_priority(item):
            # Actual Tribe memberships outrank campaign aliases. Some Frontier
            # purchases also emit synthetic TRIBE previews without membership.
            if item['library_source']=='TRIBE' and str(item['creator_id']) in tribe_creators:return -1
            return {'USER_GROUP':0,'FRONTIER':1,'TRIBE':2}[item['library_source']]
        included.sort(key=lambda i:(recorded_releases.get((i['object_id'],i['archive_id']))!=i['release_key'],source_priority(i),i['release_key']))
        unique={}
        for item in included:unique.setdefault(item['key'],item)
        included=list(unique.values())
        self.put('items',included);self.put('checked_at',time.time());client.save()
        self.put('last_check_scope',scope)
        if scope=='older':self.put('older_checked_at',self.get('checked_at'))
        count=len({release_key(i) for i in included})
        message=f'Check complete · {count} releases in scope.'
        if scope!='all':message+=f' Checked {len(models)} models; {len(all_models)-len(models)} outside this {scope} scan kept from saved results.'
        if excluded:message+=f' {excluded} collections have no files in the selected update-date scope. Select All (archiving) to include older files.'
        if not subs:message='Artist list refreshed from Shared with me, Tribes and Frontiers. Select artists to check their files.'
        if warnings:message+=f' {len(warnings)} file metadata warnings; see details below. These files were not queued.'
        self.progress(phase='complete',message=message,done=len(models),total=len(models),check_seconds=round(time.monotonic()-started,2),checked_models=len(models),warnings=warnings,errors=[])
    def deliver_originals(self,group,paths,units,base,identity,nonce):
        first=group[0];release_folder=first['release_folder'];records=[];staged_images=[]
        def moving(n,total):
            if self.stopped():raise MMFError('Re-download stopped. Resume to finish saving archives.')
            self.progress(phase='moving',message='Saving original archives',bytes=n,expected=total,speed_mbps=0)
        with release_lock(self.root,base,first['folder'],release_folder,self.stopped):
            for unit in units:
                unit.sort(key=lambda i:volume_key(i['filename'])[1]);head=unit[0]
                unit_id=hashlib.sha256(json.dumps(sorted(i['key'] for i in unit)).encode()).hexdigest()
                source_root=Path(base)/first['folder']/release_folder/(self.label+' sources')
                directory=source_directory(source_root,unit,paths)
                sub=(self.label+' sources',*directory.relative_to(source_root).parts);outputs=[]
                for item in unit:
                    path=paths[item['key']]
                    dest,size,checksum=deliver(path,base,first['folder'],release_folder,path.name,moving,subdirectories=sub,release_directory=release_folder)
                    outputs.append({'path':str(dest),'size':size,'sha256':checksum})
                warnings=[]
                def extraction(phase,count,total,received,expected):
                    self.progress(phase='extracting',progress_stage=phase,image_count=count,image_total=total,
                                  message='Extracting images · '+head['filename'],bytes=received or 0,expected=expected or 0,
                                  progress_unit='percent' if phase=='checking_parts' else 'bytes',speed_mbps=0)
                provenance={}
                from app.processing_tasks import context
                images=extract_images(paths[head['key']],self.directory/'staging'/identity/'images'/unit_id,extraction,self.stopped,warnings=warnings,provenance=provenance,processing=context(self.store,inputs=[Path(o['path']) for o in outputs],base=base,status=lambda phase,message,done,total:self.progress(phase='extracting',message=message,bytes=done or 0,expected=total or 0,progress_unit='bytes')))
                staged_images.extend(images);image_records=[]
                with image_delivery_batch():
                    for index,image in enumerate(images):
                        dest,size,checksum=deliver(image,base,first['folder'],release_folder,f'{unit_id[:8]}-{index+1}--{image.name}',moving,subdirectories=('release_images',),release_directory=release_folder)
                        image_records.append({'path':str(dest),'size':size,'sha256':checksum,'member_path':provenance.get(str(image),'')})
                manifest={'id':unit_id,'kind':'original_archives','outputs':outputs,'images':image_records,
                          'source_keys':[i['key'] for i in unit],'release_key':release_key(first),
                          'release_name':head['object_name'],'release_folder':release_folder}
                for item,output in zip(unit,outputs):
                    records.append({**item,'destination':output['path'],'sha256':output['sha256'],'repack':manifest,
                                    'images_extracted':True,'image_count':len(image_records) if item is head else 0,'warnings':warnings,
                                    'completed_at':time.time(),'redownload_id':nonce})
            with self.db() as db:
                for record in records:db.execute('INSERT OR REPLACE INTO completed VALUES (?,?)',(record['key'],json.dumps(record)))
        for path in [*paths.values(),*staged_images]:
            if path.exists():path.unlink()

    @remote_checks
    def download(self):
        client=self.client();queue=self.get('queue',[]);known=self.completed()-self.pending_redownload_keys();base=self.get('run_base');errors=[];run_warnings=[];done=sum(i['key'] in known for i in queue)
        groups=releases(queue,base)
        for group in groups.values():
            remaining=[i for i in group if i['key'] not in known]
            if not remaining:continue
            if self.stopped():break
            group.sort(key=lambda i:(i['object_id'],volume_key(i['filename'])[0],volume_key(i['filename'])[1]));first=group[0]
            self.progress(release_key=release_key(first))
            release_folder=first['release_folder']
            redownload=self.get('redownload',{})
            nonce=redownload.get('id','') if any(i['key'] in redownload.get('keys',[]) for i in group) else ''
            identity=hashlib.sha256((json.dumps(sorted(i['key'] for i in group))+nonce).encode()).hexdigest()
            work=self.directory/'staging'/identity;work.mkdir(parents=True,exist_ok=True)
            try:
                current={};paths={};units=[unit for unit in source_units(group) if any(i['key'] not in known for i in unit)]
                transfer_group=[i for unit in units for i in unit]
                from app.disk_space import check_capacity
                size=sum(i['size'] for i in transfer_group)
                capacity_error=check_capacity(work,base,size,size,filename=first['release_folder'])
                if capacity_error:raise DeliveryError(capacity_error)
                for unit in units:
                    unit_dir=work/safe_component('source-'+str(unit[0]['object_id'])+'-'+str(unit[0]['archive_id']));unit_dir.mkdir(exist_ok=True)
                    for item in unit:paths[item['key']]=unit_dir/safe_component(item['filename'])
                for item in transfer_group:
                    if item['object_id'] not in current:current[item['object_id']]={self.id_type(a['id']):a for a in self.network(lambda:client.downloadables(item['object_id']),'checking '+item['filename'])['archives']}
                    remote=current[item['object_id']].get(item['archive_id'])
                    if not remote or int(remote['size'])!=item['size'] or remote.get('updatedAt','')!=item['updated_at']:raise MMFError(self.label+' file changed after checking. Run Check availability again.')
                    self.progress(phase='downloading',message=item['filename'],done=done,total=len(queue),bytes=0,expected=item['size'],speed_mbps=0)
                    last=[0.0]
                    def transfer(n,total,speed):
                        if time.monotonic()-last[0]>.35 or n==total:self.progress(phase='downloading',message=item['filename'],bytes=n,expected=total,speed_mbps=round(speed,2));last[0]=time.monotonic()
                    self.network(lambda:client.download(item,paths[item['key']],transfer,self.stopped),item['filename'])
                self.deliver_originals(transfer_group,paths,units,base,identity,nonce)
                known.update(i['key'] for i in group);done+=len(remaining)
                self.progress(done=done,total=len(queue))
            except LoginRequired:raise
            except Exception as error:
                errors.append({'creator':first['creator'],'release':first['release'],'error':str(error) if isinstance(error,(ValueError,OSError,ExtractionError,DeliveryError)) else type(error).__name__})
                self.progress(errors=errors)
                from app.disk_space import is_space_error
                if is_space_error(str(error)):break
        phase='stopped' if self.stopped() else 'error' if errors or done<len(queue) else 'complete'
        message=('Download error — run incomplete. ' if phase=='error' else '')+f'{done}/{len(queue)} files completed.'
        if done<len(queue):message+=' Saved progress is retained. Restore the connection if needed, then Resume to retry unfinished files.'
        from app.disk_space import is_space_error
        if errors and is_space_error(errors[-1]['error']):message=errors[-1]['error']
        self.progress(phase=phase,message=message,done=done,total=len(queue),errors=errors,bytes=0,expected=0,speed_mbps=0)
        client.save()

if __name__=='__main__':
    from app.subscription_store import SubscriptionStore
    os.umask(0o077)
    manager=MMFManager(SubscriptionStore(Path(sys.argv[1])))
    try:
        manager.check() if sys.argv[2]=='check' else manager.download()
    except Exception as error:
        if isinstance(error,LoginRequired):manager.put('auth_required',True)
        manager.progress(phase='stopped' if manager.stopped() else 'error',message=str(error) if isinstance(error,(ValueError,OSError)) else 'MMF task failed; saved progress retained.',speed_mbps=0)
    finally:os.close(int(sys.argv[3]))
