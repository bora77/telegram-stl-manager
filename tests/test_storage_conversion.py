import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from app.mmf_repack import repack
from app.file_delivery import digest
from app.release_images import listing
from app.storage_conversion import after_upload
from app.mmf_release_prepare import save as save_plan,rows as plans,confirm_released
from app.mmf_release_upload import execute,attempts,pad_source
from tests import test_mmf_release_upload as upload_tests
from tests.test_mmf_release_upload import FakeCLI,BotCLI
from tests.test_draco_conversion import mesh,ROOT
from tests import test_worker_images as worker_tests

class StorageLockTests(unittest.TestCase):
    def test_calendar_month_and_artist_folder_share_the_same_lock(self):
        from app.file_delivery import release_lock
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with release_lock(root,root,'Example','2026-09'):
                with self.assertRaises(BlockingIOError):
                    with release_lock(root,root,'Example','Example 2026-09',blocking=False):pass
                with release_lock(root,root,'Example','2026-10',blocking=False):pass

@unittest.skipUnless((ROOT/'.tools/draco/build.json').exists(),'Build Draco tools for integration tests.')
class StorageUploadTests(unittest.TestCase):
    setUp=upload_tests.UploadTests.setUp
    begin=upload_tests.UploadTests.begin
    def actual_archive(self):
        source=self.folder/'Model.stl';mesh(source)
        zip_path=self.folder/'original.zip'
        with zipfile.ZipFile(zip_path,'w') as z:z.writestr('Model.stl',source.read_bytes());z.writestr('readme.txt','Keep this')
        output=repack(zip_path,self.manager.directory/'test-pack','original',release_name='Example 2026-09',compression_level=0)[0]
        self.archive.write_bytes(output.read_bytes())
        self.plan.update(storage_mode='geometry',keys=['A'],release_key='release',outputs=[{'path':str(self.archive),'size':self.archive.stat().st_size,'sha256':digest(self.archive)}])
        save_plan(self.manager,self.plan)
        config=self.manager.store.config();config['release_draco_mode']='geometry';self.manager.store.atomic_write(self.manager.store.config_path,config)

    def test_upload_original_then_store_convert_and_confirm_original_receipt(self):
        self.actual_archive();original=self.archive.read_bytes();row=self.begin();client=FakeCLI()
        run=client._run
        def verify_upload(args,*rest,**kw):
            if args[1]=='release-upload' and '--photo' not in args:
                path=Path(args[args.index('--path')+1]);self.assertEqual(path.read_bytes(),original)
            return run(args,*rest,**kw)
        client._run=verify_upload;execute(self.manager,row,client)
        saved=plans(self.manager)[0]
        self.assertEqual(row['state'],'complete');self.assertEqual(saved['storage']['state'],'complete')
        self.assertFalse(self.archive.exists());self.assertEqual(saved['upload_outputs'][0]['sha256'],row['files'][-1]['sha256'])
        stored=Path(saved['outputs'][0]['path']);_,entries=listing(stored,self.manager.directory,lambda:False)
        self.assertIn('Model.drc',[e['name'] for e in entries]);self.assertNotIn('Model.stl',[e['name'] for e in entries])
        self.assertEqual(pad_source(self.manager,self.plan['id'])['id'],row['id'])
        confirm_released(self.manager,{'preparation_id':self.plan['id'],'attempt_id':row['id'],'confirmed':True})
        self.assertTrue(plans(self.manager)[0]['publication'])

    def test_naming_only_after_upload_keeps_original_upload_receipts(self):
        from app.storage_naming import DEFAULT_TEMPLATE
        self.actual_archive();original=self.archive.read_bytes()
        config=self.manager.store.config();config.update(release_draco_mode='off',storage_naming_template=DEFAULT_TEMPLATE);self.manager.store.atomic_write(self.manager.store.config_path,config)
        row=self.begin();execute(self.manager,row,FakeCLI());saved=plans(self.manager)[0]
        self.assertEqual(row['state'],'complete');self.assertEqual(saved['storage']['state'],'complete')
        target=Path(saved['outputs'][0]['path']);self.assertEqual(target.read_bytes(),original)
        self.assertIn(' - ',target.name);self.assertEqual(saved['upload_outputs'][0]['sha256'],row['files'][-1]['sha256'])
        self.assertEqual(pad_source(self.manager,self.plan['id'])['id'],row['id'])

    def test_storage_failure_preserves_successful_upload_and_can_retry_without_upload(self):
        self.actual_archive();row=self.begin()
        with patch('app.storage_conversion.deliver',side_effect=OSError('NAS disconnected')):execute(self.manager,row,FakeCLI())
        self.assertEqual(row['state'],'complete');self.assertTrue(self.archive.exists())
        plan=plans(self.manager)[0];self.assertEqual(plan['storage']['state'],'warning')
        with patch('app.draco_conversion.convert_members',side_effect=AssertionError('Reuse verified conversion cache')):after_upload(self.manager,plan,row)
        self.assertEqual(plans(self.manager)[0]['storage']['state'],'complete');self.assertFalse(self.archive.exists())

    def test_storage_retry_action_does_not_send_any_telegram_messages(self):
        from app.mmf_release_upload import start
        self.actual_archive();row=self.begin()
        with patch('app.storage_conversion.deliver',side_effect=OSError('NAS disconnected')):execute(self.manager,row,FakeCLI())
        with patch('app.mmf_release_upload.subprocess.Popen'):
            result=start(self.manager,{'retry_storage':self.plan['id']})
        retry=next(r for r in attempts(self.manager) if r['id']==result['attempt_id'])
        with patch('app.mmf_release_upload.TelegramCLI',side_effect=AssertionError('Storage retry must not access Telegram')):execute(self.manager,retry)
        self.assertEqual(plans(self.manager)[0]['storage']['state'],'complete')

    def test_storage_merge_preserves_a_concurrent_publication_confirmation(self):
        from app.storage_conversion import save_storage
        self.actual_archive();stale=dict(self.plan)
        published={**self.plan,'publication':{'keys':['A'],'method':'manual_external'}};save_plan(self.manager,published)
        stale['storage']={'state':'running','message':'Converting'};save_storage(self.manager,stale)
        self.assertEqual(plans(self.manager)[0]['publication'],published['publication'])

    def test_publication_cleanup_reloads_stored_outputs_after_waiting(self):
        from app.mmf_release_prepare import cleanup_published_sources
        self.actual_archive();directory=self.folder/(self.manager.label+' sources');directory.mkdir()
        original=directory/'download.zip';original.write_bytes(b'original download')
        item={'key':'A','repack':{'outputs':[{'path':str(original),'size':original.stat().st_size,'sha256':digest(original)}]}}
        self.plan.update(items=[item],publication={'keys':['A'],'method':'manual_external'})
        save_plan(self.manager,self.plan);stale=dict(self.plan)
        with self.manager.db() as db:db.execute('INSERT INTO completed VALUES (?,?)',('A',json.dumps(item)))
        row=self.begin();execute(self.manager,row,FakeCLI())
        cleanup_published_sources(self.manager,stale)
        saved=plans(self.manager)[0]
        self.assertEqual(saved['source_cleanup']['state'],'complete');self.assertFalse(original.exists())
        self.assertTrue(Path(saved['outputs'][0]['path']).exists())
        with self.manager.db() as db:item=json.loads(db.execute("SELECT data FROM completed WHERE key='A'").fetchone()[0])
        self.assertEqual(item['source_cleanup']['release_outputs'],saved['outputs'])

    def test_forward_after_storage_conversion_uses_original_telegram_receipt(self):
        self.actual_archive();pad=self.begin();pad_client=FakeCLI();execute(self.manager,pad,pad_client)
        self.plan=plans(self.manager)[0]
        from datetime import datetime
        from app.mmf_release_upload import start
        choice={'mode':'bot','profile':'eve','creator':'Example','month':datetime.now().strftime('%Y-%m'),'destination':'@example_bot'}
        with patch('app.mmf_release_upload.subprocess.Popen'):response=start(self.manager,{'preparation_id':self.plan['id'],'delivery':choice})
        row=next(r for r in attempts(self.manager) if r['id']==response['attempt_id']);client=BotCLI();client.pad_messages=pad_client.messages
        execute(self.manager,row,client)
        self.assertEqual(client.uploads,[]);self.assertEqual(row['representation'],'upload');self.assertTrue(client.completed)

    def test_explicit_reupload_uses_stored_representation(self):
        self.actual_archive();first=self.begin();execute(self.manager,first,FakeCLI())
        self.plan=plans(self.manager)[0];second=self.begin();client=FakeCLI();execute(self.manager,second,client)
        self.assertEqual(second['representation'],'storage')
        self.assertEqual(second['files'][-1]['sha256'],self.plan['outputs'][0]['sha256'])
        confirm_released(self.manager,{'preparation_id':self.plan['id'],'attempt_id':second['id'],'confirmed':True})


@unittest.skipUnless((ROOT/'.tools/draco/build.json').exists(),'Build Draco tools for integration tests.')
class StorageDownloadTests(unittest.TestCase):
    def test_split_archive_maps_all_original_parts_to_verified_stored_archive(self):
        from app.release_images import command
        with tempfile.TemporaryDirectory() as d:
            helper=worker_tests.WorkerImageTests();self.addCleanup(helper.doCleanups)
            root=Path(d);worker,store,sub,state,base=helper.setup_worker(root)
            worker.run['config']={**store.config(),'release_draco_mode':'geometry'}
            model=root/'model.stl';mesh(model)
            command(['a','-t7z','-mx0','-v4k',str(root/'Example 2026-09.7z'),str(model)],root,lambda:False)
            records=[];parts=sorted(root.glob('Example 2026-09.7z.*'));self.assertGreater(len(parts),1)
            for index,part in enumerate(parts,1):
                row=store.history.register(source_message_id=index,creator=sub['creator'],topic_url=sub['topic_url'],filename=part.name,bytes_total=part.stat().st_size,release_month='2026-09',batch_id=worker.batch)
                directory=state/'staging'/str(row['id']);directory.mkdir(parents=True)
                staged=directory/part.name;staged.write_bytes(part.read_bytes());receipt=directory/'receipt.json'
                receipt.write_text(json.dumps({'message_url':sub['topic_url']+'/'+str(index),'size':staged.stat().st_size,'sha256':digest(staged)}))
                records.append({'id':row['id'],'source_message_id':index,'filename':part.name,'staged':staged,'receipt':receipt,'month':'2026-09','sub':sub})
            worker.finish_release(records)
            with store.history.connect() as db:rows=[dict(r) for r in db.execute('SELECT * FROM downloads')]
            self.assertTrue(all(r['state']=='downloaded' for r in rows));self.assertEqual(sum(r['bytes_total'] for r in rows),sum(p.stat().st_size for p in parts))
            receipts=[json.loads(r['storage_receipt']) for r in rows]
            self.assertEqual(len({r['identity'] for r in receipts}),1)
            stored=Path(receipts[0]['outputs'][0]['destination']);self.assertTrue(stored.is_file())
            self.assertEqual(len(store.history.managed_releases({'r':stored.parent})['r']['archives']),1)

    def test_telegram_converts_before_final_move_and_keeps_source_identity(self):
        with tempfile.TemporaryDirectory() as d:
            helper=worker_tests.WorkerImageTests();self.addCleanup(helper.doCleanups)
            root=Path(d);worker,store,sub,state,base=helper.setup_worker(root)
            worker.run['config']={**store.config(),'release_draco_mode':'geometry'}
            model=root/'model.stl';mesh(model);archive=state/'incoming.zip'
            with zipfile.ZipFile(archive,'w') as z:z.writestr('model.stl',model.read_bytes())
            original_size=archive.stat().st_size;original_hash=digest(archive)
            item={'filename':'Example 2026-09.zip','source_message_id':1,'topic_url':sub['topic_url'],'message_url':sub['topic_url']+'/1','bytes_total':original_size}
            worker.transfer(sub,item,'2026-09',downloaded=archive)
            with store.history.connect() as db:row=dict(db.execute('SELECT * FROM downloads WHERE source_message_id=1').fetchone())
            self.assertEqual(row['state'],'downloaded');self.assertEqual(row['bytes_total'],original_size);self.assertEqual(row['sha256'],original_hash)
            receipt=json.loads(row['storage_receipt']);stored=Path(receipt['outputs'][0]['destination'])
            self.assertTrue(stored.is_file());self.assertFalse((stored.parent/item['filename']).exists())
            _,members=listing(stored,root,lambda:False);self.assertEqual([m['name'] for m in members],['model.drc'])
            self.assertTrue(store.history.was_downloaded(1));self.assertTrue(store.history.managed_releases({'r':stored.parent})['r']['available'])
            queue=store.history.queue(worker.batch);self.assertEqual(queue['completed_files'],1);self.assertNotIn('storage_receipt',queue['recent_completed'][0])
