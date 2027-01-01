"""Read-only completed-download catalogue with on-demand saved collage images."""
import hashlib
import json
import os
import re
from pathlib import Path
import sqlite3
import stat
import threading
import time
import math
import io
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from PIL import Image,ImageOps
from datetime import datetime,timezone
from app.collage_sets import read as read_set
from app.file_delivery import mount_identity,DeliveryError
from app.no_release import placeholder


def rows(path,sql):
    if not path.is_file():return []
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=3) as db:
        db.row_factory=sqlite3.Row
        return [dict(row) for row in db.execute(sql)]


def completion_time(value):
    """Normalize provider epochs and SQLite UTC date strings before sorting."""
    if value is None or value=='':return 0
    try:
        result=float(value)
    except (ValueError,TypeError):
        try:
            date=datetime.fromisoformat(str(value).replace('Z','+00:00'))
            result=(date if date.tzinfo else date.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError,OverflowError):return 0
    return result if math.isfinite(result) and result>0 else 0


class HistoryView:
    def __init__(self,store,*,background=True):
        self.store=store;self.images={};self.lock=threading.Lock()
        self.background=background;self.galleries=OrderedDict();self.thumbnails=OrderedDict()
        self.pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix='history-gallery') if background else None

    def cached_gallery(self,group,base,refresh=False):
        from app.activity_control import enabled
        if not enabled(self.store.root):
            with self.lock:entry=self.galleries.get((str(base),group.get('directory'),group['release']),{})
            return list(entry.get('images',[])),'Activities paused',False
        if not self.background:
            try:mount_identity(base);images,message=self.gallery(group,base)
            except (OSError,ValueError,DeliveryError):return [],'Storage unavailable',False
            return images,message,False
        key=(str(base),group.get('directory'),group['release']);now=time.monotonic()
        with self.lock:
            entry=self.galleries.get(key)
            if entry is None:
                # Bound pending work even when clients page/search repeatedly.
                if sum(e['busy'] for e in self.galleries.values())>=32:return [],'Checking collages…',True
                entry={'busy':False,'at':0,'images':[],'message':'Checking collages…'};self.galleries[key]=entry
            if not entry['busy'] and (now-entry['at']>60 or refresh and now-entry['at']>1):
                entry['busy']=True
                snapshot=dict(group)
                def read():
                    images=[];message='Collages unavailable'
                    try:
                        if not enabled(self.store.root):raise ValueError('Activities paused')
                        mount_identity(base);images,message=self.gallery(snapshot,base)
                        if images:
                            first=dict(images[0])
                            try:
                                data,_=self.image(first['id'])
                                with Image.open(io.BytesIO(data)) as original:
                                    if original.width*original.height>40_000_000:raise ValueError('Image too large')
                                    original.thumbnail((240,240))
                                    thumb=ImageOps.exif_transpose(original).convert('RGB')
                                    output=io.BytesIO();thumb.save(output,format='JPEG',quality=78)
                                with self.lock:
                                    self.thumbnails[first['id']]=(str(base),output.getvalue())
                                    self.thumbnails.move_to_end(first['id'])
                                    while len(self.thumbnails)>256:self.thumbnails.popitem(last=False)
                                first['thumbnail_url']='/api/history/thumbnail?id='+first['id'];images=[first,*images[1:]]
                            except (OSError,ValueError,Image.DecompressionBombError):pass
                    except (OSError,ValueError,DeliveryError):message='Storage unavailable'
                    finally:
                        with self.lock:
                            entry.update(busy=False,at=time.monotonic(),images=images,message=message)
                            for old in list(self.galleries):
                                if len(self.galleries)<=256:break
                                if not self.galleries[old]['busy'] and old!=key:self.galleries.pop(old)
                self.pool.submit(read)
            return list(entry['images']),entry['message'],entry['busy']

    def thumbnail(self,key):
        with self.lock:cached=self.thumbnails.get(key)
        if not cached or cached[0]!=str(Path(self.store.config()['download_directory']).absolute()):
            raise ValueError('Refresh history to load this thumbnail.')
        return cached[1],'image/jpeg'

    def catalogue(self):
        base=Path(self.store.config()['download_directory']).absolute();groups={}
        def add(artist,release,folder,paths,filename,size,source,completed):
            if not artist:return
            directory=None
            if folder:
                candidate=Path(folder)
                if candidate.is_absolute() and '..' not in candidate.parts:
                    try:candidate.relative_to(base);directory=candidate
                    except ValueError:pass
            label=release or 'Undated'
            key=hashlib.sha256(json.dumps([str(directory) if directory else artist,label]).encode()).hexdigest()
            relative=directory.relative_to(base).parts if directory else ()
            artist_key=relative[0].casefold() if relative else artist.strip().casefold()
            group=groups.setdefault(key,{'id':key,'artist':artist,'artist_key':artist_key,'release':label,'directory':str(directory) if directory else None,'sources':set(),'files':{},'completed_at':0,'completed_by_source':{},'no_release':True})
            group['no_release']=group['no_release'] and placeholder(filename)
            finished=completion_time(completed)
            group['sources'].add(source);group['completed_at']=max(group['completed_at'],finished)
            group['completed_by_source'][source]=max(group['completed_by_source'].get(source,0),finished)
            for path,amount in paths or [(filename,size)]:
                name=Path(path).name
                if not name:continue
                entry=group['files'].setdefault(name,{'name':name,'bytes':max(0,int(amount or 0)),'sources':set()})
                entry['sources'].add(source)
        for r in rows(self.store.history.path,"SELECT creator,release_month,original_destination,filename,bytes_total,origin,storage_receipt,completed_at FROM downloads WHERE state='downloaded' AND origin='download'"):
            receipt=json.loads(r['storage_receipt'] or '{}');outputs=receipt.get('outputs',[])
            paths=[(o.get('destination') or o.get('path',''),o.get('size')) for o in outputs]
            path=Path(paths[0][0] if paths else r['original_destination'] or '')
            add(r['creator'],r['release_month'],str(path.parent),paths,r['filename'],r['bytes_total'],'Telegram',r['completed_at'])
        for provider in ('mmf','gumroad'):
            records=[json.loads(r['data']) for r in rows(self.store.root/'data'/provider/'manager.sqlite3','SELECT data FROM completed')]
            latest={}
            for r in sorted(records,key=lambda r:completion_time(r.get('completed_at'))):
                latest[(r.get('creator_id'),r.get('object_id'),r.get('archive_id',r.get('key')))]=r
            for r in latest.values():
                folder=r.get('folder');release=r.get('release_folder')
                directory=base/folder/release if folder and release else None
                outputs=(r.get('repack') or {}).get('outputs',[])
                cleanup=r.get('source_cleanup') or {}
                if cleanup.get('state')=='complete':outputs=cleanup.get('release_outputs') or outputs
                paths=[(o.get('path') or o.get('destination',''),o.get('size')) for o in outputs]
                label=r.get('release_month') or r.get('release') or release
                add(r.get('creator',''),label,str(directory) if directory else None,paths,r.get('filename',''),r.get('size'),provider.upper(),r.get('completed_at'))
        result=[]
        for group in groups.values():
            group['sources']=sorted(group['sources']);group['files']=[{**f,'sources':sorted(f['sources'])} for f in group['files'].values()]
            group['files'].sort(key=lambda f:f['name'].casefold());group['bytes']=sum(f['bytes'] for f in group['files']);result.append(group)
        result.sort(key=lambda g:g['release'],reverse=True)
        result.sort(key=lambda g:g['artist'].casefold())
        return result

    def safe_file(self,path,base):
        path=Path(path);base=Path(base)
        if '..' in path.parts or not path.is_relative_to(base):raise ValueError('Image is outside the configured storage folder.')
        current=path
        while current!=base:
            if current.is_symlink():raise ValueError('Image path contains a symbolic link.')
            current=current.parent
        return path

    def gallery(self,group,base):
        directory=group.get('directory')
        if not directory:return [],'No saved release folder'
        directory=self.safe_file(Path(directory),base)
        if not directory.is_dir() and re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])',group['release']):
            from app.release_rules import existing_release_directory
            directory=self.safe_file(directory.parent/existing_release_directory(directory.parent,group['release']),base)
        if not directory.is_dir():return [],'Release folder unavailable'
        manifest=read_set(directory)
        if manifest:
            candidates=[directory/f['filename'] for f in manifest['files']]
        else:
            # Legacy auto-collages live beside archives, never under release_images.
            candidates=[]
            for p in directory.iterdir():
                if p.suffix.lower() not in ('.jpg','.jpeg','.png','.webp'):continue
                # User-created collages are allowed to have arbitrary names.
                candidates.append(p)
            if directory.parent==base and group['release']!='Undated':
                candidates=[p for p in candidates if group['release'] in p.name]
        images=[]
        for path in sorted(candidates):
            self.safe_file(path,base)
            if not path.is_file() or not 0<path.stat().st_size<=32*1024**2:continue
            key=hashlib.sha256(str(path.relative_to(base)).encode()).hexdigest()
            with self.lock:self.images[key]=(str(base),str(path))
            images.append({'id':key,'name':path.stem,'url':'/api/history/image?id='+key})
        return images,'' if images else 'No release this month' if group.get('no_release') else 'No saved collage'

    def view(self,query):
        page=max(0,int(query.get('page',['0'])[0]));search=query.get('q',[''])[0].strip().casefold();month=query.get('month',[''])[0];source=query.get('source',[''])[0]
        all_groups=self.catalogue()
        source_groups=[g for g in all_groups if not source or source in g['sources']]
        for group in source_groups:
            relevant={source} if source else set(group['sources'])
            group['completed_at']=max((time for name,time in group['completed_by_source'].items() if name in relevant),default=0)
        source_groups.sort(key=lambda g:(-g['completed_at'],g['artist'].casefold(),g['release']))
        now=time.time();cutoff=now-30*24*60*60
        recent=[g for g in source_groups if cutoff<=g['completed_at']<=now]
        latest={}
        for group in recent:latest.setdefault(group['artist_key'],group)
        recent=list(latest.values())
        groups=[g for g in recent if (not search or search in (g['artist']+' '+g['release']).casefold()) and (not month or g['release']==month)]
        page=min(page,max(0,(len(groups)-1)//20));visible=groups[page*20:page*20+20];base=Path(self.store.config()['download_directory']).absolute()
        available=True;pending=False
        for group in visible:
            images,message,busy=self.cached_gallery(group,base,query.get('refresh')==['1'])
            pending=pending or busy
            if message=='Storage unavailable':available=False
            group['gallery_pending']=busy
            group['collages']=images;group['image_status']=message;group.pop('directory',None)
        backfill=None
        if source in ('','Telegram'):
            try:
                saved=json.loads((self.store.root/'data/collages/backfill-status.json').read_text())
                backfill={k:saved.get(k) for k in ('state','done','total','created','collages','existing','draft','no_images','failed','current','message','heartbeat')}
                if backfill['state']=='running' and time.time()-float(backfill.get('heartbeat') or 0)>120:backfill.update(state='interrupted',message='The backfill stopped reporting progress; saved work is retained.')
            except (OSError,ValueError):pass
        return {'groups':visible,'page':page,'total':len(groups),'pages':max(1,(len(groups)+19)//20),'artists':len({g['artist_key'] for g in recent}),'releases':len(recent),'storage_available':available,'gallery_pending':pending,'backfill':backfill,'window_days':30}

    def image(self,key):
        from app.activity_control import require_enabled
        require_enabled(self.store.root)
        with self.lock:record=self.images.get(key)
        if not record:raise ValueError('Refresh history to load this image.')
        base,path=record
        if str(Path(self.store.config()['download_directory']).absolute())!=base:raise ValueError('Storage folder changed. Refresh history.')
        mount_identity(base);path=self.safe_file(Path(path),Path(base))
        parts=path.relative_to(base).parts;parent=os.open(base,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            for name in parts[:-1]:
                child=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent);os.close(parent);parent=child
            fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW,dir_fd=parent)
        finally:os.close(parent)
        with os.fdopen(fd,'rb') as stream:
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=32*1024**2:raise ValueError('Invalid collage image.')
            data=stream.read(32*1024**2+1)
        mime={'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.webp':'image/webp'}.get(path.suffix.lower())
        if not mime or len(data)>32*1024**2:raise ValueError('Invalid collage image.')
        return data,mime

    def organizer_gallery(self,plan_id,release):
        plan=json.loads((self.store.root/'data/organizer-plan.json').read_text())
        if not plan_id or plan.get('id')!=plan_id:raise ValueError('Organizer preview changed; refresh the page.')
        allowed=set()
        for item in plan.get('files',[]):
            target=item.get('release_directory')
            if not target:
                destination=item.get('destination') or ''
                target=destination.split('/')[0] if '/' in destination else item.get('month')
            if target:allowed.add(target)
        if release not in allowed:raise ValueError('Choose a release from the current organizer preview.')
        base=Path(self.store.config()['download_directory']).absolute()
        if Path(plan['base']).absolute()!=base:raise ValueError('Storage setting changed; refresh the organizer.')
        mount_identity(base)
        group={'artist':plan['creator'],'release':release,'directory':str(base/plan['creator_folder']/release)}
        images,message=self.gallery(group,base)
        from app.mmf_release_prepare import has_release_images
        from app.no_release import release_is_empty
        has_images=has_release_images(self.safe_file(base/plan['creator_folder']/release/'release_images',base))
        empty=release_is_empty(plan,release)
        return {'collages':images,'message':'No release this month' if empty else message,'has_images':has_images,'no_release':empty}
