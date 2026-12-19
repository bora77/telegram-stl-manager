from tests.test_support import configure_source
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from app.folder_organizer import inventory, match_files, Organizer
from app.organizer_apply import ApplyWorker, PinnedFolder, ready_groups, start_application, check_parts
from app.release_images import flat_image_name
from app.file_delivery import digest
from app.subscription_store import SubscriptionStore
from tests.test_release_images import damaged_image_zip

TOPIC='https://t.me/c/123456789/200'


def release_path(folder, month):
    from app.release_rules import existing_release_directory
    return folder / existing_release_directory(folder, month)


class OrganizerApplyTests(unittest.TestCase):
    def test_part_lookup_indexes_attachments_once_for_large_previews(self):
        from app.organizer_apply import set_part_requirements
        from app.release_images import volume_key
        groups=[{'key':f'2026-01/archive{i}','records':[]} for i in range(1000)]
        attachments=[{'filename':f'archive{i}.7z.001','bytes_total':100} for i in range(1000)]
        with patch('app.organizer_apply.volume_key',wraps=volume_key) as key:
            set_part_requirements(groups,{'attachments':attachments,'files':[]})
        self.assertLess(key.call_count,4000)
        self.assertEqual(groups[-1]['part_requirements'][0]['filename'],'archive999.7z.001')

    def test_confirm_prefix_match_plans_move_then_records_original_telegram_identity(self):
        from app.folder_organizer import suggest_name_match
        with tempfile.TemporaryDirectory() as temporary:
            store,folder=self.setup_store(Path(temporary));directory=release_path(folder,'2026-01');directory.mkdir()
            original=directory/'Example Loyalty Rewards.zip';self.archive(original);content=original.read_bytes()
            plan=self.preview(store,folder);item=plan['attachments'][0]
            item.update(filename='Loyalty Rewards.zip',topic_url=TOPIC)
            match_files(plan['files'],plan['attachments'],set());store.atomic_write(Organizer(store).path,plan)
            self.assertIsNotNone(suggest_name_match(plan,plan['files'][0]))
            self.assertFalse(store.history.was_downloaded(100))
            changed=Organizer(store).confirm_name_match({'plan_id':'preview','source':plan['files'][0]['source'],'message_id':100})
            self.assertEqual(changed['files'][0]['telegram_status'],'matched')
            self.assertTrue(original.exists());self.assertFalse(store.history.was_downloaded(100))
            with patch('app.organizer_apply.Popen'):
                result=start_application(store,{'plan_id':changed['id'],'extract_images':False})
            job_id=result['application']['id'];ApplyWorker(store,job_id).execute()
            self.assertTrue(store.history.was_downloaded(100))
            self.assertFalse(original.exists());self.assertEqual((directory/'Loyalty Rewards.zip').read_bytes(),content)

    def test_name_confirmation_rejects_changed_file_and_same_size_unrelated_name(self):
        from app.folder_organizer import suggest_name_match
        with tempfile.TemporaryDirectory() as temporary:
            store,folder=self.setup_store(Path(temporary));original=folder/'Example 2026-01.zip';self.archive(original)
            plan=self.preview(store,folder);item=plan['attachments'][0];item.update(filename='2026-01.zip',topic_url=TOPIC)
            match_files(plan['files'],plan['attachments'],set());store.atomic_write(Organizer(store).path,plan)
            self.assertIsNotNone(suggest_name_match(plan,plan['files'][0]))
            original.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Local file changed'):
                Organizer(store).confirm_name_match({'plan_id':'preview','source':original.name,'message_id':100})
            item['filename']='Other model.zip'
            self.assertIsNone(suggest_name_match(plan,plan['files'][0]))

    def test_standalone_replacement_preserves_original_on_failure_and_resumes(self):
        from app.organizer_repair import replacement_options
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);original=folder/'Example 2026-01.zip';self.archive(original)
            full=original.read_bytes();original.write_bytes(b'old local archive')
            plan=self.preview(store,folder);item=plan['attachments'][0]
            item.update(bytes_total=len(full),topic_url=TOPIC,dc_id=2,document_id=1234)
            match_files(plan['files'],plan['attachments'],set());store.atomic_write(Organizer(store).path,plan)
            self.assertEqual(len(replacement_options(plan)),1)
            with patch('app.organizer_apply.Popen'):
                status=start_application(store,{'plan_id':'preview','replacement_source':original.name,'release_folder':plan['files'][0]['release_directory'],'extract_images':False})
            job_id=status['application']['id']
            with patch('app.organizer_repair.TelegramCLI') as Client:
                Client.return_value.download.side_effect=OSError('Offline');ApplyWorker(store,job_id).execute()
            self.assertEqual(original.read_bytes(),b'old local archive');self.assertFalse(store.history.was_downloaded(100))
            with patch('app.organizer_apply.Popen'):start_application(store,{'job_id':job_id},resume=True)
            staged=root/'download.zip';staged.write_bytes(full)
            with patch('app.organizer_repair.TelegramCLI') as Client:
                Client.return_value.download.return_value=staged;ApplyWorker(store,job_id).execute()
            job=self.job(store);self.assertEqual(job['releases_review'],0,job.get('message'))
            backup=Path(job['groups'][0]['repairs'][0]['backup']['path'])
            self.assertEqual(backup.read_bytes(),b'old local archive')
            self.assertFalse(original.exists());self.assertTrue(store.history.was_downloaded(100))
            self.assertEqual((release_path(folder,'2026-01')/original.name).read_bytes(),full)
            self.assertFalse(json.loads(Organizer(store).path.read_text()).get('folder_results'))

    def test_transient_storage_error_retries_without_double_counting(self):
        import errno
        from app.organizer_storage import apply as actual
        from app.io_retry import retry as bounded_retry
        with tempfile.TemporaryDirectory() as temporary:
            store,folder=self.setup_store(Path(temporary));self.archive(folder/'Example 2026-01.zip')
            config=store.config();config['storage_naming_template']='{artist} - {month} - {model}';store.atomic_write(store.config_path,config)
            plan=self.preview(store,folder);plan['storage_config']={**plan.get('storage_config',{}),'storage_naming_template':config['storage_naming_template']};store.atomic_write(Organizer(store).path,plan)
            job_id=self.start(store);calls=[]
            def transient(*args):
                calls.append(1);actual(*args)
                if len(calls)==1:raise OSError(errno.EIO,'Temporary NAS failure after storage commit')
            with patch('app.organizer_storage.apply',side_effect=transient),patch('app.io_retry.retry',side_effect=lambda op,check,notice:bounded_retry(op,check,notice,delays=(0,0,0))):
                ApplyWorker(store,job_id).execute()
            job=self.job(store)
            self.assertEqual(len(calls),2);self.assertEqual(job['state'],'completed')
            self.assertEqual(job['files_done'],1);self.assertEqual(job['releases_done'],1);self.assertEqual(job['releases_review'],0)
            self.assertTrue(store.history.was_downloaded(100))

    def test_named_release_stays_put_and_images_use_same_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            store,folder=self.setup_store(Path(temporary))
            release=folder/'Example Bonus 2026-01';release.mkdir()
            archive=release/'Example Bonus 2026-01.zip';self.archive(archive)
            original=archive.read_bytes()
            plan=self.preview(store,folder)
            self.assertEqual(plan['files'][0]['action'],'keep')
            job_id=self.start(store)
            ApplyWorker(store,job_id).execute()
            self.assertEqual(self.job(store)['state'],'completed')
            self.assertEqual(archive.read_bytes(),original)
            self.assertTrue((release/'release_images').is_dir())
            self.assertFalse((folder/'2026-01').exists())

    def test_apply_ignores_images_in_older_preview_and_still_extracts_archives(self):
        with tempfile.TemporaryDirectory() as temporary:
            store,folder=self.setup_store(Path(temporary))
            self.archive(folder/'Example 2026-01.zip')
            plan=self.preview(store,folder)
            cover=folder/'Example 2026-01.JPG';cover.write_bytes(b'existing cover')
            from app.organizer_apply import identity
            image={'filename':cover.name,'source':cover.name,'size':cover.stat().st_size,
                   'identity':identity(cover.stat()),'month':'2026-01',
                   'destination':'2026-01/'+cover.name,'action':'move'}
            plan['files'].append(image)
            plan['attachments'].append({'source_message_id':101,'message_url':TOPIC+'/101',
                'filename':cover.name,'bytes_total':cover.stat().st_size})
            match_files(plan['files'],plan['attachments'],set())
            store.atomic_write(Organizer(store).path,plan)
            self.assertEqual(len(ready_groups(plan)),1)
            job_id=self.start(store);ApplyWorker(store,job_id).execute()
            job=self.job(store)
            self.assertEqual((job['state'],job['files_total'],job['files_done']),('completed',1,1))
            self.assertEqual(cover.read_bytes(),b'existing cover')
            self.assertFalse((release_path(folder, '2026-01')/cover.name).exists())
            images=list((release_path(folder, '2026-01') / 'release_images').iterdir())
            self.assertEqual({p.read_bytes() for p in images},{b'first image',b'second image'})
            self.assertTrue(store.history.was_downloaded(100));self.assertFalse(store.history.was_downloaded(101))

    def test_running_job_keeps_its_display_plan_after_preview_is_replaced(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);self.archive(folder/'Example 2026-01.zip')
            original=self.preview(store,folder);job_id=self.start(store)
            newer={**original,'id':'newer-preview','creator':'Different preview','files':[]}
            store.atomic_write(Organizer(store).path,newer)
            before=(store.root/'data/organizer-apply.json').read_bytes()
            status=Organizer(store).status();job=status['application'];display=job['display_plan']
            self.assertEqual(status['id'],'newer-preview');self.assertEqual(job['id'],job_id)
            self.assertEqual(display['id'],original['id']);self.assertEqual(display['creator'],'Example')
            self.assertEqual(display['files'][0]['source'],original['files'][0]['source'])
            self.assertEqual(display['files'][0]['size'],original['files'][0]['size'])
            self.assertTrue(display['display_only']);self.assertNotIn('identity',display['files'][0])
            self.assertNotIn('groups',job);self.assertEqual((store.root/'data/organizer-apply.json').read_bytes(),before)
            self.assertEqual(json.loads(Organizer(store).path.read_text())['id'],'newer-preview')

    def repair_fixture(self, root, monthly=False, missing=False):
        store,folder=self.setup_store(root);image=root/'preview.jpg';image.write_bytes(os.urandom(6000))
        subprocess.run(['7z','a','-mx0','-v4k',str(folder/'Example 2026-01.7z'),str(image)],stdout=subprocess.DEVNULL,check=True)
        first=folder/'Example 2026-01.7z.001';full=first.read_bytes();first.write_bytes(b'incomplete original')
        if monthly:
            (release_path(folder, '2026-01')).mkdir();first=first.rename(release_path(folder, '2026-01')/first.name)
        plan=self.preview(store,folder)
        for item in plan['attachments']:
            item.update(topic_url=TOPIC,dc_id=2,document_id=123456+item['source_message_id'])
            if item['filename']==first.name:item['bytes_total']=len(full)
        if missing:
            first.unlink();plan['files']=[f for f in plan['files'] if f['filename']!=first.name]
        match_files(plan['files'],plan['attachments'],set());store.atomic_write(Organizer(store).path,plan)
        job_id=self.start(store);ApplyWorker(store,job_id).execute()
        self.assertEqual(self.job(store)['releases_review'],1)
        source=root/'cli-transfer/payload.part';source.parent.mkdir();source.write_bytes(full)
        class Client:
            calls=0
            def download(self,item,progress,stopped,status):
                self.calls+=1;status({'event':'download_start'});progress(0,len(full));progress(len(full),len(full));return source
            def close(self):pass
            def cleanup_transfer(self,item):pass
        return store,folder,job_id,first,full,image,source,Client()

    def request_repair(self, store, job_id):
        with patch('app.organizer_apply.Popen'):start_application(store,{'job_id':job_id},resume=True,repair=True)

    def test_manual_repair_downloads_exact_part_backs_up_original_and_finishes_release(self):
        for missing in (False,True):
            with self.subTest(missing=missing),tempfile.TemporaryDirectory() as temporary:
                store,folder,job_id,first,full,image,source,client=self.repair_fixture(Path(temporary),missing=missing)
                options=Organizer(store).status()['application']['repair_files']
                self.assertEqual(len(options),1);self.assertEqual(options[0]['bytes_total'],len(full))
                self.assertTrue(options[0]['release_folder'])
                with patch('app.organizer_repair.TelegramCLI',return_value=client):
                    with patch('app.organizer_apply.Popen'):start_application(store,{'job_id':job_id},resume=True)
                    ApplyWorker(store,job_id).execute();self.assertEqual(client.calls,0) # Ordinary Retry never downloads.
                    self.request_repair(store,job_id);ApplyWorker(store,job_id).execute()
                job=self.job(store);self.assertEqual((job['state'],job['files_done'],job['files_total'],job['releases_review']),('completed',2,2,0),job['message'])
                self.assertEqual(client.calls,1);self.assertFalse(first.exists());self.assertFalse(source.exists())
                target=release_path(folder, '2026-01')/first.name;self.assertEqual(target.read_bytes(),full)
                self.assertEqual(next((release_path(folder, '2026-01') / 'release_images').iterdir()).read_bytes(),image.read_bytes())
                repair=job['groups'][0]['repairs'][0]
                if not missing:self.assertEqual(Path(repair['backup']['path']).read_bytes(),b'incomplete original')
                with store.history.connect() as db:
                    row=dict(db.execute('SELECT * FROM downloads WHERE filename=?',(first.name,)).fetchone())
                self.assertEqual(row['state'],'downloaded');self.assertEqual(row['sha256'],digest(target));self.assertEqual(row['origin'],'download')
                self.assertIsNotNone(row['download_seconds']);self.assertEqual(row['image_count'],1)

    def test_repair_delivery_failure_reuses_download_and_preserves_local_backup(self):
        for after_publish in (False,True):
            with self.subTest(after_publish=after_publish),tempfile.TemporaryDirectory() as temporary:
                store,folder,job_id,first,full,image,source,client=self.repair_fixture(Path(temporary),monthly=after_publish)
                self.request_repair(store,job_id)
                from app.file_delivery import deliver
                def fail_delivery(*args,**kwargs):
                    if after_publish:deliver(*args,**kwargs)
                    raise OSError('test interrupted delivery')
                with patch('app.organizer_repair.TelegramCLI',return_value=client):
                    with patch('app.organizer_repair.deliver',side_effect=fail_delivery):ApplyWorker(store,job_id).execute()
                    failed=self.job(store);repair=failed['groups'][0]['repairs'][0]
                    self.assertEqual(failed['releases_review'],1);self.assertFalse(store.history.was_downloaded(repair['item']['source_message_id']))
                    self.assertEqual(Path(repair['backup']['path']).read_bytes(),b'incomplete original');self.assertTrue(source.exists())
                    if not after_publish:self.assertEqual(first.read_bytes(),b'incomplete original')
                    with patch('app.organizer_apply.Popen'):start_application(store,{'job_id':job_id},resume=True)
                    ApplyWorker(store,job_id).execute()
                self.assertEqual(client.calls,1);self.assertEqual(self.job(store)['releases_review'],0,self.job(store)['message'])
                self.assertEqual((release_path(folder, '2026-01')/first.name).read_bytes(),full);self.assertFalse(source.exists())

    def test_repair_refuses_changed_original_or_wrong_sized_download(self):
        for failure in ('original','download'):
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as temporary:
                store,folder,job_id,first,full,image,source,client=self.repair_fixture(Path(temporary))
                if failure=='original':first.write_bytes(b'user replaced this file')
                else:source.write_bytes(b'truncated download')
                before=first.read_bytes();self.request_repair(store,job_id)
                with patch('app.organizer_repair.TelegramCLI',return_value=client):ApplyWorker(store,job_id).execute()
                self.assertEqual(self.job(store)['releases_review'],1);self.assertEqual(first.read_bytes(),before)
                self.assertFalse((release_path(folder, '2026-01')/first.name).exists())
                self.assertEqual(client.calls,0 if failure=='original' else 1)

    def test_repair_rejects_changed_preview_or_ambiguous_source_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            store,folder,job_id,*_=self.repair_fixture(Path(temporary))
            plan=json.loads(Organizer(store).path.read_text())
            plan['attachments'][0]['topic_url']='https://t.me/c/999999999/200'
            store.atomic_write(Organizer(store).path,plan)
            with self.assertRaisesRegex(ValueError,'No unambiguous'):self.request_repair(store,job_id)

    def test_stopped_repair_resumes_only_after_manual_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            store,folder,job_id,first,full,image,source,client=self.repair_fixture(Path(temporary))
            self.request_repair(store,job_id)
            def stop(*args,**kwargs):
                (store.root/'data/organizer-stop').touch();raise RuntimeError('Stopped by request')
            with patch('app.organizer_repair.TelegramCLI',return_value=client):
                with patch.object(client,'download',side_effect=stop):ApplyWorker(store,job_id).execute()
                self.assertEqual(self.job(store)['state'],'stopped');self.assertEqual(first.read_bytes(),b'incomplete original')
                with patch('app.organizer_apply.Popen'):start_application(store,{'job_id':job_id},resume=True)
                ApplyWorker(store,job_id).execute()
            self.assertEqual(client.calls,1);self.assertEqual(self.job(store)['releases_review'],0)

    def test_incomplete_volume_set_is_skipped_before_moves_even_without_images(self):
        for images in (True,False):
            with self.subTest(images=images),tempfile.TemporaryDirectory() as temporary:
                store,folder=self.setup_store(Path(temporary))
                first=folder/'Example 2026-01.7z.001';first.write_bytes(b'truncated')
                second=folder/'Example 2026-01.7z.002';second.write_bytes(b'complete second part')
                self.archive(folder/'Example 2026-02.zip')
                plan=self.preview(store,folder)
                plan['attachments'][0]['bytes_total']=2000
                match_files(plan['files'],plan['attachments'],set())
                store.atomic_write(Organizer(store).path,plan)
                job_id=self.start(store,images=images);ApplyWorker(store,job_id).execute()
                job=self.job(store)
                self.assertEqual((job['state'],job['files_done'],job['files_review']),('completed',1,1))
                self.assertEqual(job['releases_review'],1)
                self.assertIn('local: 9; Telegram: 2,000 bytes',job['groups'][0]['error'])
                self.assertEqual(first.read_bytes(),b'truncated');self.assertEqual(second.read_bytes(),b'complete second part')
                self.assertFalse((folder/'2026-01').exists())
                self.assertTrue((release_path(folder, '2026-02') / 'Example 2026-02.zip').exists())
                self.assertFalse(store.history.was_downloaded(100));self.assertFalse(store.history.was_downloaded(101))
                self.assertTrue(store.history.was_downloaded(102))

    def test_release_failures_continue_and_retry_preserves_completed_work_and_images(self):
        with tempfile.TemporaryDirectory() as temporary:
            store,folder=self.setup_store(Path(temporary))
            bad=folder/'Example 2026-01.zip'
            with zipfile.ZipFile(bad,'w') as z:
                link=zipfile.ZipInfo('escape.jpg');link.create_system=3;link.external_attr=0o120777<<16
                z.writestr(link,'../escape.jpg')
            original=bad.read_bytes()
            for month in ('02','03'):self.archive(folder/('Example 2026-'+month+'.zip'))
            self.preview(store,folder);job_id=self.start(store)
            record=store.history.import_organized
            def fail_one(job,records,*args,**kwargs):
                if records[0]['month']=='2026-02':raise OSError('temporary database failure')
                return record(job,records,*args,**kwargs)
            with patch.object(store.history,'import_organized',side_effect=fail_one):ApplyWorker(store,job_id).execute()
            job=self.job(store)
            self.assertEqual((job['files_done'],job['files_review'],job['releases_review']),(1,2,2))
            self.assertEqual(bad.read_bytes(),original);self.assertFalse((Path(temporary)/'escape.jpg').exists())
            self.assertFalse(store.history.was_downloaded(100));self.assertFalse(store.history.was_downloaded(101));self.assertTrue(store.history.was_downloaded(102))
            status=Organizer(store).status()['application']
            self.assertEqual([f['state'] for f in status['files']],['needs_review','needs_review','completed'])
            self.assertTrue(status['files'][1]['moved']);self.assertIn('database',status['files'][1]['error'])
            target=release_path(folder, '2026-03') / 'Example 2026-03.zip';inode=target.stat().st_ino
            with patch('app.organizer_apply.Popen'):start_application(store,{'job_id':job_id},resume=True)
            from app.release_images import extract_images
            with patch('app.organizer_apply.extract_images',wraps=extract_images) as extraction:
                ApplyWorker(store,job_id).execute()
            self.assertEqual(extraction.call_count,1) # Only unsafe release; moved release reuses verified images.
            self.assertEqual(self.job(store)['files_done'],2);self.assertEqual(self.job(store)['files_review'],1)
            self.assertTrue(store.history.was_downloaded(101));self.assertEqual(target.stat().st_ino,inode)
            self.archive(bad);self.preview(store,folder)
            self.start(store) # A fresh preview is allowed after replacing a skipped original.

    def test_cancel_and_mount_loss_still_stop_the_whole_operation(self):
        for mode in ('stop','mount'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as temporary:
                store,folder=self.setup_store(Path(temporary))
                for month in ('01','02'):self.archive(folder/('Example 2026-'+month+'.zip'))
                self.preview(store,folder);job_id=self.start(store);worker=ApplyWorker(store,job_id)
                def fail(*args,**kwargs):
                    if mode=='stop':(store.root/'data/organizer-stop').touch()
                    else:worker.job['mount']=['disconnected']
                    raise ValueError('release failure')
                with patch('app.organizer_apply.extract_images',side_effect=fail) as extraction:worker.execute()
                self.assertEqual(extraction.call_count,1)
                self.assertEqual(self.job(store)['state'],'stopped' if mode=='stop' else 'failed')
                self.assertEqual(self.job(store)['files_done'],0)
                self.assertEqual(len(list(folder.glob('*.zip'))),2)

    def test_part_checks_handle_gaps_and_old_rar_zip_numbering(self):
        independent={'records':[{'filename':'Release part3.rar'}]}
        with self.assertRaisesRegex(ValueError,'Incomplete archive set'):check_parts(independent)
        check_parts(independent,standalone=True)
        for names,valid in [(['Release.7z.001','Release.7z.003'],False),
                            (['Release.7z.002'],False),(['Release.rar','Release.r00','Release.r01'],True),
                            (['Release.r00'],False),(['Release.zip','Release.z01','Release.z02'],True)]:
            group={'records':[{'filename':name} for name in names]}
            with self.subTest(names=names):
                if valid:check_parts(group)
                else:
                    with self.assertRaisesRegex(ValueError,'Incomplete archive set'):check_parts(group)

    def test_completed_status_accepts_compact_storage_conversion_receipts(self):
        from app.organizer_apply import application_status
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store,folder=self.setup_store(root)
            with zipfile.ZipFile(folder/'Example 2026-01.zip','w') as archive:archive.writestr('model.stl','mesh')
            plan=self.preview(store,folder)
            with patch('app.organizer_apply.Popen'):result=start_application(store,{'plan_id':plan['id'],'extract_images':False})
            ApplyWorker(store,result['application']['id']).execute()
            job=json.loads((root/'data/organizer-apply.json').read_text())
            for conversion,expected,unknown in [({'converted':False},0,False),({'converted':True},0,True),({'converted':True,'converted_count':7,'skipped_count':2},7,False),({'converted':[{},{}],'skipped':[]},2,False)]:
                with self.subTest(conversion=conversion):
                    job['groups'][0]['storage']={'state':'complete','inputs':[{'size':10}],'receipt':{'conversion':conversion,'outputs':[{'size':10}]}}
                    store.atomic_write(root/'data/organizer-apply.json',job)
                    status=application_status(store)
                    self.assertEqual(status['state'],'completed');self.assertEqual(status['storage_summary']['converted'],expected)
                    self.assertEqual(status['storage_summary']['conversion_count_unknown'],unknown)

    def test_new_preview_shelves_stopped_job_but_same_plan_requires_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store,folder=self.setup_store(root)
            with zipfile.ZipFile(folder/'Example 2026-01.zip','w') as archive:archive.writestr('model.stl','mesh')
            plan=self.preview(store,folder)
            with patch('app.organizer_apply.Popen'):result=start_application(store,{'plan_id':plan['id'],'extract_images':False})
            job=json.loads((root/'data/organizer-apply.json').read_text());job['state']='stopped';job['checkpoint']='preserve this journal'
            store.atomic_write(root/'data/organizer-apply.json',job)
            with self.assertRaisesRegex(FileExistsError,'fresh preview'):start_application(store,{'plan_id':plan['id'],'extract_images':False})
            with self.assertRaisesRegex(ValueError,'fresh preview'):start_application(store,{'plan_id':'invalid','extract_images':False})
            self.assertEqual(json.loads((root/'data/organizer-apply.json').read_text()),job)
            plan['id']='fresh-preview';store.atomic_write(root/'data/organizer-plan.json',plan)
            with patch('app.organizer_apply.Popen'):result=start_application(store,{'plan_id':plan['id'],'extract_images':False})
            self.assertNotEqual(result['application']['id'],job['id'])
            self.assertEqual(json.loads((root/'data/organizer-jobs'/(job['id']+'.json')).read_text()),job)

    def test_damaged_images_warn_while_archives_move_and_history_commits(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root)
            damaged=folder/'Example 2026-01.zip';damaged_image_zip(damaged);original=damaged.read_bytes()
            self.archive(folder/'Example 2026-02.zip')
            self.preview(store,folder);job_id=self.start(store)
            ApplyWorker(store,job_id).execute()
            self.assertEqual(self.job(store)['state'],'completed',self.job(store)['message'])
            self.assertEqual(self.job(store)['files_done'],2)
            images=list((release_path(folder, '2026-01') / 'release_images').iterdir())
            self.assertEqual({p.read_bytes() for p in images},{b'good image',b'recovered image'})
            target=release_path(folder, '2026-01')/damaged.name
            self.assertEqual(target.read_bytes(),original);self.assertFalse(damaged.exists())
            warnings=Organizer(store).status()['application']['warnings']
            self.assertTrue(any('broken.jpg' in w and 'skipped' in w for w in warnings))
            target.unlink() # Warnings and download history outlive NAS placement.
            with store.history.connect() as db:
                record=dict(db.execute('SELECT * FROM downloads WHERE filename=?',(damaged.name,)).fetchone())
            self.assertEqual(record['state'],'downloaded');self.assertEqual(record['image_count'],2)
            self.assertTrue(any('broken.jpg' in w for w in json.loads(record['image_warnings'])))

    def setup_store(self, root):
        store=SubscriptionStore(configure_source(root))
        base=root/'nas';base.mkdir();folder=base/'Example';folder.mkdir()
        store.atomic_write(store.config_path,{'revision':0,'download_directory':str(base)})
        store.atomic_write(root/'data/creators.json',{'creators':[{'name':'Example','topic_url':TOPIC,'within_approved_group':True}]})
        return store,folder

    def preview(self, store, folder):
        files=inventory(folder)
        attachments=[{'source_message_id':100+i,'message_url':TOPIC+'/'+str(100+i),
                      'filename':row['filename'],'bytes_total':row['size']} for i,row in enumerate(files)]
        match_files(files,attachments,set())
        plan={'id':'preview','state':'completed','dry_run':True,'backend':'cli','base':str(folder.parent),
              'creator':'Example','creator_folder':'Example','topic_url':TOPIC,'files':files,'attachments':attachments}
        store.atomic_write(Organizer(store).path,plan)
        return plan

    def start(self, store, images=True):
        with patch('app.organizer_apply.Popen'):
            result=start_application(store,{'plan_id':'preview','extract_images':images})
        return result['application']['id']

    def job(self, store):return json.loads((store.root/'data/organizer-apply.json').read_text())

    def archive(self, path):
        with zipfile.ZipFile(path,'w') as z:
            z.writestr('one/preview.jpg',b'first image')
            z.writestr('two/preview.jpg',b'second image')
            z.writestr('model.stl',b'model data')

    def test_manual_apply_moves_matched_files_and_backfills_flat_images_and_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root)
            archive=folder/'Example 2026-01.zip';self.archive(archive);original=archive.read_bytes()
            (folder/'Loyalty.zip').write_bytes(b'unclear month')
            plan=self.preview(store,folder)
            self.assertFalse(plan['files'][1]['would_record'])
            job_id=self.start(store)
            self.assertTrue(archive.exists()) # Starting is still separate from executing.
            ApplyWorker(store,job_id).execute()
            self.assertEqual(self.job(store)['state'],'completed')
            destination=release_path(folder, '2026-01')/archive.name
            self.assertEqual(destination.read_bytes(),original);self.assertFalse(archive.exists())
            images=list((release_path(folder, '2026-01') / 'release_images').iterdir())
            self.assertEqual({p.read_bytes() for p in images},{b'first image',b'second image'})
            self.assertTrue(all(p.is_file() for p in images));self.assertEqual(len(images),2)
            self.assertTrue((folder/'Loyalty.zip').exists())
            self.assertTrue(store.history.was_downloaded(100))
            destination.unlink() # History remains valid if archives move away later.
            self.assertTrue(store.history.was_downloaded(100))
            with store.history.connect() as db:
                record=dict(db.execute('SELECT * FROM downloads').fetchone())
                self.assertEqual(record['origin'],'organizer');self.assertIsNone(record['sha256'])
                self.assertEqual(db.execute('SELECT COUNT(*) FROM organized_files').fetchone()[0],1)

    def test_already_organized_archive_gains_images_and_preserves_download_details(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);month=release_path(folder, '2026-08');month.mkdir()
            archive=month/'Example 2026-08.zip';self.archive(archive)
            original=archive.stat()
            row=store.history.register(source_message_id=100,creator='Example',topic_url=TOPIC,filename=archive.name,bytes_total=archive.stat().st_size,release_month='2026-08')
            from app.file_delivery import digest
            store.history.complete(row['id'],destination=archive,verified_size=archive.stat().st_size,sha256=digest(archive))
            with store.history.connect() as db:before=dict(db.execute('SELECT * FROM downloads').fetchone())
            self.preview(store,folder);ApplyWorker(store,self.start(store)).execute()
            self.assertEqual(self.job(store)['state'],'completed')
            self.assertEqual(archive.stat().st_ino,original.st_ino)
            self.assertEqual(len(list((month/'release_images').iterdir())),2)
            with store.history.connect() as db:after=dict(db.execute('SELECT * FROM downloads').fetchone())
            for key in ('sha256','origin','original_destination','completed_at','download_seconds'):
                self.assertEqual(after[key],before[key])
            self.assertEqual(after['image_count'],2)

    def test_new_preview_reuses_extraction_even_after_images_move_away(self):
        for empty,warnings in ((False,[]),(True,[]),(False,['Damaged member skipped'])):
            with self.subTest(empty=empty,warnings=warnings),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary);store,folder=self.setup_store(root);archive=folder/'Example 2026-01.zip'
                with zipfile.ZipFile(archive,'w') as z:
                    z.writestr('model.stl',b'model')
                    if not empty:z.writestr('preview.jpg',b'image')
                self.preview(store,folder)
                from app.release_images import extract_images
                def extract(*args,**kwargs):
                    result=extract_images(*args,**kwargs);kwargs['warnings'].extend(warnings);return result
                with patch('app.organizer_apply.extract_images',side_effect=extract):ApplyWorker(store,self.start(store)).execute()
                self.assertEqual(self.job(store)['releases_review'],0)
                destination=release_path(folder, '2026-01') / 'release_images'
                for image in destination.glob('*'):image.unlink()
                store=SubscriptionStore(root) # Persistence across processes/jobs.
                self.preview(store,folder)
                status=Organizer(store).status()['files'][0]
                self.assertEqual(status['image_count'],0 if empty else 1)
                self.assertEqual(status['image_status'],'complete_with_warnings' if warnings else 'complete')
                self.assertTrue(status['images_extracted_at'])
                with patch('app.organizer_apply.extract_images',side_effect=AssertionError('must skip saved extraction')) as extraction,\
                     patch('app.organizer_apply.deliver',side_effect=AssertionError('must not repeat image delivery')):
                    ApplyWorker(store,self.start(store)).execute()
                extraction.assert_not_called()
                self.assertEqual(self.job(store)['releases_review'],0,self.job(store)['message'])
                self.assertTrue(self.job(store)['groups'][0]['images_reused'])
                self.assertEqual(self.job(store)['groups'][0]['image_warnings'],warnings)
                self.assertEqual(list(destination.glob('*')),[])

    def test_images_saved_before_archive_move_survive_a_new_job(self):
        for failure in ('images','archives'):
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary);store,folder=self.setup_store(root);archive=folder/'Example 2026-01.zip';self.archive(archive)
                self.preview(store,folder);job_id=self.start(store)
                target='app.organizer_apply.deliver' if failure=='images' else 'app.organizer_apply.PinnedFolder.move'
                with patch(target,side_effect=OSError('test interrupted move')):ApplyWorker(store,job_id).execute()
                self.assertEqual(self.job(store)['releases_review'],1);self.assertFalse(store.history.was_downloaded(100))
                records=self.job(store)['groups'][0]['records'];destination=release_path(folder, '2026-01') / 'release_images'
                saved=store.history.image_extraction(TOPIC,records,destination)
                self.assertEqual(saved is not None,failure=='archives')
                self.preview(store,folder)
                from app.release_images import extract_images
                with patch('app.organizer_apply.extract_images',wraps=extract_images) as extraction:
                    ApplyWorker(store,self.start(store)).execute()
                self.assertEqual(extraction.call_count,1 if failure=='images' else 0)
                self.assertEqual(self.job(store)['releases_review'],0,self.job(store)['message'])
                self.assertTrue(store.history.was_downloaded(100))

    def test_old_name_repair_warnings_are_normalized_without_reextracting(self):
        notice="release.zip: extracted 'bad:name.jpg' using safe name 'bad_name.jpg'."
        for legacy in (False,True):
            for problems in ([],['Damaged image skipped']):
                with self.subTest(legacy=legacy,problems=problems),tempfile.TemporaryDirectory() as temporary:
                    store,folder=self.setup_store(Path(temporary));self.archive(folder/'Example 2026-01.zip')
                    self.preview(store,folder);ApplyWorker(store,self.start(store)).execute()
                    self.preview(store,folder)
                    job=self.job(store);group=job['groups'][0];warnings=[notice]+problems
                    group.update(image_warnings=warnings,image_status='complete_with_warnings')
                    job['message']+=' '+str(len(warnings))+' image warning(s); recoverable images were kept and original archives remain intact.'
                    path=store.root/'data/organizer-apply.json';store.atomic_write(path,job);before=path.read_bytes()
                    with store.history.connect() as db:
                        db.execute("UPDATE downloads SET image_warnings=?,image_status='complete_with_warnings'",(json.dumps(warnings),))
                        db.execute("UPDATE image_extractions SET warnings=?,state='complete_with_warnings'",(json.dumps(warnings),))
                        if legacy:db.execute('DELETE FROM image_extractions')
                    status=Organizer(store).status();application=status['application']
                    expected='complete_with_warnings' if problems else 'complete'
                    self.assertEqual(status['files'][0]['image_status'],expected)
                    self.assertEqual(application['files'][0]['image_status'],expected)
                    self.assertEqual(application['warnings'],[group['key']+' · '+w for w in problems])
                    self.assertEqual('1 image warning(s)' in application['message'],bool(problems))
                    self.assertNotIn('2 image warning(s)',application['message'])
                    self.assertEqual(path.read_bytes(),before)
                    destination=release_path(folder, '2026-01') / 'release_images'
                    saved=store.history.image_extraction(TOPIC,group['records'],destination)
                    self.assertEqual(saved['images'],group['images']);self.assertEqual(saved['warnings'],problems)
                    self.assertEqual(saved['state'],expected)
                    # Old receipts compare equal after notice filtering and can
                    # be reused without reading or delivering any image again.
                    receipt=store.history.record_image_extraction(TOPIC,group['records'],saved['images'],destination,warnings=problems)
                    self.assertEqual(receipt['warnings'],problems);self.assertEqual(receipt['state'],expected)
                    worker=ApplyWorker(store,job['id'])
                    self.assertEqual(worker.job['groups'][0]['image_warnings'],problems)
                    self.assertEqual(worker.job['groups'][0]['image_status'],expected)

    def test_extraction_receipt_requires_the_same_source_parts_sizes_and_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);destination=release_path(folder, '2026-01') / 'release_images'
            first={'filename':'Example 2026-01.7z.001','size':100};second={'filename':'Example 2026-01.7z.002','size':20}
            history=store.history
            history.record_image_extraction(TOPIC,[first,second],[],destination)
            self.assertIsNotNone(history.image_extraction(TOPIC,[second,first],destination))
            self.assertIsNone(history.image_extraction(TOPIC,[first],destination))
            self.assertIsNone(history.image_extraction(TOPIC,[first,dict(second,size=21)],destination))
            self.assertIsNone(history.image_extraction(TOPIC+'0',[first,second],destination))
            self.assertIsNone(history.image_extraction(TOPIC,[first,second],release_path(folder, '2026-02') / 'release_images'))
            with self.assertRaises(ValueError):history.image_extraction('https://t.me/c/987654321/200',[first],destination)

    def test_legacy_manifests_are_migrated_and_reused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);archive=folder/'Example 2026-01.zip';self.archive(archive)
            self.preview(store,folder);ApplyWorker(store,self.start(store)).execute()
            with store.history.connect() as db:
                db.execute('DELETE FROM image_extractions')
                db.execute('ALTER TABLE downloads DROP COLUMN image_status')
                db.execute('ALTER TABLE downloads DROP COLUMN images_extracted_at')
            store=SubscriptionStore(root);self.preview(store,folder)
            self.assertEqual(Organizer(store).status()['files'][0]['image_status'],'complete')
            with patch('app.organizer_apply.extract_images',side_effect=AssertionError('reuse legacy manifest')) as extraction:
                ApplyWorker(store,self.start(store)).execute()
            extraction.assert_not_called();self.assertEqual(self.job(store)['releases_review'],0)

    def test_changed_source_and_new_destination_skip_before_mutation_or_history(self):
        for changed in ('size','same_size','destination','symlink'):
            with self.subTest(changed=changed),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary);store,folder=self.setup_store(root);source=folder/'Example 2026-01.zip'
                source.write_bytes(b'original');self.archive(folder/'Example 2026-02.zip');self.preview(store,folder)
                if changed=='size':source.write_bytes(b'changed')
                if changed=='same_size':source.write_bytes(b'changed!');os.utime(source,ns=(1,1))
                if changed=='destination':
                    (release_path(folder, '2026-01')).mkdir();(release_path(folder, '2026-01')/source.name).write_bytes(b'existing')
                if changed=='symlink':
                    source.unlink();source.symlink_to(root/'outside')
                ApplyWorker(store,self.start(store)).execute()
                self.assertEqual(self.job(store)['state'],'completed')
                self.assertEqual(self.job(store)['releases_review'],1)
                self.assertFalse(store.history.was_downloaded(100))
                self.assertTrue(store.history.was_downloaded(101))

    def test_resume_after_rename_and_failed_history_commit_uses_saved_images(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);source=folder/'Example 2026-01.zip';self.archive(source)
            self.preview(store,folder);job_id=self.start(store)
            with patch.object(store.history,'import_organized',side_effect=OSError('database unavailable')):
                ApplyWorker(store,job_id).execute()
            self.assertEqual(self.job(store)['state'],'completed');self.assertGreater(self.job(store)['releases_review'],0);self.assertFalse(store.history.was_downloaded(100))
            self.assertFalse(source.exists());self.assertTrue((release_path(folder, '2026-01')/source.name).exists())
            status=Organizer(store).status()['application']
            self.assertNotIn('groups',status);self.assertNotIn('mount',status)
            self.assertTrue(status['files'][0]['moved']);self.assertFalse(status['files'][0]['recorded'])
            self.assertEqual(status['files'][0]['state'],'needs_review')
            with patch('app.organizer_apply.extract_images',side_effect=AssertionError('must reuse saved extraction')):
                ApplyWorker(store,job_id).execute()
            self.assertEqual(self.job(store)['state'],'completed');self.assertTrue(store.history.was_downloaded(100))
            status=Organizer(store).status()['application']
            self.assertTrue(status['files'][0]['recorded']);self.assertEqual(status['files'][0]['state'],'completed')
            self.assertEqual(len(list((release_path(folder, '2026-01') / 'release_images').iterdir())),2)

    def test_live_status_tracks_each_file_without_claiming_history_before_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root)
            for month in ('01','02'):(folder/('Example 2026-'+month+'.zip')).write_bytes(b'archive')
            self.preview(store,folder);job_id=self.start(store,images=False)
            snapshots=[];original=store.history.import_organized
            def record(*args,**kwargs):
                snapshots.append(Organizer(store).status()['application'])
                return original(*args,**kwargs)
            with patch.object(store.history,'import_organized',side_effect=record):ApplyWorker(store,job_id).execute()
            self.assertEqual(len(snapshots),2)
            first,second=snapshots
            self.assertTrue(first['files'][0]['moved']);self.assertFalse(first['files'][0]['recorded'])
            self.assertEqual(first['files'][0]['state'],'recording');self.assertEqual(first['files'][1]['state'],'pending')
            self.assertTrue(second['files'][0]['recorded']);self.assertFalse(second['files'][1]['recorded'])
            self.assertTrue(all(f['recorded'] for f in Organizer(store).status()['application']['files']))

    def test_split_set_spanning_flat_and_month_folders_extracts_and_commits_together(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);image=root/'preview.jpg';image.write_bytes(os.urandom(6000))
            subprocess.run(['7z','a','-mx0','-v4k',str(folder/'Example 2026-07.7z'),str(image)],stdout=subprocess.DEVNULL,check=True)
            parts=sorted(folder.glob('*.7z.*'));self.assertEqual(len(parts),2)
            (release_path(folder, '2026-07')).mkdir();parts[1].rename(release_path(folder, '2026-07')/parts[1].name)
            self.preview(store,folder);ApplyWorker(store,self.start(store)).execute()
            self.assertEqual(self.job(store)['state'],'completed')
            self.assertTrue(all((release_path(folder, '2026-07')/p.name).exists() for p in parts))
            self.assertEqual(list((release_path(folder, '2026-07') / 'release_images').iterdir())[0].read_bytes(),image.read_bytes())
            self.assertTrue(store.history.was_downloaded(100));self.assertTrue(store.history.was_downloaded(101))

    def test_cancel_preserves_originals_and_can_resume_without_images(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);source=folder/'Example 2026-01.zip';self.archive(source)
            self.preview(store,folder);job_id=self.start(store,images=False)
            (root/'data/organizer-stop').touch();ApplyWorker(store,job_id).execute()
            self.assertEqual(self.job(store)['state'],'stopped');self.assertTrue(source.exists())
            with patch('app.organizer_apply.Popen'):
                result=start_application(store,{'job_id':job_id},resume=True)
            self.assertEqual(result['application']['id'],job_id)
            ApplyWorker(store,job_id).execute()
            self.assertEqual(self.job(store)['state'],'completed')
            self.assertFalse((release_path(folder, '2026-01') / 'release_images').exists())

    def test_existing_loose_duplicate_is_removed_only_when_contents_match(self):
        for identical in (True,False):
            with self.subTest(identical=identical), tempfile.TemporaryDirectory() as temporary:
                store,folder=self.setup_store(Path(temporary))
                source=folder/'Example 2026-01.zip';source.write_bytes(b'original')
                target=release_path(folder, '2026-01')/source.name;target.parent.mkdir()
                target.write_bytes(b'original' if identical else b'different'[:8])
                inode=target.stat().st_ino
                plan=self.preview(store,folder)
                self.assertTrue(source.exists()) # Preview is read-only.
                self.assertEqual(next(r for r in plan['files'] if r['source']==source.name)['action'],'duplicate')
                job_id=self.start(store,images=False);ApplyWorker(store,job_id).execute()
                self.assertEqual(target.stat().st_ino,inode)
                self.assertEqual(target.read_bytes(),b'original' if identical else b'different'[:8])
                self.assertEqual(source.exists(),not identical)
                self.assertEqual(self.job(store)['releases_review'],0 if identical else 1)
                self.assertEqual(store.history.was_downloaded(100),identical)

    def test_unsafe_destinations_and_conflicts_are_never_applied(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);source=folder/'Example 2026-01.zip';source.write_bytes(b'original')
            month=release_path(folder, '2026-01');month.mkdir();(month/source.name).write_bytes(b'original')
            plan=self.preview(store,folder);groups=ready_groups(plan)
            self.assertEqual(len(groups),1);self.assertEqual(len(groups[0]['records']),1)
            self.assertEqual(groups[0]['records'][0]['action'],'duplicate')
            plan['files'][0]['destination']='../outside.zip'
            with self.assertRaises(ValueError):ready_groups(plan)
            pinned=PinnedFolder(folder.parent,'Example')
            try:
                with self.assertRaises(ValueError):pinned.parent('../outside.zip')
            finally:pinned.close()

    def test_active_download_allows_apply_but_replaced_preview_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);self.archive(folder/'Example 2026-01.zip');self.preview(store,folder)
            with patch('app.organizer_apply.Popen') as launch:
                with self.assertRaises(ValueError):start_application(store,{'plan_id':'old','extract_images':True})
                with patch.object(store,'queue',return_value={'active':True}):
                    start_application(store,{'plan_id':'preview','extract_images':True})
                launch.assert_called_once()
                with self.assertRaises(FileExistsError):start_application(store,{'plan_id':'preview','extract_images':True})

    def test_preview_can_start_during_download_and_rejects_second_preview(self):
        import fcntl
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root)
            store.atomic_write(store.runs.path,{'state':'downloading'})
            with (root/'data/worker.lock').open('a') as lock,patch('app.folder_organizer.subprocess') as process_module:
                launch=process_module.Popen
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                payload={'dry_run':True,'topic_url':TOPIC,'creator_folder':'Example'}
                self.assertEqual(Organizer(store).start(payload)['state'],'starting')
                launch.assert_called_once()
                with self.assertRaises(FileExistsError):Organizer(store).start(payload)

    def test_downloaded_destination_reuse_survives_failed_history_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);source=folder/'Example 2026-01.zip';self.archive(source)
            self.preview(store,folder);job_id=self.start(store,images=False)
            target=release_path(folder, '2026-01')/source.name;target.parent.mkdir();target.write_bytes(source.read_bytes())
            original=target.read_bytes();inode=target.stat().st_ino
            with patch.object(store.history,'import_organized',side_effect=OSError('test database failure')):
                ApplyWorker(store,job_id).execute()
            self.assertEqual(self.job(store)['state'],'completed');self.assertGreater(self.job(store)['releases_review'],0);self.assertFalse(source.exists())
            self.assertFalse(store.history.was_downloaded(100))
            with patch('app.organizer_apply.Popen'):start_application(store,{'job_id':job_id},resume=True)
            ApplyWorker(store,job_id).execute()
            self.assertEqual(self.job(store)['state'],'completed');self.assertTrue(store.history.was_downloaded(100))
            self.assertEqual(target.read_bytes(),original);self.assertEqual(target.stat().st_ino,inode)

    def test_different_destination_arriving_after_preview_preserves_both_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,folder=self.setup_store(root);source=folder/'Example 2026-01.zip';source.write_bytes(b'original')
            self.preview(store,folder);job_id=self.start(store,images=False)
            target=release_path(folder, '2026-01')/source.name;target.parent.mkdir();target.write_bytes(b'conflict')
            ApplyWorker(store,job_id).execute()
            self.assertEqual(self.job(store)['state'],'completed');self.assertGreater(self.job(store)['releases_review'],0)
            self.assertEqual(source.read_bytes(),b'original');self.assertEqual(target.read_bytes(),b'conflict')
            self.assertFalse(store.history.was_downloaded(100))

    def test_mixed_volume_resume_rejoins_completed_first_part(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);store,folder=self.setup_store(root)
            image=root/'preview.jpg';image.write_bytes(os.urandom(12000))
            subprocess.run(['7z','a','-mx0','-v4k',str(folder/'Example 2026-01.7z'),str(image)],stdout=subprocess.DEVNULL,check=True)
            for part in folder.glob('*.7z.*'):
                if part.suffix!='.001':part.rename(folder/('Example 2026-01'+part.suffix))
            plan=self.preview(store,folder);job_id=self.start(store)
            job=self.job(store);records=job['groups'][0]['records']
            first=next(r for r in records if r['filename'].endswith('.001'))
            pinned=PinnedFolder(folder.parent,'Example')
            try:
                first['move_started']=True;pinned.move(first);first['moved']=True
            finally:pinned.close()
            job['groups']=[{'key':'2026-01/example 2026-01.7z','month':'2026-01','records':[first],'state':'completed'},
                           {'key':'2026-01/example 2026-01','month':'2026-01','records':[r for r in records if r is not first],'state':'needs_review'}]
            job.update(state='completed',releases_review=1,files_done=1,moves_done=1)
            store.atomic_write(store.root/'data/organizer-apply.json',job)
            with patch('app.organizer_apply.Popen'):start_application(store,{'job_id':job_id},resume=True)
            self.assertEqual(len(self.job(store)['groups']),1)
            ApplyWorker(store,job_id).execute()
            final=self.job(store)
            self.assertEqual(final['releases_review'],0)
            self.assertEqual(final['files_done'],len(records))
            self.assertEqual([p.read_bytes() for p in (release_path(folder, '2026-01') / 'release_images').iterdir()],[image.read_bytes()])
            for r in records:self.assertTrue((folder/r['destination']).is_file())

    def legacy_parts_job(self, root):
        store,folder=self.setup_store(root)
        parts=['Example 2026-01_part1.rar','Example 2026-01_part2.rar']
        for i,name in enumerate(parts):(folder/name).write_bytes(('archive part '+str(i+1)).encode())
        (folder/'Example 2026-02.zip').write_bytes(b'another release')
        plan=self.preview(store,folder);job_id=self.start(store)
        job=self.job(store)
        # Simulate the old journal: first part completed, second not processed,
        # and an unrelated release with cached extraction at its original index.
        job['groups']=[{'key':r['month']+'/'+r['filename'].casefold(),'month':r['month'],
                        'records':[r],'state':'pending'} for r in plan['files']]
        first=job['groups'][0];record=first['records'][0]
        pinned=PinnedFolder(folder.parent,'Example')
        try:
            record['move_started']=True;pinned.move(record);record['moved']=True
        finally:pinned.close()
        images_folder=release_path(folder, '2026-01') / 'release_images';images_folder.mkdir()
        image=images_folder/flat_image_name(parts[0],'gallery/preview.jpg');image.write_bytes(b'original image')
        first['images']=[{'path':image.name,'source_path':'gallery/preview.jpg','size':image.stat().st_size,'sha256':digest(image)}]
        store.history.import_organized(job,first['records'],first['images'],images_folder)
        first['state']='completed'
        cached=store.root/'data/organizer-work'/job_id/'2/images/output/other.jpg'
        cached.parent.mkdir(parents=True);cached.write_bytes(b'cached image')
        job['groups'][2]['images']=[{'path':flat_image_name('Example 2026-02.zip','other.jpg'),
                                   'source_path':'other.jpg','size':cached.stat().st_size,'sha256':digest(cached)}]
        job.update(state='failed',files_done=1,moves_done=1,releases_total=3,releases_done=1,
                   current_release=job['groups'][1]['key'],phase='extracting')
        store.atomic_write(store.root/'data/organizer-apply.json',job)
        return store,folder,job_id,parts,image

    def test_legacy_parts_resume_preserves_counts_images_history_and_cached_work(self):
        with tempfile.TemporaryDirectory() as temp:
            store,folder,job_id,parts,image=self.legacy_parts_job(Path(temp))
            first_inode=(release_path(folder, '2026-01')/parts[0]).stat().st_ino;image_inode=image.stat().st_ino
            with store.history.connect() as db:before=dict(db.execute('SELECT * FROM downloads').fetchone())
            old_job=self.job(store)
            with patch('app.organizer_apply.Popen'):
                status=start_application(store,{'job_id':job_id},resume=True)['application']
            self.assertEqual(status['files_done'],1);self.assertTrue(status['files'][0]['recorded'])
            job=self.job(store)
            self.assertEqual((job['releases_total'],job['releases_done']),(2,0))
            self.assertEqual([g['work_index'] for g in job['groups']],[1,2])
            self.assertEqual(len(job['groups'][0]['records']),2)
            backup=store.root/'data/organizer-jobs'/(job_id+'.before-volume-grouping.json')
            self.assertEqual(json.loads(backup.read_text()),old_job)
            def extract(first,work,progress,stopped,**kwargs):
                self.assertEqual(first.name,parts[0])
                self.assertEqual({p.name for p in first.parent.iterdir()},set(parts))
                for i,name in enumerate(parts):self.assertEqual((first.parent/name).read_bytes(),('archive part '+str(i+1)).encode())
                target=work/'output/gallery/preview.jpg';target.parent.mkdir(parents=True);target.write_bytes(b'original image')
                return [target]
            with patch('app.organizer_apply.extract_images',side_effect=extract) as extraction,patch.object(store.history,'import_organized',side_effect=OSError('temporary history error')):
                ApplyWorker(store,job_id).execute()
            self.assertEqual(extraction.call_count,1)
            failed=self.job(store)
            self.assertEqual((failed['state'],failed['files_done'],failed['moves_done']),('completed',1,3))
            self.assertTrue(Organizer(store).status()['application']['files'][0]['recorded'])
            self.assertFalse(Organizer(store).status()['application']['files'][1]['recorded'])
            with patch('app.organizer_apply.Popen'):
                start_application(store,{'job_id':job_id},resume=True)
            self.assertEqual([g.get('images') for g in self.job(store)['groups']],[g.get('images') for g in failed['groups']]) # Retry preserves cached images.
            self.assertEqual([g.get('work_index') for g in self.job(store)['groups']],[g.get('work_index') for g in failed['groups']])
            with patch('app.organizer_apply.extract_images',side_effect=AssertionError('must reuse both cached extractions')):
                ApplyWorker(store,job_id).execute()
            done=self.job(store)
            self.assertEqual((done['state'],done['files_done'],done['moves_done'],done['releases_done']),('completed',3,3,2))
            self.assertTrue(all(f['recorded'] for f in Organizer(store).status()['application']['files']))
            self.assertEqual((release_path(folder, '2026-01')/parts[0]).stat().st_ino,first_inode)
            self.assertEqual(image.stat().st_ino,image_inode)
            self.assertEqual(len(list(image.parent.iterdir())),1)
            with store.history.connect() as db:
                self.assertEqual(dict(db.execute('SELECT * FROM downloads WHERE id=?',(before['id'],)).fetchone()),before)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM downloads').fetchone()[0],3)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM organized_files').fetchone()[0],3)

    def test_resumed_group_rechecks_completed_part_before_touching_pending_files(self):
        for change in ('missing','changed'):
            with self.subTest(change=change),tempfile.TemporaryDirectory() as temp:
                store,folder,job_id,parts,image=self.legacy_parts_job(Path(temp))
                first=release_path(folder, '2026-01')/parts[0]
                if change=='missing':first.unlink()
                else:first.write_bytes(b'changed')
                with patch('app.organizer_apply.Popen'):
                    start_application(store,{'job_id':job_id},resume=True)
                with patch('app.organizer_apply.extract_images') as extraction:ApplyWorker(store,job_id).execute()
                extraction.assert_not_called()
                self.assertEqual(self.job(store)['state'],'completed');self.assertGreater(self.job(store)['releases_review'],0)
                self.assertTrue((folder/parts[1]).is_file());self.assertFalse((release_path(folder, '2026-01')/parts[1]).exists())
                with store.history.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM downloads').fetchone()[0],2)

    def test_fresh_preview_groups_underscore_parts_and_selects_one_competing_upload(self):
        with tempfile.TemporaryDirectory() as temp:
            store,folder=self.setup_store(Path(temp))
            for part in ('_part1','_part2'):(folder/('Example 2026-01'+part+'.rar')).write_bytes(b'part')
            plan=self.preview(store,folder)
            self.assertEqual(len(ready_groups(plan)),1)
            (folder/'Example 2026-01.part1.rar').write_bytes(b'competing part')
            plan=self.preview(store,folder)
            groups=ready_groups(plan)
            self.assertEqual(len(groups),1)
            self.assertEqual([r['filename'] for r in groups[0]['records']],['Example 2026-01.part1.rar'])
            self.assertEqual(len(groups[0]['previous_files']),2)
            # Selection follows the larger-upload policy; the worker still
            # validates its archive header before moving any previous files.


if __name__=='__main__':unittest.main()

class OrganizerRemountTests(unittest.TestCase):
 def test_remount(self):
  import copy
  from app.organizer_apply import identity, revalidate_reconnected_mount
  with tempfile.TemporaryDirectory() as d:
   base=Path(d);folder=base/'Artist';folder.mkdir();f=folder/'part.001';f.write_bytes(b'archive')
   actual=identity(f.stat());old={**actual,'device':123,'inode':456}
   current=[d,'//server/share','cifs',actual['device']]
   job={'base':d,'creator_folder':'Artist','mount':[d,'//server/share','cifs',123],'groups':[{'state':'pending','records':[{'source':f.name,'destination':f.name,'identity':old}], 'repairs':[{'original':{'source':f.name,'identity':old}}]}]}
   with patch('app.organizer_apply.mount_identity',return_value=tuple(current)):
    bad=copy.deepcopy(job);bad['groups'][0]['repairs'][0]['original']['identity']['size']+=1
    before=copy.deepcopy(bad)
    with self.assertRaisesRegex(ValueError,'File changed'):revalidate_reconnected_mount(bad)
    self.assertEqual(bad,before)
    wrong=copy.deepcopy(job);wrong['mount'][1]='//other/share'
    with self.assertRaisesRegex(ValueError,'different filesystem'):revalidate_reconnected_mount(wrong)
    self.assertTrue(revalidate_reconnected_mount(job));self.assertEqual(job['groups'][0]['records'][0]['identity'],actual)
    self.assertEqual(job['groups'][0]['repairs'][0]['original']['identity'],actual)
    self.assertFalse(revalidate_reconnected_mount(job))
