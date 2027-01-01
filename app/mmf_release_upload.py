"""Manual release uploads: every retry is a new durable attempt, collage first."""
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import threading
import uuid
from app.file_delivery import digest, release_lock
from app.telegram_cli import TelegramCLI, CLIError, require_release_collage,require_release_collages

ACTIVE={'queued','uploading','verifying','preparing','conversation'}


def queue_lock(manager):return manager.root/'data'/'release-upload-queue.lock'
def worker_lock(manager):return manager.root/'data'/'release-upload-worker.lock'


def managers(manager):
    """Both providers share a Telegram connection and must serialize conversations."""
    result=[manager]
    other='gumroad' if manager.provider=='mmf' else 'mmf'
    if (manager.root/'data'/other/'manager.sqlite3').exists():
        from app.mmf_manager import MMFManager
        from app.gumroad_manager import GumroadManager
        result.append((GumroadManager if other=='gumroad' else MMFManager)(manager.store))
    return result


def pending(manager):
    return sorted(((m,r) for m in managers(manager) for r in attempts(m) if r['state']=='queued'),
                  key=lambda pair:(pair[1]['created_at'],pair[1]['id']))


def attempts(manager):
    with manager.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS release_uploads (id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        return [json.loads(r[0]) for r in db.execute('SELECT data FROM release_uploads')]


def save(manager,row):
    with manager.db() as db:
        db.execute('INSERT OR REPLACE INTO release_uploads VALUES (?,?)',(row['id'],json.dumps(row)))
        if row.get('parent_upload_id'):
            found=db.execute('SELECT data FROM release_uploads WHERE id=?',(row['parent_upload_id'],)).fetchone()
            if found:
                parent=json.loads(found[0])
                for key in ('files','bytes','total','speed_mbps','current'):parent[key]=row.get(key)
                parent['message']='Release channel: '+row.get('message','')
                parent['state']='uploading' if row['state'] in ACTIVE else 'preparing'
                db.execute('UPDATE release_uploads SET data=? WHERE id=?',(json.dumps(parent),parent['id']))


def busy(manager):
    with worker_lock(manager).open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);return False
        except BlockingIOError:return True


def completion_ready(row):
    files=row.get('files',[]);messages=row.get('messages',[])
    return (not row.get('bot_rejected') and row.get('delivery',{}).get('mode')=='bot' and row.get('delivery',{}).get('profile')=='eve'
            and len(files)>=2 and len(files)==len(messages)
            and all(f.get('uploaded')==f.get('size') and m.get('message_id')
                    for f,m in zip(files,messages)))


def pad_source(manager,plan_id):
    from app.mmf_release_prepare import rows
    plan=next((p for p in rows(manager) if p['id']==plan_id),{})
    from app.storage_conversion import upload_outputs
    from app.collage_sets import read as read_collage_set
    collage_set=plan.get('collage_set') or (read_collage_set(plan['directory']) if plan.get('directory') else None)
    def matches_plan(row):
        expected={Path(o['path']).name:o for o in upload_outputs(plan,row)}
        if collage_set:
            wanted={(f['filename'],f['size'],f['sha256']) for f in collage_set['files']}
            actual={(f.get('source_name',f.get('name')),f.get('size'),f.get('sha256')) for f,m in zip(row.get('files',[]),row.get('messages',[])) if m.get('kind')=='collage'}
            if actual!=wanted:return False
        archives=[{**f,'name':f.get('source_name',f.get('name'))} for f in row.get('files',[]) if f.get('source_name',f.get('name')) in expected]
        return len(archives)==len(expected) and all(
            ('size' not in expected[f['name']] or f.get('size')==expected[f['name']]['size']) and
            ('sha256' not in expected[f['name']] or f.get('sha256')==expected[f['name']]['sha256']) for f in archives)
    candidates=[r for r in attempts(manager) if r['preparation_id']==plan_id and r['state']=='complete'
                and r.get('delivery',{}).get('mode','pad')=='pad' and matches_plan(r)]
    if not candidates:return None
    source=max(candidates,key=lambda r:r['created_at'])
    files=source.get('files',[]);messages=source.get('messages',[])
    if (len(files)<2 or len(files)!=len(messages)
            or not re.fullmatch(r'-[1-9][0-9]{0,18}',source.get('destination',''))
            or any(f.get('state')!='complete' or not m.get('message_id') or
                   m.get('kind')!=('collage' if str(f.get('name','')).lower().endswith('.jpg') else 'archive')
                   for n,(f,m) in enumerate(zip(files,messages)))):
        raise ValueError('The saved release-channel receipt is incomplete. Review it before releasing; no files were re-uploaded.')
    return source


def status(manager):
    with queue_lock(manager).open('a') as gate, worker_lock(manager).open('a') as lock:
        fcntl.flock(gate,fcntl.LOCK_EX)
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);active=False
        except BlockingIOError:active=True
        rows=attempts(manager)
        for row in rows:
            if row['state'] in ACTIVE-{'queued'} and not active:
                row.update(state='interrupted',message='Upload interrupted. Check the selected destination before re-uploading; some messages may already exist.')
                save(manager,row)
        positions={r['id']:n+1 for n,(m,r) in enumerate(pending(manager))}
        for row in rows:
            row['can_finish']=row['state'] in ('failed','interrupted') and completion_ready(row)
            if row['state']=='queued':
                row['queue_position']=positions[row['id']]
                stage='Ready for upload' if row.get('preparation_id') else 'Waiting to prepare'
                row['message']=f"{stage} · position {row['queue_position']}" if active else 'Upload queue paused. Resume when ready.'
        return {'active':active,'attempts':rows}


def plan_collages(plan, archive):
    receipt=plan.get('collage_set')
    if not receipt:return require_release_collages(archive)
    from app.mmf_release_prepare import verified
    paths=[]
    for entry in receipt['files']:
        name=entry['filename']
        if Path(name).name!=name:raise ValueError('Invalid saved collage filename.')
        path=verified(str(Path(plan['directory'])/name),entry,plan['base'])
        paths.append(path)
    if not paths:raise ValueError('Save a collage or single image for this batch.')
    return paths


def inputs(manager,plan):
    base=Path(manager.store.config()['download_directory']).resolve(strict=True)
    folder=Path(plan['directory'])
    if not folder.resolve(strict=True).is_relative_to(base):raise ValueError('This release is outside the configured download folder.')
    archives=[]
    for output in plan.get('outputs',[]):
        p=Path(output['path'])
        if p.parent!=folder or not re.search(r'\.7z(?:\.\d{3,})?$',p.name,re.I) or not p.is_file():raise ValueError('A prepared release archive is missing.')
        if any(part.is_symlink() for part in (p,*p.parents)):raise ValueError('Release paths must not be symbolic links.')
        if not 0<p.stat().st_size<=4000*1024*1024:raise ValueError('Release archive size is invalid.')
        if output.get('size') is not None and p.stat().st_size!=output['size']:raise ValueError('The release archive differs from its prepared version. Restore or rebuild it before uploading.')
        archives.append(p)
    if not archives:raise ValueError('Prepare this release before uploading.')
    collage=plan_collages(plan,archives[0])[0]
    return collage,archives


def channel_naming(manager,row,plan,client,work):
    """Apply loyalty naming to channel-only uploads as well as bot workflows."""
    if row.get('bot_naming'):return row['bot_naming']
    choice=row.get('delivery',{})
    first=next(iter(plan.get('items',[])),{})
    from app.release_batches import release_type
    kind=choice.get('release_kind') or (plan.get('batch') or {}).get('kind') or release_type(first.get('release',''),first.get('release_month'))
    if kind!='loyalty':return None
    from app.mmf_release_flow import BotConversation,creator_key
    creator=choice.get('creator') or first.get('creator')
    if not creator:raise ValueError('The loyalty release is missing its creator name.')
    settings=manager.get('release_bot_settings',{})
    bot=settings.get('destination') if settings.get('profile','eve')=='eve' else None
    naming={'profile':'eve','creator':creator,'release_kind':'loyalty','month':None}
    if bot:
        alias_key=bot.casefold()+':'+creator_key(creator)
        aliases=manager.get('eve_creator_names',{})
        canonical=aliases.get(alias_key)
        if not canonical:
            def export(label):
                output=work/('naming-'+label+'.json')
                client._run(['stl','release-history','--chat',bot,'--output',output],work,lambda:False,timeout=60)
                return json.loads(output.read_text())['messages']
            # Recent menus and upload prompts often already contain the name;
            # prefer those to starting another bot conversation.
            messages=export('history');names=set()
            for m in messages:
                raw=m.get('raw',{})
                if raw.get('Out'):continue
                names.update(b['Text'] for b in BotConversation.buttons(m) if creator_key(b.get('Text',''))==creator_key(creator))
                for line in raw.get('Message','').splitlines():
                    match=re.fullmatch(r'(.+?) - (?:Loyalty|Welcome Pack|\d{2}-\d{2})',line.strip())
                    if match and creator_key(match[1])==creator_key(creator):names.add(match[1])
            if len(names)>1:raise ValueError('Eve returned ambiguous creator spellings; review the bot before uploading.')
            canonical=next(iter(names),None)
            if not canonical:
                conversation=BotConversation(client,work,{**naming,'destination':bot},export,lambda *args:None)
                canonical=conversation.resolve_creator()
            aliases[alias_key]=canonical;manager.put('eve_creator_names',aliases)
        naming['creator']=canonical
    return naming


def start(manager,payload):
    with queue_lock(manager).open('a') as gate:
        fcntl.flock(gate,fcntl.LOCK_EX)
        return enqueue(manager,payload)


def enqueue(manager,payload):
    from app.mmf_release_prepare import rows
    lock=worker_lock(manager).open('a')
    try:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);active=False
        except BlockingIOError:active=True
        if payload.get('stop_storage'):
            plan=next((p for p in rows(manager) if p['id']==payload['stop_storage']),None)
            if not plan or plan.get('storage',{}).get('state')!='running':raise ValueError('No storage conversion is running for this release.')
            manager.put('storage_stop:'+plan['id'],True);return {'stopping':True}
        if payload.get('retry_storage'):
            plan=next((p for p in rows(manager) if p['id']==payload['retry_storage']),None)
            if not plan:raise ValueError('Choose an existing release.')
            source=next((r for r in reversed(sorted(attempts(manager),key=lambda r:r.get('created_at',0))) if r['preparation_id']==plan['id'] and r['state']=='complete' and r.get('messages')),None)
            if not source:raise ValueError('A verified upload is required before storage conversion.')
            if any(r.get('storage_only') and r['preparation_id']==plan['id'] and r['state'] in ACTIVE for r in attempts(manager)):raise FileExistsError('Storage conversion is already queued.')
            row={'id':uuid.uuid4().hex,'preparation_id':plan['id'],'title':plan['title'],'storage_only':True,'source_upload_id':source['id'],
                 'state':'queued','message':'Queued to retry storage only.','created_at':time.time(),'files':[],'messages':[],'delivery':{},'number':0}
            save(manager,row)
            if not active:launch(manager,row,lock)
            return {'queued':True,'attempt_id':row['id']}
        if payload.get('retry_completion'):
            row=next((r for r in attempts(manager) if r['id']==payload['retry_completion']),None)
            if not row or row['state'] not in ('failed','interrupted') or not completion_ready(row):
                raise ValueError('Only a fully delivered bot release can retry completion.')
            row.update(state='queued',completion_only=True,message='Queued to finish the existing bot release.')
            for f in row['files']:f['state']='complete'
            save(manager,row)
            if not active:launch(manager,row,lock)
            return {'started':True,'queued':active,'attempt_id':row['id']}
        if payload.get('cancel_queued'):
            row=next((r for r in attempts(manager) if r['id']==payload['cancel_queued']),None)
            if not row or row['state']!='queued':raise ValueError('Only waiting uploads can be removed from the queue.')
            row.update(state='cancelled',message='Removed from upload queue.');save(manager,row)
            return {'cancelled':True}
        if payload.get('resume_queue'):
            if active:return {'started':True}
            waiting=pending(manager)
            if not waiting:raise ValueError('No waiting uploads to resume.')
            launch(manager,waiting[0][1],lock)
            return {'started':True}
        workflow=payload.get('workflow')
        if workflow:
            if not isinstance(workflow,dict) or not isinstance(workflow.get('keys'),list) or not re.fullmatch(r'[a-f0-9]{64}',str(workflow.get('release_key',''))):raise ValueError('Invalid release workflow.')
            plan={'id':None,'title':payload['title']}
        else:
            plan=next((p for p in rows(manager) if p['id']==payload.get('preparation_id') and p['state']=='complete'),None)
            if not plan:raise ValueError('Choose a prepared release.')
            if payload.get('delivery',{}).get('mode')!='bot' or not pad_source(manager,plan['id']):inputs(manager,plan)
        choice=payload.get('delivery') or {'mode':'pad','destination':manager.store.config().get('release_pad_destination','')}
        destination=choice.get('destination','')
        if choice.get('mode')=='bot':
            if not pad_source(manager,plan['id']) and not re.fullmatch(r'-[1-9][0-9]{0,18}',manager.store.config().get('release_pad_destination','')):
                raise ValueError('Choose Your Telegram Release Channel in Configuration before releasing through a bot.')
            from app.mmf_release_flow import delivery
            checked=delivery(manager,{**choice,'bot':destination,**{k:'\n'.join(choice[k]) for k in ('before','after') if isinstance(choice.get(k),list)}})
            choice={**choice,**checked}
        elif choice.get('mode')!='pad' or not re.fullmatch(r'-[1-9][0-9]{0,18}',destination):raise ValueError('Choose Your Telegram Release Channel in Configuration.')
        history=attempts(manager)
        if any(r['state'] in ACTIVE and ((workflow and r.get('workflow',{}).get('release_key')==workflow['release_key']) or (plan['id'] and r['preparation_id']==plan['id'])) for r in history):
            raise FileExistsError('This release is already uploading or queued.')
        row={'id':uuid.uuid4().hex,'preparation_id':plan['id'],'title':plan['title'],'destination':destination,'delivery':choice,'storage_mode':manager.store.config().get('release_draco_mode','off'),'state':'queued','message':'Preparing upload.','created_at':time.time(),'messages':[],
             'number':1+bool(plan.get('test_upload'))+sum(r['preparation_id']==plan['id'] for r in history)}
        row['storage_config']={k:v for k,v in manager.store.config().items() if k in ('release_volume_mib','release_compression_level','release_compression_threads','storage_naming_template')}
        if workflow:row['workflow']=workflow
        save(manager,row)
        if not active:launch(manager,row,lock)
        return {'started':True,'queued':active,'attempt_id':row['id']}
    finally:lock.close()


def launch(manager,row,lock):
    log=os.open(manager.directory/'upload.log',os.O_WRONLY|os.O_APPEND|os.O_CREAT,0o600)
    try:
        subprocess.Popen([sys.executable,'-m','app.mmf_release_upload',str(manager.root),row['id'],str(lock.fileno()),getattr(manager,'provider','mmf')],pass_fds=(lock.fileno(),),stdout=log,stderr=log,stdin=subprocess.DEVNULL,start_new_session=True,cwd=manager.root)
    except Exception:
        raise RuntimeError('Could not start upload worker. The saved queue can be resumed.') from None
    finally:os.close(log)


def prepare_lane(manager,stop,failed):
    """One preparation lane can run alongside the single Telegram lane."""
    while not stop.is_set():
        from app.activity_control import enabled
        if not enabled(manager.root):return
        with queue_lock(manager).open('a') as gate:
            fcntl.flock(gate,fcntl.LOCK_EX)
            waiting=[(m,r) for m,r in pending(manager) if r.get('workflow') and not r.get('preparation_id')]
            if waiting:
                owner,row=waiting[0]
                row.update(state='preparing',message='Preparing archive before upload.');save(owner,row)
        if not waiting:
            stop.wait(.2);continue
        try:
            if row.get('workflow') and not row.get('preparation_id'):
                from app import mmf_release_prepare as prepare
                current=[i for i in owner.state(release_keys={row['workflow']['release_key']})['items'] if i['release_key']==row['workflow']['release_key']]
                if sorted({i['key'] for i in current})!=row['workflow']['keys'] or any(not i['completed'] for i in current):raise ValueError('Release files changed. Review the release before queuing again.')
                try:result=prepare.start(owner,{'release_key':row['workflow']['release_key']},synchronous=True)
                except FileExistsError:
                    if not owner.busy():raise
                    with queue_lock(manager).open('a') as gate:
                        fcntl.flock(gate,fcntl.LOCK_EX)
                        row.update(state='queued',message='Waiting for the current preparation or download.');save(owner,row)
                    stop.wait(1)
                    continue
                row['preparation_id']=result['preparation_id']
            with queue_lock(manager).open('a') as gate:
                fcntl.flock(gate,fcntl.LOCK_EX)
                row.update(state='queued',message='Archive ready · waiting for upload.');save(owner,row)
        except Exception as error:
            with queue_lock(manager).open('a') as gate:
                fcntl.flock(gate,fcntl.LOCK_EX)
                row.update(state='failed',message=str(error)+' Upload queue paused; review this attempt before retrying.')
                save(owner,row);failed.set();stop.set()
            return


def drain(manager,lock_fd):
    stop=threading.Event();failed=threading.Event()
    def launch_preparer():
        thread=threading.Thread(target=prepare_lane,args=(manager,stop,failed),name='release-preparation')
        thread.start();return thread
    thread=launch_preparer()
    try:
        while not failed.is_set():
            from app.activity_control import enabled
            if not enabled(manager.root):stop.set();return
            if not thread.is_alive() and not stop.is_set():raise RuntimeError('Release preparation worker stopped unexpectedly; saved queue retained.')
            row=None
            with queue_lock(manager).open('a') as gate:
                fcntl.flock(gate,fcntl.LOCK_EX)
                waiting=pending(manager)
                ready=[pair for pair in waiting if not pair[1].get('workflow') or pair[1].get('preparation_id')]
                preparing=any(r['state']=='preparing' and r.get('workflow') and not r.get('preparation_id') for m in managers(manager) for r in attempts(m))
                if failed.is_set():break
                if ready:
                    owner,row=ready[0]
                    row.update(state='preparing',message='Preparing upload.');save(owner,row)
                elif not waiting and not preparing:stop.set()
            if stop.is_set():
                thread.join()
                with queue_lock(manager).open('a') as gate:
                    fcntl.flock(gate,fcntl.LOCK_EX)
                    if failed.is_set():return
                    if pending(manager):
                        stop.clear();thread=launch_preparer();continue
                    # Hand off ownership under the enqueue gate: arrivals either
                    # join this run or launch the next one, never get stranded.
                    fcntl.flock(lock_fd,fcntl.LOCK_UN);return
            if row is None:
                stop.wait(.2);continue
            try:execute(owner,row)
            except Exception as error:
                row.update(state='failed',message=str(error)+' Upload queue paused; review this attempt before retrying.')
                save(owner,row);stop.set();return
    finally:
        stop.set();thread.join()


def execute(manager,row,client=None):
    from app.mmf_release_prepare import rows
    plan=next(p for p in rows(manager) if p['id']==row['preparation_id'])
    if row.get('storage_only'):
        from app.storage_conversion import after_upload
        source=next(r for r in attempts(manager) if r['id']==row['source_upload_id'] and r['state']=='complete')
        after_upload(manager,plan,source)
        plan=next(p for p in rows(manager) if p['id']==row['preparation_id'])
        if plan.get('publication') and plan.get('storage',{}).get('state')=='complete':
            from app.mmf_release_prepare import cleanup_published_sources
            cleanup_published_sources(manager,plan)
        if plan.get('storage',{}).get('state')=='complete' and not plan['storage'].get('cleanup_warning'):
            source.pop('storage_warning',None);source['message']='Release published and confirmed by the bot.' if source.get('delivery',{}).get('mode')=='bot' else 'Release uploaded and verified.'
            save(manager,source)
        row.update(state='complete',message='Storage retry finished; no Telegram files were sent.');save(manager,row);return
    row.setdefault('representation','storage' if plan.get('upload_outputs') else 'upload')
    row['title']=plan['title'];save(manager,row)
    loyalty=(row.get('delivery',{}).get('mode')=='bot' and row.get('delivery',{}).get('profile')=='eve' and row.get('delivery',{}).get('release_kind')=='loyalty')
    if row.get('delivery',{}).get('mode')=='bot' and not loyalty and not row.get('completion_only') and not pad_source(manager,plan['id']):
        target=manager.store.config().get('release_pad_destination','')
        if not re.fullmatch(r'-[1-9][0-9]{0,18}',target):raise ValueError('Choose Your Telegram Release Channel in Configuration before releasing through a bot.')
        pad={'id':uuid.uuid4().hex,'preparation_id':plan['id'],'title':plan['title'],'destination':target,
             'delivery':{'mode':'pad','destination':target},'state':'preparing','message':'Uploading to release channel first.',
             'created_at':time.time(),'messages':[],'number':row['number'],'parent_upload_id':row['id']}
        save(manager,pad)
        execute(manager,pad,client)
    client=client or TelegramCLI(root=manager.root)
    work=manager.directory/'uploads'/row['id'];work.mkdir(parents=True,exist_ok=True,mode=0o700)
    def update(state,message):
        if state=='complete' and row.get('cleanup_warning'):message+=' Source cleanup needs attention: '+row['cleanup_warning']
        if state=='complete' and row.get('storage_warning'):message+=' Storage conversion needs attention.'
        row.update(state=state,message=message);save(manager,row)
    def export(label):
        output=work/(label+'.json')
        client._run(['stl','release-history','--chat',row['destination'],'--output',output],work,lambda:False,timeout=120)
        data=json.loads(output.read_text())
        if row.get('bot_id'):
            raw_id=row['bot_id'];kind='UserID'
        else:
            marked=int(row['destination']);raw_id=-marked-1000000000000 if marked<=-1000000000000 else -marked
            kind='ChannelID' if marked<=-1000000000000 else 'ChatID'
        if data.get('id')!=raw_id or any(m.get('raw',{}).get('PeerID')!={kind:raw_id} for m in data['messages']):raise CLIError('Upload destination verification failed.')
        return data['messages']
    try:
        update('preparing','Checking destination and collage.')
        conversation=None
        if row.get('delivery',{}).get('mode')=='bot':
            from app.mmf_release_flow import BotConversation
            conversation=BotConversation(client,work,{**row['delivery'],'title':plan['title'],'append':plan.get('number',0)>0},export,update)
            conversation.command('info')
            peer=json.loads((work/'bot.json').read_text())
            if peer.get('bot') is not True or type(peer.get('id')) is not int or peer['id']<=0:raise CLIError('The recipient is not a verified bot.')
            row['bot_id']=peer['id'];row['destination']=str(peer['id']);conversation.choice['destination']=row['destination']
        else:
            allowed=client.destinations()['destinations']
            peer=next((d for d in allowed if d['id']==row['destination']),None)
            if not peer:raise CLIError('The saved Release Pad is unavailable or does not allow uploads.')
            row['bot_naming']=channel_naming(manager,row,plan,client,work)
            save(manager,row)
        row['destination_title']=peer['title']
        if row.get('completion_only'):
            if not conversation or not completion_ready(row):raise ValueError('No verified bot delivery to finish.')
            history=export('completion-recovery')
            first=min(m['message_id'] for m in row['messages']);last=max(m['message_id'] for m in row['messages'])
            if any(m['id']>last and (m['raw'].get('Out') or 'Upload a release for ' in m['raw'].get('Message','')) for m in history):
                raise ValueError('The bot conversation has changed since this release. Review it before completing; no files were resent.')
            conversation.baseline={m['id']:conversation.fingerprint(m) for m in history if m['id']<first}
            confirmed=next((m for m in history if m['id']>last and not m['raw'].get('Out') and 'Upload done and saved.' in m['raw'].get('Message','')),None)
            confirmation=confirmed or conversation.finish()
            record_publication(manager,row,confirmation)
            row['finished_at']=time.time();update('complete','Release published and confirmed by the bot.')
            return
        source=pad_source(manager,plan['id']) if conversation else None
        if loyalty:
            # Resolve the canonical creator spelling from Eve before naming the
            # channel upload. No media or completion is sent by begin().
            conversation.begin()
            from app.mmf_release_flow import creator_key
            aliases=manager.get('eve_creator_names',{})
            aliases[row['delivery']['destination'].casefold()+':'+creator_key(row['delivery']['creator'])]=conversation.choice['creator']
            manager.put('eve_creator_names',aliases)
            prefix=conversation.choice['creator']+' - Loyalty'
            compatible=source and all(
                m.get('caption','').startswith(prefix) and
                (m['kind']=='collage' or (f.get('name','').startswith(prefix+' - ')
                 and m['filename']==f.get('remote_name',f.get('name'))))
                for f,m in zip(source['files'],source['messages']))
            if not compatible:
                target=manager.store.config().get('release_pad_destination','')
                if not re.fullmatch(r'-[1-9][0-9]{0,18}',target):raise ValueError('Choose Your Telegram Release Channel in Configuration.')
                update('preparing','Correcting loyalty filenames in your release channel; this older upload needs one replacement transfer.' if source else 'Preparing the loyalty release-channel upload.')
                pad={'id':uuid.uuid4().hex,'preparation_id':plan['id'],'title':plan['title'],'destination':target,
                     'delivery':{'mode':'pad','destination':target},'state':'preparing','message':'Uploading with Eve-compatible names.',
                     'created_at':time.time(),'messages':[],'number':row['number'],'parent_upload_id':row['id'],
                     'bot_naming':dict(conversation.choice)}
                save(manager,pad);execute(manager,pad,client)
                source=pad_source(manager,plan['id'])
        if conversation and not source:raise ValueError('A verified release-channel upload is required before forwarding to the bot.')
        if source:
            forward_existing(manager,row,source,conversation,client,work,export,update)
            row['finished_at']=time.time()
            update('complete','Release published and confirmed by the bot.')
            return
        with release_lock(manager.root,plan['base'],plan['folder'],plan['release_folder']):
            collage,archives=inputs(manager,plan)
            collages=plan_collages(plan,archives[0]);sources=[*collages,*archives]
            from app.collage_sets import photo_labels
            labels=({f['filename']:f.get('label','Collage') for f in plan['collage_set']['files']}
                    if plan.get('collage_set') else photo_labels(manager.root,plan['directory']))
            if shutil.disk_usage(work).free<sum(p.stat().st_size for p in sources)+64*1024*1024:raise ValueError('Not enough local space to stage the release upload.')
            staged=[]
            # Snapshot the current release files, including deliberate local replacements.
            for source in sources:
                from app.activity_control import require_enabled
                require_enabled(manager.root);target=work/source.name
                with source.open('rb') as incoming,target.open('wb') as outgoing:
                    while block:=incoming.read(4*1024**2):
                        require_enabled(manager.root);outgoing.write(block)
                checksum=digest(target)
                if source.stat().st_size!=target.stat().st_size or digest(source)!=checksum:raise ValueError('Release changed while staging. Retry when editing is finished.')
                expected=next((o for o in plan.get('outputs',[]) if Path(o['path'])==source),{})
                if expected.get('sha256') and checksum!=expected['sha256']:raise ValueError('The release archive checksum differs from its prepared version. Restore or rebuild it before uploading.')
                photo=source in collages
                staged.append({'path':str(source),'name':source.name,'kind':'collage' if photo else 'archive','caption':plan['title']+' · '+labels.get(source.name,'Collage') if photo else plan['title'],'size':target.stat().st_size,'sha256':checksum,'uploaded':0,'state':'queued'})
            row['files']=staged;row['total']=sum(f['size'] for f in staged);row['bytes']=0;save(manager,row)
        if conversation:conversation.begin()
        naming=conversation
        if row.get('bot_naming'):
            from app.mmf_release_flow import BotConversation
            naming=BotConversation(None,None,row['bot_naming'],None,None)
        for info in staged:
            if naming:
                info['source_name']=info['name']
                info['name']=naming.upload_filename(info['name'])
                label=labels.get(info['source_name'],'Collage') if info['kind']=='collage' else None
                info['caption']=naming.upload_caption(plan['title'],label)
        for index,info in enumerate(staged):
            from app.activity_control import require_enabled
            require_enabled(manager.root)
            if conversation:conversation.checkpoint()
            path=work/Path(info['path']).name
            photo=info['kind']=='collage'
            before={m['id'] for m in export(f'before-{index}')}
            update('uploading',f'Uploading {index+1}/{len(staged)}: {info["name"]}')
            # The app's archive gate expects the artist/month folder structure.
            send_dir=work/'send'/Path(plan['folder'])/Path(plan['release_folder']);send_dir.mkdir(parents=True,exist_ok=True)
            sent_path=send_dir/info['name']
            if not sent_path.exists():os.link(path,sent_path)
            from app.collages import collage_filename
            gate_collage=send_dir/collage_filename({'folder':plan['folder'],'month':plan['release_folder']})
            if not photo and not gate_collage.exists():os.link(work/collages[0].name,gate_collage)
            if not photo:require_release_collage(sent_path)
            progress_file=work/(f'progress-{index}.json')
            args=['stl','release-upload','--chat',row['destination'],'--path',sent_path,'--caption',info['caption'],'--progress',progress_file]
            if photo:args.append('--photo')
            info['state']='uploading';row['current']=index;row['speed_mbps']=0
            def tick():
                try:progress=json.loads(progress_file.read_text())
                except (OSError,ValueError):return
                info['uploaded']=max(info['uploaded'],min(info['size'],int(progress.get('uploaded',0))))
                row['bytes']=sum(f['uploaded'] for f in staged)
                row['speed_mbps']=round(max(0,float(progress.get('speed_mbps',0))),2)
                save(manager,row)
            client._run(args,work,lambda:False,tick=tick,timeout=3600)
            tick();info['state']='verifying';row['speed_mbps']=0
            update('verifying',f'Verifying {info["name"]} at the selected destination.')
            receipt=json.loads(progress_file.read_text()) if progress_file.exists() else {}
            sent_id=receipt.get('sent_message_id')
            if sent_id is not None and (type(sent_id) is not int or sent_id<=0):raise CLIError('Invalid upload message receipt; the file may already be delivered.')
            matches=[]
            for m in export(f'after-{index}'):
                raw=m['raw'];media=raw.get('Media') or {}
                if m['id'] in before or not raw.get('Out') or raw.get('Message')!=info['caption']:continue
                if sent_id is not None and m['id']!=sent_id:continue
                if photo and media.get('Photo'):matches.append(m)
                if not photo and (sent_id is not None or m.get('file')==sent_path.name) and (media.get('Document') or {}).get('Size')==info['size']:matches.append(m)
            if len(matches)!=1:raise CLIError('Could not verify delivery. Check the selected destination before re-uploading; the message may already exist.')
            info.update(uploaded=info['size'],state='complete');row['bytes']=sum(f['uploaded'] for f in staged)
            remote_name=sent_path.name if photo else matches[0].get('file')
            if not isinstance(remote_name,str) or not remote_name:raise CLIError('Delivered archive has no filename; review the saved message.')
            info['remote_name']=remote_name
            row['messages'].append({'message_id':matches[0]['id'],'filename':remote_name,'kind':info['kind'],'caption':info['caption']});save(manager,row)
        if conversation:
            first=min(m['message_id'] for m in row['messages'])
            conversation.baseline={k:v for k,v in conversation.baseline.items() if k<first}
            confirmation=conversation.finish()
            record_publication(manager,row,confirmation)
        row['finished_at']=time.time();update('complete','Release published and confirmed by the bot.' if conversation else 'Release uploaded and verified.')
        if not conversation and not row.get('parent_upload_id'):
            from app.storage_conversion import after_upload
            after_upload(manager,plan,row)
            if row.get('storage_warning'):row['message']+=' Storage preparation needs attention; the verified upload is retained.'
            save(manager,row)
    except Exception as error:
        if 'Eve rejected the release:' in str(error):row['bot_rejected']=True
        row['speed_mbps']=0
        if 'current' in row and row['files'][row['current']]['state']!='complete':row['files'][row['current']]['state']='failed'
        row['finished_at']=time.time();update('failed',str(error)+' Re-upload is available.');raise
    finally:
        client.close()
        # Only private upload snapshots; release files on the destination are untouched.
        for path in work.glob('*'):
            if path.is_file() and re.search(r'\.(?:jpg|7z)(?:\.\d+)?$',path.name,re.I):path.unlink()
        if (work/'send').is_dir():shutil.rmtree(work/'send')


def forward_existing(manager,row,source,conversation,client,work,export,update):
    """Reuse verified Telegram messages; never stage or upload local bytes."""
    from app.mmf_release_prepare import rows,save as save_plan
    plan=next(p for p in rows(manager) if p['id']==row['preparation_id'])
    row['source_upload_id']=source['id'];row['transfer_mode']='forward'
    row['representation']=source.get('representation','upload')
    row['files']=[{**f,'uploaded':0,'state':'queued'} for f in source['files']]
    row['total']=sum(f['size'] for f in row['files']);row['bytes']=0;row['speed_mbps']=0
    save(manager,row)
    conversation.begin()
    for index,(info,message) in enumerate(zip(row['files'],source['messages'])):
        conversation.checkpoint()
        before={m['id'] for m in export(f'before-forward-{index}')}
        row['current']=index;info['state']='forwarding'
        # Persist a stable request ID before sending, including on uncertain delivery.
        info['random_id']=uuid.uuid4().int & ((1<<63)-1) or 1
        update('uploading',f'Forwarding {index+1}/{len(row["files"])} from your release channel: {info["name"]}')
        client._run(['stl','release-forward','--from',source['destination'],'--to',row['destination'],
                     '--message',message['message_id'],'--random-id',info['random_id'],
                     '--output',work/f'forward-{index}.json'],work,lambda:False,timeout=120)
        matches=[]
        replies=export(f'after-forward-{index}')
        for m in replies:
            if m['id'] not in before:conversation.check_rejection(m)
        for m in replies:
            raw=m['raw'];media=raw.get('Media') or {}
            # The CLI serializes absent TL headers as an object of zero values.
            # Only populated fields indicate retained forwarding attribution.
            attribution=raw.get('FwdFrom') or {}
            if m['id'] in before or not raw.get('Out') or any(attribution.values()):continue
            # Legacy queued receipts kept the monthly title before packaging
            # assigned an Addendum title. The prepared plan supplied the caption.
            if raw.get('Message')!=message.get('caption',plan['title']):continue
            if message['kind']=='collage' and media.get('Photo'):matches.append(m)
            elif message['kind']=='archive' and m.get('file')==message['filename'] and (media.get('Document') or {}).get('Size')==info['size']:matches.append(m)
        if len(matches)!=1:raise CLIError('Could not verify the forwarded message. Check the bot before retrying. No local files were uploaded.')
        info.update(uploaded=info['size'],state='complete');row['bytes']=sum(f['uploaded'] for f in row['files'])
        row['messages'].append({**message,'message_id':matches[0]['id']});save(manager,row)
    first=min(m['message_id'] for m in row['messages'])
    conversation.baseline={k:v for k,v in conversation.baseline.items() if k<first}
    confirmation=conversation.finish()
    record_publication(manager,row,confirmation)


def record_publication(manager,row,confirmation):
    from app.mmf_release_prepare import rows,save as save_plan,cleanup_published_sources
    plan=next(p for p in rows(manager) if p['id']==row['preparation_id'])
    plan['publication']={'confirmed_at':time.time(),'method':'bot_confirmation','upload_id':row['id'],
                         'message_id':confirmation['id'],'keys':list(plan['keys'])}
    save_plan(manager,plan)
    row['state']='complete';save(manager,row)
    from app.storage_conversion import after_upload
    after_upload(manager,plan,row)
    plan=next(p for p in rows(manager) if p['id']==row['preparation_id'])
    cleanup_published_sources(manager,plan)
    if plan.get('source_cleanup',{}).get('state')=='warning':row['cleanup_warning']=plan['source_cleanup']['message']


if __name__=='__main__':
    from app.subscription_store import SubscriptionStore
    from app.mmf_manager import MMFManager
    if len(sys.argv)>4 and sys.argv[4]=='gumroad':
        from app.gumroad_manager import GumroadManager
        manager=GumroadManager(SubscriptionStore(Path(sys.argv[1])))
    else:manager=MMFManager(SubscriptionStore(Path(sys.argv[1])))
    try:drain(manager,int(sys.argv[3]))
    finally:os.close(int(sys.argv[3]))
