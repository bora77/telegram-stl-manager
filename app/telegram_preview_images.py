"""Explicit, scoped Telegram preview discovery and user-selected image imports."""
import fcntl
import hashlib
import json
from pathlib import Path
import re
import threading
import time
import uuid
import zipfile
from app.telegram_cli import TelegramCLI,parse_export
from app.source_scope import load_source
from app.release_rules import release_month
from app.file_delivery import deliver,release_lock,mount_identity,digest
from app.processing_verification import scope,remote_checks,inspect_image_data

PICTURES={'.jpg','.jpeg','.png','.webp'}
LIMIT=32*1024**2

def candidates(data,topic,month,scope,selected_ids=()):
    parse_export(data,topic,scope=scope) # Validates every message, including photos.
    messages=sorted(data['messages'],key=lambda m:m['id']);anchors=[]
    for m in messages:
        if not (m['raw'].get('Media') or {}).get('Document'):continue
        name=m.get('file','')
        if not re.search(r'\.(?:zip|rar|7z)(?:\.\d+)?$',name,re.I):continue
        date=month if m['id'] in selected_ids else release_month(name)
        if date:anchors.append((m,date))
    album_dates={}
    for m in messages:
        raw=m['raw'];album=raw.get('GroupedID')
        date=next((date for anchor,date in anchors if anchor['id']==m['id']),None) or release_month(re.sub(r'[#@]',' ',raw.get('Message','')))
        if album and date:album_dates.setdefault(album,set()).add(date)
    result=[]
    for m in messages:
        raw=m['raw'];media=raw.get('Media') or {};photo=media.get('Photo');doc=media.get('Document');name=m.get('file','')
        render=bool(doc and Path(name).suffix.lower()=='.zip' and re.search(r'render|preview|picture|image',name,re.I))
        if not photo and not (doc and (Path(name).suffix.lower() in PICTURES or render)):continue
        size=doc.get('Size',0) if doc else 0
        if photo:
            sizes=photo.get('Sizes') or []
            if not sizes:continue
            size=sizes[-1].get('Size') or (sizes[-1].get('Sizes') or [0])[-1]
        if type(size) is not int or not 0<size<=LIMIT:continue
        explicit=release_month(name) if doc else None
        explicit=explicit or release_month(re.sub(r'[#@]',' ',raw.get('Message','')))
        if explicit and explicit!=month:continue
        album=raw.get('GroupedID');dates=album_dates.get(album,set())
        if dates and dates!={month}:continue
        reply=(raw.get('ReplyTo') or {}).get('ReplyToMsgID')
        if explicit==month:evidence='Month in filename or caption';confidence='linked'
        elif dates=={month}:evidence='Same album as the dated release archive';confidence='linked'
        elif any(a['id']==reply and date==month for a,date in anchors):evidence='Reply to this release archive';confidence='linked'
        else:
            nearby=[(a,date) for a,date in anchors if a['id']>m['id'] and raw.get('FromID') and a['raw'].get('FromID')==raw['FromID'] and 0<=a['raw'].get('Date',0)-raw.get('Date',0)<=2]
            if not nearby or min(nearby,key=lambda pair:pair[0]['id'])[1]!=month:continue
            evidence='Nearby post from the same sender; confirm this is the correct release';confidence='suggested'
        result.append({'message_id':m['id'],'media_id':(photo or doc)['ID'],'size':size,'name':name if doc else 'Telegram preview.jpg','render_zip':render,'evidence':evidence,'confidence':confidence})
    return result

class PreviewImages:
    def __init__(self,store,client_factory=TelegramCLI):
        self.store=store;self.root=store.root;self.directory=self.root/'data/telegram-preview-images';self.directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.client_factory=client_factory

    def target(self,plan_id,release):
        plan=json.loads((self.root/'data/organizer-plan.json').read_text());base=Path(self.store.config()['download_directory']).resolve()
        if plan.get('id')!=plan_id or Path(plan['base']).resolve()!=base:raise ValueError('The organizer preview or storage folder changed. Reopen this action.')
        files=[f for f in plan.get('files',[]) if (f.get('release_directory') or ((f.get('destination') or '').split('/')[0] if '/' in (f.get('destination') or '') else f.get('month')))==release]
        months={f.get('month') for f in files if f.get('month')}
        if not files or len(months)!=1:raise ValueError('Choose a release with one known month from the current preview.')
        from app.no_release import release_is_empty
        if release_is_empty(plan,release):raise ValueError('This month is explicitly marked No Release; no preview images are expected.')
        folder=plan['creator_folder']
        for value in (folder,release):
            if not isinstance(value,str) or not value or value in ('.','..') or re.search(r'[/\\\x00-\x1f]',value):raise ValueError('Invalid release folder.')
        if (base/folder).is_symlink() or (base/folder/release).is_symlink():raise ValueError('Release folders cannot be symbolic links.')
        scope=load_source(self.root);topic=plan['topic_url']
        if scope.topic_id(topic) is None:raise ValueError('Artist is outside the configured Telegram source.')
        ids=set()
        for f in files:
            if f.get('source_message_id'):ids.add(f['source_message_id'])
            ids.update(f.get('source_message_ids',[]))
            for origin in f.get('storage_origins',[]):ids.update(origin.get('source_message_ids',[]))
        return {'plan_id':plan_id,'base':str(base),'folder':folder,'release':release,'month':months.pop(),'topic':topic,'topic_id':scope.topic_id(topic),'source_chat_id':scope.chat_id,'archive_ids':sorted(ids),'artist':plan['creator']}

    def path(self,id):
        if not isinstance(id,str) or not re.fullmatch('[a-f0-9]{32}',id):raise ValueError('Invalid preview request.')
        path=self.directory/id
        if self.directory.is_symlink() or path.is_symlink():raise ValueError('Invalid preview storage path.')
        return path

    def read(self,id):return json.loads((self.path(id)/'state.json').read_text())
    def write(self,job):self.store.atomic_write(self.path(job['id'])/'state.json',job)
    def status(self,id):
        job=self.read(id)
        if job['source_chat_id']!=load_source(self.root).chat_id:raise ValueError('Telegram source changed. Search again.')
        return {k:job.get(k) for k in ('id','state','message','artist','release','done','total','images','warnings','saved')}

    def start(self,payload):
        lock=(self.directory/'worker.lock').open('a')
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:lock.close();raise ValueError('Another Telegram preview search is running. Please wait.')
        try:
            target=self.target(payload.get('plan_id'),payload.get('release'))
            job={**target,'id':uuid.uuid4().hex,'state':'searching','message':'Reading this creator’s Telegram preview posts…','images':[],'warnings':[],'done':0,'total':0}
            self.write(job)
            threading.Thread(target=self.search,args=(job,lock),daemon=True).start()
        except Exception:lock.close();raise
        return self.status(job['id'])

    def search(self,job,lock,linked_only=False,export_file=None):
        client=None
        from app.activity_control import cancellation
        cancelled=cancellation(self.root,getattr(self,'cancelled',lambda:False))
        try:
            work=self.path(job['id']);client=self.client_factory(root=self.root)
            if getattr(client,'use_service',True) is False:raise ValueError('Update or rebuild the custom Telegram CLI to enable preview downloads.')
            if export_file is None:
                client._run(['stl','files','--topic',job['topic_id'],'--after-id',0,'--output',work/'messages.json'],work,cancelled,timeout=180)
            self.target(job['plan_id'],job['release'])
            data=json.loads(Path(export_file or work/'messages.json').read_text());found=candidates(data,job['topic'],job['month'],client.source,job['archive_ids'])
            if linked_only:found=[item for item in found if item['confidence']=='linked']
            if len(found)>24:job['warnings'].append('Showing the first 24 matching messages. Refine the release before retrieving more.');found=found[:24]
            job['total']=len(found);budget=128*1024**2;deadline=time.monotonic()+180
            for candidate in found:
                if cancelled():raise InterruptedError('Telegram image lookup stopped.')
                self.target(job['plan_id'],job['release'])
                if time.monotonic()>=deadline:job['warnings'].append('Preview search time limit reached. Available images are shown below.');break
                if candidate['size']>budget:job['warnings'].append('Preview download size limit reached.');break
                budget-=candidate['size'];mid=candidate['message_id'];path=work/(str(mid)+'.media');receipt=work/(str(mid)+'.json')
                job.update(message='Loading preview '+str(job['done']+1)+' / '+str(len(found))+'…');self.write(job)
                try:
                    client._run(['stl','preview-media','--topic',job['topic_id'],'--message',mid,'--media-id',candidate['media_id'],'--output',path,'--receipt',receipt],work,lambda:cancelled() or time.monotonic()>=deadline,timeout=min(120,max(1,deadline-time.monotonic())))
                    proof=json.loads(receipt.read_text())
                    def progress(phase,message,done,total):job.update(message=message);self.write(job)
                    with scope(self.store,progress=progress,stopped=lambda:time.monotonic()>=deadline):
                        if proof['message_id']!=mid or proof['media_id']!=candidate['media_id'] or proof['size']!=path.stat().st_size or digest(path)!=proof['sha256']:raise ValueError('Preview changed during download.')
                        self.decode(job,candidate,path)
                except Exception as error:
                    if 'unknown Telegram operation' in str(error):raise ValueError('Update or rebuild the custom Telegram CLI to enable preview downloads.') from error
                    job['warnings'].append(candidate['name']+': '+str(error))
                job['done']+=1;self.write(job)
            job['images'].sort(key=lambda i:(i['confidence']!='linked',-i['width']*i['height'],i['message_id']))
            failed=bool(found and not job['images'] and job['warnings'])
            job.update(state='failed' if failed else 'ready',message='Preview messages were found, but their images could not be loaded. See the errors below and retry.' if failed else 'Select the images to save. Nothing has been added to the release yet.' if job['images'] else 'No usable preview images found for this release.');self.write(job)
        except Exception as error:job.update(state='failed',message=str(error));self.write(job)
        finally:
            if client:client.close()
            lock.close()

    def decode(self,job,candidate,path):
        work=self.path(job['id'])
        def image(data,name):
            from app.activity_control import require_enabled
            require_enabled(self.root)
            if len(job['images'])>=64 or sum(i['size'] for i in job['images'])+len(data)>128*1024**2:raise ValueError('Preview image limit reached.')
            details=inspect_image_data(data,work)
            if details.get('reason'):raise ValueError(details['reason'])
            width,height=details['width'],details['height'];ext={'JPEG':'.jpg','PNG':'.png','WEBP':'.webp'}[details['format']]
            sha=details.get('sha256') or hashlib.sha256(data).hexdigest();id=hashlib.sha256((str(candidate['message_id'])+name+sha).encode()).hexdigest()[:32]
            if any(i['sha256']==sha for i in job['images']):return
            output=work/(id+ext);output.write_bytes(data)
            job['images'].append({'id':id,'name':Path(name).name,'width':width,'height':height,'size':len(data),'sha256':sha,'extension':ext,'message_id':candidate['message_id'],'evidence':candidate['evidence'],'confidence':candidate['confidence'],'url':'/api/telegram-preview/image?job='+job['id']+'&image='+id})
        if not candidate['render_zip']:image(path.read_bytes(),candidate['name']);return
        with zipfile.ZipFile(path) as archive:
            entries=[i for i in archive.infolist() if not i.is_dir() and Path(i.filename).suffix.lower() in PICTURES]
            if len(entries)>64 or sum(i.file_size for i in entries)>128*1024**2 or any(i.file_size>LIMIT for i in entries):raise ValueError('Render ZIP exceeds preview limits.')
            for entry in entries:image(archive.read(entry),entry.filename)

    def image(self,id,image_id):
        if not isinstance(image_id,str) or not re.fullmatch('[a-f0-9]{32}',image_id):raise ValueError('Invalid preview image.')
        job=self.read(id);self.status(id)
        image=next((i for i in job['images'] if i['id']==image_id),None)
        if not image:raise ValueError('Unknown preview image.')
        path=self.path(id)/(image['id']+image['extension'])
        if path.is_symlink() or path.stat().st_size!=image['size']:raise ValueError('Preview image changed.')
        return path.read_bytes(),{'.jpg':'image/jpeg','.png':'image/png','.webp':'image/webp'}[image['extension']]

    @remote_checks
    def save(self,payload):
        job=self.read(payload.get('job'));ids=payload.get('images')
        if job['state']!='ready' or not isinstance(ids,list) or not ids or len(ids)>64 or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):raise ValueError('Select one or more ready preview images.')
        target=self.target(job['plan_id'],job['release'])
        if any(target[k]!=job[k] for k in ('base','folder','release','topic','source_chat_id')):raise ValueError('Release destination changed; search again.')
        by_id={i['id']:i for i in job['images']}
        if any(id not in by_id for id in ids):raise ValueError('Choose images from this search only.')
        lock=(self.directory/'worker.lock').open('a')
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with release_lock(self.root,job['base'],job['folder'],job['release'],blocking=False):
                mount_identity(job['base']);saved=[]
                for id in ids:
                    item=by_id[id];path=self.path(job['id'])/(id+item['extension'])
                    if path.is_symlink() or digest(path)!=item['sha256']:raise ValueError('Selected preview changed; search again.')
                    stem=re.sub(r'[^\w .-]','_',Path(item['name']).stem).encode()[:100].decode(errors='ignore').strip(' .') or 'preview'
                    name='Telegram - '+str(item['message_id'])+' - '+stem+' - '+item['sha256'][:10]+item['extension']
                    destination,size,sha=deliver(path,job['base'],job['folder'],job['month'],name,subdirectories=('release_images',),release_directory=job['release'])
                    saved.append({'path':str(destination),'message_id':item['message_id'],'sha256':sha,'size':size})
                job['saved']=saved;self.write(job)
            return {'saved':len(saved),'message':'Images saved. Existing collages and manual drafts were kept.','folder':job['folder'],'release':job['release']}
        except BlockingIOError:raise ValueError('This release or preview search is busy. Wait before saving images.')
        finally:lock.close()
