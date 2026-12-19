"""Create missing collage sets once a downloaded artist/month is complete."""
from pathlib import Path
from app.file_delivery import mount_identity
from app.processing_verification import scope
from app.release_rules import existing_release_directory


def telegram_fallback(job):
    """Import only photos explicitly linked to this downloaded release month."""
    import fcntl,uuid
    from app.telegram_preview_images import PreviewImages
    from app.source_scope import load_source
    source=load_source(job.store.root);topic=job.sub['topic_url']
    if source.topic_id(topic) is None:raise ValueError('Creator is outside the configured Telegram source.')
    with job.worker.history.connect() as db:
        ids=[r[0] for r in db.execute("SELECT source_message_id FROM downloads WHERE topic_url=? AND release_month=? AND state='downloaded'",(topic,job.job['month']))]
    target={'plan_id':'download-'+job.worker.batch,'base':job.job['base'],'folder':job.job['creator_folder'],
            'release':job.month,'month':job.job['month'],'topic':topic,'topic_id':source.topic_id(topic),
            'source_chat_id':source.chat_id,'archive_ids':ids,'artist':job.sub['creator']}
    class DownloadPreviews(PreviewImages):
        def cancelled(self):return job.stopped()
        def target(self,plan_id,release):
            job.check()
            if plan_id!=target['plan_id'] or release!=target['release'] or self.store.config()['download_directory']!=target['base'] or load_source(self.root).chat_id!=target['source_chat_id']:
                raise ValueError('Download image destination or Telegram source changed.')
            return dict(target)
    previews=DownloadPreviews(job.store)
    lock=(previews.directory/'worker.lock').open('a')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:lock.close();raise ValueError('Telegram image lookup is busy; retry this release later.')
    request={**target,'id':uuid.uuid4().hex,'state':'searching','message':'Finding release images in Telegram…',
             'images':[],'warnings':[],'done':0,'total':0}
    job.progress('telegram_images','Finding release images in Telegram · '+job.month,0,None)
    cache=getattr(job.worker,'_telegram_preview_exports',{});cache_key=(source.chat_id,topic)
    previews.write(request);previews.search(request,lock,linked_only=True,export_file=cache.get(cache_key))
    exported=previews.path(request['id'])/'messages.json'
    if exported.is_file():cache[cache_key]=exported;job.worker._telegram_preview_exports=cache
    job.check()
    if request['state']=='failed':raise ValueError(request['message']+' '+'; '.join(request['warnings']))
    if not request['images']:
        job.job['telegram_image_fallback']={'state':'not_found','message':'No explicitly linked Telegram release images found.'};job.save();return False
    result=previews.save({'job':request['id'],'images':[i['id'] for i in request['images']]})
    job.job['telegram_image_fallback']={'state':'saved','count':result['saved'],'preview_job':request['id']};job.save()
    return True


class DownloadCollageJob:
    def __init__(self,worker,sub,month):
        self.worker=worker;self.store=worker.store;self.sub=sub
        base=worker.run['download_directory'];folder=sub['creator_folder']
        self.month=existing_release_directory(Path(base)/folder,month)
        key=sub['topic_url']+'|'+month
        self.job=worker.run.setdefault('download_collage_jobs',{}).setdefault(key,{
            'base':base,'creator_folder':folder,'creator':sub['creator'],'topic_url':sub['topic_url'],
            'month':month,'collage_results':{}})
        from app.no_release import placeholder
        with worker.history.connect() as db:names=[r['filename'] for r in db.execute("SELECT filename FROM downloads WHERE topic_url=? AND release_month=? AND state='downloaded'",(sub['topic_url'],month))]
        self.job['intentional_no_release']=bool(names) and all(placeholder(n) for n in names)
        self.mount=mount_identity(base)

    def stopped(self):return self.worker.stopped()
    def check(self):
        if self.stopped():raise InterruptedError('Collage creation stopped. Resume keeps completed downloads.')
        if mount_identity(self.job['base'])!=self.mount:raise ValueError('Storage mount changed during collage creation.')
    def save(self):self.store.atomic_write(self.worker.path,self.worker.run)
    def image_begin(self,*args,**kwargs):pass
    def image_advance(self,*args,**kwargs):pass
    def progress(self,phase,message,done,total,unit='files',**extra):
        host=extra.get('processing_host')
        self.worker.update('extracting',message+((' · '+host) if host else ''),
            current_creator=self.sub['creator'],collage_phase=phase,collage_done=done,collage_total=total,collage_unit=unit)


def generate(worker,sub,month):
    """Called outside the download release lock: collage code owns that lock."""
    key=(sub['topic_url'],month)
    if key in getattr(worker,'_collage_attempted',set()):return
    planned=[item for owner,item,m in worker.planned if owner['topic_url']==sub['topic_url'] and m==month]
    if any(not worker.history.was_downloaded(item['source_message_id']) for item in planned):return
    if any(r['sub']['topic_url']==sub['topic_url'] and r['month']==month for r in worker.pending):return
    worker._collage_attempted=getattr(worker,'_collage_attempted',set());worker._collage_attempted.add(key)
    job=None
    try:
        job=DownloadCollageJob(worker,sub,month);job.save();job.check()
        from app.organizer_collages import create_missing
        with scope(worker.store,progress=worker.verification_progress,stopped=worker.stopped):
            create_missing(job,job.month)
            if job.job['collage_results'].get(job.month,{}).get('state')=='no_images' and telegram_fallback(job):
                create_missing(job,job.month)
        job.job.pop('warning',None);job.save()
    except Exception as error:
        if worker.stopped():raise
        if job:
            job.job.setdefault('collage_results',{}).setdefault(job.month,{}).update(state='failed',message=str(error));job.save()
        message=sub['creator']+' · '+month+' · Automatic collage: '+str(error)+'. Downloads are retained; retry via the collage editor or organizer.'
        entry=worker.run.setdefault('download_collage_jobs',{}).setdefault(sub['topic_url']+'|'+month,{'topic_url':sub['topic_url'],'month':month})
        entry['warning']=message;worker.warn(message)
    finally:
        worker.run.pop('collage_phase',None)
        worker.store.atomic_write(worker.path,worker.run)


def finish_ready(worker):
    # Recovery after a crash/Stop between recording delivery and making collages:
    # inspect only this run, never backfill an artist's entire download history.
    with worker.history.connect() as db:
        completed={(r['topic_url'],r['release_month']) for r in db.execute(
            "SELECT DISTINCT topic_url,release_month FROM downloads WHERE batch_id=? AND state='downloaded'",(worker.batch,))}
    completed.update((j['topic_url'],j['month']) for j in worker.run.get('download_collage_jobs',{}).values())
    for sub in worker.run['subscriptions']:
        for topic,month in sorted(completed,key=lambda pair:(pair[0],pair[1] or '')):
            if topic==sub['topic_url'] and month:generate(worker,sub,month)
