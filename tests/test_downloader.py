from tests.test_support import configure_source
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
import fcntl
import time
from unittest.mock import patch
from app.release_rules import release_month, in_scope, first_month, baseline_month
from app.file_delivery import deliver, DeliveryError, release_lock
from app.subscription_store import SubscriptionStore

class DownloaderTests(unittest.TestCase):
    def test_history_reader_does_not_block_completed_download_commit(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as temp:
            store=SubscriptionStore(configure_source(Path(temp)))
            row=store.history.register(source_message_id=201,creator='Example',topic_url='https://t.me/c/123456789/200',filename='file.zip',bytes_total=10)
            reader=sqlite3.connect(store.history.path)
            try:
                self.assertEqual(reader.execute('PRAGMA journal_mode').fetchone()[0],'wal')
                reader.execute('BEGIN');reader.execute('SELECT * FROM downloads').fetchall()
                start=time.monotonic()
                store.history.complete(row['id'],destination=Path(temp)/'file.zip',verified_size=10,sha256='a'*64)
                self.assertLess(time.monotonic()-start,1)
                self.assertTrue(store.history.was_downloaded(201))
                self.assertEqual(reader.execute('SELECT state FROM downloads').fetchone()[0],'queued')
            finally:reader.rollback();reader.close()

    def test_resumed_success_removes_transfer_errors_from_legacy_scan_warnings(self):
        from app.run_manager import current_run_warnings,update_run_outcome
        with tempfile.TemporaryDirectory() as tmp:
            store=SubscriptionStore(configure_source(Path(tmp)))
            row=store.history.register(source_message_id=201,creator='Example',topic_url='https://t.me/c/123456789/200',filename='Example.7z',bytes_total=10,release_month='2026-01',batch_id='resume')
            old='Example · Example.7z: Not enough local staging space.'
            run={'id':'resume','plan_version':1,'state':'needs_review','resume_requested':True,'warnings':[old],'scan_warnings':[old]}
            with store.history.connect() as db:db.execute("UPDATE downloads SET state='paused',error='Not enough local staging space.' WHERE id=?",(row['id'],))
            current_run_warnings(run,store.history)
            self.assertEqual(run['warnings'],[old]);self.assertEqual(run['scan_warnings'],[])
            store.history.complete(row['id'],destination=Path(tmp)/'done.7z',verified_size=10,sha256='a'*64)
            run['scan_warnings']=[old]
            current_run_warnings(run,store.history);update_run_outcome(run,store.history)
            self.assertEqual(run['warnings'],[]);self.assertEqual(run['state'],'completed')
            genuine='Another artist: connection failed during checking.'
            run['scan_warnings']=[old,genuine]
            current_run_warnings(run,store.history)
            self.assertEqual(run['warnings'],[genuine])

    def test_kronos_accepts_exact_short_or_full_host_only(self):
        import os
        from types import SimpleNamespace
        from app.file_delivery import mount_identity
        device=Path('/').stat().st_dev;number=f'{os.major(device)}:{os.minor(device)}'
        guard=unittest.mock.Mock()
        guard.read_text.return_value=json.dumps([{'path':'/mnt/kronos-stl','sources':['//kronos/STL','//kronos.fritz.box/STL'],'fstype':'cifs'}])
        mock_guard=patch('app.file_delivery.MOUNT_GUARDS',guard);mock_guard.start();self.addCleanup(mock_guard.stop)
        for source,kind,accepted in (('//kronos/STL','cifs',True),('//kronos.fritz.box/STL','cifs',True),('//other/STL','cifs',False),('//kronos.fritz.box/other','cifs',False),('//kronos.fritz.box/STL','ext4',False)):
            with self.subTest(source=source,kind=kind),patch('app.file_delivery.Path.resolve',return_value=Path('/mnt/kronos-stl')),patch('app.file_delivery.Path.stat',return_value=SimpleNamespace(st_dev=device)),patch('app.file_delivery.subprocess.check_output',return_value=json.dumps({'filesystems':[{'target':'/mnt/kronos-stl','source':source,'fstype':kind,'maj:min':number}]})):
                if accepted:self.assertEqual(mount_identity('/mnt/kronos-stl')[1],source)
                else:
                    with self.assertRaises(DeliveryError):mount_identity('/mnt/kronos-stl')

    def test_mount_identity_selects_actual_device_below_automount(self):
        import os
        from app.file_delivery import mount_identity
        with tempfile.TemporaryDirectory() as temp:
            device=Path(temp).stat().st_dev;number=f'{os.major(device)}:{os.minor(device)}'
            smb={'target':temp,'source':'//kronos/STL','fstype':'cifs','maj:min':number}
            wrapper={'target':temp,'source':'systemd-1','fstype':'autofs','maj:min':'999:999'}
            for entries in ([wrapper,smb],[smb,wrapper]):
                with patch('app.file_delivery.subprocess.check_output',return_value=json.dumps({'filesystems':entries})):
                    self.assertEqual(mount_identity(temp),(temp,'//kronos/STL','cifs',device))
            for entries in ([wrapper],[{**smb,'maj:min':'999:998'}]):
                with patch('app.file_delivery.subprocess.check_output',return_value=json.dumps({'filesystems':entries})):
                    with self.assertRaises(DeliveryError):mount_identity(temp)

    def test_worker_status_and_stop_controls_are_independent(self):
        from app.folder_organizer import Organizer
        from app.organizer_apply import application_status
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store=SubscriptionStore(configure_source(root))
            store.atomic_write(store.runs.path,{'state':'downloading','message':'test'})
            store.atomic_write(root/'data/organizer-plan.json',{'state':'scanning','heartbeat':time.time()-100})
            store.atomic_write(root/'data/organizer-apply.json',{'state':'running','heartbeat':time.time()-100,'groups':[]})
            with (root/'data/worker.lock').open('a') as download,(root/'data/organizer-worker.lock').open('a') as organizer:
                fcntl.flock(download,fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.assertEqual(store.runs.status()['state'],'downloading')
                self.assertEqual(Organizer(store).status()['state'],'interrupted')
                self.assertEqual(application_status(store)['state'],'interrupted')
                fcntl.flock(download,fcntl.LOCK_UN);fcntl.flock(organizer,fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.assertEqual(store.runs.status()['state'],'interrupted')
                self.assertEqual(application_status(store)['state'],'running')
            store.runs.stop()
            self.assertTrue((root/'data/stop-request').exists());self.assertFalse((root/'data/organizer-stop').exists())
            (root/'data/stop-request').unlink();Organizer(store).stop()
            self.assertTrue((root/'data/organizer-stop').exists());self.assertFalse((root/'data/stop-request').exists())

    def test_bandwidth_counts_live_downloads_and_excludes_processing(self):
        with tempfile.TemporaryDirectory() as temp:
            store=SubscriptionStore(configure_source(temp))
            files=[{'state':'downloading','download_finished_at':None,'download_speed_bps':15e6},
                   {'state':'downloading','download_finished_at':None,'download_speed_bps':14e6},
                   {'state':'downloading','download_finished_at':'finished','download_speed_bps':30e6},
                   {'state':'queued','download_finished_at':None,'download_speed_bps':30e6}]
            with patch.object(store.history,'queue',return_value={'files':files}),patch.object(store.runs,'status',return_value={'id':'batch','state':'downloading'}):
                status=store.queue()['bandwidth']
                self.assertEqual(status,{'target_mbps':28,'speed_bps':29e6,'active_files':2})
            for phase in ('extracting','copying','stopped'):
                with patch.object(store.history,'queue',return_value={'files':files}),patch.object(store.runs,'status',return_value={'id':'batch','state':phase}):
                    self.assertEqual(store.queue()['bandwidth'],{'target_mbps':28,'speed_bps':None,'active_files':0})

    def test_adaptive_speed_stays_visible_during_processing_and_ignores_old_batches(self):
        with tempfile.TemporaryDirectory() as temp:
            store=SubscriptionStore(configure_source(temp))
            status={'batch_id':'batch','active':True,'target_mbps':28,'transfers':[
                {'phase':'downloading','speed_bps':9e6},{'phase':'downloading','speed_bps':19e6},
                {'phase':'verifying','speed_bps':20e6}]}
            store.atomic_write(store.root/'data/download-scheduler.json',status)
            run={'id':'batch','state':'extracting','adaptive_scheduler':True}
            with patch.object(store.history,'queue',return_value={'files':[]}),patch.object(store.runs,'status',return_value=run):
                result=store.queue();self.assertIsNotNone(result['scheduler'])
                self.assertEqual(result['bandwidth'],{'target_mbps':28,'speed_bps':28e6,'active_files':2})
                run['id']='another-batch';self.assertIsNone(store.queue()['scheduler'])
                run.update(id='batch',state='stopped');self.assertIsNone(store.queue()['scheduler'])

    def test_waiting_on_same_month_can_stop_without_releasing_other_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);cancelled=False
            def waiting():
                nonlocal cancelled
                cancelled=True
            with release_lock(root,root,'Example','2026-09'):
                with release_lock(root,root,'Example','2026-10'):pass
                with self.assertRaisesRegex(DeliveryError,'Stopped'):
                    with release_lock(root,root,'example','2026-09',lambda:cancelled,waiting):self.fail('Concurrent owner entered')
                with self.assertRaisesRegex(DeliveryError,'Stopped'):
                    with release_lock(root,root,'Example','2026-09',lambda:cancelled):self.fail('Other owner lost its lock')
            with release_lock(root,root,'Example','2026-09'):pass

    def test_release_month_not_posting_month_and_parts(self):
        self.assertEqual(release_month('Atlan Forge - 2026-07.7z.002'),'2026-07')
        self.assertEqual(release_month('Atlan Forge - 24-07 - Loyalty.7z.001'),'2024-07')
        self.assertEqual(release_month('Atlan Forge - 24-07.7z.001'),'2024-07')
        self.assertIsNone(release_month('Archive part 001.7z.002'))
        self.assertEqual(release_month('Example September 2026.zip'),'2026-09')
        self.assertEqual(release_month('Atlan Forge - September 2024.7z'),'2024-09')
        self.assertIsNone(release_month('Example 2024.7z'))
        self.assertEqual(release_month('Example 2026-August.rar'),'2026-08')
        self.assertIsNone(release_month('Loyalty.7z'))
        self.assertIsNone(release_month('2026-07 and 2026-08.zip'))
        for filename,expected in [('Example 02-22.zip','2022-02'),('Example 09.22.rar','2022-09'),
                                  ('Example_03_23_release.zip','2023-03'),('Example 01-02.zip',None),
                                  ('Example 00-22.zip',None),('Example 13-22.zip',None)]:
            with self.subTest(filename=filename):self.assertEqual(release_month(filename),expected)
        for filename,expected in [('Example 01-2023.zip','2023-01'),('Example 09.2022.rar','2022-09'),
                                  ('Example_03_2023_Release.zip','2023-03'),('Example 04-2023 - April 23.zip','2023-04'),
                                  ('Example 2023-01.zip','2023-01'),('Example 3_2023.zip','2023-03'),
                                  ('Example 13-2023.zip',None),('Example 00.2022.zip',None),
                                  ('Example 103_2023.zip',None),('Example 03_20230.zip',None),
                                  ('Example 01-2023 and 02-2023.zip',None)]:
            with self.subTest(filename=filename):self.assertEqual(release_month(filename),expected)
        sub={'download_scope':'future','start_month':'2026-09'}
        self.assertTrue(in_scope(sub,'2026-09'))
        self.assertTrue(in_scope(sub,'2026-10'))
        self.assertFalse(in_scope(sub,'2026-08'))
        self.assertEqual(first_month('2026-08-31T22:30:00+00:00'),'2026-09')
        self.assertEqual(baseline_month('2026-09-12T12:00:00+00:00'),'2026-08')
        self.assertEqual(baseline_month('2026-01-12T12:00:00+00:00'),'2025-12')
    def test_verified_delivery_does_not_overwrite_or_delete_source(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp);source=base/'source.zip';source.write_bytes(b'valid test data')
            target,size,checksum=deliver(source,base,'Example','2026-09','file.zip')
            self.assertEqual(target.read_bytes(),source.read_bytes())
            self.assertTrue(source.exists()) # worker deletes only after DB commit
            self.assertEqual(deliver(source,base,'Example','2026-09','file.zip')[2],checksum)
            source.write_bytes(b'different')
            with self.assertRaises(DeliveryError):deliver(source,base,'Example','2026-09','file.zip')
            self.assertEqual(target.read_bytes(),b'valid test data')
    def test_interrupted_delivery_keeps_source(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp);source=base/'source.zip';source.write_bytes(b'valid test data')
            def cancel(*_):raise RuntimeError('cancel')
            with self.assertRaises(RuntimeError):deliver(source,base,'Example','2026-09','file.zip',cancel)
            self.assertTrue(source.exists())
            self.assertFalse((base/'Example/2026-09/file.zip').exists())
            self.assertEqual(list((base/'Example/2026-09').iterdir()),[])
    def test_mount_change_keeps_source(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp);source=base/'source.zip';source.write_bytes(b'test')
            with patch('app.file_delivery.mount_identity',side_effect=[('nas',1),('local',2)]),self.assertRaises(DeliveryError):deliver(source,base,'Example','2026-09','file.zip')
            self.assertTrue(source.exists())
    def test_saving_or_reading_does_not_start_a_worker(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            store=SubscriptionStore(configure_source(temp))
            self.assertEqual(store.queue()['worker_state'],'idle')
            self.assertFalse(store.queue()['can_start'])
            with self.assertRaises(ValueError):store.runs.start({'revision':0,'config_revision':0})
            launch.assert_not_called()
    def test_manual_start_snapshots_saved_settings_and_blocks_double_click(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            store=SubscriptionStore(configure_source(temp))
            store.atomic_write(store.path,{'version':2,'revision':1,'saved_at':'2026-09-12T12:00:00+00:00','subscriptions':[{'topic_url':'https://t.me/c/123456789/200','download_scope':'future'}]})
            run=store.runs.start({'revision':1,'config_revision':0})
            self.assertEqual(run['subscriptions'][0]['start_month'],'2026-08')
            launch.assert_called_once()
            with self.assertRaises(FileExistsError):store.runs.start({'revision':1,'config_revision':0})
            store.runs.stop();self.assertTrue((Path(temp)/'data/stop-request').exists())

if __name__=='__main__':unittest.main()

class ResumeTests(unittest.TestCase):
    def setUp(self):
        # These fixtures simulate attachment transfer, not Telegram photo lookup.
        self.enterContext(patch('app.download_collages.telegram_fallback',return_value=False))

    def finish_fake_transfer(self,store,root,transfers):
        def transfer(sub,item,month):
            transfers.append(item['source_message_id'])
            row=store.history.register(source_message_id=item['source_message_id'],creator=sub['creator'],topic_url=sub['topic_url'],filename=item['filename'],bytes_total=item['bytes_total'])
            store.history.complete(row['id'],destination=str(root/'delivered'/item['filename']),verified_size=item['bytes_total'],sha256='0'*64)
        return transfer

    def test_saved_queue_skips_direct_images_without_rescanning_or_claiming_downloads(self):
        from app import download_worker
        from app.download_plan import DownloadPlan
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store,state,run=self.fixture(root);a,b=run['subscriptions'];transfers=[]
            archive=self.item(a,201);pending={**self.item(a,202),'filename':'Example A 2026-09.JPG'}
            finished={**self.item(a,203),'filename':'Example A 2026-09.png'}
            typed={**self.item(b,301),'filename':'Example B 2026-09 preview','mime_type':'image/jpeg'}
            rows={}
            for item in (pending,finished):
                rows[item['source_message_id']]=store.history.register(source_message_id=item['source_message_id'],creator=a['creator'],topic_url=a['topic_url'],filename=item['filename'],bytes_total=item['bytes_total'],batch_id=run['id'])
            store.history.complete(rows[203]['id'],destination=str(root/'existing-image.png'),verified_size=123,sha256='0'*64)
            plan=DownloadPlan(store,run)
            for sub,items in ((a,[archive,pending,finished]),(b,[typed])):
                plan.save(sub,[{'item':item,'month':'2026-09'} for item in items],{'creator':sub['creator'],'eligible_files':len(items)},[])
            class CLI:
                def list_files(inner,*args,**kwargs):raise AssertionError('Saved artist checks must be reused')
                def close(inner):pass
            with patch.object(download_worker,'ROOT',root),patch.object(download_worker,'STATE',state),patch.object(download_worker,'TelegramCLI',return_value=CLI()),patch.object(download_worker.Worker,'transfer',side_effect=self.finish_fake_transfer(store,root,transfers)):
                worker=download_worker.Worker(run['id']);worker.execute()
            self.assertEqual(worker.run['state'],'completed',worker.run['message']);self.assertEqual(transfers,[201])
            self.assertEqual(sum(r['ignored_images'] for r in worker.run['creator_results']),3)
            with store.history.connect() as db:
                excluded=dict(db.execute('SELECT * FROM downloads WHERE id=?',(rows[202]['id'],)).fetchone())
                kept=dict(db.execute('SELECT * FROM downloads WHERE id=?',(rows[203]['id'],)).fetchone())
                self.assertIsNone(db.execute('SELECT * FROM downloads WHERE source_message_id=301').fetchone())
            self.assertEqual(excluded['state'],'paused');self.assertEqual(excluded['batch_id'],'excluded-images-'+run['id']);self.assertIn('excluded',excluded['error'])
            self.assertEqual(kept['state'],'downloaded');self.assertEqual(kept['batch_id'],run['id'])
            self.assertEqual(store.history.queue(run['id'])['total_files'],2)

    def test_new_scan_skips_image_documents_before_month_review_or_download_registration(self):
        from app import download_worker
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store,state,run=self.fixture(root);transfers=[]
            class CLI:
                def list_files(inner,topic,*args,**kwargs):
                    sub=next(s for s in run['subscriptions'] if s['topic_url']==topic)
                    mid=201 if sub==run['subscriptions'][0] else 301
                    return [self.item(sub,mid),{**self.item(sub,mid+1),'filename':'undated-preview.JPEG'},{**self.item(sub,mid+2),'filename':'unnamed preview','mime_type':'image/png'}]
                def close(inner):pass
            with patch.object(download_worker,'ROOT',root),patch.object(download_worker,'STATE',state),patch.object(download_worker,'TelegramCLI',return_value=CLI()),patch.object(download_worker.Worker,'transfer',side_effect=self.finish_fake_transfer(store,root,transfers)):
                worker=download_worker.Worker(run['id']);worker.execute()
            self.assertEqual(worker.run['state'],'completed',worker.run['message']);self.assertEqual(transfers,[201,301])
            self.assertEqual(worker.run['warnings'],[]);self.assertEqual(sum(r['ignored_images'] for r in worker.run['creator_results']),4)
            self.assertEqual(store.history.queue(run['id'])['total_files'],2)

    def fixture(self, root):
        store=SubscriptionStore(configure_source(root));base=root/'destination';base.mkdir()
        state=root/'telegram';state.mkdir()
        subs=[{'creator':name,'creator_folder':name,'topic_url':f'https://t.me/c/123456789/{topic}',
               'download_scope':'from_month','start_month':'2026-09'} for name,topic in [('Example A',200),('Example B',300)]]
        run={'id':'resume-test','state':'starting','started_at':'2026-09-12T12:00:00+00:00','subscriptions':subs,
             'download_directory':str(base),'warnings':[],'creators_done':0,'plan_version':1}
        store.atomic_write(store.runs.path,run)
        store.atomic_write(store.config_path,{'revision':1,'download_directory':str(base),'server_speed_threshold_mbps':20})
        return store,state,run

    def item(self, sub, mid):
        return {'filename':sub['creator']+' 2026-09.zip','source_message_id':mid,'topic_url':sub['topic_url'],
                'message_url':sub['topic_url']+'/'+str(mid),'bytes_total':123,'dc_id':4,'document_id':mid+1000}

    def test_scheduled_resume_rechecks_stop_and_failure_identity_under_run_lock(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            root=Path(temp);store,state,run=self.fixture(root)
            run.update(state='failed',finished_at='2026-09-12T13:00:00+00:00')
            store.atomic_write(store.runs.path,run)
            sub=run['subscriptions'][0]
            row=store.history.register(source_message_id=201,creator=sub['creator'],topic_url=sub['topic_url'],filename='test.zip',bytes_total=123,batch_id=run['id'])
            with store.history.connect() as db:db.execute("UPDATE downloads SET state='paused',error='Telegram service disconnected' WHERE id=?",(row['id'],))
            payload={'run_id':run['id'],'scheduled_retry_for':run['finished_at']}
            store.runs.stop()
            with self.assertRaises(FileExistsError):store.runs.resume(payload)
            launch.assert_not_called()
            (root/'data/stop-request').unlink()
            with self.assertRaises(FileExistsError):store.runs.resume({**payload,'scheduled_retry_for':'old'})
            launch.assert_not_called()
            result=store.runs.resume(payload)
            self.assertEqual(result['id'],run['id']);self.assertEqual(result['subscriptions'],run['subscriptions'])
            self.assertTrue(result['resume_requested']);launch.assert_called_once()
            with self.assertRaises(FileExistsError):store.runs.resume(payload)
            launch.assert_called_once()

    def test_resume_keeps_batch_and_saved_selection_with_current_server_settings(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            root=Path(temp);store,state,run=self.fixture(root)
            run.update(state='stopped',finished_at='2026-09-12T13:00:00+00:00')
            store.atomic_write(store.runs.path,run);store.runs.stop()
            # A later subscription edit must not change this saved run.
            store.atomic_write(store.path,{'revision':2,'subscriptions':[]})
            resumed=store.runs.resume({'run_id':run['id']})
            self.assertEqual(resumed['id'],run['id']);self.assertEqual(resumed['subscriptions'],run['subscriptions'])
            self.assertEqual(resumed['config']['server_speed_threshold_mbps'],20)
            self.assertEqual(resumed['resume_count'],1);self.assertNotIn('finished_at',resumed)
            self.assertFalse((root/'data/stop-request').exists());launch.assert_called_once()
            self.assertEqual(store.runs.status()['state'],'starting') # fresh grace, despite old started_at
            with self.assertRaises(FileExistsError):store.runs.resume({'run_id':run['id']})
            launch.assert_called_once()

    def corrupt_fixture(self,root):
        from app.download_plan import DownloadPlan
        store,state,run=self.fixture(root);sub=run['subscriptions'][0];item=self.item(sub,201)
        row=store.history.register(source_message_id=201,creator=sub['creator'],topic_url=sub['topic_url'],
            filename=item['filename'],bytes_total=item['bytes_total'],release_month='2026-09',batch_id=run['id'])
        with store.history.connect() as db:
            db.execute("UPDATE downloads SET state='paused',error='ERROR: Data Error : inner.zip',bytes_downloaded=bytes_total,download_finished_at='finished' WHERE id=?",(row['id'],))
        run.update(state='needs_review');store.atomic_write(store.runs.path,run)
        DownloadPlan(store,run).save(sub,[{'item':item,'month':'2026-09'}],{'creator':sub['creator']},[])
        staging=state/'staging'/str(row['id']);staging.mkdir(parents=True)
        (staging/item['filename']).write_bytes(b'corrupt archive');(staging/'receipt.json').write_text('{}')
        cli=root/'cli';cache=cli/'transfers'/'201';cache.mkdir(parents=True)
        (cache/'payload.part').write_bytes(b'cached bad bytes');(cache/'complete.json').write_text('{}')
        return store,state,cli,run,item,row,staging,cache

    def test_corrupt_redownload_preserves_old_copies_and_resets_both_caches(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            root=Path(temp);store,state,cli,run,item,row,staging,cache=self.corrupt_fixture(root)
            self.assertTrue(store.queue()['files'][0]['corrupt_archive'])
            with patch('app.telegram_cli.STATE',state),patch('app.telegram_cli.CLI_STATE',cli):
                result=store.runs.resume({'run_id':run['id'],'redownload_ids':[row['id']]})
            self.assertEqual(result['id'],run['id']);launch.assert_called_once()
            self.assertFalse(staging.exists());self.assertFalse(cache.exists())
            backups=[Path(p) for p in result['redownloads'][-1]['backups']]
            self.assertEqual((backups[0]/item['filename']).read_bytes(),b'corrupt archive')
            self.assertEqual((backups[1]/'payload.part').read_bytes(),b'cached bad bytes')
            fresh=store.history.queue(run['id'])['files'][0]
            self.assertEqual((fresh['state'],fresh['bytes_downloaded'],fresh['download_finished_at']),('queued',0,None))
            self.assertFalse(store.history.was_downloaded(201))

    def test_restart_from_zero_accepts_transfer_error_and_resets_caches(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            root=Path(temp);store,state,cli,run,item,row,staging,cache=self.corrupt_fixture(root)
            with store.history.connect() as db:
                db.execute("UPDATE downloads SET error='LOCATION_INVALID',download_finished_at=NULL WHERE id=?",(row['id'],))
            with patch('app.telegram_cli.STATE',state),patch('app.telegram_cli.CLI_STATE',cli):
                result=store.runs.resume({'run_id':run['id'],'restart_ids':[row['id']]})
            launch.assert_called_once()
            self.assertEqual(result['restart_progress_ids'],[row['id']])
            other=store.history.register(source_message_id=202,creator=run['subscriptions'][0]['creator'],topic_url=run['subscriptions'][0]['topic_url'],filename='done.zip',bytes_total=100,release_month='2026-09',batch_id=run['id'])
            with store.history.connect() as db:db.execute("UPDATE downloads SET state='downloaded',bytes_downloaded=100 WHERE id=?",(other['id'],))
            q=store.history.queue(run['id'],progress_ids=result['restart_progress_ids'])
            self.assertEqual(q['total_files'],1);self.assertEqual(q['completed_files'],0)
            self.assertEqual(q['bytes_downloaded'],0)
            self.assertTrue(any(r['id']==other['id'] for r in q['recent_completed']))
            self.assertFalse(cache.exists());self.assertFalse(staging.exists())
            fresh=store.history.queue(run['id'])['files'][0]
            self.assertEqual(fresh['bytes_downloaded'],0)
            self.assertIsNone(fresh['error'])
            with store.history.connect() as db:db.execute("UPDATE downloads SET state='downloaded' WHERE id=?",(row['id'],))
            with self.assertRaises(ValueError):store.runs.corrupt_rows(run,[row['id']],require_corrupt=False)

    def test_restart_unfinished_skips_completed_files(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen'):
            root=Path(temp);store,state,cli,run,item,row,staging,cache=self.corrupt_fixture(root)
            sub=run['subscriptions'][0]
            other=store.history.register(source_message_id=202,creator=sub['creator'],topic_url=sub['topic_url'],filename='done.zip',bytes_total=100,release_month='2026-09',batch_id=run['id'])
            with store.history.connect() as db:db.execute("UPDATE downloads SET state='downloaded',bytes_downloaded=100 WHERE id=?",(other['id'],))
            with patch('app.telegram_cli.STATE',state),patch('app.telegram_cli.CLI_STATE',cli):
                result=store.runs.resume({'run_id':run['id'],'restart_unfinished':True})
            self.assertEqual(result['restart_progress_ids'],[row['id']])
            self.assertTrue(store.history.was_downloaded(202))
            q=store.history.queue(run['id'],progress_ids=result['restart_progress_ids'])
            self.assertEqual((q['bytes_downloaded'],q['completed_files'],q['total_files']),(0,0,1))

    def test_mark_broken_release_skips_current_uploads_and_retains_files(self):
        with tempfile.TemporaryDirectory() as temp:
            store,state,cli,run,item,row,staging,cache=self.corrupt_fixture(Path(temp))
            with store.history.connect() as db:db.execute("UPDATE downloads SET error='Missing volume' WHERE id=?",(row['id'],))
            other=store.history.register(source_message_id=202,creator='Example',topic_url=item['topic_url'],filename='Other.zip',bytes_total=10,release_month='2026-10',batch_id=run['id'])
            store.runs.ignore_corrupt({'run_id':run['id'],'mark_broken':True,'topic_url':item['topic_url'],'release_month':'2026-09'})
            self.assertTrue(store.history.should_skip(201));self.assertFalse(store.history.was_downloaded(201))
            self.assertFalse(store.history.should_skip(202));self.assertTrue(staging.is_dir());self.assertTrue(cache.is_dir())
            with self.assertRaises(ValueError):store.runs.ignore_corrupt({'run_id':run['id'],'mark_broken':True,'topic_url':'foreign','release_month':'2026-10'})
            store.runs.ignore_corrupt({'run_id':run['id'],'restore':True,'file_ids':[row['id']]})
            self.assertFalse(store.history.should_skip(201));self.assertFalse(store.history.was_downloaded(201))

    def test_ignore_corrupt_source_finishes_run_without_claiming_download_or_removing_file(self):
        from app import download_worker
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            root=Path(temp);store,state,cli,run,item,row,staging,cache=self.corrupt_fixture(root)
            result=store.runs.ignore_corrupt({'run_id':run['id'],'file_ids':[row['id']]})
            self.assertEqual(result['state'],'completed');self.assertEqual(result['unfinished_files'],0)
            self.assertEqual(result['ignored_count'],1);self.assertFalse(store.history.was_downloaded(201))
            self.assertTrue(store.history.should_skip(201));self.assertFalse(store.history.should_skip(202))
            self.assertTrue(staging.is_dir());self.assertTrue(cache.is_dir());launch.assert_not_called()
            q=store.queue();self.assertEqual(q['total_files'],0);self.assertEqual(q['history_completed'],0)
            self.assertEqual(len(q['ignored_files']),1);self.assertEqual(q['run']['warnings'],[])
            with patch.object(download_worker,'ROOT',root),patch.object(download_worker,'STATE',state):
                worker=download_worker.Worker(run['id'])
                worker.queue_item(run['subscriptions'][0],item,'2026-09');self.assertEqual(worker.planned,[])
                worker.transfer(run['subscriptions'][0],item,'2026-09') # Must not access Telegram.

    def test_redownload_fetches_new_bytes_instead_of_reusing_the_corrupt_archive(self):
        from app import download_worker
        from app.file_delivery import digest
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store,state,cli,run,item,row,staging,cache=self.corrupt_fixture(root)
            with patch('app.telegram_cli.STATE',state),patch('app.telegram_cli.CLI_STATE',cli),patch('app.run_manager.subprocess.Popen'):
                store.runs.resume({'run_id':run['id'],'redownload_ids':[row['id']]})
            source=root/'fresh.part';source.write_bytes(b'N'*item['bytes_total'])
            from unittest.mock import Mock
            client=Mock();client.download.return_value=source
            with patch.object(download_worker,'ROOT',root),patch.object(download_worker,'STATE',state):
                worker=download_worker.Worker(run['id']);worker.telegram=client
                def finish(records):
                    self.assertEqual(records[0]['staged'].read_bytes(),b'N'*item['bytes_total'])
                    store.history.complete(row['id'],destination=str(root/'destination'/'archive.zip'),
                        verified_size=item['bytes_total'],sha256=digest(records[0]['staged']))
                with patch.object(worker,'finish_release',side_effect=finish):worker.transfer(run['subscriptions'][0],item,'2026-09')
            client.download.assert_called_once();self.assertTrue(store.history.was_downloaded(201))

    def test_failed_cache_reset_restores_both_original_copies(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            root=Path(temp);store,state,cli,run,item,row,staging,cache=self.corrupt_fixture(root)
            rename=Path.rename
            def fail_second(source,target):
                if source==cache:raise OSError('test cache rename failure')
                return rename(source,target)
            with patch('app.telegram_cli.STATE',state),patch('app.telegram_cli.CLI_STATE',cli),patch.object(Path,'rename',fail_second):
                with self.assertRaises(OSError):store.runs.resume({'run_id':run['id'],'redownload_ids':[row['id']]})
            self.assertEqual((staging/item['filename']).read_bytes(),b'corrupt archive')
            self.assertEqual((cache/'payload.part').read_bytes(),b'cached bad bytes')
            self.assertEqual(store.history.queue(run['id'])['files'][0]['state'],'paused');launch.assert_not_called()

    def test_corrupt_actions_reject_stale_ids_completed_files_and_noncorruption_errors(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            root=Path(temp);store,state,cli,run,item,row,staging,cache=self.corrupt_fixture(root)
            for ids in ([],[True],[row['id'],row['id']],[9999]):
                with self.assertRaises(ValueError):store.runs.ignore_corrupt({'run_id':run['id'],'file_ids':ids})
            with self.assertRaises(FileExistsError):store.runs.ignore_corrupt({'run_id':'old','file_ids':[row['id']]})
            with store.history.connect() as db:db.execute("UPDATE downloads SET error='No space left on device' WHERE id=?",(row['id'],))
            with self.assertRaises(ValueError):store.runs.resume({'run_id':run['id'],'redownload_ids':[row['id']]})
            self.assertTrue(staging.is_dir());self.assertTrue(cache.is_dir());launch.assert_not_called()
            with store.history.connect() as db:db.execute("UPDATE downloads SET state='downloaded',error='ERROR: Data Error' WHERE id=?",(row['id'],))
            run['state']='failed';store.atomic_write(store.runs.path,run)
            with self.assertRaises(ValueError):store.runs.ignore_corrupt({'run_id':run['id'],'file_ids':[row['id']]})

    def test_corrupt_redownload_rejects_changed_checkpoint_before_touching_cached_bytes(self):
        from app.download_plan import DownloadPlan
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            root=Path(temp);store,state,cli,run,item,row,staging,cache=self.corrupt_fixture(root)
            plan=DownloadPlan(store,run);sub=run['subscriptions'][0]
            plan.save(sub,[{'item':{**item,'bytes_total':999},'month':'2026-09'}],{'creator':sub['creator']},[])
            with patch('app.telegram_cli.STATE',state),patch('app.telegram_cli.CLI_STATE',cli):
                with self.assertRaises(ValueError):store.runs.resume({'run_id':run['id'],'redownload_ids':[row['id']]})
            self.assertTrue(staging.is_dir());self.assertTrue(cache.is_dir());launch.assert_not_called()

    def test_resume_rejects_stale_run_busy_worker_changed_folder_and_source(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            root=Path(temp);store,state,run=self.fixture(root);run['state']='failed';store.atomic_write(store.runs.path,run)
            with self.assertRaises(FileExistsError):store.runs.resume({'run_id':'old-run'})
            with (root/'data/worker.lock').open('a') as worker:
                fcntl.flock(worker,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with self.assertRaisesRegex(FileExistsError,'finishing'):store.runs.resume({'run_id':run['id']})
            config=store.config();store.atomic_write(store.config_path,{**config,'download_directory':str(root)})
            with self.assertRaisesRegex(ValueError,'destination changed'):store.runs.resume({'run_id':run['id']})
            store.atomic_write(store.config_path,config)
            store.atomic_write(root/'data/source.json',{'chat_id':987654321,'toc_message_id':100})
            with self.assertRaisesRegex(ValueError,'another Telegram source'):store.runs.resume({'run_id':run['id']})
            launch.assert_not_called()

    def test_launch_failure_keeps_resumable_queue(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen',side_effect=OSError('fixture')):
            root=Path(temp);store,state,run=self.fixture(root);run['state']='stopped';store.atomic_write(store.runs.path,run)
            with self.assertRaisesRegex(ValueError,'saved queue was kept'):store.runs.resume({'run_id':run['id']})
            saved=store.runs.status();self.assertEqual(saved['state'],'failed');self.assertEqual(saved['id'],run['id'])
            self.assertTrue(store.queue()['can_resume'])

    def test_resume_only_scans_unfinished_artist_and_skips_completed_download(self):
        from app import download_worker
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store,state,run=self.fixture(root);a,b=run['subscriptions'];calls=[];transfers=[]
            class CLI:
                def list_files(inner,topic,stopped,status,**kwargs):
                    calls.append(topic)
                    if topic==b['topic_url']:
                        store.runs.stop();raise download_worker.WorkerError('Stopped during metadata scan')
                    return [self.item(a,201)]
                def close(inner):pass
            def transfer(worker,sub,item,month):
                transfers.append(item['source_message_id']);row=store.history.register(source_message_id=item['source_message_id'],creator=sub['creator'],
                    topic_url=sub['topic_url'],filename=item['filename'],bytes_total=item['bytes_total'])
                store.history.complete(row['id'],destination=str(root/'moved-away.zip'),verified_size=123,sha256='0'*64)
            with patch.object(download_worker,'ROOT',root),patch.object(download_worker,'STATE',state),patch.object(download_worker,'TelegramCLI',return_value=CLI()):
                worker=download_worker.Worker(run['id']);worker.execute()
                self.assertEqual(worker.run['state'],'stopped');self.assertEqual(worker.run['creators_checked'],1)
                self.assertIsNotNone(worker.plan.load(a));self.assertIsNone(worker.plan.load(b))
                # The organizer can finish A while the downloader is stopped.
                transfer(worker,a,self.item(a,201),'2026-09');transfers.clear();calls.clear()
                with patch('app.run_manager.subprocess.Popen'):store.runs.resume({'run_id':run['id']})
                cli=CLI()
                def list_remaining(topic,*args,**kwargs):
                    calls.append(topic);self.assertEqual(topic,b['topic_url']);return [self.item(b,301)]
                with patch.object(cli,'list_files',side_effect=list_remaining),patch.object(download_worker,'TelegramCLI',return_value=cli),patch.object(download_worker.Worker,'transfer',transfer):
                    resumed=download_worker.Worker(run['id']);resumed.execute()
                self.assertEqual(resumed.run['state'],'completed',resumed.run['message'])
                self.assertEqual(calls,[b['topic_url']]);self.assertEqual(transfers,[301]);self.assertEqual(resumed.run['creators_done'],2)

    def test_failure_after_all_checks_resumes_without_any_artist_scan(self):
        from app import download_worker
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store,state,run=self.fixture(root);subs=run['subscriptions'];calls=[];transfers=[]
            class CLI:
                def list_files(inner,topic,*args,**kwargs):
                    calls.append(topic);index=[s['topic_url'] for s in subs].index(topic);return [self.item(subs[index],201+index*100)]
                def close(inner):pass
            cli=CLI()
            with patch.object(download_worker,'ROOT',root),patch.object(download_worker,'STATE',state),patch.object(download_worker,'TelegramCLI',return_value=cli):
                with patch.object(download_worker.Worker,'transfer',side_effect=RuntimeError('Transfer interrupted')):
                    worker=download_worker.Worker(run['id']);worker.execute()
                self.assertEqual(worker.run['state'],'failed');self.assertEqual(worker.run['creators_checked'],2)
                with patch('app.run_manager.subprocess.Popen'):store.runs.resume({'run_id':run['id']})
                with patch.object(cli,'list_files',side_effect=AssertionError('Already checked')),patch.object(download_worker.Worker,'transfer',side_effect=self.finish_fake_transfer(store,root,transfers)):
                    resumed=download_worker.Worker(run['id']);resumed.execute()
                self.assertEqual(resumed.run['state'],'completed',resumed.run['message']);self.assertEqual(transfers,[201,301])

    def test_legacy_checkpoints_use_exact_old_queue_not_newer_catalog_posts(self):
        from app.download_plan import DownloadPlan
        from app.topic_catalog import TopicCatalog
        from tests.test_support import TEST_SOURCE
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store,state,run=self.fixture(root);a,b=run['subscriptions'];run.pop('plan_version')
            run.update(creators_checked=1,creator_results=[{'creator':a['creator']},{'creator':b['creator']}])
            item=self.item(a,201);newer={**self.item(a,202),'filename':'Example A 2026-09 newer.zip'}
            TopicCatalog(root,TEST_SOURCE).commit(a['topic_url'],0,202,[item,newer])
            for sub,mid in [(a,201),(b,301)]:
                f=self.item(sub,mid);store.history.register(source_message_id=mid,creator=sub['creator'],topic_url=sub['topic_url'],
                    filename=f['filename'],bytes_total=f['bytes_total'],release_month='2026-09',batch_id=run['id'])
            plan=DownloadPlan(store,run);plan.seed_legacy()
            self.assertEqual([r['item']['source_message_id'] for r in plan.load(a)['items']],[201])
            self.assertIsNone(plan.load(b)) # incomplete scan, even with a partial result
            run['creators_checked']=2;plan.seed_legacy();self.assertIsNone(plan.load(b)) # missing metadata requires only B to be checked

    def test_checkpoint_rejects_changed_scope_or_attachment_identity(self):
        from app.download_plan import DownloadPlan
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store,state,run=self.fixture(root);sub=run['subscriptions'][0];plan=DownloadPlan(store,run)
            plan.save(sub,[{'item':self.item(sub,201),'month':'2026-09'}],{'creator':sub['creator']},[])
            original=json.loads(plan.path(sub).read_text())
            changed=json.loads(json.dumps(original));changed['items'][0]['item']['message_url']='https://t.me/c/987654321/200/201'
            store.atomic_write(plan.path(sub),changed)
            with self.assertRaises(ValueError):plan.load(sub)
            store.atomic_write(plan.path(sub),original);sub['start_month']='2026-10'
            with self.assertRaises(ValueError):DownloadPlan(store,run).load(sub)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('app.download_collages.telegram_fallback',return_value=False))

    def test_batch_moves_file_records_history_and_skips_completed_id(self):
        from app import download_worker
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);state=root/'telegram';state.mkdir();base=root/'destination';base.mkdir()
            store=SubscriptionStore(configure_source(root))
            store.atomic_write(store.config_path,{'revision':0,'download_directory':str(base)})
            topic='https://t.me/c/123456789/200'
            sub={'creator':'Example','topic_url':topic,'creator_folder':'Example','download_scope':'future','start_month':'2026-09'}
            store.atomic_write(root/'data/run.json',{'id':'test','state':'starting','subscriptions':[sub],'download_directory':str(base),'warnings':[],'creators_done':0})
            old=store.history.register(source_message_id=1,creator='Example',topic_url=topic,filename='Example 2026-09 A.zip',bytes_total=1)
            store.history.complete(old['id'],destination=str(base/'moved-away.zip'),verified_size=1,sha256='0'*64)
            fixture=state/'fixture.zip'
            with zipfile.ZipFile(fixture,'w') as archive:
                archive.writestr('Pictures/preview.JPG',b'original image bytes')
                archive.writestr('Model.stl',b'model bytes')
            class FakeUI:
                def __init__(self):self.calls=[]
                def list_files(self,topic,stopped,status,**kwargs):
                    return [{'filename':'Example 2026-09 A.zip','source_message_id':1,'message_url':topic+'/1','bytes_total':1},
                            {'filename':'Example 2026-09 B.zip','source_message_id':2,'message_url':topic+'/2','bytes_total':fixture.stat().st_size}]
                def download(self,item,progress,stopped,status=None):
                    self.calls.append(item['source_message_id']);source=state/item['filename']
                    source.write_bytes(fixture.read_bytes())
                    progress(1,source.stat().st_size)
                    with store.history.connect() as db:
                        row=db.execute('SELECT * FROM downloads WHERE source_message_id=2').fetchone()
                        assert row['bytes_total']==fixture.stat().st_size and row['download_finished_at'] is None
                    progress(source.stat().st_size,source.stat().st_size);return source
                def scroll_files(self):pass
                def close(self):pass
            ui=FakeUI()
            with patch.object(download_worker,'ROOT',root),patch.object(download_worker,'STATE',state),patch.object(download_worker,'TelegramCLI',return_value=ui):
                worker=download_worker.Worker('test');worker.execute()
            self.assertEqual(ui.calls,[2])
            with zipfile.ZipFile(base/'Example/Example 2026-09/Example 2026-09 B.zip') as archive:
                self.assertEqual(archive.read('Model.stl'),b'model bytes')
            images=list((base/'Example/Example 2026-09/release_images').rglob('*.JPG'))
            self.assertEqual(len(images),1)
            self.assertEqual(images[0].read_bytes(),b'original image bytes')
            self.assertFalse((state/'Example 2026-09 B.zip').exists())
            self.assertTrue(store.history.was_downloaded(2))
            with store.history.connect() as db:
                row=db.execute('SELECT image_count,images_manifest FROM downloads WHERE source_message_id=2').fetchone()
                self.assertEqual(row['image_count'],1)
                self.assertEqual(json.loads(row['images_manifest'])[0]['size'],20)
            self.assertEqual(json.loads((root/'data/run.json').read_text())['state'],'completed')

class FailedRunOutcomeTests(unittest.TestCase):
    def test_connection_failure_is_not_reported_as_complete(self):
        from unittest.mock import Mock
        from app.run_manager import update_run_outcome
        history=Mock()
        history.batch_outcome.return_value={'unfinished_files':1,'completed_files':2,'total_files':3}
        run={'id':'offline-run','state':'needs_review','plan_version':1,'warnings':['Connection timed out']}
        update_run_outcome(run,history)
        self.assertEqual(run['state'],'failed')
        self.assertIn('Download error',run['message'])
        self.assertIn('Resume',run['message'])
        self.assertEqual(run['completed_files'],2)

class WindowsPublishTests(unittest.TestCase):
    def test_unsupported_rename_uses_link_and_retains_staged_source(self):
        import ctypes,errno
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp);source=base/'source.zip';source.write_bytes(b'verified data')
            with patch('app.file_delivery.ctypes.CDLL') as libc:
                libc.return_value.renameat2.side_effect=lambda *args:(ctypes.set_errno(errno.EINVAL) or -1)
                target,_,_=deliver(source,base,'Example','2026-09','file.zip')
            self.assertEqual(target.read_bytes(),source.read_bytes())
            self.assertTrue(source.exists())
            self.assertFalse(list(target.parent.glob('*.partial')))

    def test_fallback_never_overwrites_racing_destination(self):
        import ctypes,errno,os
        from app.file_delivery import rename_no_replace
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp);(base/'source').write_bytes(b'new');(base/'target').write_bytes(b'existing')
            fd=os.open(base,os.O_RDONLY|os.O_DIRECTORY)
            try:
                with patch('app.file_delivery.ctypes.CDLL') as libc:
                    libc.return_value.renameat2.side_effect=lambda *args:(ctypes.set_errno(errno.EINVAL) or -1)
                    with self.assertRaises(FileExistsError):rename_no_replace(fd,'source',fd,'target')
                self.assertEqual((base/'target').read_bytes(),b'existing')
                self.assertEqual((base/'source').read_bytes(),b'new')
            finally:os.close(fd)
