import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from app.processing import Processing
from app.processing_worker import Worker
from app.organizer_apply import ApplyWorker
from app.organizer_prefetch import ImagePrefetch
from tests import test_organizer_apply as organizer_tests

class OrganizerPrefetchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.helper=organizer_tests.OrganizerApplyTests();self.addCleanup(self.helper.doCleanups)
        self.store,self.folder=self.helper.setup_store(self.root)
        for month in ('01','02','03'):self.helper.archive(self.folder/f'Example 2026-{month}.zip')
        self.plan=self.helper.preview(self.store,self.folder)
        self.broker=Processing(self.store.root);self.pair=self.broker.add('Fixture worker')
        config=self.store.config();config.update(processing_device=self.pair['worker']);self.store.atomic_write(self.store.config_path,config)
        self.remote=Worker(self.pair,Path(config['download_directory']),self.root/'scratch',root=self.store.root);self.remote.extraction_slots=3
        self.thread=threading.Thread(target=self.remote.run,daemon=True);self.thread.start();self.addCleanup(self.close)
        deadline=time.monotonic()+5
        while not self.broker.online(config['download_directory'],self.pair['worker'])['online']:
            if time.monotonic()>deadline:self.fail('Worker not ready')
            time.sleep(.05)
        self.job_id=self.helper.start(self.store)
    def close(self):self.remote.closing.set();self.thread.join(timeout=10)
    def test_multiple_release_extractions_overlap_and_only_main_worker_records(self):
        barrier=threading.Barrier(3);calls=[];actual=self.remote.package
        def execute(job):
            if job['action']=='extract':calls.append(job['id']);barrier.wait(timeout=10)
            return actual(job)
        with patch.object(self.remote,'package',side_effect=execute):ApplyWorker(self.store,self.job_id).execute()
        result=self.helper.job(self.store)
        self.assertEqual(len(calls),3);self.assertEqual(result['state'],'completed',result.get('message'))
        self.assertEqual(result['files_done'],3);self.assertEqual(result['releases_review'],0)
    def test_completed_prefetch_is_reused_and_does_not_move_or_record_sources(self):
        worker=ApplyWorker(self.store,self.job_id);worker.work.mkdir(parents=True)
        calls=[];actual=self.remote.package
        def execute(job):calls.append(job['action']);return actual(job)
        with patch.object(self.remote,'package',side_effect=execute):
            prefetch=ImagePrefetch(worker)
            try:
                for future in list(prefetch.futures.values()):future.result(timeout=15)
            finally:prefetch.close()
            self.assertEqual(len(list(self.folder.glob('*.zip'))),3)
            self.assertFalse(self.store.history.was_downloaded(100))
            ApplyWorker(self.store,self.job_id).execute()
        self.assertEqual(calls.count('extract'),3)
        self.assertEqual(self.helper.job(self.store)['files_done'],3)
    def test_stop_cancels_prefetch_without_publishing(self):
        entered=threading.Event();release=threading.Event();actual=self.remote.package
        def execute(job):
            if job['action']=='extract':entered.set();release.wait(5)
            return actual(job)
        with patch.object(self.remote,'package',side_effect=execute):
            running=threading.Thread(target=lambda:ApplyWorker(self.store,self.job_id).execute());running.start()
            try:
                self.assertTrue(entered.wait(5));(self.store.root/'data/organizer-stop').touch();release.set();running.join(10)
                self.assertFalse(running.is_alive())
            finally:release.set();running.join(10)
        self.assertEqual(self.helper.job(self.store)['state'],'stopped')
        self.assertEqual(len(list(self.folder.glob('*.zip'))),3)
        self.assertFalse(self.store.history.was_downloaded(100))
    def test_image_progress_does_not_reset_between_cards(self):
        worker=ApplyWorker(self.store,self.job_id);worker.image_begin('release',['analyze','render'])
        worker.image_advance('analyze',10,10);worker.image_advance('render',1,3)
        value=worker.job['image_work']['value'];self.assertLess(value,1)
        worker.image_advance('render',.5,3);self.assertEqual(worker.job['image_work']['value'],value)
        worker.image_advance('render',3,3);self.assertTrue(worker.job['image_work']['complete'])
