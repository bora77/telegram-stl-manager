#!/usr/bin/env python3
"""Finite manual subscription batch using the standalone Telegram CLI."""
import fcntl
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import shutil
import tempfile
import time
from datetime import datetime,timezone
from app.subscription_store import SubscriptionStore
from app.telegram_cli import TelegramCLI, CLIError as WorkerError, STATE, CLI_STATE, safe_filename, completed_transfer_receipt
from app.release_rules import release_month, in_scope, existing_release_directory
from app.download_plan import DownloadPlan
from app.transfer_metrics import TransferMeter
from app.processing_verification import remote_checks,image_delivery_batch
from app.file_delivery import deliver, mount_identity, digest, release_lock
from app.release_images import extract_images, ExtractionError, MissingVolumeError, volume_key, flat_image_name, listing, is_image_attachment, image_warnings

ROOT=Path(__file__).resolve().parent.parent
class Worker:
    def __init__(self,batch):
        self.store=SubscriptionStore(ROOT);self.history=self.store.history
        self.path=ROOT/'data/run.json';self.run=json.loads(self.path.read_text())
        if self.run['id']!=batch:raise RuntimeError('Run was replaced before start.')
        self.batch=batch;self.telegram=None;self.pending=[];self.planned=[];self.numbered_rars=set();self.image_exclusion_ids=None
        self.archive_versions={};self.selected_archive_ids={}
        self.plan=DownloadPlan(self.store,self.run)
    def archive_key(self,name,sub,month):
        name=self.processing_name(name,sub,month)
        match=re.fullmatch(r'(.+)[ _.-](\d+)\.rar',name,re.I)
        if match and (sub['topic_url'],month,match[1].casefold()) in self.numbered_rars:
            return 'numbered-rar:'+match[1].casefold(),int(match[2])
        return volume_key(name)
    def processing_name(self,name,sub,month):
        return getattr(self,'part_aliases',{}).get((sub['topic_url'],month,name),name)
    def prepare_part_aliases(self):
        """Repair separator-only split ZIP/7z names when every part is unique."""
        groups={};self.part_aliases={}
        for sub,item,month in self.planned:
            match=re.fullmatch(r'(.+\.(?:zip|7z))\.(\d{3})',item['filename'],re.I)
            if match:groups.setdefault((sub['topic_url'],month,re.sub(r'[ _]+',' ',match[1]).casefold()),[]).append((item['filename'],match[1],int(match[2])))
        for (topic,month,_),parts in groups.items():
            indexes=[p[2] for p in parts]
            if len(parts)<2 or sorted(indexes)!=list(range(1,len(parts)+1)):continue
            stem=next(p[1] for p in parts if p[2]==1)
            for name,_,index in parts:self.part_aliases[topic,month,name]=stem+f'.{index:03}'
    def discover_numbered_rar(self,record,error):
        # A bare number can also label an independent release. Only group it
        # when 7-Zip explicitly identifies a companion of this outer archive.
        first=re.fullmatch(r'(.+)[ _.-](\d+)\.rar',record['filename'],re.I)
        missing=re.fullmatch(r'(.+)[ _.-](\d+)\.rar',error.missing,re.I)
        if error.archive.name!=record['filename'] or error.archive.parent.name!='inputs' or not first or not missing or first[1].casefold()!=missing[1].casefold():return False
        self.numbered_rars.add((record['sub']['topic_url'],record['month'],first[1].casefold()))
        return True
    def stage_part(self,record):
        if not any(r['id']==record['id'] for r in self.pending):self.pending.append(record)
        with self.history.connect() as db:db.execute("UPDATE downloads SET state='queued',error=NULL,bytes_downloaded=? WHERE id=?",(record['staged'].stat().st_size,record['id']))
        self.update('downloading','Archive part ready locally; collecting the remaining parts · '+record['filename'])
    def stopped(self):
        from app.activity_control import enabled
        return (ROOT/'data/stop-request').exists() or not enabled(self.store.root)
    def verification_progress(self,phase,message,done,total):
        self.update(self.run.get('state','extracting'),message)
    def update(self,state,message,**extra):
        self.run.update(state=state,message=message,**extra);self.store.atomic_write(self.path,self.run)
    def warn(self,message):
        if message not in self.run['warnings']:self.run['warnings'].append(message)
        self.store.atomic_write(self.path,self.run)
    def pause(self,records,error):
        with self.history.connect() as db:
            for record in records:
                db.execute("UPDATE downloads SET state='paused',error=? WHERE id=? AND state!='downloaded'",(str(error),record['id']))
    @remote_checks
    def transfer(self,sub,item,month,downloaded=None):
        if is_image_attachment(item):self.exclude_image(sub,item);return
        filename=item['filename']
        if self.history.should_skip(item['source_message_id']):return
        row=self.history.register(source_message_id=item['source_message_id'],creator=sub['creator'],topic_url=sub['topic_url'],filename=filename,bytes_total=item.get('bytes_total'),release_month=month,batch_id=self.batch)
        item_id=row['id']
        with self.history.connect() as db:db.execute("UPDATE downloads SET batch_id=?,state='queued',error=NULL WHERE id=? AND state!='downloaded'",(self.batch,item_id))
        stagedir=STATE/'staging'/str(item_id);stagedir.mkdir(parents=True,exist_ok=True,mode=0o700)
        staged=stagedir/filename;receipt=stagedir/'receipt.json'
        record={'id':item_id,'source_message_id':item['source_message_id'],'staged':staged,'receipt':receipt,'filename':filename,'month':month,'sub':sub}
        try:
            mount_identity(self.run['download_directory'])
            if not (staged.is_file() and receipt.is_file()):
                if staged.exists():raise WorkerError('An unverified staging file needs review: '+filename)
                self.update('downloading','Downloading '+filename,current_creator=sub['creator'],download_server=None,server_stage=None,server_test_reason=None)
                meter=None
                def progress(done,total,estimate=None):
                    nonlocal meter
                    if meter is None:meter=TransferMeter()
                    self.history.record_transfer(item_id,done,total,meter.sample(done,finished=total is not None and done==total),estimate)
                def cli_status(event):
                    nonlocal meter
                    kind=event.get('event')
                    if kind=='waiting_for_telegram':
                        self.update('downloading','Waiting for the current Telegram scan to finish · '+filename)
                    elif kind=='network_reconnecting':
                        self.update('downloading',f"Connection interrupted · retry {event['attempt']}/{event['attempts']} in {event['retry_in']}s · "+filename)
                    elif kind=='download_start':meter=None
                    elif kind=='download_resumed' and meter is None:meter=TransferMeter(initial_bytes=event.get('bytes',0))
                    if kind in ('speed_retest_pending','speed_retest_queued'):
                        self.update('downloading',f"Speed below {event['threshold_bps']/1e6:g} MB/s for at least two minutes; server check queued for the next file. Downloading "+filename)
                    elif kind=='server_slow_retest':
                        reason=event.get('reason','sustained_slowdown')
                        message='Speed below half the threshold; comparing servers…' if reason=='below_half_threshold' else 'Comparing servers after sustained slow download speed…'
                        self.update('downloading',message,server_test_reason=reason)
                    elif kind=='server_test_fallback':
                        self.update('downloading','Server comparison unavailable; keeping the previous server.')
                    if kind=='server_testing':
                        label={'sustained_slowdown':'Comparing servers after sustained slowdown','below_half_threshold':'Speed below half the threshold; comparing servers'}.get(self.run.get('server_test_reason'),'Comparing download servers')
                        self.update('downloading',f"{label} · {event['index']} / {event['count']}",server_test=event,server_stage='testing')
                    elif kind=='server_selected':
                        self.update('downloading','Downloading '+filename,download_server=event['endpoint'],server_stage='selected')
                    elif kind=='download_resumed':
                        self.update('downloading','Resuming '+filename,download_server=event['endpoint'],server_stage='selected')
                    elif kind=='server_retry':
                        self.update('downloading','Connection failed; comparing servers again before retrying.',server_stage='retrying')
                    elif kind=='download_finished':
                        self.update('downloading','Verifying downloaded file · '+filename)
                source=downloaded if downloaded is not None else self.telegram.download(item,progress,self.stopped,cli_status)
                copied_source=None
                try:os.rename(source,staged)
                except OSError as error:
                    if error.errno!=errno.EXDEV:raise
                    info=source.stat();copied_source=(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
                    # Isolated runtime views can put the two local stores on
                    # different mounts. Keep the CLI copy until delivery and
                    # the staging receipt are durable; cleanup_transfer follows.
                    staging_started=time.monotonic();last_staging=[0]
                    def staging_progress(done,total):
                        if self.stopped():raise WorkerError('Stopped while staging; downloaded source retained.')
                        now=time.monotonic()
                        if now-last_staging[0]<.5 and done!=total:return
                        last_staging[0]=now;elapsed=now-staging_started
                        self.update('copying','Staging downloaded file for processing · '+filename,
                                    copy_filename=filename,copy_bytes=done,copy_total=total,move_stage='staging',
                                    move_seconds=elapsed,move_speed_bps=done/elapsed if elapsed>0 else None)
                    deliver(source,STATE,'staging',month,filename,staging_progress,
                            release_directory=str(item_id))
                self.store.atomic_write(receipt,{'message_url':item['message_url'],'size':staged.stat().st_size,'sha256':digest(staged)})
                if copied_source is not None:
                    info=source.stat()
                    if (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)!=copied_source:
                        raise WorkerError('Downloaded source changed while staging; both copies retained for review.')
                    source.unlink()
                if hasattr(self.telegram,'cleanup_transfer'):self.telegram.cleanup_transfer(item)
            proof=json.loads(receipt.read_text())
            if proof['message_url']!=item['message_url'] or staged.stat().st_size!=proof['size']:raise WorkerError('Staged file does not match its download receipt.')
            if item.get('bytes_total') is not None and staged.stat().st_size!=item['bytes_total']:raise WorkerError('Staged file differs from Telegram’s exact file size.')
            if proof.get('sha256') and digest(staged)!=proof['sha256']:raise WorkerError('Staged file failed checksum verification.')
            if self.archive_key(filename,sub,month)[1]>0:
                self.stage_part(record)
                return
            try:self.finish_release([record])
            except MissingVolumeError as error:
                if self.stopped():raise
                if self.discover_numbered_rar(record,error):self.stage_part(record)
                elif Path(filename).suffix.lower() in ('.rar','.zip'):self.pending.append(record)
                else:raise
            except ExtractionError:
                if self.stopped():raise
                # A .rar or .zip can be the first volume even without a numbered
                # suffix. Retry with any remaining parts after the creator scan.
                if Path(filename).suffix.lower() not in ('.rar','.zip'):raise
                self.pending.append(record)
        except Exception as error:
            self.pause([record],error)
            raise
    def move_one(self,source,sub,month,filename,subdirectories=()):
        move_meter=TransferMeter();copied_bytes=0;move_clock=None;move_result=None
        self.update('copying','Moving '+filename+' to destination',copy_filename=filename,copy_bytes=0,copy_total=source.stat().st_size,move_stage='preparing',move_seconds=0,move_speed_bps=None,move_average_bps=None)
        def copy_progress(done,total):
            nonlocal copied_bytes
            copied_bytes=done
            if self.stopped():raise WorkerError('Stopped by request; staged release kept.')
            measured=move_meter.sample(done)
            self.update('copying','Moving '+filename+' to destination',copy_bytes=done,copy_total=total,move_seconds=measured['download_seconds'],move_speed_bps=measured['download_speed_bps'],move_average_bps=measured['download_average_bps'])
        def copy_phase(phase):
            nonlocal move_meter,move_clock,move_result
            if self.stopped():raise WorkerError('Stopped by request; staged release kept.')
            if phase=='transferring':move_meter=TransferMeter();move_clock=time.monotonic()
            extra={}
            if phase=='verifying' and move_clock is not None:
                elapsed=time.monotonic()-move_clock
                move_result={'seconds':elapsed,'average':copied_bytes/elapsed if elapsed>0 else None}
                extra={'move_seconds':elapsed,'move_average_bps':move_result['average']}
            message='Verifying '+filename+' at the destination…' if phase=='verifying' else 'Moving '+filename+' to the destination…' if phase=='transferring' else 'Preparing move to the destination…'
            self.update('copying',message,move_stage=phase,move_speed_bps=None,**extra)
        destination,size,checksum=deliver(source,self.run['download_directory'],sub['creator_folder'],month,filename,copy_progress,copy_phase,subdirectories=subdirectories,release_directory=existing_release_directory(Path(self.run['download_directory'])/sub['creator_folder'],month))
        move_result=move_result or {'seconds':None,'average':None}
        return {'destination':str(destination),'size':size,'sha256':checksum,'move_seconds':move_result['seconds'],'move_average_bps':move_result['average']}
    @remote_checks
    def finish_release(self,records):
        sub=records[0]['sub'];month=records[0]['month'];key=lambda name:self.archive_key(name,sub,month)
        records=sorted(records,key=lambda r:key(r['filename'])[1]);first=records[0]['filename']
        try:
            present={r['source_message_id'] for r in records}
            family=[item for owner,item,m in self.planned if owner['topic_url']==sub['topic_url'] and m==month
                    and self.archive_key(item['filename'],sub,month)[0]==key(first)[0]]
            # Repeated standalone attachments (for example PDF magazines) are
            # independent uploads, not missing companions of one another.
            multipart=any(key(item['filename'])[1]>0 for item in family+records)
            missing=[item for item in family if item['source_message_id'] not in present
                     and not self.history.was_downloaded(item['source_message_id'])] if multipart else []
            if missing:
                raise ExtractionError('Archive is incomplete because a download did not finish: '+', '.join(i['filename'] for i in missing)+'. Local parts retained; Resume downloads the missing parts before extraction.')
            if len({r['filename'] for r in records})!=len(records):
                raise ExtractionError('Multiple uploads contain the same archive part name. Resume to select one complete upload; local files retained.')
            # A companion may have completed before image extraction was added.
            # Reuse its verified NAS copy without downloading or moving it again.
            companions=[];names={r['filename'] for r in records}
            if any(key(name)[1]>0 for name in names):
                group_key=key(first)[0]
                with self.history.connect() as db:
                    completed=[dict(r) for r in db.execute("SELECT * FROM downloads WHERE state='downloaded' AND topic_url=? AND release_month=?",(sub['topic_url'],month))]
                for row in completed:
                    selected=self.selected_archive_ids.get((sub['topic_url'],month,group_key))
                    if selected is not None and row['source_message_id'] not in selected:continue
                    if row['filename'] not in names and key(row['filename'])[0]==group_key:
                        companions.append(row);names.add(row['filename'])
                first=min(names,key=lambda name:key(name)[1])
            if key(first)[1]>1:
                from app.release_images import standalone_rar
                independent=(len(records)==1 and not companions and first.lower().endswith('.rar')
                             and standalone_rar(records[0]['staged'],STATE/'staging',self.stopped))
                if not independent:raise ExtractionError('First archive volume is missing; all downloaded parts were kept locally.')
            image_destination=Path(self.run['download_directory'])/sub['creator_folder']/existing_release_directory(Path(self.run['download_directory'])/sub['creator_folder'],month)/'release_images'
            archives=[{'filename':r['filename'],'size':r['staged'].stat().st_size} for r in records]
            archives.extend({'filename':r['filename'],'size':r['bytes_total']} for r in companions)
            for archive,record in zip(archives,records+companions):
                mid=record['source_message_id'];version=self.archive_versions.get(mid)
                if version:archive.update(archive_version=version,source_message_ids=[mid])
            saved=self.history.image_extraction(sub['topic_url'],archives,image_destination)
            if saved:
                manifest=saved['images']
                self.update('extracting','Images already extracted; using saved status.',images_done=len(manifest),images_total=len(manifest))
            else:
                with tempfile.TemporaryDirectory(prefix='release-work-',dir=STATE/'staging') as temporary:
                    work=Path(temporary);inputs=work/'inputs';inputs.mkdir()
                    for record in records:
                        os.link(record['staged'],inputs/self.processing_name(record['filename'],sub,month))
                    for companion in companions:
                        self.stage_completed_part(companion,inputs,sub,month)
                        alias=self.processing_name(companion['filename'],sub,month)
                        if alias!=companion['filename']:os.rename(inputs/companion['filename'],inputs/alias)
                    if key(first)[0].startswith('numbered-rar:'):
                        header,_=listing(inputs/first,work,self.stopped)
                        volumes=re.search(r'^Volumes = (\d+)$',header,re.M)
                        indexes=sorted(key(name)[1] for name in names)
                        if 'Multivolume = +' not in header or not volumes or int(volumes[1])!=len(names) or indexes!=list(range(1,len(names)+1)):
                            raise ExtractionError('Numbered RAR files do not form one complete archive set; all parts were kept locally.')
                    started=time.monotonic();last_update=0;last_stage=None
                    def extraction_progress(stage,count,total,done,expected):
                        nonlocal last_update,last_stage
                        if self.stopped():raise ExtractionError('Stopped by request; staged release kept.')
                        now=time.monotonic()
                        if stage==last_stage and stage!='complete' and now-last_update<.8:return
                        last_update=now;last_stage=stage
                        label={'listing':'Reading archive contents','checking_parts':'Checking split archive integrity','extracting':'Extracting release images','complete':'Image extraction complete'}[stage]
                        self.update('extracting',label+' · '+first,current_creator=sub['creator'],extraction_stage=stage,images_done=count,images_total=total,extraction_bytes=done,extraction_total=expected,extraction_seconds=now-started)
                    from app.processing_tasks import context
                    images=extract_images(inputs/self.processing_name(first,sub,month),work/'images',extraction_progress,self.stopped,processing=context(self.store,inputs=[inputs/self.processing_name(name,sub,month) for name in names],base=self.run['download_directory'],status=lambda phase,message,done,total:self.update('extracting',message,extraction_stage=phase,extraction_bytes=done,extraction_total=total)))
                    manifest=[]
                    with image_delivery_batch():
                        for image in images:
                            relative=image.relative_to(work/'images'/'output')
                            name=flat_image_name(first,relative)
                            result=self.move_one(image,sub,month,name,('release_images',))
                            manifest.append({'path':name,'source_path':str(relative),'size':result['size'],'sha256':result['sha256']})
            self.history.record_image_extraction(sub['topic_url'],archives,manifest,image_destination,
                                                 warnings=saved['warnings'] if saved else ())
            delivered=[]
            config=self.run.get('config') or self.store.config()
            mode=config.get('release_draco_mode','off');storage_work=None
            if mode!='off' and companions:
                self.warn('Storage conversion skipped for '+first+': previously stored companion parts were retained unchanged.')
                mode='off'
            if mode!='off':
                from app.storage_conversion import prepare
                identity=hashlib.sha256(json.dumps([[r['source_message_id'],json.loads(r['receipt'].read_text())['sha256']] for r in records]+[mode],sort_keys=True).encode()).hexdigest()
                storage_work=STATE/'storage'/identity;storage_work.mkdir(parents=True,exist_ok=True)
                def storage_progress(**values):
                    self.update('extracting',values.get('message','Preparing final storage copy')+' · '+first,storage_progress=values,current_creator=sub['creator'])
                with tempfile.TemporaryDirectory(prefix='storage-inputs-',dir=STATE/'staging') as temporary:
                    inputs=Path(temporary)
                    for record in records:os.link(record['staged'],inputs/self.processing_name(record['filename'],sub,month))
                    for companion in companions:
                        self.stage_completed_part(companion,inputs,sub,month)
                        alias=self.processing_name(companion['filename'],sub,month)
                        if alias!=companion['filename']:os.rename(inputs/companion['filename'],inputs/alias)
                    from app.processing_tasks import context
                    outputs,report=prepare(inputs/self.processing_name(first,sub,month),storage_work,identity,mode,config,storage_progress,self.stopped,processing=context(self.store,inputs=[inputs/self.processing_name(r['filename'],sub,month) for r in records+companions],config=config,base=self.run['download_directory']))
                    if report['converted']:
                        from app.storage_naming import names as storage_names
                        target_names=storage_names(outputs,sub['creator_folder'],month,config)
                        stored=[self.move_one(output,sub,month,name) for output,name in zip(outputs,target_names)]
                        receipt={'identity':identity,'mode':mode,'outputs':stored,'conversion':report,'sources':archives}
                        for record in records:
                            original=json.loads(record['receipt'].read_text())
                            if record['staged'].stat().st_size!=original['size'] or digest(record['staged'])!=original['sha256']:raise ExtractionError('Source archive changed during storage conversion; local originals retained.')
                            delivered.append({'id':record['id'],'destination':stored[0]['destination'],'size':original['size'],'sha256':original['sha256'],
                                              'move_seconds':sum(o['move_seconds'] for o in stored),'move_average_bps':stored[-1]['move_average_bps'],'storage_receipt':receipt})
                        self.history.record_image_extraction(sub['topic_url'],[{'filename':Path(o['destination']).name,'size':o['size']} for o in stored],manifest,image_destination)
                    for skipped in report['skipped']:self.warn(skipped['name']+': '+skipped['reason'])
                    if report.get('nested_archives_unchanged'):self.warn(first+': nested archives retained without mesh conversion.')
                self.update('extracting','Storage preparation complete.',storage_progress=None)
            if not delivered:
                from app.storage_naming import names as storage_names
                target_names=storage_names([self.processing_name(r['filename'],sub,month) for r in records],sub['creator_folder'],month,config)
                for record,target_name in zip(records,target_names):
                    result=self.move_one(record['staged'],sub,month,target_name)
                    delivered.append(dict(result,id=record['id']))
                if target_names!=[r['filename'] for r in records]:
                    outputs=[{**r,'source_filename':original['filename']} for r,original in zip(delivered,records)]
                    outputs.extend({'destination':r['original_destination'],'size':r['bytes_total'],'sha256':r['sha256'],'source_filename':r['filename']} for r in companions)
                    if any(not o['sha256'] for o in outputs):raise ExtractionError('A previously stored companion needs checksum verification before renaming this set.')
                    receipt={'identity':hashlib.sha256(json.dumps(outputs,sort_keys=True).encode()).hexdigest(),'mode':'off','outputs':outputs,
                             'conversion':{'converted':[]},'naming_template':config.get('storage_naming_template',''),
                             'sources':[{'filename':r['filename'],'size':r['staged'].stat().st_size if 'staged' in r else r['bytes_total'],'source_message_ids':[r['source_message_id']]} for r in records+companions]}
                    for result in delivered:result['storage_receipt']=receipt
            self.history.complete_release(delivered,manifest,image_destination)
            if delivered and delivered[0].get('storage_receipt',{}).get('naming_template'):
                self.history.record_storage({'topic_url':sub['topic_url']},delivered[0]['storage_receipt']['sources'],delivered[0]['storage_receipt'])
            if storage_work:shutil.rmtree(storage_work,ignore_errors=True)
            # No volume is removed before the entire release commits together.
            for record in records:
                record['staged'].unlink();record['receipt'].unlink();record['staged'].parent.rmdir()
        except Exception as error:
            self.pause(records,error)
            raise
    def stage_completed_part(self,row,inputs,sub,month):
        if row.get('storage_receipt') and json.loads(row['storage_receipt']).get('conversion',{}).get('converted'):raise ExtractionError('This older archive part was converted for storage. Redownload the complete original archive set to repair it; stored files were kept.')
        base=Path(self.run['download_directory']);mount_identity(base)
        filename=row['filename']
        if Path(filename).name!=filename or filename in ('.','..'):raise ExtractionError('Invalid saved archive part name.')
        directory=base/sub['creator_folder']/existing_release_directory(base/sub['creator_folder'],month)
        source=Path(row['original_destination'])
        if source.parent!=directory or any(path.is_symlink() for path in (source,*source.parents)):
            raise ExtractionError('Previously downloaded archive part needs review at its recorded destination: '+filename)
        imported_without_hash=row.get('origin')=='organizer' and row['sha256'] is None
        if not source.is_file() or source.stat().st_size!=row['bytes_total'] or (not imported_without_hash and not re.fullmatch('[0-9a-f]{64}',row['sha256'] or '')):
            raise ExtractionError('Previously downloaded archive part is missing or changed: '+filename)
        original=source.stat()
        if shutil.disk_usage(inputs).free<row['bytes_total']+1024**3:
            raise ExtractionError('Not enough staging space to reuse a downloaded archive part.')
        checksum=hashlib.sha256();done=0;started=time.monotonic();last_update=0
        with source.open('rb') as incoming,(inputs/filename).open('xb') as out:
            while block:=incoming.read(4*1024*1024):
                if self.stopped():raise ExtractionError('Stopped while preparing archive parts; originals retained.')
                if done+len(block)>row['bytes_total']:raise ExtractionError('Previously downloaded archive part changed size.')
                out.write(block);checksum.update(block);done+=len(block)
                now=time.monotonic()
                if now-last_update>.8:
                    self.update('extracting','Preparing previously downloaded archive part · '+filename,
                                extraction_stage='preparing_parts',extraction_bytes=done,extraction_total=row['bytes_total'],
                                images_done=0,images_total=None,extraction_seconds=now-started)
                    last_update=now
        current=source.stat()
        unchanged=(current.st_size,current.st_mtime_ns,current.st_ino)==(original.st_size,original.st_mtime_ns,original.st_ino)
        valid_hash=digest(inputs/filename)==checksum.hexdigest() if imported_without_hash else checksum.hexdigest()==row['sha256']
        if done!=row['bytes_total'] or not unchanged or not valid_hash:
            raise ExtractionError('Previously downloaded archive part failed checksum verification: '+filename)
    def finish_pending(self,sub,month=None,keep_going=False,ready_only=False):
        groups={};processed=set()
        for record in self.pending:
            if record['sub']['topic_url']==sub['topic_url'] and (month is None or record['month']==month):
                groups.setdefault((record['month'],self.archive_key(record['filename'],sub,record['month'])[0]),[]).append(record)
        for records in groups.values():
            if ready_only:
                key=self.archive_key(records[0]['filename'],sub,records[0]['month'])[0]
                present={r['source_message_id'] for r in records}
                expected=[item for owner,item,m in self.planned if owner['topic_url']==sub['topic_url'] and m==records[0]['month'] and self.archive_key(item['filename'],sub,m)[0]==key]
                if any(i['source_message_id'] not in present and not self.history.was_downloaded(i['source_message_id']) for i in expected):continue
            try:self.finish_release(records)
            except Exception as error:
                if self.stopped() or not keep_going:raise
                self.warn(sub['creator']+' · '+records[0]['filename']+': '+str(error))
            processed.update(r['id'] for r in records)
        self.pending=[r for r in self.pending if r['id'] not in processed]
    def scan(self,sub):
        topic=sub['topic_url'];received=0;started=time.monotonic()
        def status(message):
            self.update('scanning',sub['creator']+' · '+message,current_creator=sub['creator'],files_listed=received,scan_page=None,creators_checked=len(self.run.get('creator_results',[])))
        def on_files(files):
            nonlocal received
            received+=len(files);status('Reading new attachment metadata…')
        status('Checking for new releases…')
        items=self.telegram.list_files(topic,self.stopped,status,on_files=on_files,incremental=True)
        result={'creator':sub['creator'],'latest_release_month':None,'eligible_files':0,'already_downloaded':0,'outside_scope':0,'ignored_images':0}
        result.update(scan_seconds=time.monotonic()-started,**{k:v for k,v in getattr(self.telegram,'last_scan',{}).items() if k in ('mode','new_files','catalog_files')})
        self.run.setdefault('creator_results',[]).append(result)
        with self.history.connect() as db:
            downloaded={r['source_message_id'] for r in db.execute("SELECT source_message_id FROM downloads WHERE topic_url=? AND state='downloaded'",(topic,))}
        warnings=[];entries=[]
        for item in items:
            if self.stopped():raise WorkerError('Stopped by request.')
            if is_image_attachment(item):result['ignored_images']+=1;self.exclude_image(sub,item);continue
            if not safe_filename(item['filename']):
                warnings.append(sub['creator']+': unsafe attachment filename needs review.');continue
            month=release_month(item['filename'])
            if month is None:
                warnings.append(sub['creator']+': release month needs review for '+item['filename']);continue
            result['latest_release_month']=max(result['latest_release_month'] or month,month)
            if not in_scope(sub,month):result['outside_scope']+=1;continue
            result['eligible_files']+=1
            entries.append({'item':{**item,'topic_url':topic},'month':month})
        all_entries=entries;entries=self.select_uploads(sub,entries)
        result['eligible_files']=len(entries)
        for entry in entries:
            if entry['item']['source_message_id'] in downloaded:result['already_downloaded']+=1
            else:self.queue_item(sub,entry['item'],entry['month'])
        self.run['warnings']=list(dict.fromkeys(self.run['warnings']+warnings))
        self.run.setdefault('scan_warnings',[]).extend(warnings)
        self.plan.save(sub,all_entries,result,warnings)
        self.update('scanning',f"{sub['creator']} · check complete",files_listed=received,telegram_file_count=len(items),creators_checked=len(self.run['creator_results']))
    def exclude_image(self,sub,item):
        # Remove pending images from this batch without claiming they were
        # downloaded or removing any existing local/NAS files or saved receipts.
        if self.image_exclusion_ids is None:
            with self.history.connect() as db:
                self.image_exclusion_ids={(r['topic_url'],r['source_message_id']) for r in db.execute("SELECT topic_url,source_message_id FROM downloads WHERE batch_id=? AND state!='downloaded'",(self.batch,))}
        key=(sub['topic_url'],item['source_message_id'])
        if key not in self.image_exclusion_ids:return
        with self.history.connect() as db:
            db.execute("UPDATE downloads SET batch_id=?,state='paused',error='Skipped: direct image attachments are excluded.' WHERE batch_id=? AND topic_url=? AND source_message_id=? AND state!='downloaded'",
                       ('excluded-images-'+self.batch,self.batch,sub['topic_url'],item['source_message_id']))
        self.image_exclusion_ids.discard(key)
    def select_uploads(self,sub,entries):
        from app.organizer_versions import uploads, complete
        from app.release_images import is_archive
        groups={};excluded=set()
        for entry in entries:
            item=entry['item']
            if is_archive(item['filename']):groups.setdefault((entry['month'],self.archive_key(item['filename'],sub,entry['month'])[0]),[]).append(item)
        for (month,family),items in groups.items():
            variants=uploads(items)
            if len(variants)<2:continue
            candidates=[v for v in variants if complete(v)]
            if not candidates:continue
            preferred=max(candidates,key=lambda v:(sum(a['bytes_total'] for a in v),max(a['source_message_id'] for a in v)))
            ids={a['source_message_id'] for a in preferred};token=str(max(ids))
            self.selected_archive_ids[sub['topic_url'],month,family]=ids
            self.archive_versions.update({mid:token for mid in ids})
            excluded.update(a['source_message_id'] for a in items if a['source_message_id'] not in ids)
        if excluded:
            with self.history.connect() as db:
                for mid in excluded:
                    db.execute("UPDATE downloads SET batch_id=?,state='paused',error='Superseded by the preferred complete upload; local files retained.' WHERE batch_id=? AND topic_url=? AND source_message_id=? AND state!='downloaded'",
                               ('superseded-'+self.batch,self.batch,sub['topic_url'],mid))
        return [entry for entry in entries if entry['item']['source_message_id'] not in excluded]
    def queue_item(self,sub,item,month):
        if is_image_attachment(item):self.exclude_image(sub,item);return
        if self.history.should_skip(item['source_message_id']):return
        item={**item,'topic_url':sub['topic_url']}
        row=self.history.register(source_message_id=item['source_message_id'],creator=sub['creator'],topic_url=sub['topic_url'],
                                  filename=item['filename'],bytes_total=item['bytes_total'],release_month=month,batch_id=self.batch)
        if row['filename']!=item['filename'] or row['topic_url']!=sub['topic_url']:
            raise WorkerError('Previously queued attachment identity changed; review required.')
        stagedir=STATE/'staging'/str(row['id']);staged=stagedir/item['filename'];receipt=stagedir/'receipt.json'
        local=staged.is_file() and not staged.is_symlink() and receipt.is_file() and not receipt.is_symlink()
        reuse=row.get('download_finished_at') and (local or completed_transfer_receipt(item,getattr(self.telegram,'state',CLI_STATE)))
        with self.history.connect() as db:
            reset='' if reuse else ',bytes_downloaded=0,download_started_at=NULL,download_finished_at=NULL,download_seconds=NULL,download_speed_bps=NULL,download_average_bps=NULL'
            db.execute("UPDATE downloads SET batch_id=?,state='queued',error=NULL,bytes_total=?"+reset+" WHERE id=? AND state!='downloaded'",(self.batch,item['bytes_total'],row['id']))
        self.planned.append((sub,item,month))
    def cleanup_completed(self):
        # Only the worker owns these scratch directories. Download receipts and
        # source volumes live separately and survive an interrupted extraction.
        for scratch in (STATE/'staging').glob('release-work-*'):
            if scratch.is_dir() and not scratch.is_symlink():shutil.rmtree(scratch)
        with self.history.connect() as db:
            rows=[dict(r) for r in db.execute("SELECT * FROM downloads WHERE state='downloaded'")]
        for row in rows:
            directory=STATE/'staging'/str(row['id']);staged=directory/row['filename'];receipt=directory/'receipt.json'
            if staged.is_file() and not staged.is_symlink() and receipt.is_file() and digest(staged)==row['sha256']:
                staged.unlink();receipt.unlink();directory.rmdir()
    def reuse_staged(self,job):
        directory=STATE/'staging'/str(job.row_id)
        staged=directory/job.item['filename'];receipt=directory/'receipt.json'
        return staged.is_file() and not staged.is_symlink() and receipt.is_file() and not receipt.is_symlink()
    def execute_adaptive(self):
        from app.adaptive_downloads import AdaptiveDownloads
        from collections import Counter
        planned=[]
        for sub in self.run['subscriptions']:
            planned.extend(sorted((p for p in self.planned if p[0]['topic_url']==sub['topic_url']),
                                  key=lambda p:(p[2],self.archive_key(p[1]['filename'],sub,p[2]))))
        remaining=Counter((sub['topic_url'],month) for sub,_,month in planned)
        artists=Counter(sub['topic_url'] for sub,_,_ in planned)
        self.run['creators_done']=sum(sub['topic_url'] not in artists for sub in self.run['subscriptions'])
        self.update('downloading','Starting adaptive downloads from the saved queue.',adaptive_scheduler=True)
        with AdaptiveDownloads(self.store,self.run,planned,self.stopped,self.reuse_staged,
                               cli_factory=TelegramCLI,state=self.telegram.state) as scheduler:
            while (job:=scheduler.next_ready()) is not None:
                sub,item,month=job.sub,job.item,job.month
                try:
                    if job.error:self.warn(sub['creator']+' · '+item['filename']+': '+job.error)
                    else:
                        def waiting():self.update('downloading','Waiting for organization of '+sub['creator']+' · '+month,current_creator=sub['creator'])
                        with release_lock(ROOT,self.run['download_directory'],sub['creator_folder'],month,self.stopped,waiting):
                            self.transfer(sub,item,month,downloaded=job.source)
                            self.finish_pending(sub,month,keep_going=True,ready_only=True)
                    remaining[sub['topic_url'],month]-=1
                    if not remaining[sub['topic_url'],month]:
                        with release_lock(ROOT,self.run['download_directory'],sub['creator_folder'],month,self.stopped):
                            self.finish_pending(sub,month,keep_going=True)
                        from app.download_collages import generate
                        generate(self,sub,month)
                except Exception as error:
                    if self.stopped():raise
                    self.warn(sub['creator']+' · '+item['filename']+': '+str(error))
                finally:
                    artists[sub['topic_url']]-=1
                    self.run['creators_done']=sum(artists[sub['topic_url']]==0 for sub in self.run['subscriptions'])
                    scheduler.handled(job)
                self.update('downloading','Downloading queued releases; completed files are processed as they arrive.')
            # A delivery error must not strand unrelated completed archive sets.
            for sub in self.run['subscriptions']:
                months={r['month'] for r in self.pending if r['sub']['topic_url']==sub['topic_url']}
                for month in sorted(months):
                    with release_lock(ROOT,self.run['download_directory'],sub['creator_folder'],month,self.stopped):
                        self.finish_pending(sub,month,keep_going=True)
    def execute(self):
        try:
            self.cleanup_completed()
            self.telegram=TelegramCLI(root=ROOT,config=self.run.get('config',self.store.config()))
            if self.run.get('resume_requested'):self.plan.seed_legacy()
            scans=list(self.run.get('scan_warnings',[])) if self.run.get('availability_checked_at') else []
            self.run.update(plan_version=1,creator_results=[],creators_done=0,creators_checked=0,warnings=list(scans),scan_warnings=list(scans))
            self.prepare_plan()
            self.prepare_part_aliases()
            if getattr(self.telegram,'use_service',False):self.execute_adaptive()
            else:self.execute_sequential()
            from app.download_collages import finish_ready
            finish_ready(self)
            self.run['warnings']=image_warnings(self.run['warnings'])
            from app.run_manager import update_run_outcome, current_run_warnings
            current_run_warnings(self.run,self.history)
            self.run.update(state='needs_review' if self.run['warnings'] else 'completed',message=('Run needs attention. Some files or artist checks need review; see details below.' if self.run['warnings'] else 'Run complete. All eligible discovered files are handled.'))
            update_run_outcome(self.run,self.history)
            self.update(self.run['state'],self.run['message'],finished_at=datetime.now(timezone.utc).isoformat())
        except Exception as error:
            self.update('stopped' if self.stopped() else 'failed',str(error),finished_at=datetime.now(timezone.utc).isoformat())
        finally:
            if self.telegram:self.telegram.close()
    def prepare_plan(self):
        for sub in self.run['subscriptions']:
            if self.stopped():raise WorkerError('Stopped by request.')
            saved=self.plan.load(sub)
            if saved is None:
                if self.run.get('availability_checked_at'):raise WorkerError('Saved availability queue is missing. Check availability again before downloading.')
                self.scan(sub)
            else:
                for entry in self.select_uploads(sub,saved['items']):
                    if self.stopped():raise WorkerError('Stopped by request.')
                    self.queue_item(sub,entry['item'],entry['month'])
                result=dict(saved['result']);ignored=sum(is_image_attachment(entry['item']) for entry in saved['items'])
                if ignored:
                    result['ignored_images']=result.get('ignored_images',0)+ignored
                    result['eligible_files']=max(0,result.get('eligible_files',0)-ignored)
                self.run['creator_results'].append(result)
                self.update('scanning','Using saved queue · '+sub['creator'],creators_checked=len(self.run['creator_results']),files_listed=0)
    def execute_sequential(self):
        for sub in self.run['subscriptions']:
            planned=sorted((p for p in self.planned if p[0]['topic_url']==sub['topic_url']),key=lambda p:(p[2],self.archive_key(p[1]['filename'],sub,p[2])))
            from itertools import groupby
            for month,monthly in groupby(planned,key=lambda p:p[2]):
                def waiting():self.update('downloading','Waiting for organization of '+sub['creator']+' · '+month,current_creator=sub['creator'])
                with release_lock(ROOT,self.run['download_directory'],sub['creator_folder'],month,self.stopped,waiting):
                    group=None
                    for _,item,_ in monthly:
                        next_group=self.archive_key(item['filename'],sub,month)[0]
                        if group is not None and group!=next_group:self.finish_pending(sub)
                        if group!=next_group:
                            from app.disk_space import check_capacity
                            size=sum(i['bytes_total'] for _,i,m in planned if m==month and self.archive_key(i['filename'],sub,month)[0]==next_group)
                            error=check_capacity(getattr(self.telegram,'state',STATE),self.run['download_directory'],size,size,filename=item['filename'])
                            if error:raise WorkerError(error)
                        # transfer checks history again after acquiring the
                        # month: the organizer may have completed it meanwhile.
                        self.transfer(sub,item,month)
                        group=self.archive_key(item['filename'],sub,month)[0]
                    self.finish_pending(sub)
                from app.download_collages import generate
                generate(self,sub,month)
            self.run['creators_done']+=1

if __name__=='__main__':
    os.umask(0o077)
    with (ROOT/'data/worker.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        Worker(sys.argv[1]).execute()
