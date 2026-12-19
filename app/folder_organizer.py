"""Read-only folder plans matched against exact CLI filenames and sizes."""
import fcntl
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from difflib import SequenceMatcher
from functools import lru_cache

from app.file_delivery import mount_identity
from app.file_size import display_size, matches_size
from app.release_images import is_image_attachment, volume_key, image_warnings
from app.release_rules import release_month, existing_release_directory
from app.subscription_store import SubscriptionStore
from app.telegram_cli import TelegramCLI

ROOT = Path(__file__).resolve().parent.parent
ACTIVE = ('starting', 'scanning', 'applying')


def worker_busy(store):
    """Minimal activity probe; other queues never evaluate organizer results."""
    with (store.root/'data/organizer-worker.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return True
    # Cover the brief interval between starting a subprocess and its worker lock.
    for name in ('organizer-plan.json','organizer-apply.json'):
        try:
            data=json.loads((store.root/'data'/name).read_text())
            stamp=data.get('heartbeat')
            if data.get('state')=='starting' and type(stamp) in (int,float) and time.time()-stamp<15:return True
        except (OSError,ValueError,TypeError,AttributeError):continue
    return False


def inventory(folder):
    """Inspect immediate files and dated release folders; never create anything."""
    folder = Path(folder)
    rows = []
    candidates = list(folder.iterdir())
    for child in tuple(candidates):
        if not child.is_symlink() and child.is_dir() and release_month(child.name) is not None:
            candidates.extend(child.iterdir())
    for path in sorted(candidates):
        if path.name=='.collage-set.json' or is_image_attachment({'filename':path.name}) or path.is_symlink() or not path.is_file():
            continue
        relative = str(path.relative_to(folder))
        month = release_month(path.name)
        if month is None and path.parent != folder and release_month(path.parent.name) is not None:
            month = release_month(path.parent.name)
        release_dir=month
        if month:
            existing=existing_release_directory(folder,month)
            if path.parent!=folder and release_month(path.parent.name)==month:
                release_dir=path.parent.name
            else:release_dir=existing
        target = folder / release_dir / path.name if month else None
        action = 'review' if month is None else 'keep' if path == target else 'conflict' if target.exists() else 'move'
        info=path.stat()
        if action == 'conflict' and path.parent == folder and not target.is_symlink() and target.is_file() and target.stat().st_size == info.st_size:
            action = 'duplicate'
        rows.append({'filename': path.name, 'source': relative, 'size': info.st_size,
                     'identity': {'size':info.st_size,'mtime_ns':info.st_mtime_ns,'device':info.st_dev,'inode':info.st_ino},
                     'month': month, 'release_directory':release_dir, 'destination': str(target.relative_to(folder)) if target else None,
                     'action': action, 'telegram_status': 'pending', 'would_record': False,
                     'reason': 'Apply will compare contents and remove the loose copy only if identical.' if action == 'duplicate' else 'Release month is unclear.' if not month else 'Destination already exists; review both files.' if action == 'conflict' else ''})
    targets={}
    for row in rows:
        if row['destination']:targets.setdefault(row['destination'].casefold(),[]).append(row)
    for group in targets.values():
        if len(group)>1:
            for row in group:
                if row['action']=='move':
                    row.update(action='conflict',reason='Multiple existing files would use the same destination; review required.')
    return rows


@lru_cache(maxsize=4096)
def name_key(name):
    # Tolerate spacing/punctuation and the common OCR rendering of .7z as .72.
    name=re.sub(r'\.72(?=\.|$)', '.7z', name.strip(), flags=re.I)
    return ''.join(c for c in name.casefold() if c.isalnum())


@lru_cache(maxsize=65536)
def name_score(local,displayed):
    actual=name_key(local);observed=name_key(displayed)
    if not observed:return 0
    if actual==observed:return 1
    # Telegram may clip long filenames. The size must still identify one local
    # filename, and overlapping candidate names are explicitly ambiguous.
    clipped=displayed.rstrip().endswith(('...','…','..')) or not re.search(r'\.(?:7z|72|zip|rar|jpg|jpeg|png|webp|gif|stl|\d{3})$',displayed,re.I)
    if clipped and len(observed)>=20:
        if actual.startswith(observed):return .96
        prefix=actual[:len(observed)]
        if re.findall(r'\d+',prefix)==re.findall(r'\d+',observed):
            ratio=SequenceMatcher(None,prefix,observed).ratio()
            if ratio>=.93:return .93
    if len(observed)>=20 and actual.endswith(observed):return .95
    if re.findall(r'\d+',actual)!=re.findall(r'\d+',observed):return 0
    ratio=SequenceMatcher(None,actual,observed).ratio()
    return ratio if ratio>=.9 else 0


def match_files(files, attachments, downloaded, complete=True):
    """Map displayed names and rounded sizes, without opening any messages."""
    if all('bytes_total' in item for item in attachments):
        return match_exact_files(files,attachments,downloaded,complete)
    found={i:[] for i in range(len(files))};ambiguous=set();name_seen=set();evidence={i:[] for i in range(len(files))}
    for item in attachments:
        choices=[]
        for i,file in enumerate(files):
            score=name_score(file['filename'],item['filename'])
            if not score:continue
            name_seen.add(i)
            evidence[i].append((score,item))
            if matches_size(file['size'],display_size(item.get('size_text',''))):
                choices.append((i,score))
        if not choices:continue
        best=max(score for _,score in choices)
        choices=[(i,score) for i,score in choices if score>=best-.015]
        keys={name_key(files[i]['filename']) for i,_ in choices}
        if len(keys)>1:
            ambiguous.update(i for i,_ in choices);continue
        for i,score in choices:found[i].append((score,item))
    for i,file in enumerate(files):
        for field in ('message_url','source_message_id','telegram_size','telegram_name','match_kind'):file.pop(field,None)
        file['already_recorded']=(file['filename'],file['size']) in downloaded
        file['would_record']=False
        if evidence[i]:
            _,item=max(evidence[i],key=lambda match:match[0])
            file.update(telegram_name=item['filename'],telegram_size=item.get('size_text',''))
        if found[i]:
            score,item=max(found[i],key=lambda match:match[0])
            file.update(telegram_status='matched',telegram_name=item['filename'],telegram_size=item['size_text'],
                        match_kind='Name + size' if score==1 else 'Displayed name + size')
            file['would_record']=not file['already_recorded'] and file.get('action') in ('move','keep','duplicate')
        else:
            readable=display_size(file.get('telegram_size','')) is not None
            file['telegram_status']='ambiguous' if i in ambiguous else ('size_mismatch' if readable else 'size_unreadable') if i in name_seen else 'unmatched' if complete else 'pending'


def match_exact_files(files, attachments, downloaded, complete=True):
    by_name={}
    for item in attachments:by_name.setdefault(item['filename'],[]).append(item)
    for file in files:
        for key in ('message_url','source_message_id','source_message_ids','telegram_size','telegram_bytes','telegram_name','match_kind'):
            file.pop(key,None)
        file.update(already_recorded=(file['filename'],file['size']) in downloaded,would_record=False)
        candidates=by_name.get(file['filename'],[])
        matched=[item for item in candidates if item['bytes_total']==file['size']]
        if matched:
            item=matched[-1]
            file.update(telegram_status='matched',telegram_name=item['filename'],telegram_bytes=item['bytes_total'],
                        telegram_size=f"{item['bytes_total']:,} bytes",match_kind='Exact filename + bytes',
                        source_message_ids=[m['source_message_id'] for m in matched],
                        source_message_id=item['source_message_id'],message_url=item['message_url'])
            file['would_record']=not file['already_recorded'] and file.get('action') in ('move','keep','duplicate')
        elif candidates:
            item=candidates[-1]
            file.update(telegram_status='size_mismatch',telegram_name=item['filename'],telegram_bytes=item['bytes_total'],telegram_size=f"{item['bytes_total']:,} bytes")
        else:file['telegram_status']='unmatched' if complete else 'pending'


def suggest_name_match(plan,file):
    """Suggest only an artist-prefix difference plus exact size, never auto-match."""
    from app.telegram_cli import safe_filename
    from app.release_images import is_archive, volume_key
    if (file.get('telegram_status')!='unmatched' or not file.get('identity') or not file.get('month')
            or not file.get('release_directory') or file.get('storage_protected') or file.get('storage_managed')
            or not is_archive(file['filename']) or volume_key(file['filename'])[1]):return None
    artist=str(plan.get('creator','')).strip().casefold()
    def key(name):
        value=name.casefold()
        if artist and value.startswith(artist) and value[len(artist):len(artist)+1] in (' ','-','_'):
            value=value[len(artist):].lstrip(' -_')
        return value
    items=[a for a in plan.get('attachments',[]) if safe_filename(a.get('filename'))
           and a['filename']!=file['filename'] and key(a['filename'])==key(file['filename'])
           and a.get('bytes_total')==file['size'] and a.get('topic_url')==plan.get('topic_url')
           and type(a.get('source_message_id')) is int and a['source_message_id']>0
           and a.get('message_url')==plan['topic_url']+'/'+str(a['source_message_id'])]
    if len({a['filename'] for a in items})!=1:return None
    # Do not claim one Telegram file for several local candidate copies.
    if sum(f.get('size')==file['size'] and key(f['filename'])==key(file['filename']) for f in plan.get('files',[]))!=1:return None
    item=max(items,key=lambda a:a['source_message_id'])
    return {k:item[k] for k in ('filename','bytes_total','source_message_id')}


class Organizer:
    def __init__(self, store):
        self.store = store
        self.root = store.root
        self.path = self.root / 'data/organizer-plan.json'

    def status(self):
        if not self.path.exists():
            plan={'state': 'idle', 'dry_run': True, 'files': [], 'message': 'Choose an artist and folder to preview.'}
        else:plan = json.loads(self.path.read_text())
        # Older saved previews may include loose images. Leave those files and
        # their receipts alone, and exclude them from the current organizer view.
        plan['files']=[file for file in plan.get('files',[]) if not is_image_attachment(file)]
        if plan.get('state') not in ('starting','scanning') and plan.get('backend')=='cli':
            from app.organizer_versions import project
            project(plan,self.store.history)
        # Extraction totals belong to an archive set, including all its volumes.
        # Publish the grouping for display without changing per-file receipts.
        for file in plan.get('files',[]):
            file['image_group']=(file.get('month') or '')+'/'+volume_key(file['filename'])[0]
        image_parts=Counter(file['image_group'] for file in plan.get('files',[]))
        for file in plan.get('files',[]):file['image_group_parts']=image_parts[file['image_group']]
        # Show durable extraction results even for a preview saved before this
        # feature, without reading archives or their image directories again.
        if plan.get('topic_url'):
            with self.store.history.connect() as db:
                images={(r['filename'],r['bytes_total'],r['images_destination']):dict(r) for r in db.execute(
                    '''SELECT filename,bytes_total,images_destination,image_status,image_count,images_extracted_at,image_warnings
                       FROM downloads WHERE topic_url=? AND images_extracted_at IS NOT NULL''',(plan['topic_url'],))}
            for file in plan.get('files',[]):
                if file.get('archive_version'):
                    file.update(image_status=None,image_count=None,images_extracted_at=None)
                    continue
                destination=str(Path(plan.get('base',''))/plan.get('creator_folder','')/(file.get('release_directory') or file.get('month') or '')/'release_images')
                row=images.get((file['filename'],file['size'],destination),{})
                if row.get('image_status')=='complete_with_warnings' and not image_warnings(json.loads(row['image_warnings'])):
                    row['image_status']='complete'
                file.update({k:row.get(k) for k in ('image_status','image_count','images_extracted_at')})
            for group in plan.get('version_groups',{}).values():
                destination=Path(plan.get('base',''))/plan.get('creator_folder','')/group.get('release_directory',group['month'])/'release_images'
                saved=self.store.history.image_extraction(plan['topic_url'],group['records'],destination)
                if saved:
                    for file in plan['files']:
                        if file.get('archive_version')==group['version']['id']:
                            file.update(image_status=saved['state'],image_count=len(saved['images']),images_extracted_at=saved['completed_at'])
        if plan['state'] in ACTIVE and time.time() - plan.get('heartbeat', 0) > 60:
            with (self.root / 'data/organizer-worker.lock').open('a') as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    plan.update(state='interrupted', message='Preview interrupted. Run another dry run to continue.')
        from app.organizer_storage import annotate
        annotate(plan,self.store.history)
        from app.organizer_apply import application_status, RUNNING
        job=application_status(self.store)
        if job:
            plan['application']=job
            if job['state'] in RUNNING:plan.update(state='applying',message=job['message'])
        plan['supports_folder_apply']=True
        if plan.get('state')=='completed' and plan.get('backend')=='cli':
            from app.organizer_repair import replacement_options
            replacements={r['file']['source']:r['item'] for r in replacement_options(plan)}
            for file in plan.get('files',[]):
                file['replacement_available']=file['source'] in replacements
                file['name_match_suggestion']=suggest_name_match(plan,file)
        return plan

    def confirm_name_match(self,payload):
        from app.organizer_apply import PinnedFolder
        with (self.root/'data/operation.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            plan=self.status()
            if worker_busy(self.store) or plan.get('state')!='completed' or plan.get('id')!=payload.get('plan_id'):
                raise ValueError('Run a completed preview and wait for organizing to finish.')
            if self.store.config()['download_directory']!=plan['base'] or self.store.history.source.topic_id(plan['topic_url']) is None:
                raise ValueError('Source or storage settings changed. Preview again.')
            rows=[f for f in plan['files'] if f['source']==payload.get('source')]
            if len(rows)!=1:raise ValueError('File is no longer in this preview.')
            file=rows[0];suggestion=suggest_name_match(plan,file)
            if not suggestion or suggestion['source_message_id']!=payload.get('message_id'):
                raise ValueError('Suggested match changed. Preview again.')
            destination=file['release_directory']+'/'+suggestion['filename']
            pinned=PinnedFolder(plan['base'],plan['creator_folder'])
            try:
                if pinned.info(file['source'])!=file['identity']:raise ValueError('Local file changed. Preview again.')
                if pinned.info(destination) is not None:raise ValueError('The Telegram filename already exists. Preview again.')
            finally:pinned.close()
            # Confirmation changes the plan only. The normal organizer performs
            # the guarded move and records the original Telegram identity later.
            raw=json.loads(self.path.read_text())
            target=next(f for f in raw['files'] if f['source']==file['source'])
            target.update(filename=suggestion['filename'],destination=destination,action='move',
                confirmed_name_match={'original_filename':file['filename'],'message_id':suggestion['source_message_id']})
            match_exact_files([target],plan['attachments'],set())
            target['match_kind']='User-confirmed artist prefix + exact bytes'
            raw['id']=uuid.uuid4().hex # A finished job must not disable this revised plan.
            raw.pop('version_groups',None)
            raw.get('folder_results',{}).pop(file['release_directory'],None)
            self.store.atomic_write(self.path,raw)
            return self.status()

    def dismiss_finished(self):
        """Hide old results without deleting plans, receipts, or resumable work."""
        plan=self.status();job=plan.get('application') or {}
        if plan['state'] in ACTIVE or job.get('state') in ('starting','running'):
            return
        self.store.atomic_write(self.root/'data/organizer-dismissed.json',
                                {'plan_id':plan.get('id'),'job_id':job.get('id')})

    def display_status(self):
        plan=self.status();job=plan.get('application') or {}
        # Native attachment metadata and replacement plans are only needed by
        # the worker. Do not resend megabytes of them on every browser poll.
        for key in ('attachments','version_groups','storage_config'):plan.pop(key,None)
        if plan['state'] in ACTIVE or job.get('state') in ('starting','running'):
            return plan
        try:dismissed=json.loads((self.root/'data/organizer-dismissed.json').read_text())
        except (OSError,ValueError):return plan
        if job.get('id') and job['id']==dismissed.get('job_id'):
            plan.pop('application',None)
        if plan.get('id') and plan['id']==dismissed.get('plan_id'):
            plan={'state':'idle','dry_run':True,'files':[],
                  'message':'Choose an artist and folder to preview.',
                  **({'application':plan['application']} if plan.get('application') else {})}
        return plan

    def start(self, payload):
        if payload.get('dry_run') is not True:
            raise ValueError('Only dry runs are enabled. No file or history changes can be applied.')
        catalog = json.loads((self.root / 'data/creators.json').read_text())['creators']
        creator = next((c for c in catalog if c['topic_url'] == payload.get('topic_url') and c['within_approved_group']), None)
        if not creator:
            raise ValueError('Choose an artist from the approved Table of Contents.')
        folder = payload.get('creator_folder')
        from app.processing_protocol import SPACE
        if isinstance(folder,str) and folder.casefold()==SPACE:raise ValueError('The processing workspace cannot be organized as an artist folder.')
        if not isinstance(folder, str) or folder in ('', '.', '..') or re.search(r'[\\/\x00]', folder):
            raise ValueError('Choose one artist folder under the configured download directory.')
        base = Path(self.store.config()['download_directory'])
        mount_identity(base)
        target = base / folder
        if target.is_symlink() or not target.is_dir() or target.resolve().parent != base.resolve():
            raise ValueError('Artist folder must exist inside the configured download directory.')
        with (self.root / 'data/operation.lock').open('a') as operation:
            fcntl.flock(operation, fcntl.LOCK_EX)
            if self.status()['state'] in ACTIVE:
                raise FileExistsError('Another folder operation is active. Wait for it to finish.')
            plan = {'id': uuid.uuid4().hex, 'state': 'starting', 'dry_run': True,
                    'creator': creator['name'], 'topic_url': creator['topic_url'], 'creator_folder': folder,
                    'base': str(base), 'files': inventory(target), 'attachments': [], 'warnings': [], 'comparison_mode':'filename_and_size',
                    'heartbeat': time.time(), 'started_at': datetime.now(timezone.utc).isoformat(),
                    'backend':'cli','message': 'Reading exact Telegram filenames and sizes.'}
            config=self.store.config();plan['storage_mode']=config.get('release_draco_mode','off')
            plan['storage_config']={k:v for k,v in config.items() if k in ('release_volume_mib','release_compression_level','release_compression_threads','storage_naming_template')}
            self.store.atomic_write(self.path, plan)
            (self.root / 'data/organizer-stop').unlink(missing_ok=True)
            with (self.root / 'data/organizer.log').open('ab') as log:
                subprocess.Popen([sys.executable, '-m', 'app.folder_organizer', plan['id']], cwd=self.root,
                                 stdout=log, stderr=log, start_new_session=True)
        return plan

    def stop(self):
        (self.root / 'data/organizer-stop').touch(mode=0o600)
        return {'message': 'Stop requested. The preview or saved organization progress will remain available.'}


def scan_plan(store, plan_id):
    organizer = Organizer(store)
    plan = organizer.status()
    if plan.get('id') != plan_id:
        return
    ui = None
    from app.organizer_collages import coverage
    coverage(plan)
    def save(message=None, **values):
        plan.update(heartbeat=time.time(), **values)
        if message is not None:
            plan['message'] = message
        # History is read only for this operation, including matched files.
        with store.history.connect() as db:
            downloaded = {(r['filename'],r['bytes_total']) for r in db.execute("SELECT filename,bytes_total FROM downloads WHERE state='downloaded' AND topic_url=?",(plan['topic_url'],))}
        match_files(plan['files'], plan['attachments'], downloaded,complete=plan['state'] not in ACTIVE)
        from app.organizer_storage import annotate
        annotate(plan,store.history)
        store.atomic_write(organizer.path, plan)
    try:
        ui = TelegramCLI(root=store.root,config=store.config())
        topic = plan['topic_url']
        stopped=lambda:(store.root/'data/organizer-stop').exists()
        plan.update(rows_read=0,attachments=[],backend='cli')
        def status(message):save(plan['creator']+' · '+message,state='scanning')
        def on_files(files):
            plan['attachments'].extend(files)
            save('Comparing exact filenames and sizes…',state='scanning',rows_read=len(plan['attachments']))
        plan['attachments']=ui.list_files(topic,stopped,status,on_files=on_files)
        plan.update(telegram_file_count=len(plan['attachments']),rows_read=len(plan['attachments']))
        save('Dry run complete: filenames and sizes mapped. No files moved and no download records changed.', state='completed', finished_at=datetime.now(timezone.utc).isoformat())
    except Exception as error:
        save(str(error), state='stopped' if (store.root/'data/organizer-stop').exists() else 'failed')
    finally:
        if ui:ui.close()


if __name__ == '__main__':
    with (ROOT / 'data/organizer-worker.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        scan_plan(SubscriptionStore(ROOT), sys.argv[1])
