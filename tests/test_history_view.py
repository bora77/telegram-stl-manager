import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from app.history_view import HistoryView,completion_time
from app.file_delivery import DeliveryError
from app.subscription_store import SubscriptionStore
from tests.test_support import configure_source


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=configure_source(Path(self.tmp.name));self.store=SubscriptionStore(self.root)
        self.base=self.root/'downloads';self.base.mkdir()
        self.store.atomic_write(self.store.config_path,{'revision':0,'download_directory':str(self.base)})
        self.view=HistoryView(self.store,background=False)
        clock=patch('app.history_view.time.time',return_value=completion_time('2026-12-07 12:00:00'));clock.start();self.addCleanup(clock.stop)

    def record(self,number=1,artist='Artist',month='2026-11',state='downloaded',origin='download',receipt=None):
        directory=self.base/artist/(artist+' '+month)
        with self.store.history.connect() as db:
            db.execute('INSERT INTO downloads(source_chat_id,source_message_id,creator,topic_url,filename,release_month,state,bytes_total,original_destination,origin,storage_receipt) VALUES(?,?,?,?,?,?,?,?,?,?,?)',('1',number,artist,'fixture','models.zip',month,state,123,str(directory/'models.zip'),origin,json.dumps(receipt) if receipt else None))
            db.execute("UPDATE downloads SET completed_at='2026-12-01 12:00:00' WHERE source_message_id=?",(number,))
        return directory

    def test_slow_storage_does_not_block_history_and_background_work_is_shared(self):
        import threading,time
        self.record();view=HistoryView(self.store);release=threading.Event();started=threading.Event()
        def slow(*args):started.set();release.wait(5);return [],'No saved collage'
        try:
            with patch.object(view,'gallery',side_effect=slow) as gallery:
                before=time.monotonic();result=view.view({})
                self.assertLess(time.monotonic()-before,1);self.assertTrue(result['gallery_pending'])
                self.assertTrue(started.wait(1));view.view({});self.assertEqual(gallery.call_count,1)
                release.set();view.pool.shutdown(wait=True)
                self.assertFalse(view.view({})['gallery_pending'])
        finally:release.set();view.pool.shutdown(wait=True)

    def test_thumbnail_is_small_and_full_image_remains_available(self):
        import io
        from PIL import Image
        directory=self.record();directory.mkdir(parents=True)
        path=directory/'collage.jpg';Image.new('RGB',(2400,2400),'red').save(path)
        view=HistoryView(self.store)
        try:
            view.view({});view.pool.shutdown(wait=True)
            image=view.view({})['groups'][0]['collages'][0]
            data,mime=view.thumbnail(image['id']);self.assertEqual(mime,'image/jpeg')
            with Image.open(io.BytesIO(data)) as thumb:self.assertLessEqual(max(thumb.size),240)
            self.assertLess(len(data),len(path.read_bytes())/5)
            self.assertEqual(view.image(image['id'])[0],path.read_bytes())
        finally:view.pool.shutdown(wait=True)

    def test_completed_history_survives_missing_storage_and_excludes_failed(self):
        self.record();self.record(2,state='failed');self.record(3,artist='Other',origin='organizer')
        with patch('app.history_view.mount_identity',side_effect=DeliveryError('offline')):
            result=self.view.view({})
        self.assertEqual(result['total'],1);self.assertFalse(result['storage_available'])
        self.assertEqual([g['sources'] for g in result['groups']],[['Telegram']])
        with self.store.history.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM downloads WHERE source_message_id=3").fetchone()[0],'downloaded')

    def test_organizing_old_download_does_not_make_it_recent(self):
        self.record();self.record(2,origin='organizer')
        with self.store.history.connect() as db:
            db.execute("UPDATE downloads SET completed_at='2025-01-01 12:00:00' WHERE source_message_id=1")
        self.assertEqual(self.view.view({'source':['Telegram']})['total'],0)

    def test_visible_collages_and_modal_image_are_read_only(self):
        directory=self.record();directory.mkdir(parents=True)
        picture=directory/'Artist - 2026-11 - Model.jpg';picture.write_bytes(b'\xff\xd8example')
        result=self.view.view({});gallery=result['groups'][0]['collages'];self.assertEqual(len(gallery),1)
        self.assertEqual(self.view.image(gallery[0]['id']),(picture.read_bytes(),'image/jpeg'))
        before=self.store.history.path.read_bytes();self.view.view({});self.assertEqual(before,self.store.history.path.read_bytes())
        picture.unlink();picture.symlink_to(self.root/'private.jpg')
        with self.assertRaises(ValueError):self.view.image(gallery[0]['id'])

    def test_renamed_storage_receipts_and_provider_records_share_month(self):
        directory=self.base/'Artist'/'Artist 2026-11'
        self.record(receipt={'outputs':[{'destination':str(directory/'renamed.7z'),'size':88}]})
        provider=self.root/'data/mmf';provider.mkdir(exist_ok=True)
        with sqlite3.connect(provider/'manager.sqlite3') as db:
            db.execute('CREATE TABLE completed(key TEXT PRIMARY KEY,data TEXT)')
            for index in range(2):
                item={'creator':'Artist alias','creator_id':1,'object_id':2,'archive_id':3,'folder':'Artist','release_folder':'Artist 2026-11','release_month':'2026-11','filename':'supported.zip','size':20+index,'completed_at':index}
                db.execute('INSERT INTO completed VALUES(?,?)',(str(index),json.dumps(item)))
        result=self.view.view({});self.assertEqual(result['total'],1)
        row=result['groups'][0];self.assertEqual(row['sources'],['MMF','Telegram']);self.assertEqual(row['bytes'],109);self.assertEqual(len(row['files']),2)

    def test_pagination_filters_and_unknown_image_ids(self):
        for i in range(25):self.record(i+1,artist=f'Artist {i:02}')
        result=self.view.view({'page':['1']});self.assertEqual(len(result['groups']),5);self.assertEqual(result['pages'],2)
        self.assertEqual(self.view.view({'q':['Artist 24'],'month':['2026-11']})['total'],1)
        self.assertEqual(self.view.view({'source':['MMF']})['total'],0)
        with self.assertRaises(ValueError):self.view.image('../secret')

    def test_paths_outside_base_never_offer_images(self):
        directory=self.record(receipt={'outputs':[{'destination':str(self.root/'private'/'outside.zip'),'size':12}]})
        self.assertEqual(self.view.view({})['groups'][0]['collages'],[])

    def test_organizer_gallery_is_scoped_to_current_preview_without_history_scan(self):
        directory=self.record(month='2021-01');directory.mkdir(parents=True)
        image=directory/'My own collage.jpg';image.write_bytes(b'\xff\xd8example')
        plan={'id':'preview','base':str(self.base),'creator':'Artist','creator_folder':'Artist','files':[{'month':'2021-01','release_directory':'Artist 2021-01'}]}
        self.store.atomic_write(self.root/'data/organizer-plan.json',plan)
        with patch.object(self.view,'catalogue',side_effect=AssertionError('Must not scan history')):
            gallery=self.view.organizer_gallery('preview','Artist 2021-01')
        self.assertEqual(len(gallery['collages']),1)
        self.assertFalse(gallery['has_images'])
        extracted=directory/'release_images';extracted.mkdir();(extracted/'preview.jpg').write_bytes(b'\xff\xd8example')
        self.assertTrue(self.view.organizer_gallery('preview','Artist 2021-01')['has_images'])
        self.assertEqual(self.view.image(gallery['collages'][0]['id'])[0],image.read_bytes())
        for id,release in [('old-preview','Artist 2021-01'),('preview','Artist 2021-02'),('preview','../secret')]:
            with self.assertRaises(ValueError):self.view.organizer_gallery(id,release)

    def test_recent_feed_uses_download_time_and_keeps_multiple_recent_releases(self):
        self.record(1,artist='Alpha',month='2026-11')
        self.record(2,artist='Alpha',month='2026-09')
        self.record(3,artist='Zulu',month='2026-10')
        self.record(4,artist='Old artist',month='2026-11')
        self.record(5,artist='Unknown date',month='2026-11')
        with self.store.history.connect() as db:
            for number,date in [(1,'2026-12-01 12:00:00'),(2,'2026-12-03 12:00:00'),(3,'2026-12-04 12:00:00'),(4,'2026-11-06 12:00:00'),(5,None)]:
                db.execute('UPDATE downloads SET completed_at=? WHERE source_message_id=?',(date,number))
        groups=self.view.view({})['groups']
        self.assertEqual([(g['artist'],g['release']) for g in groups],[('Zulu','2026-10'),('Alpha','2026-09'),('Alpha','2026-11')])
        self.assertGreater(groups[0]['completed_at'],groups[1]['completed_at'])
        self.assertEqual(self.view.view({'month':['2026-11']})['total'],1)

    def test_epochs_and_sqlite_dates_use_the_same_utc_order(self):
        value=completion_time('2026-12-01 10:00:00')
        self.assertEqual(value,completion_time('2026-12-01T10:00:00Z'))
        self.assertEqual(value,completion_time(str(value)))
        for invalid in [None,'','unknown',float('nan'),float('inf')]:self.assertEqual(completion_time(invalid),0)

    def test_exact_30_day_boundary_and_future_dates(self):
        self.record(1,artist='At boundary');self.record(2,artist='Too old');self.record(3,artist='Future')
        with self.store.history.connect() as db:
            for number,date in [(1,'2026-11-07 12:00:00'),(2,'2026-11-07 11:59:59'),(3,'2026-12-08 12:00:00')]:db.execute('UPDATE downloads SET completed_at=? WHERE source_message_id=?',(date,number))
        self.assertEqual([g['artist'] for g in self.view.view({})['groups']],['At boundary'])
