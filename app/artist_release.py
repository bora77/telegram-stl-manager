"""On-demand, source-scoped latest Telegram release previews."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import threading
import time
import uuid
from PIL import Image,ImageOps
from app.source_scope import load_source
from app.telegram_cli import TelegramCLI,parse_export
from app.telegram_preview_images import PreviewImages
from app.release_images import is_archive
from app.release_rules import release_month


def latest_release(data,topic,source):
    files=[f for f in parse_export(data,topic,scope=source) if not f['unsafe_filename'] and is_archive(f['filename'])]
    if not files:return None
    messages={m['id']:m for m in data['messages']}
    # Render-only ZIPs belong to the pictures, not the release selection.
    files=[f for f in files if not any(w in f['filename'].casefold() for w in ('renders.zip','images.zip','previews.zip'))]
    if not files:return None
    item=max(files,key=lambda f:f['source_message_id']);raw=messages[item['source_message_id']]['raw']
    month=release_month(item['filename']) or release_month(raw.get('Message',''))
    return {'filename':item['filename'],'message_url':item['message_url'],'message_id':item['source_message_id'],
            'month':month,'posted_at':raw.get('Date'),
            'archive_ids':[f['source_message_id'] for f in files if month and release_month(f['filename'])==month] or [item['source_message_id']]}


class ArtistRelease:
    def __init__(self,store):
        self.store=store;self.root=store.root
        self.directory=self.root/'data/artist-releases';self.directory.mkdir(parents=True,exist_ok=True)
        self.previews=PreviewImages(store)

    def target(self,topic):
        source=load_source(self.root)
        creators=json.loads((self.root/'data/creators.json').read_text())['creators']
        row=next((c for c in creators if c.get('topic_url')==topic and c.get('within_approved_group')),None)
        if not row or source.topic_id(topic) is None:raise ValueError('Choose an artist from the configured Table of Contents.')
        key=hashlib.sha256((str(source.chat_id)+'|'+topic).encode()).hexdigest()
        return source,row,self.directory/(key+'.json')

    def status(self,topic):
        _,_,path=self.target(topic)
        try:result=json.loads(path.read_text())
        except FileNotFoundError:result={'state':'empty','images':[]}
        if result.get('state')=='loading' and time.time()-result.get('started_at',0)>420:
            result.update(state='error',error='The previous lookup was interrupted. Refresh to try again.')
        result['stale']=time.time()-result.get('checked_at',0)>3600
        return result

    def start(self,payload):
        topic=payload.get('topic');source,creator,path=self.target(topic);old=self.status(topic)
        if old.get('state')=='loading' or (not old['stale'] and not payload.get('refresh')):return old
        lock=(self.previews.directory/'worker.lock').open('a')
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close();return {**old,'busy':True,'error':'Another Telegram image lookup is running. Try Refresh shortly.'}
        try:
            current={**old,'state':'loading','started_at':time.time(),'error':None}
            self.store.atomic_write(path,current)
            threading.Thread(target=self.load,args=(topic,source,creator,path,current,lock),daemon=True,name='artist-release').start()
        except Exception:lock.close();raise
        return current

    def load(self,topic,source,creator,path,result,lock):
        client=None
        try:
            work=self.previews.path(uuid.uuid4().hex);work.mkdir(parents=True,exist_ok=True)
            export=work/'messages.json';client=TelegramCLI(root=self.root)
            client._run(['stl','files','--topic',source.topic_id(topic),'--after-id',0,'--output',export],work,lambda:False,timeout=180)
            self.target(topic)
            data=json.loads(export.read_text());latest=latest_release(data,topic,source)
            images=[]
            if latest and latest['month']:
                owner=self
                class ReleasePreviews(PreviewImages):
                    def target(self,*args):
                        current,_,_=owner.target(topic)
                        if current.chat_id!=source.chat_id:raise ValueError('Telegram source changed.')
                preview=ReleasePreviews(self.store,client_factory=TelegramCLI)
                job={'id':work.name,'plan_id':'artist-info','release':latest['month'],'month':latest['month'],
                     'topic':topic,'topic_id':source.topic_id(topic),'source_chat_id':source.chat_id,
                     'archive_ids':latest['archive_ids'],'artist':creator['name'],'images':[],'warnings':[],
                     'state':'searching','done':0,'total':0}
                preview.write(job)
                preview.search(job,os.fdopen(os.dup(lock.fileno()),'a'),linked_only=True,export_file=export)
                if job['state']=='failed':raise ValueError(job['message'])
                for item in job['images']:
                    from app.activity_control import require_enabled
                    require_enabled(self.root)
                    picture=work/(item['id']+item['extension'])
                    with Image.open(picture) as original:
                        original.thumbnail((480,360));thumb=ImageOps.exif_transpose(original).convert('RGB')
                        thumb.save(work/(item['id']+'.thumb.jpg'),format='JPEG',quality=82)
                    from urllib.parse import urlencode
                    query=urlencode({'topic':topic,'image':item['id']})
                    images.append({'id':item['id'],'name':item['name'],'width':item['width'],'height':item['height'],
                                   'thumbnail_url':'/api/artist-release/image?'+query,
                                   'url':item['url']})
            self.target(topic)
            result.update(state='ready',checked_at=time.time(),release=latest,images=images,preview_job=work.name,error=None)
        except Exception as error:result.update(state='error',error=str(error))
        finally:
            if client:client.close()
            try:self.store.atomic_write(path,result)
            finally:lock.close()

    def image(self,topic,image_id):
        saved=self.status(topic)
        if not any(i['id']==image_id for i in saved.get('images',[])):raise ValueError('Refresh the artist preview to load this image.')
        path=self.previews.path(saved['preview_job'])/(image_id+'.thumb.jpg')
        if path.is_symlink() or not 0<path.stat().st_size<=2*1024**2:raise ValueError('Invalid thumbnail.')
        return path.read_bytes(),'image/jpeg'
