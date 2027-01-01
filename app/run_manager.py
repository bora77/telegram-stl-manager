"""Saved download batches and guarded resume, including browser-scheduled recovery."""
import fcntl
import sys
import json
import os
import re
from pathlib import Path
import subprocess
import threading
import uuid
from datetime import datetime,timezone
from app.release_images import image_warnings


def corrupt_download(row):
    return (row.get('state') in ('paused','failed','needs_review') and not row.get('ignored_at')
            and bool(re.search(r'ERROR:\s*Data Error|CRC (?:Failed|Error)|failed checksum verification|invalid stored block lengths',
                               row.get('error') or '',re.I)))


def connection_retry_eligible(run, history):
    """Only retries of existing work whose unresolved errors are connection failures."""
    if run.get('state') != 'failed' or not run.get('id') or not run.get('finished_at'):
        return False
    from app.telegram_cli import CLIError, retryable_download_error
    with history.connect() as db:
        rows=db.execute("SELECT state,error FROM downloads WHERE batch_id=? AND state!='downloaded' AND ignored_at IS NULL",(run['id'],)).fetchall()
    errors=[r['error'] for r in rows if r['error']]
    return bool(errors) and all(retryable_download_error(CLIError(error)) for error in errors)


def normalize_run_warnings(data):
    previous=data.get('warnings',[])
    data['warnings']=image_warnings(previous)
    if data.get('state')=='needs_review' and previous and not data['warnings']:
        data.update(state='completed',message='Manual run finished. All eligible discovered files are handled.')


def update_run_outcome(data,history):
    if data.get('id') and data.get('state') in ('completed','needs_review'):
        data.update(history.batch_outcome(data['id']))
        if data['unfinished_files']:
            data.update(state='failed',message=f"Download error — run incomplete: {data['completed_files']} / {data['total_files']} complete. Resume retries the remaining {data['unfinished_files']} files using saved artist checks and verified local downloads.")
        elif data.get('plan_version')==1 and not data.get('warnings'):
            data.update(state='completed',message='Run complete. All eligible discovered files are handled.')
            if data.get('ignored_count'):data['message']=f"Run complete. {data['ignored_count']} corrupt attachment(s) ignored by you."


def current_run_warnings(data,history):
    if data.get('plan_version')!=1 or not data.get('id'):return
    scans=data.get('scan_warnings')
    if scans is None:
        scans=[] if data.get('resume_requested') else [w for w in data.get('warnings',[]) if ': release month needs review for ' in w or ': unsafe attachment filename needs review.' in w]
    # Older workers shared the warnings and scan_warnings list in memory.
    # Transfer errors accidentally persisted as scan errors, even after Resume
    # completed those files. Rebuild file warnings from current history only.
    with history.connect() as db:
        prefixes=tuple(r['creator']+' · '+r['filename']+': ' for r in db.execute(
            'SELECT creator,filename FROM downloads WHERE batch_id=?',(data['id'],)))
    scans=[w for w in scans if not prefixes or not w.startswith(prefixes)]
    data['scan_warnings']=list(scans)
    problems=[] if data.get('state') in ('starting','scanning') else history.run_warnings(data['id'])
    collages=[job['warning'] for job in data.get('download_collage_jobs',{}).values() if job.get('warning')]
    data['warnings']=list(dict.fromkeys(scans+problems+collages))


class RunManager:
    def __init__(self,store):
        self.store=store;self.root=store.root;self.path=self.root/'data/run.json';self.lock=threading.Lock();self.process=None
    def status(self):
        if not self.path.exists():return {'state':'idle','message':'Ready for a manual run.','warnings':[]}
        data=json.loads(self.path.read_text())
        normalize_run_warnings(data)
        current_run_warnings(data,self.store.history)
        update_run_outcome(data,self.store.history)
        if data['state'] in ('starting','scanning','downloading','extracting','copying','stopping'):
            lockpath=self.root/'data/worker.lock'
            with lockpath.open('a') as stream:
                try:fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:pass
                else:
                    if data['state']!='starting' or (datetime.now(timezone.utc)-datetime.fromisoformat(data.get('launch_at') or data['started_at'])).total_seconds()>15:
                        data['state']='interrupted';data['message']='The previous run stopped. Resume the saved queue; staged files and history were kept.'
        return data
    def start(self,payload):
        with self.lock,(self.root/'data/operation.lock').open('a') as operation:
            fcntl.flock(operation,fcntl.LOCK_EX)
            current=self.status()
            if current['state'] in ('starting','scanning','downloading','extracting','copying','stopping'):raise FileExistsError('A download run is already active.')
            settings=self.store.read();config=self.store.config()
            if payload.get('revision')!=settings['revision'] or payload.get('config_revision')!=config['revision']:raise FileExistsError('Settings changed. Load saved subscriptions before starting.')
            if not settings['subscriptions']:raise ValueError('Save at least one subscription first.')
            batch=uuid.uuid4().hex
            run={'id':batch,'state':'starting','started_at':datetime.now(timezone.utc).isoformat(),'message':'Starting manual run.','warnings':[],
                'subscriptions':settings['subscriptions'],'download_directory':config['download_directory'],'config':config,'backend':'cli','creators_done':0,'creators_total':len(settings['subscriptions']),'plan_version':1}
            from app.availability import Availability
            if payload.get('mode','all') not in ('all','detected'):raise ValueError('Invalid download mode.')
            if payload.get('mode')=='detected' and not Availability(self.store).seed_download_run(run):
                raise ValueError('Availability results no longer match your subscriptions. Use Check and download all.')
            (self.root/'data/stop-request').unlink(missing_ok=True)
            self.store.atomic_write(self.path,run)
            with (self.root/'data/worker.log').open('ab') as log:
                self.process=subprocess.Popen([sys.executable,'-m','app.download_worker',batch],cwd=self.root,stdout=log,stderr=log,start_new_session=True)
            return run
    def resume(self,payload):
        with self.lock,(self.root/'data/operation.lock').open('a') as operation:
            fcntl.flock(operation,fcntl.LOCK_EX)
            run=self.status()
            if 'scheduled_retry_for' in payload:
                if (payload['scheduled_retry_for'] != run.get('finished_at') or
                    (self.root/'data/stop-request').exists() or
                    not connection_retry_eligible(run,self.store.history)):
                    raise FileExistsError('The failed run changed or automatic recovery was cancelled.')
            if not (run['state'] in ('failed','stopped','interrupted') or run['state']=='needs_review' and run.get('unfinished_files',0)):
                raise FileExistsError('There are no unfinished downloads to resume.')
            if not run.get('id') or payload.get('run_id')!=run['id']:raise FileExistsError('The download run changed. Refresh the queue before resuming.')
            if not run.get('subscriptions'):raise ValueError('The saved subscriptions are missing; start a new run.')
            with (self.root/'data/worker.lock').open('a') as worker:
                try:fcntl.flock(worker,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise FileExistsError('The previous download worker is still finishing. Resume again shortly.')
            config=self.store.config()
            if Path(config['download_directory']).resolve()!=Path(run['download_directory']).resolve():
                raise ValueError('The destination changed. Restore the saved run’s download folder or start a new run.')
            from app.download_plan import DownloadPlan
            DownloadPlan(self.store,run) # Validate saved source and run identity before launch.
            if payload.get('restart_unfinished') is True:
                if 'restart_ids' in payload or 'redownload_ids' in payload:raise ValueError('Choose one restart action.')
                with self.store.history.connect() as db:
                    ids=[r[0] for r in db.execute("SELECT id FROM downloads WHERE batch_id=? AND state!='downloaded' AND ignored_at IS NULL",(run['id'],))]
                payload={**payload,'restart_ids':ids}
            if 'restart_ids' in payload and 'redownload_ids' in payload:raise ValueError('Choose one restart action.')
            if 'restart_ids' in payload:
                rows=self.corrupt_rows(run,payload['restart_ids'],require_corrupt=False)
                self.prepare_redownload(run,rows)
                with self.store.history.connect() as db:
                    run['restart_progress_ids']=[r[0] for r in db.execute("SELECT id FROM downloads WHERE batch_id=? AND state!='downloaded' AND ignored_at IS NULL",(run['id'],))]
            if 'redownload_ids' in payload:
                rows=self.corrupt_rows(run,payload['redownload_ids'])
                self.prepare_redownload(run,rows)
            now=datetime.now(timezone.utc).isoformat()
            run.update(state='starting',message='Resuming the saved queue…',resumed_at=now,launch_at=now,resume_requested=True,
                       resume_count=run.get('resume_count',0)+1,config=config)
            run.pop('finished_at',None)
            (self.root/'data/stop-request').unlink(missing_ok=True)
            self.store.atomic_write(self.path,run)
            try:
                with (self.root/'data/worker.log').open('ab') as log:
                    self.process=subprocess.Popen([sys.executable,'-m','app.download_worker',run['id']],cwd=self.root,stdout=log,stderr=log,start_new_session=True)
            except OSError as error:
                run.update(state='failed',message='Could not launch the download worker; the saved queue was kept.')
                self.store.atomic_write(self.path,run)
                raise ValueError(run['message']) from error
            return run

    def corrupt_rows(self,run,ids,require_corrupt=True):
        if not isinstance(ids,list) or not ids or any(type(i) is not int or i<=0 for i in ids) or len(ids)!=len(set(ids)):
            raise ValueError('Choose corrupt files from the current run.')
        with self.store.history.connect() as db:
            rows=[dict(r) for r in db.execute('SELECT * FROM downloads WHERE batch_id=?',(run['id'],)) if r['id'] in ids]
        topics={s['topic_url'] for s in run['subscriptions']}
        if len(rows)!=len(ids) or any((not corrupt_download(r) if require_corrupt else r['state'] not in ('paused','failed','needs_review','queued') or bool(r.get('ignored_at'))) or r['topic_url'] not in topics or
                r['source_chat_id']!=str(self.store.history.source.chat_id) for r in rows):
            raise ValueError('Only unfinished '+('corrupt ' if require_corrupt else '')+'files in this run can use this action.')
        return rows

    def prepare_redownload(self,run,rows):
        from app.download_plan import DownloadPlan
        from app.telegram_cli import STATE, CLI_STATE
        plan=DownloadPlan(self.store,run)
        # Verify every requested file against the saved exact metadata first.
        checkpoints={}
        for row in rows:
            sub=next(s for s in run['subscriptions'] if s['topic_url']==row['topic_url'])
            if row['topic_url'] not in checkpoints:checkpoints[row['topic_url']]=plan.load(sub)
            saved=checkpoints[row['topic_url']]
            item=next((e['item'] for e in (saved or {}).get('items',[]) if e['item']['source_message_id']==row['source_message_id']),None)
            if not item or item['filename']!=row['filename'] or item['bytes_total']!=row['bytes_total']:
                raise ValueError('Saved file metadata is missing or changed. Run a fresh check first.')
        token=uuid.uuid4().hex
        moves=[]
        for row in rows:
            for base,identifier in ((Path(STATE)/'staging',row['id']),(Path(CLI_STATE)/'transfers',row['source_message_id'])):
                source=base/str(identifier)
                if base.is_symlink() or source.is_symlink():raise ValueError('Invalid local download cache directory.')
                if source.exists():
                    if not source.is_dir():raise ValueError('Invalid local download cache directory.')
                    backup=base/'redownload-backups'
                    if backup.is_symlink():raise ValueError('Invalid redownload backup directory.')
                    moves.append((source,backup/token/str(identifier)))
        moved=[]
        try:
            for source,target in moves:
                target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                source.rename(target);moved.append((source,target))
            with self.store.history.connect() as db:
                for row in rows:
                    db.execute("""UPDATE downloads SET state='queued',error=NULL,bytes_downloaded=0,
                        download_started_at=NULL,download_finished_at=NULL,download_seconds=NULL,
                        download_speed_bps=NULL,download_average_bps=NULL,sha256=NULL WHERE id=?""",(row['id'],))
        except Exception:
            for source,target in reversed(moved):target.rename(source)
            raise
        run.setdefault('redownloads',[]).append({'requested_at':datetime.now(timezone.utc).isoformat(),
            'file_ids':[r['id'] for r in rows],'backups':[str(target) for _,target in moved]})

    def ignore_corrupt(self,payload):
        with self.lock,(self.root/'data/operation.lock').open('a') as operation:
            fcntl.flock(operation,fcntl.LOCK_EX)
            run=self.status()
            if payload.get('run_id')!=run.get('id'):raise FileExistsError('The download run changed. Refresh the queue.')
            restoring=payload.get('restore') is True
            if run['state'] not in (('failed','stopped','interrupted','needs_review','completed') if restoring else ('failed','stopped','interrupted','needs_review')):
                raise FileExistsError('Wait for the current download run to finish.')
            with (self.root/'data/worker.lock').open('a') as worker:
                try:fcntl.flock(worker,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise FileExistsError('The download worker is still finishing.')
            from app.download_plan import DownloadPlan
            DownloadPlan(self.store,run)
            if restoring:
                ids=payload.get('file_ids')
                if not isinstance(ids,list) or not ids or any(type(i) is not int or i<=0 for i in ids) or len(set(ids))!=len(ids):raise ValueError('Choose skipped uploads from this run.')
                topics={s['topic_url'] for s in run['subscriptions']}
                with self.store.history.connect() as db:
                    rows=[dict(r) for r in db.execute('SELECT id,topic_url,source_chat_id,ignored_at,state FROM downloads WHERE batch_id=?',(run['id'],)) if r['id'] in ids]
                    if len(rows)!=len(ids) or any(not r['ignored_at'] or r['state']=='downloaded' or r['topic_url'] not in topics or r['source_chat_id']!=str(self.store.history.source.chat_id) for r in rows):raise ValueError('Only skipped uploads from this run can be restored.')
                    for row in rows:db.execute('UPDATE downloads SET ignored_at=NULL,ignore_reason=NULL WHERE id=?',(row['id'],))
                run['state']='needs_review';current_run_warnings(run,self.store.history);update_run_outcome(run,self.store.history)
                self.store.atomic_write(self.path,run);return run
            broken=payload.get('mark_broken') is True
            if broken:
                topic=payload.get('topic_url');month=payload.get('release_month')
                if not isinstance(month,str) or not re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])',month):raise ValueError('Choose a release month from this run.')
                with self.store.history.connect() as db:
                    ids=[r['id'] for r in db.execute("SELECT id FROM downloads WHERE batch_id=? AND topic_url=? AND release_month=? AND state!='downloaded' AND ignored_at IS NULL",(run['id'],topic,month))]
                rows=self.corrupt_rows(run,ids,require_corrupt=False)
            else:rows=self.corrupt_rows(run,payload.get('file_ids'))
            with self.store.history.connect() as db:
                for row in rows:
                    db.execute("UPDATE downloads SET ignored_at=CURRENT_TIMESTAMP,ignore_reason=? WHERE id=?",('Broken release marked by user' if broken else 'Corrupt source ignored by user',row['id']))
            current_run_warnings(run,self.store.history)
            outcome=self.store.history.batch_outcome(run['id'])
            if not outcome['unfinished_files']:run['state']='needs_review' if run.get('warnings') else 'completed'
            update_run_outcome(run,self.store.history)
            self.store.atomic_write(self.path,run)
            return run
    def stop(self):
        with self.lock,(self.root/'data/operation.lock').open('a') as operation:
            fcntl.flock(operation,fcntl.LOCK_EX)
            (self.root/'data/stop-request').touch(mode=0o600)
        return {'message':'Stop requested. Scheduled connection recovery cancelled; completed files are retained.'}
