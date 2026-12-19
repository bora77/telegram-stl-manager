import json
from pathlib import Path
import tempfile
import io
import zipfile
import unittest
from unittest.mock import patch
from PIL import Image
from app.download_worker import Worker
from app.download_collages import generate,finish_ready
from app.collage_sets import read
from app.subscription_store import SubscriptionStore
from app.run_manager import current_run_warnings
from tests.test_support import configure_source


class DownloadCollageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=configure_source(Path(self.tmp.name));self.store=SubscriptionStore(self.root)
        self.base=self.root/'downloads';self.base.mkdir()
        self.store.atomic_write(self.store.config_path,{'revision':0,'download_directory':str(self.base)})
        self.sub={'creator':'Example','creator_folder':'Example','topic_url':'https://t.me/c/123456789/200'}
        self.directory=self.base/'Example'/'Example 2026-01';images=self.directory/'release_images';images.mkdir(parents=True)
        Image.new('RGB',(480,640),'red').save(images/'Model-front.jpg')
        self.worker=Worker.__new__(Worker);w=self.worker
        w.store=self.store;w.history=self.store.history;w.path=self.root/'data/run.json';w.batch='collage-test';w.pending=[];w.planned=[]
        w.run={'id':w.batch,'download_directory':str(self.base),'subscriptions':[self.sub],'warnings':[],'plan_version':1,'state':'downloading'}
        w.stopped=lambda:False
        self.add_record(1)

    def add_record(self,mid,state='downloaded'):
        w=self.worker;name=f'Example 2026-01.7z.{mid:03}'
        w.history.register(source_message_id=mid,creator='Example',topic_url=self.sub['topic_url'],filename=name,bytes_total=10,release_month='2026-01',batch_id=w.batch)
        with w.history.connect() as db:db.execute('UPDATE downloads SET state=? WHERE source_message_id=?',(state,mid))
        w.planned.append((self.sub,{'filename':name,'source_message_id':mid},'2026-01'))

    def test_creates_square_set_after_complete_month_and_keeps_existing(self):
        generate(self.worker,self.sub,'2026-01');manifest=read(self.directory)
        self.assertIsNotNone(manifest)
        data={f['filename']:(self.directory/f['filename']).read_bytes() for f in manifest['files']}
        for name in data:
            with Image.open(self.directory/name) as image:self.assertEqual(image.width,image.height)
        self.worker._collage_attempted=set();generate(self.worker,self.sub,'2026-01')
        self.assertEqual(data,{name:(self.directory/name).read_bytes() for name in data})

    def test_incomplete_parts_do_not_create_partial_collage(self):
        self.add_record(2,'queued')
        with patch('app.organizer_collages.create_missing') as create:generate(self.worker,self.sub,'2026-01');create.assert_not_called()
        self.assertFalse((self.directory/'.collage-set.json').exists())

    def test_empty_archives_use_telegram_images_then_create_collage(self):
        (self.directory/'release_images'/'Model-front.jpg').unlink()
        def fallback(job):
            Image.new('RGB',(640,480),'blue').save(self.directory/'release_images'/'Telegram-preview.jpg')
            return True
        with patch('app.download_collages.telegram_fallback',side_effect=fallback) as retrieve:
            generate(self.worker,self.sub,'2026-01');retrieve.assert_called_once()
        self.assertIsNotNone(read(self.directory))

    def test_existing_images_do_not_request_telegram_fallback(self):
        with patch('app.download_collages.telegram_fallback') as retrieve:
            generate(self.worker,self.sub,'2026-01');retrieve.assert_not_called()

    def test_manual_editor_draft_is_preserved(self):
        from app.collages import CollageStore
        c=CollageStore(self.store);opened=c.index('Example','Example 2026-01')
        draft={**opened['selection'],'release_id':opened['release']['id'],'revision':opened['revision']}
        saved=c.save_selection(draft)
        generate(self.worker,self.sub,'2026-01')
        entry=next(iter(self.worker.run['download_collage_jobs'].values()))
        self.assertEqual(entry['collage_results']['Example 2026-01']['state'],'draft')
        self.assertFalse((self.directory/'.collage-set.json').exists())

    def test_user_collage_with_unusual_filename_is_preserved(self):
        path=self.directory/'My own artwork.png';Image.new('RGB',(20,20),'green').save(path);before=path.read_bytes()
        generate(self.worker,self.sub,'2026-01')
        self.assertEqual(path.read_bytes(),before);self.assertFalse((self.directory/'.collage-set.json').exists())
        entry=next(iter(self.worker.run['download_collage_jobs'].values()))
        self.assertEqual(entry['collage_results']['Example 2026-01']['state'],'existing')

    def test_manual_platform_batch_draft_is_preserved(self):
        from app.collages import CollageStore
        c=CollageStore(self.store);opened=c.index('Example','Example 2026-01',batch={'id':'b'*64,'title':'Example addendum','number':1,'kind':'monthly'},batch_images=[{'path':str(self.directory/'release_images'/'Model-front.jpg')}])
        c.save_selection({**opened['selection'],'release_id':opened['release']['id'],'revision':opened['revision']})
        generate(self.worker,self.sub,'2026-01')
        self.assertFalse((self.directory/'.collage-set.json').exists())
        entry=next(iter(self.worker.run['download_collage_jobs'].values()))
        self.assertEqual(entry['collage_results']['Example 2026-01']['state'],'draft')

    def test_resume_uses_completed_run_records_without_downloading_again(self):
        self.worker.planned=[]
        with patch('app.organizer_collages.create_missing') as create:
            finish_ready(self.worker);create.assert_called_once()
        self.assertTrue(self.worker.history.was_downloaded(1))

    def test_failure_retains_download_and_warning_after_status_refresh(self):
        with patch('app.organizer_collages.create_missing',side_effect=ValueError('Renderer unavailable')):generate(self.worker,self.sub,'2026-01')
        self.assertTrue(self.worker.history.was_downloaded(1));current_run_warnings(self.worker.run,self.worker.history)
        self.assertTrue(any('Renderer unavailable' in x for x in self.worker.run['warnings']))

    def test_stop_preserves_partial_job_for_resume(self):
        def partial(adapter,month):
            adapter.job['collage_results'][month]={'exports':{'card':'saved-export'}};adapter.save()
            self.worker.stopped=lambda:True
            raise InterruptedError('Stopped')
        with patch('app.organizer_collages.create_missing',side_effect=partial),self.assertRaises(InterruptedError):generate(self.worker,self.sub,'2026-01')
        saved=json.loads(self.worker.path.read_text());self.assertEqual(next(iter(saved['download_collage_jobs'].values()))['collage_results']['Example 2026-01']['exports'],{'card':'saved-export'})

    def test_downloader_pipeline_extracts_and_automatically_saves_collages(self):
        from app import download_worker
        state=self.root/'telegram';state.mkdir();fixture=self.root/'fixture.zip'
        image=io.BytesIO();Image.new('RGB',(640,480),'blue').save(image,format='JPEG')
        with zipfile.ZipFile(fixture,'w') as archive:archive.writestr('Model/preview.jpg',image.getvalue());archive.writestr('model.stl',b'model')
        self.sub.update(download_scope='future',start_month='2026-01')
        self.store.atomic_write(self.worker.path,self.worker.run)
        topic=self.sub['topic_url']
        class FakeCLI:
            def list_files(self,*args,**kwargs):return [{'filename':'Example 2026-01.zip','source_message_id':2,'message_url':topic+'/2','bytes_total':fixture.stat().st_size}]
            def download(self,item,progress,*args,**kwargs):
                path=state/item['filename'];path.write_bytes(fixture.read_bytes());progress(path.stat().st_size,path.stat().st_size);return path
            def close(self):pass
        with patch.object(download_worker,'ROOT',self.root),patch.object(download_worker,'STATE',state),patch.object(download_worker,'TelegramCLI',return_value=FakeCLI()):
            Worker(self.worker.batch).execute()
        run=json.loads(self.worker.path.read_text())
        self.assertEqual(run['state'],'completed',run.get('warnings'))
        self.assertTrue(self.worker.history.was_downloaded(2));self.assertIsNotNone(read(self.directory))
