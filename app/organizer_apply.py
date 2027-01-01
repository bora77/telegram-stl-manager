"""Manually applied folder plans, with durable per-release recovery."""
import fcntl
import json
import os
from pathlib import Path, PurePosixPath
from app.processing_verification import remote_checks,image_delivery_batch
import re
import shutil
import stat
from subprocess import Popen
import sys
import time
import uuid
from datetime import datetime, timezone

from app.file_delivery import deliver, digest, mount_identity, release_lock, rename_no_replace
from app.release_images import extract_images, flat_image_name, is_image_attachment, volume_key, image_warnings
from app.subscription_store import SubscriptionStore
from app.telegram_cli import safe_filename
from app.transfer_metrics import TransferMeter

ROOT = Path(__file__).resolve().parent.parent
RUNNING = ('starting', 'running')
RETRYABLE = ('failed', 'stopped', 'interrupted')


def has_skipped_releases(job):
    return bool(job and job.get('state') == 'completed' and (job.get('releases_review', 0) or job.get('collage_failed',0)))


def identity(info):
    return {'size': info.st_size, 'mtime_ns': info.st_mtime_ns,
            'device': info.st_dev, 'inode': info.st_ino}


def normalize_image_results(job):
    """Reclassify old name-repair notices without changing extraction receipts."""
    for group in job.get('groups',[]):
        if 'image_warnings' not in group:continue
        group['image_warnings']=image_warnings(group['image_warnings'])
        if group.get('image_status')=='complete_with_warnings' and not group['image_warnings']:
            group['image_status']='complete'
    from app.no_release import release_is_empty,MESSAGE
    ignored=set()
    for folder,result in job.get('collage_results',{}).items():
        groups=[g for g in job.get('groups',[]) if (g.get('release_directory') or g['month'])==folder]
        if result.get('state')=='no_images' and groups and all(g['state']=='completed' for g in groups) and release_is_empty(job,folder):
            result.update(state='not_applicable',message=MESSAGE);ignored.add(folder)
            job.setdefault('collage_coverage',{})[folder]={'state':'not_applicable','count':0}
    if ignored:
        job['collage_warnings']=[w for w in job.get('collage_warnings',[]) if not any(w.startswith(folder+': ') for folder in ignored)]
        count=sum(r.get('state')=='no_images' for r in job['collage_results'].values())
        job.setdefault('collage_summary',{})['no_images']=count
        job['message']=re.sub(r'\d+ without images',str(count)+' without images',job.get('message',''))
    if job.get('state')=='completed':
        count=sum(len(group.get('image_warnings',[])) for group in job.get('groups',[]))
        suffix=' image warning(s); recoverable images were kept and original archives remain intact.'
        job['message']=re.sub(r' \d+'+re.escape(suffix)+r'$', ' '+str(count)+suffix if count else '',job.get('message',''))


def application_status(store):
    path = store.root / 'data/organizer-apply.json'
    if not path.exists():return None
    job = json.loads(path.read_text())
    normalize_image_results(job)
    from app.organizer_repair import candidates
    plan_path=store.root/'data/organizer-plan.json'
    plan=json.loads(plan_path.read_text()) if plan_path.exists() else {}
    if job.get('plan_id') and plan.get('id')==job['plan_id']:set_part_requirements(job['groups'],plan)
    if job['state'] in RUNNING and time.time() - job.get('heartbeat', 0) > 30:
        with (store.root / 'data/organizer-worker.lock').open('a') as lock:
            try:fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:pass
            else:job.update(state='interrupted', message='Organization interrupted. Resume to finish this saved plan.')
    # Publish only the per-file outcome needed by the live table. The recovery
    # identities and extraction manifests remain in the private journal.
    result = {k: v for k, v in job.items() if k not in ('groups', 'mount','collage_results')}
    folders={}
    for group in job.get('groups',[]):folders.setdefault(group.get('release_directory') or group['month'],[]).append(group)
    result.update(folder_total=len(folders),folder_done=sum(all(g['state']=='completed' for g in groups) for groups in folders.values()),
                  folder_review=sum(all(g['state'] in ('completed','needs_review') for g in groups) and any(g['state']=='needs_review' for g in groups) for groups in folders.values()))
    repair_folders={g['key']:g.get('release_directory') or g['month'] for g in job.get('groups',[])}
    result['repair_files']=[{'filename':r['item']['filename'],'bytes_total':r['item']['bytes_total'],
                             'release_folder':repair_folders[r['group']],
                             'local_bytes':r['original']['identity']['size'] if r['original'] else None} for r in candidates(job,plan)]
    result['warnings']=[group['key']+' · '+warning for group in job.get('groups',[]) for warning in group.get('image_warnings',[])]
    result['warnings'] += [group['key']+' · '+group['error'] for group in job.get('groups',[]) if group.get('error')]
    result['warnings'] += job.get('collage_warnings',[])
    result['warnings'] += [group['key']+' · '+r['name']+': '+r['reason'] for group in job.get('groups',[]) for r in group.get('storage',{}).get('receipt',{}).get('conversion',{}).get('skipped',[])]
    stored=[g['storage'] for g in job.get('groups',[]) if g.get('storage',{}).get('state')=='complete']
    def count(conversion,key):
        value=conversion.get(key,[])
        if isinstance(value,list):return len(value)
        saved=conversion.get(key+'_count')
        return saved if type(saved) is int and saved>=0 else 0
    result['storage_summary']={'converted':sum(count(s['receipt'].get('conversion',{}),'converted') for s in stored),
                               'kept':sum(count(s['receipt'].get('conversion',{}),'skipped') for s in stored),
                               'conversion_count_unknown':any(s['receipt'].get('conversion',{}).get('converted') is True and type(s['receipt']['conversion'].get('converted_count')) is not int for s in stored),
                               'before':sum(i['size'] for s in stored for i in s['inputs']),
                               'after':sum(o['size'] for s in stored for o in s['receipt']['outputs'])}
    result['files'] = []
    for group in job.get('groups', []):
        current = group['key'] == job.get('current_release')
        for record in group['records']:
            if is_image_attachment(record):continue
            recorded = group['state'] == 'completed' or bool(record.get('recorded'))
            state = 'completed' if recorded else 'moved' if record.get('moved') else 'pending'
            if group['state']=='needs_review' and not recorded:state='needs_review'
            elif current and not recorded:
                if job['state'] in RUNNING:
                    state = job.get('phase', 'preparing')
                elif job['state'] in RETRYABLE:
                    state = 'paused'
            result['files'].append({'source': record['source'], 'destination': record.get('storage_destination',record['destination']),
                                    'moved': bool(record.get('moved')), 'recorded': recorded, 'state': state,
                                    'image_status':group.get('image_status'), 'image_count':len(group.get('images') or []),
                                    'image_group':group['key'], 'image_group_parts':len(group['records']),
                                    'images_extracted_at':group.get('images_extracted_at'),
                                    'storage_mode':job.get('storage_mode','off'),'storage_state':group.get('storage',{}).get('state'),
                                    'error': group.get('error', '')})
    if job.get('plan_id') and plan.get('id')!=job['plan_id']:
        # An older saved job may be resumed after a newer preview was made.
        # Its progress must describe that job's files, not the newer preview.
        fields=('source','destination','filename','size','month','action','telegram_status',
                'telegram_name','telegram_bytes','telegram_size','would_record','already_recorded',
                'reason','image_status','image_count','images_extracted_at')
        result['display_plan']={k:job[k] for k in ('base','creator','creator_folder','topic_url') if k in job}
        result['display_plan'].update(id=job['plan_id'],state='completed',display_only=True,warnings=[],
            message='Files in the saved organization job.',
            files=[{k:record[k] for k in fields if k in record} for group in job.get('groups',[]) for record in group['records'] if not is_image_attachment(record)])
    return result


class PinnedFolder:
    """No-overwrite moves through handles pinned to the selected NAS folder."""
    def __init__(self, base, folder):
        self.base = Path(base)
        self.mount = mount_identity(self.base)
        if not safe_filename(folder):raise ValueError('Invalid artist folder.')
        basefd = os.open(self.base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:self.fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=basefd)
        finally:os.close(basefd)
        self.path = self.base / folder
        if os.fstat(self.fd).st_dev != self.mount[-1]:
            self.close();raise ValueError('Artist folder is on a different filesystem.')

    def close(self):os.close(self.fd)

    def parent(self, relative, create=False):
        parts = PurePosixPath(relative).parts
        if not parts or PurePosixPath(relative).is_absolute() or any(not safe_filename(p) for p in parts):
            raise ValueError('Unsafe path in folder plan.')
        fd = os.dup(self.fd)
        try:
            for part in parts[:-1]:
                if create:
                    try:os.mkdir(part, dir_fd=fd)
                    except FileExistsError:pass
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd);fd = child
                if os.fstat(fd).st_dev != self.mount[-1]:raise ValueError('Folder filesystem changed.')
            return fd, parts[-1]
        except BaseException:
            os.close(fd);raise

    def info(self, relative):
        try:fd, name = self.parent(relative)
        except FileNotFoundError:return None
        try:
            try:info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:return None
            if not stat.S_ISREG(info.st_mode):raise ValueError('A planned file was replaced by a link or directory.')
            return identity(info)
        finally:os.close(fd)

    def locate(self, record):
        source = self.info(record['source'])
        if source is not None:
            if source != record['identity']:raise ValueError('File changed since preview: ' + record['source'])
            if record['source'] != record['destination']:
                target=self.info(record['destination'])
                if record.get('action') == 'duplicate' and target is None:
                    raise ValueError('Organized copy is missing; duplicate cleanup skipped.')
                if target is not None and target != record.get('destination_identity'):
                    # A concurrent downloader may have delivered this exact
                    # archive since Preview. Reuse it only after byte validation.
                    if target['size']!=source['size'] or digest(self.path/record['source'])!=digest(self.path/record['destination']):
                        raise FileExistsError('A different file now exists: ' + record['destination'])
                    if self.info(record['source'])!=source or self.info(record['destination'])!=target:
                        raise ValueError('Files changed while checking the existing destination.')
                    record['destination_identity']=target
            return record['source']
        if record.get('move_started') and self.info(record['destination']) == self.destination_identity(record):
            return record['destination']
        raise ValueError('Planned source is missing: ' + record['source'])

    @staticmethod
    def destination_identity(record):
        return record.get('destination_identity',record['identity'])

    def move(self, record):
        if mount_identity(self.base) != self.mount:raise ValueError('Destination mount changed.')
        source = self.locate(record)
        if source == record['destination']:return
        sourcefd, name = self.parent(source)
        try:
            targetfd, target = self.parent(record['destination'], create=True)
            try:
                if identity(os.stat(name, dir_fd=sourcefd, follow_symlinks=False)) != record['identity']:
                    raise ValueError('Source changed before move: ' + source)
                if record.get('destination_identity'):
                    if self.info(record['destination'])!=record['destination_identity']:
                        raise ValueError('Verified destination changed before removing the duplicate source.')
                    os.unlink(name,dir_fd=sourcefd)
                else:
                    rename_no_replace(sourcefd,name,targetfd,target)
                os.fsync(targetfd);os.fsync(sourcefd)
            finally:os.close(targetfd)
        finally:os.close(sourcefd)
        if self.info(record['destination']) != self.destination_identity(record):
            raise ValueError('Moved file metadata changed; review required.')


def ready_groups(plan,create_collages=False):
    from app.organizer_versions import choices
    versions=choices(plan)
    attachments = {a['source_message_id']: a for a in plan.get('attachments', []) if 'source_message_id' in a}
    groups = {}
    duplicate_targets={r['destination'] for r in plan.get('files',[])
                       if r.get('action')=='duplicate' and r.get('telegram_status')=='matched' and r.get('month')}
    for original in plan.get('files', []):
        if original.get('storage_managed'):continue
        if is_image_attachment(original):continue
        if (original.get('month') or '')+'/'+volume_key(original['filename'])[0] in versions:continue
        if original.get('action') not in ('move', 'keep', 'duplicate') or original.get('telegram_status') != 'matched' or not original.get('month'):
            continue
        if not original.get('identity'):raise ValueError('Run a fresh preview before applying this older plan.')
        record = json.loads(json.dumps(original))
        ids = record.get('source_message_ids', [])
        if not ids or not safe_filename(record['filename']):raise ValueError('A file needs a fresh exact Telegram comparison.')
        release_dir=record.get('release_directory') or record['month']
        from app.release_rules import release_month
        if not safe_filename(release_dir) or release_month(release_dir)!=record['month']:raise ValueError('Invalid release directory in plan.')
        if record['destination'] != release_dir + '/' + record['filename']:
            raise ValueError('Invalid monthly destination in plan.')
        for message in ids:
            item = attachments.get(message, {})
            if item.get('filename') != record['filename'] or item.get('bytes_total') != record['size']:
                raise ValueError('Plan differs from its exact Telegram file metadata.')
        if record['action']=='duplicate' and record['source']!=record['filename']:
            raise ValueError('Only loose files may be removed as duplicates.')
        if record['action']=='keep' and record['destination'] in duplicate_targets:continue
        key = record['month'] + '/' + volume_key(record['filename'])[0]
        groups.setdefault(key, {'key': key, 'month': record['month'], 'release_directory':release_dir, 'records': [], 'state': 'pending'})['records'].append(record)
    for group in groups.values():
        indexes = [volume_key(record['filename'])[1] for record in group['records']]
        if len(set(indexes)) != len(indexes):raise ValueError('Plan contains competing archive parts; review required.')
    groups.update(versions)
    from app.organizer_storage import stored_groups
    groups.update(stored_groups(plan,include_complete=create_collages or any(plan.get('collage_name_plan',{}).values())))
    result = [groups[key] for key in sorted(groups)]
    set_part_requirements(result, plan)
    return result


def set_part_requirements(groups, plan):
    """Retain the preview's complete volume metadata, including rejected parts."""
    families={};local_sizes={}
    for item in plan.get('attachments',[]):families.setdefault(volume_key(item['filename'])[0],[]).append(item)
    for file in plan.get('files',[]):local_sizes.setdefault(file['filename'],set()).add(file['size'])
    for group in groups:
        if group.get('storage_only'):continue
        key=group['key'].split('/',1)[1]
        related=group['version']['items'] if group.get('version') else families.get(key,[])
        if not any(volume_key(a['filename'])[1] for a in related):continue
        names=sorted({a['filename'] for a in related})
        group['part_requirements']=[{'filename':name,
            'sizes':sorted({a['bytes_total'] for a in related if a['filename']==name}),
            'local_sizes':sorted(local_sizes.get(name,()))} for name in names]


def check_parts(group, *, standalone=False):
    if standalone and len(group['records'])==1:return
    names={r['filename'] for r in group['records']}
    for part in group.get('part_requirements',[]):
        if part['filename'] in names:continue
        local=', '.join(f'{n:,}' for n in part['local_sizes']) or 'missing'
        expected=', '.join(f'{n:,}' for n in part['sizes'])
        raise ValueError(f"Incomplete archive set: {part['filename']} is not a matched part (local: {local}; Telegram: {expected} bytes). Fix the part and run a new preview.")
    indexes={volume_key(name)[1] for name in names}
    if max(indexes)==0:return
    # Old RAR/ZIP sets need their unnumbered .rar/.zip plus .r00/.z01.
    old_style=any(re.search(r'\.[rz]\d{2,}$',name,re.I) for name in names)
    start=0 if old_style else 1
    zip_gap=1 if any(re.search(r'\.z\d{2,}$',name,re.I) for name in names) else 0
    if start not in indexes or len(indexes)!=max(indexes)-start+1-zip_gap or (zip_gap and 1 in indexes):
        raise ValueError('Incomplete archive set: first or intermediate part is missing from the matched files. Fix the parts and run a new preview.')


def regroup_saved_volumes(job):
    """Repair legacy per-part grouping in memory, before an explicit Resume.

    Preserve committed file outcomes and stable work-directory indexes even
    when a completed first part joins a pending part in another directory.
    """
    buckets = {}
    changed = False
    for index, group in enumerate(job['groups']):
        if not group.get('release_directory'):
            directories={str(PurePosixPath(r['destination']).parent) for r in group['records']}
            if len(directories)!=1:raise ValueError('Saved archive parts have inconsistent destination folders. Run a fresh preview.')
            group['release_directory']=directories.pop();changed=True
        keys = {group['key']} if group.get('storage_only') or group.get('storage',{}).get('committed') or (group.get('repairs') and not group['records']) else {record['month'] + '/' + volume_key(record['filename'])[0] for record in group['records']}
        if len(keys) != 1:raise ValueError('Saved release has inconsistent archive parts; review required.')
        key = keys.pop()
        buckets.setdefault(key, []).append((index, group))
        changed = changed or key != group['key']
    if not changed:return False
    groups = []
    for key, sources in buckets.items():
        if len(sources) == 1:
            index, group = sources[0]
            group.setdefault('work_index', index)
            group['key'] = key
        else:
            records = []
            for _, previous in sources:
                for record in previous['records']:
                    record['recorded'] = previous['state'] == 'completed' or bool(record.get('recorded'))
                    records.append(record)
            records.sort(key=lambda record: volume_key(record['filename'])[1])
            indexes = [volume_key(record['filename'])[1] for record in records]
            if len(set(indexes)) != len(indexes):
                raise ValueError('Saved plan contains competing archive parts; review required.')
            index, pending = next(((i, g) for i, g in sources if g['state'] != 'completed'), sources[0])
            group = {'key': key, 'month': records[0]['month'], 'records': records,
                     'state': 'completed' if all(r['recorded'] for r in records) else 'pending',
                     'release_directory':pending['release_directory'],'work_index': pending.get('work_index', index)}
        groups.append(group)
    job['groups'] = groups
    job['releases_total'] = len(groups)
    job['releases_done'] = sum(g['state'] == 'completed' for g in groups)
    job['files_done'] = sum(g['state'] == 'completed' or bool(r.get('recorded')) for g in groups for r in g['records'])
    job.update(current_release=None, phase='preparing', progress_done=0, progress_total=None)
    return True


def revalidate_reconnected_mount(job):
    """Refresh transient CIFS IDs only at an explicit resume boundary."""
    current=list(mount_identity(job['base']))
    if current==job['mount']:return False
    if current[:3]!=job['mount'][:3] or current[2]!='cifs':
        raise ValueError('Destination is a different filesystem or share. Restore the original destination before resuming.')
    pinned=PinnedFolder(job['base'],job['creator_folder'])
    changes=[]
    def check(record, field, relative, missing_ok=False):
        expected=record.get(field)
        if not expected:return
        actual=pinned.info(relative)
        if actual is None and missing_ok:return
        if actual is None or any(actual[k]!=expected[k] for k in ('size','mtime_ns')):
            raise ValueError('File changed or disappeared since preview: '+relative+'. Run a fresh preview.')
        changes.append((record,field,actual))
    try:
        for group in job['groups']:
            if group['state']=='completed':continue
            if group.get('storage',{}).get('committed'):
                for output in group['storage']['receipt']['outputs']:
                    path=Path(output['destination']);relative=str(path.relative_to(pinned.path));actual=pinned.info(relative)
                    if not actual or actual['size']!=output['size'] or digest(path)!=output['sha256']:raise ValueError('Stored archive changed during reconnect; originals retained.')
                continue
            if group.get('version'):
                raise ValueError('The share reconnected during archive version replacement. Run a fresh preview before retrying.')
            for record in group['records']:
                source=record['source']
                if record.get('move_started') and pinned.info(source) is None:
                    source=record['destination']
                check(record,'identity',source)
                check(record,'destination_identity',record['destination'])
            for repair in group.get('repairs',[]):
                original=repair.get('original')
                if original and not repair.get('installed'):
                    check(original,'identity',original['source'],repair.get('removal_started',False))
        if list(pinned.mount)!=current or list(mount_identity(job['base']))!=current:
            raise ValueError('Destination changed again during recovery; retry when the connection is stable.')
        # Commit only after every pending file and repair original passed.
        for record,field,actual in changes:record[field]=actual
        job['mount']=current
        job['mount_revalidated_at']=datetime.now(timezone.utc).isoformat()
        return True
    finally:pinned.close()


def start_application(store, payload, resume=False, repair=False):
    from app.folder_organizer import Organizer, ACTIVE
    if 'create_collages' in payload and type(payload['create_collages']) is not bool:raise ValueError('Choose whether to create missing collages.')
    with (store.root / 'data/operation.lock').open('a') as operation:
        fcntl.flock(operation, fcntl.LOCK_EX)
        organizer = Organizer(store)
        plan = organizer.status()
        if plan['state'] in ACTIVE:
            raise FileExistsError('Wait for the current folder operation to finish.')
        path = store.root / 'data/organizer-apply.json'
        previous = application_status(store)
        if resume:
            if not previous or previous['id'] != payload.get('job_id') or (previous['state'] not in RETRYABLE and not has_skipped_releases(previous)):
                raise ValueError('No interrupted organization is available to resume.')
            job = json.loads(path.read_text())
            if job.get('release_folder'):
                folder=job['release_folder']
                if not safe_filename(folder) or any((g.get('release_directory') or g['month'])!=folder for g in job['groups']):raise ValueError('Saved folder scope is invalid.')
                plan={**plan,'files':[f for f in plan.get('files',[]) if (f.get('release_directory') or f.get('month'))==folder]}
                if 'version_groups' in plan:plan['version_groups']={k:g for k,g in plan['version_groups'].items() if (g.get('release_directory') or g['month'])==folder}
            from app.organizer_versions import upgrade
            if upgrade(job,plan):
                backup=store.root/'data/organizer-jobs'/(job['id']+'.before-version-selection.json')
                if not backup.exists():store.atomic_write(backup,json.loads(path.read_text()))
            if job.get('release_folder') and any((g.get('release_directory') or g['month'])!=job['release_folder'] for g in job['groups']):raise ValueError('Folder scope changed during recovery.')
            if regroup_saved_volumes(job):
                backup = store.root / 'data/organizer-jobs' / (job['id'] + '.before-volume-grouping.json')
                if not backup.exists():store.atomic_write(backup, json.loads(path.read_text()))
            if job['plan_id']==plan.get('id'):set_part_requirements(job['groups'],plan)
            if repair:
                from app.organizer_repair import prepare
                prepare(job,plan,store.history.source)
            revalidate_reconnected_mount(job)
            for group in job['groups']:
                if group['state']=='needs_review':group['state']='pending'
                group.pop('error',None)
            job.update(files_review=0,releases_review=0)
            if 'create_collages' in payload:job['create_collages']=payload['create_collages']
        else:
            if previous and previous['state'] in RETRYABLE and previous.get('plan_id')==payload.get('plan_id'):
                raise FileExistsError('Resume this saved organization, or run a fresh preview to start again.')
            if plan.get('id') != payload.get('plan_id') or plan['state'] != 'completed' or plan.get('backend') != 'cli':
                raise ValueError('Run a fresh preview and apply that completed plan.')
            if type(payload.get('extract_images')) is not bool:raise ValueError('Choose whether to extract images.')
            if store.config()['download_directory'] != plan['base']:raise ValueError('Download folder changed. Preview again.')
            if plan.get('storage_mode','off')!=store.config().get('release_draco_mode','off'):raise ValueError('Target mesh format changed. Run a fresh preview before applying.')
            if plan.get('storage_config',{}).get('storage_naming_template','')!=store.config().get('storage_naming_template',''):raise ValueError('Archive naming changed. Run a fresh preview before applying.')
            catalog = json.loads((store.root / 'data/creators.json').read_text())['creators']
            if not any(c['topic_url'] == plan['topic_url'] and c['within_approved_group'] for c in catalog):
                raise ValueError('Artist is outside the approved Table of Contents.')
            folder=payload.get('release_folder')
            if 'release_folder' in payload and (not isinstance(folder,str) or not safe_filename(folder)):
                raise ValueError('Choose a release folder from this preview.')
            results=plan.get('folder_results',{})
            if folder is not None and folder in results and not ('replacement_source' in payload and results[folder].get('state')=='complete'):
                raise ValueError('This folder was already applied or needs a retry. Resume its saved job or run a fresh preview.')
            if folder is None and any(r.get('state')!='complete' for r in results.values()):
                raise ValueError('A folder has unfinished work. Resume it or run a fresh preview before applying all folders.')
            done_folders={name for name,result in results.items() if result.get('state')=='complete'}
            belongs=lambda item:(item.get('release_directory') or item.get('month'))
            scoped={**plan,'files':[f for f in plan['files'] if (belongs(f)==folder if folder is not None else belongs(f) not in done_folders)]}
            if not scoped['files']:raise ValueError('No remaining files in the selected release folder.')
            if 'version_groups' in plan:
                scoped['version_groups']={key:g for key,g in plan['version_groups'].items() if (belongs(g)==folder if folder is not None else belongs(g) not in done_folders)}
            scoped['collage_name_plan']={name:rows for name,rows in plan.get('collage_name_plan',{}).items() if (name==folder if folder is not None else name not in done_folders)}
            replacement=None
            if 'replacement_source' in payload:
                from app.organizer_repair import replacement_options
                options=[r for r in replacement_options(scoped) if r['file']['source']==payload['replacement_source']]
                if len(options)!=1:raise ValueError('No unambiguous standalone replacement is available. Preview again.')
                replacement=options[0];file=replacement['file'];item=replacement['item']
                if folder!=file['release_directory']:raise ValueError('Choose the replacement archive’s release folder.')
                key=file['month']+'/'+volume_key(file['filename'])[0]
                groups=[{'key':key,'month':file['month'],'release_directory':file['release_directory'],
                         'records':[],'state':'pending','repairs':[{'group':key,'item':item,
                         'original':{'source':file['source'],'identity':file['identity']}}]}]
            else:groups = ready_groups(scoped,create_collages=payload.get('create_collages',False))
            if folder is not None and any(belongs(g)!=folder for g in groups):raise ValueError('Folder scope differs from the preview.')
            if not groups:raise ValueError('No matched files with monthly destinations are ready to apply.')
            pinned = PinnedFolder(plan['base'], plan['creator_folder'])
            try:mounted = list(pinned.mount)
            finally:pinned.close()
            if previous:
                store.atomic_write(store.root / 'data/organizer-jobs' / (previous['id'] + '.json'), json.loads(path.read_text()))
            job = {k: plan[k] for k in ('base', 'creator', 'creator_folder', 'topic_url')}
            job.update(id=uuid.uuid4().hex, plan_id=plan['id'], groups=groups, mount=mounted,
                       extract_images=payload['extract_images'], started_at=datetime.now(timezone.utc).isoformat(),
                       releases_total=len(groups), releases_done=0, releases_review=0, files_total=sum(len(g['records']) for g in groups), files_done=0, files_review=0,
                       moves_total=sum(r['action'] in ('move','duplicate') for g in groups for r in g['records']), moves_done=0,
                       skipped_files=len(plan['files'])-sum(len(g['records']) for g in groups))
            job['storage_mode']=plan.get('storage_mode','off');job['storage_config']=plan.get('storage_config',{})
            job['create_collages']=payload.get('create_collages',False)
            job['release_folder']=folder
            if replacement:job['standalone_replacement']=True
        if not job.get('create_collages'):job.update(collage_failed=0,collage_warnings=[])
        job.update(state='starting', message='Preparing the saved organization plan.', heartbeat=time.time())
        store.atomic_write(path, job)
        (store.root / 'data/organizer-stop').unlink(missing_ok=True)
        with (store.root / 'data/organizer.log').open('ab') as log:
            Popen([sys.executable, '-m','app.organizer_apply', job['id']], cwd=store.root,
                             stdout=log, stderr=log, start_new_session=True)
        return organizer.status()


class ApplyWorker:
    def __init__(self, store, job_id):
        self.store = store
        self.path = store.root / 'data/organizer-apply.json'
        self.job = json.loads(self.path.read_text())
        if self.job['id'] != job_id:raise ValueError('Organization job was replaced.')
        normalize_image_results(self.job)
        self.work = store.root / 'data/organizer-work' / job_id
        self.last_update = 0
        self.prefetch=None
        self.processing_host=None
        config=store.config()
        if config.get('processing_device','local')!='local':
            from app.processing import Processing
            self.processing_host=Processing(store.root).worker(config['processing_device'])['name']

    def stopped(self):
        from app.activity_control import enabled
        return (self.store.root / 'data/organizer-stop').exists() or not enabled(self.store.root)

    def check(self):
        if self.stopped():raise InterruptedError('Organization stopped. Resume to finish the saved plan.')
        if list(mount_identity(self.job['base'])) != self.job['mount']:raise ValueError('Destination mount changed; originals retained.')

    def save(self, **values):
        self.job.update(heartbeat=time.time(), **values)
        self.store.atomic_write(self.path, self.job)
        # Persist the directory entry too: the journal must survive a restart.
        fd=os.open(self.path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)

    def progress(self, phase, message, done=None, total=None, unit='bytes', **extra):
        if self.stopped():raise InterruptedError('Organization stopped. Resume to continue.')
        now=time.monotonic()
        extra.setdefault('processing_host',None)
        if phase==self.job.get('phase') and extra['processing_host']==self.job.get('processing_host') and now-self.last_update<.8:return
        self.last_update=now
        self.save(state='running',phase=phase,message=message,progress_done=done,progress_total=total,progress_unit=unit,**extra)

    def image_begin(self,release,stages,reuse=False):
        old=self.job.get('image_work',{})
        if reuse and old.get('release')==release and not old.get('complete'):return
        self.job['image_work']={'release':release,'stages':stages,'value':0,'known':False,'complete':False}

    def verification_progress(self,phase,message,done,total):
        self.progress(self.job.get('phase','verifying'),message,done,total,'bytes',processing_host=None if phase.startswith('local_') else self.processing_host)

    def image_advance(self,stage,done=None,total=None):
        state=self.job.get('image_work',{});stages=state.get('stages',[])
        if stage not in stages:return
        index=stages.index(stage);fraction=min(1,max(0,(done or 0)/total)) if total and total>0 else 0
        state.update(stage=stage,value=max(state.get('value',0),(index+fraction)/len(stages)),known=bool(index or total))
        state['complete']=state['value']>=1

    def images(self, group, pinned, work, *, locations=None):
        if not self.job['extract_images']:return None
        destination=pinned.path/group.get('release_directory',group['month'])/'release_images'
        origins=group.get('storage_origins') if group.get('storage_only') else None
        saved=self.store.history.image_extraction(self.job['topic_url'],origins or group['records'],destination)
        if not saved and origins:saved=self.store.history.image_extraction(self.job['topic_url'],group['records'],destination)
        if saved:
            self.image_begin(group.get('release_directory',group['month']),['analyze','render'])
            group.update(images=saved['images'],image_warnings=saved['warnings'],image_status=saved['state'],
                         images_extracted_at=saved['completed_at'],images_reused=True)
            self.save(message='Images already extracted; using saved status.')
            return saved['images']
        images_work=work/'images'
        self.image_begin(group.get('release_directory',group['month']),(['input_check'] if self.processing_host else [])+['prepare','extract','save']+(['analyze','render'] if self.job.get('create_collages') else []))
        if group.get('images') is None:
            prefetched=self.prefetch.take(group,pinned,images_work) if self.prefetch else None
            if not prefetched and images_work.exists():shutil.rmtree(images_work)
            if locations is None:locations=[(r,pinned.path/pinned.locate(r)) for r in group['records']]
            locations.sort(key=lambda pair:volume_key(pair[0]['filename'])[1])
            first=locations[0][1]
            if volume_key(first.name)[1]>1:
                from app.release_images import standalone_rar
                if not (len(locations)==1 and first.suffix.lower()=='.rar' and standalone_rar(first,work,self.stopped)):
                    raise ValueError('First archive part is missing; release left in place.')
            if len({p.parent for _,p in locations})>1:
                # Only sets split between directories need local input copies.
                inputs=work/'inputs'
                if inputs.exists():shutil.rmtree(inputs)
                inputs.mkdir(parents=True)
                total=sum(r['size'] for r,_ in locations);done=0;meter=TransferMeter()
                if shutil.disk_usage(inputs).free<total+1024**3:raise ValueError('Not enough local space to stage split archive parts.')
                for record,source in locations:
                    with source.open('rb') as incoming,(inputs/source.name).open('xb') as out:
                        while block:=incoming.read(4*1024*1024):
                            out.write(block);done+=len(block);sample=meter.sample(done)
                            self.progress('preparing','Preparing archive parts from different folders',done,total,speed_bps=sample['download_speed_bps'])
                    if pinned.info(str(source.relative_to(pinned.path)))!=record['identity']:raise ValueError('Archive part changed while staging.')
                first=inputs/first.name
            started=time.monotonic()
            def progress(stage,count,total,done,expected):
                self.image_advance('prepare' if stage in ('listing','checking_parts') else 'extract',done,expected)
                label={'listing':'Reading archive contents','checking_parts':'Checking archive parts','extracting':'Extracting images','recovering':'Recovering readable images','complete':'Images extracted'}[stage]
                self.progress('extracting',label+' · '+first.name,done,expected,'percent' if stage=='checking_parts' else 'bytes',
                              images_done=count,images_total=total,elapsed_seconds=time.monotonic()-started)
            group['image_warnings']=[]
            from app.processing_tasks import context
            if prefetched:extracted=prefetched['files'];group['image_warnings']=prefetched['warnings']
            else:extracted=extract_images(first,images_work,progress,self.stopped,warnings=group['image_warnings'],processing=context(self.store,inputs=[p for _,p in locations],base=self.job['base'],status=lambda phase,message,done,total:self.progress('extracting',message,done,total,'bytes',processing_host=None if phase=='remote_preparing' else self.processing_host)))
            self.image_advance('extract',1,1)
            manifest=[]
            for image in extracted:
                relative=str(image.relative_to(images_work/'output'))
                image_key=first.name+' version '+group['version']['id'] if group.get('version') else first.name
                manifest.append({'path':flat_image_name(image_key,relative),'source_path':relative,'size':image.stat().st_size,'sha256':digest(image)})
            group['images']=manifest
            self.save()
        images=group['images']
        image_total=sum(i['size'] for i in images);delivered=0;meter=TransferMeter()
        from app.processing_verification import current
        if current() and images:current().files([images_work/'output'/entry['source_path'] for entry in images],[entry['sha256'] for entry in images])
        with image_delivery_batch():
            for entry in images:
                self.check()
                source=images_work/'output'/entry['source_path']
                if not source.is_file() or source.stat().st_size!=entry['size'] or digest(source)!=entry['sha256']:
                    raise ValueError('Saved local image changed; organization needs review.')
                def progress(done,total):
                    self.image_advance('save',delivered+done,image_total)
                    sample=meter.sample(delivered+done)
                    self.progress('images','Moving release images to the destination',delivered+done,image_total,speed_bps=sample['download_speed_bps'])
                def phase(value):
                    self.progress('images','Verifying release images at the destination' if value=='verifying' else 'Moving release images to the destination',delivered,image_total)
                target,size,checksum=deliver(source,self.job['base'],self.job['creator_folder'],group['month'],entry['path'],progress,phase,subdirectories=('release_images',),release_directory=group.get('release_directory'))
                if size!=entry['size'] or checksum!=entry['sha256']:raise ValueError('Delivered image differs from its saved manifest.')
                delivered+=entry['size']
        self.image_advance('save',1,1)
        saved=self.store.history.record_image_extraction(self.job['topic_url'],group['records'],images,destination,
                                                        warnings=group.get('image_warnings',[]),check=self.check)
        group.update(images=saved['images'],image_status=saved['state'],images_extracted_at=saved['completed_at'])
        self.save()
        return saved['images']

    @remote_checks
    def execute(self):
        pinned=None
        try:
            self.check()
            pinned=PinnedFolder(self.job['base'],self.job['creator_folder'])
            from app.organizer_collages import coverage
            coverage(self.job);self.save()
            self.work.mkdir(parents=True,exist_ok=True,mode=0o700)
            from app.organizer_prefetch import ImagePrefetch
            self.prefetch=ImagePrefetch(self)
            self.job.update(files_review=0,releases_review=0)
            for index,group in enumerate(self.job['groups']):
                if group['state']=='completed':continue
                self.check()
                group['state']='pending'
                def waiting():self.progress('waiting','Waiting for download of '+self.job['creator']+' · '+group['month'],current_release=group['key'])
                try:
                    with release_lock(self.store.root,self.job['base'],self.job['creator_folder'],group.get('release_directory',group['month']),self.stopped,waiting):
                        self.save(state='running',phase='preparing',message='Organizing '+group['key'],current_release=group['key'],current_release_label=group.get('release_directory',group['month']),progress_done=0,progress_total=None)
                        work=self.work/str(group.get('work_index',index));work.mkdir(exist_ok=True)
                        if group.get('storage',{}).get('committed'):
                            images=group.get('images')
                        elif group.get('storage_only'):
                            if group.get('storage_error'):raise ValueError(group['storage_error'])
                            for record in group['records']:pinned.locate(record)
                            images=self.images(group,pinned,work)
                            if images is not None:
                                saved=self.store.history.record_image_extraction(self.job['topic_url'],group['storage_origins'],images,pinned.path/group.get('release_directory',group['month'])/'release_images',warnings=group.get('image_warnings',[]),check=self.check)
                                images=saved['images'];group['images']=images
                        elif group.get('version'):
                            from app.organizer_versions import apply
                            images=apply(self,group,pinned,work)
                        else:
                            for record in group['records']:
                                if record['action']=='duplicate':
                                    self.progress('checking_duplicates','Comparing duplicate archive · '+record['filename'],None,None)
                                pinned.locate(record)
                            if group.get('repairs'):
                                from app.organizer_repair import run
                                run(self,group,pinned)
                            from app.release_images import standalone_rar
                            record=group['records'][0]
                            independent=(len(group['records'])==1 and record['filename'].lower().endswith('.rar')
                                         and volume_key(record['filename'])[1]>0
                                         and standalone_rar(pinned.path/pinned.locate(record),work,self.stopped))
                            check_parts(group,standalone=independent)
                            group.pop('error',None)
                            images=self.images(group,pinned,work)
                            for record in group['records']:
                                self.check()
                                self.progress('moving','Moving archives into '+group['month'],self.job['moves_done'],self.job['moves_total'],'files')
                                pinned.locate(record)
                                record['move_started']=True;self.save()
                                pinned.move(record)
                                if not record.get('moved'):
                                    record['moved']=True
                                    if record['action'] in ('move','duplicate'):self.job['moves_done']+=1
                                self.save()
                        self.check()
                        if not group.get('storage',{}).get('committed'):
                            for record in group['records']:
                                if pinned.info(record['destination'])!=pinned.destination_identity(record):raise ValueError('Organized file changed before history recording.')
                            self.progress('recording','Recording completed files in download history',self.job['files_done'],self.job['files_total'],'files')
                            if not group.get('storage_only'):self.store.history.import_organized(self.job,group['records'],images,pinned.path/group.get('release_directory',group['month'])/'release_images',image_warnings=group.get('image_warnings',[]))
                        from app.organizer_storage import apply as store_group
                        from app.io_retry import retry
                        retry(lambda:store_group(self,group,pinned,work,images),self.check,
                            lambda attempt,delay,error:self.progress('storage_retry',f'Storage I/O error · retry {attempt}/3 in {delay}s · '+group['key'],None,None))
                        group['state']='completed'
                        self.job['releases_done']+=1
                        self.job['files_done']+=sum(not record.get('recorded') for record in group['records'])
                        for record in group['records']:record['recorded']=True
                        self.save()
                        if group.get('repairs'):
                            from app.organizer_repair import cleanup
                            cleanup(self,group)
                        if group.get('version'):
                            from app.organizer_versions import cleanup
                            cleanup(self,group)
                        shutil.rmtree(work,ignore_errors=True)
                except Exception as error:
                    # Stop and mount loss affect the whole operation. A release
                    # failure keeps its journal and does not block later releases.
                    if group.get('version'):
                        from app.organizer_versions import failed
                        failed(self,group,error)
                    self.check()
                    group.update(state='needs_review',error=str(error))
                    self.job['releases_review']+=1
                    self.job['files_review']+=sum(not r.get('recorded') for r in group['records'])
                    self.save()
                from app.organizer_collages import generate_ready
                if self.prefetch:self.prefetch.advance(group)
                generate_ready(self)
            from app.organizer_collages import generate_ready
            generate_ready(self)
            if self.prefetch:self.prefetch.close()
            warning_count=sum(len(g.get('image_warnings',[])) for g in self.job['groups'])
            message='Organization complete. Successfully organized files are recorded as downloaded.'
            if self.job['releases_review']:
                message+=f" {self.job['releases_review']} release(s) need review ({self.job['files_review']} files). Fix the reported issues, then retry skipped releases or run a new preview."
            if warning_count:message+=' '+str(warning_count)+' image warning(s); recoverable images were kept'+(' and original archives remain intact.' if self.job.get('storage_mode','off')=='off' else '. Verified storage conversion was applied where possible.')
            if self.job.get('create_collages'):
                summary=self.job.get('collage_summary',{});message+=f" Collages: {summary.get('created',0)} created, {summary.get('existing',0)} existing kept, {summary.get('no_images',0)} without images, {summary.get('draft',0)} manual drafts kept, {summary.get('failed',0)} need retry."
            if self.job.get('release_folder'):
                from app.folder_organizer import Organizer
                plan_path=Organizer(self.store).path
                plan=json.loads(plan_path.read_text())
                if plan.get('id')==self.job['plan_id']:
                    status=application_status(self.store)
                    if self.job.get('standalone_replacement'):
                        plan.get('folder_results',{}).pop(self.job['release_folder'],None)
                    else:
                        plan.setdefault('folder_results',{})[self.job['release_folder']]={'job_id':self.job['id'],
                            'state':'review' if self.job['releases_review'] or self.job.get('collage_failed') else 'complete',
                            'files':status['files'],'collage_coverage':self.job.get('collage_coverage',{})}
                    self.store.atomic_write(plan_path,plan)
            self.save(state='completed',phase='completed',message=message,finished_at=datetime.now(timezone.utc).isoformat(),progress_done=self.job['files_done'],progress_total=self.job['files_total'],progress_unit='files')
            if not self.job['releases_review'] and self.work.exists():shutil.rmtree(self.work,ignore_errors=True)
        except Exception as error:
            if self.prefetch:self.prefetch.close()
            self.save(state='stopped' if self.stopped() else 'failed',message=str(error))
        finally:
            if self.prefetch:self.prefetch.close()
            if pinned:pinned.close()


if __name__=='__main__':
    os.umask(0o077)
    with (ROOT/'data/organizer-worker.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        ApplyWorker(SubscriptionStore(ROOT),sys.argv[1]).execute()
