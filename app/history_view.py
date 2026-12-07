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
from datetime import datetime,timezone
from app.collage_sets import read as read_set
from app.file_delivery import mount_identity,DeliveryError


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
    def __init__(self,store):
        self.store=store;self.images={};self.lock=threading.Lock()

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
            group=groups.setdefault(key,{'id':key,'artist':artist,'artist_key':artist_key,'release':label,'directory':str(directory) if directory else None,'sources':set(),'files':{},'completed_at':0,'completed_by_source':{}})
            finished=completion_time(completed)
            group['sources'].add(source);group['completed_at']=max(group['completed_at'],finished)
            group['completed_by_source'][source]=max(group['completed_by_source'].get(source,0),finished)
            for path,amount in paths or [(filename,size)]:
                name=Path(path).name
                if not name:continue
                entry=group['files'].setdefault(name,{'name':name,'bytes':max(0,int(amount or 0)),'sources':set()})
                entry['sources'].add(source)
        for r in rows(self.store.history.path,"SELECT creator,release_month,original_destination,filename,bytes_total,origin,storage_receipt,completed_at FROM downloads WHERE state='downloaded'"):
            receipt=json.loads(r['storage_receipt'] or '{}');outputs=receipt.get('outputs',[])
            paths=[(o.get('destination') or o.get('path',''),o.get('size')) for o in outputs]
            path=Path(paths[0][0] if paths else r['original_destination'] or '')
            add(r['creator'],r['release_month'],str(path.parent),paths,r['filename'],r['bytes_total'],'Organizer' if r.get('origin')=='organizer' else 'Telegram',r['completed_at'])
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
        return images,'' if images else 'No saved collage'

    def view(self,query):
        page=max(0,int(query.get('page',['0'])[0]));search=query.get('q',[''])[0].strip().casefold();month=query.get('month',[''])[0];source=query.get('source',[''])[0]
        all_groups=self.catalogue()
        source_groups=[g for g in all_groups if not source or source in g['sources'] or (source=='Telegram' and 'Organizer' in g['sources'])]
        for group in source_groups:
            relevant={'Telegram','Organizer'} if source=='Telegram' else {source} if source else set(group['sources'])
            group['completed_at']=max((time for name,time in group['completed_by_source'].items() if name in relevant),default=0)
        source_groups.sort(key=lambda g:(-g['completed_at'],g['artist'].casefold(),g['release']))
        now=time.time();cutoff=now-30*24*60*60
        recent=[g for g in source_groups if cutoff<=g['completed_at']<=now]
        groups=[g for g in recent if (not search or search in (g['artist']+' '+g['release']).casefold()) and (not month or g['release']==month)]
        page=min(page,max(0,(len(groups)-1)//20));visible=groups[page*20:page*20+20];base=Path(self.store.config()['download_directory']).absolute()
        available=True
        try:mount_identity(base)
        except (OSError,ValueError,DeliveryError):available=False
        for group in visible:
            try:images,message=self.gallery(group,base) if available else ([], 'Storage unavailable')
            except (OSError,ValueError):images,message=[],'Collages unavailable'
            group['collages']=images;group['image_status']=message;group.pop('directory',None)
        backfill=None
        if source in ('','Telegram'):
            try:
                saved=json.loads((self.store.root/'data/collages/backfill-status.json').read_text())
                backfill={k:saved.get(k) for k in ('state','done','total','created','collages','existing','draft','no_images','failed','current','message','heartbeat')}
                if backfill['state']=='running' and time.time()-float(backfill.get('heartbeat') or 0)>120:backfill.update(state='interrupted',message='The backfill stopped reporting progress; saved work is retained.')
            except (OSError,ValueError):pass
        return {'groups':visible,'page':page,'total':len(groups),'pages':max(1,(len(groups)+19)//20),'artists':len({g['artist_key'] for g in recent}),'releases':len(recent),'storage_available':available,'backfill':backfill,'window_days':30}

    def image(self,key):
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
