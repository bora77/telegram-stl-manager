import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from app.storage_naming import filename,names,validate,DEFAULT_TEMPLATE
from app.organizer_apply import ApplyWorker,start_application
from app.folder_organizer import Organizer,inventory,match_files
from app.organizer_storage import annotate
from tests import test_organizer_apply as organizer_tests

CONFIG={'storage_naming_template':DEFAULT_TEMPLATE}

class NamingTests(unittest.TestCase):
    def test_same_directory_publication_preserves_original_until_commit(self):
        from app.storage_naming import deliver_stored
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);folder=base/'Artist'/'Artist 2024-08';folder.mkdir(parents=True)
            source=folder/'old.zip';source.write_bytes(b'archive data')
            target,size,sha=deliver_stored(source,base,'Artist','2024-08','new.zip',release_directory=folder.name)
            self.assertTrue(source.exists());self.assertEqual(target.read_bytes(),source.read_bytes())
            self.assertEqual(target.stat().st_ino,source.stat().st_ino)
            source.unlink();self.assertEqual(target.read_bytes(),b'archive data')

    def test_optional_model_and_multipart_extensions(self):
        for original,expected in [
            ('ZEZStudios - 2024-08 - Spiderman.7z.001','ZEZ Studios - 2024-08 - Spiderman.7z.001'),
            ('ZEZStudios - 2024-08 - Spiderman.7z.002','ZEZ Studios - 2024-08 - Spiderman.7z.002'),
            ('ZEZ Studios 2024-08.rar','ZEZ Studios - 2024-08.rar'),
            ('ZEZStudios 2024-08 Lion-O.zip','ZEZ Studios - 2024-08 - Lion-O.zip'),
            ('ZEZStudios 2024-08 Agent 47.part03.rar','ZEZ Studios - 2024-08 - Agent 47.part03.rar'),
            ('ZEZStudios 2024-08 Addendum 2.7z','ZEZ Studios - 2024-08 - Addendum 2.7z')]:
            with self.subTest(original=original):self.assertEqual(filename(original,'- ZEZ Studios','2024-08',CONFIG),expected)
    def test_named_release_and_original_mode(self):
        self.assertEqual(filename('Artist Welcome Pack.zip','Artist',None,CONFIG,release='Artist Welcome Pack'),'Artist - Welcome Pack.zip')
        self.assertEqual(filename('untouched.7z.001','Artist','2024-08',{}),'untouched.7z.001')
        self.assertEqual(filename('Artist 2024-08.rar','Artist','2024-08',{'storage_naming_template':'{month}_{artist}_{model}'}),'2024-08_Artist.rar')
    def test_invalid_templates_and_collisions(self):
        for value in ('../{model}','{unknown}','{model!r}','{model:10}','fixed','{artist}/model'):
            with self.subTest(value=value),self.assertRaises(ValueError):validate(value)
        with self.assertRaises(ValueError):names(['Model A.zip','Model B.zip'],'Artist','2024-08',{'storage_naming_template':'{artist} - {month}'})

class DownloadNamingTests(unittest.TestCase):
    def test_download_renames_storage_without_changing_source_identity(self):
        from tests import test_worker_images
        from app.file_delivery import digest
        with tempfile.TemporaryDirectory() as d:
            helper=test_worker_images.WorkerImageTests();self.addCleanup(helper.doCleanups)
            worker,store,sub,state,base=helper.setup_worker(Path(d))
            worker.run['config']={**store.config(),**CONFIG}
            source=state/'source.zip'
            with zipfile.ZipFile(source,'w') as z:z.writestr('Model.stl',b'original data')
            size=source.stat().st_size;sha=digest(source)
            item={'filename':'Example 2026-09 Model.zip','source_message_id':1,'topic_url':sub['topic_url'],'message_url':sub['topic_url']+'/1','bytes_total':size}
            worker.transfer(sub,item,'2026-09',downloaded=source)
            with store.history.connect() as db:row=dict(db.execute('SELECT * FROM downloads WHERE source_message_id=1').fetchone())
            self.assertEqual(row['state'],'downloaded');self.assertEqual(row['filename'],item['filename']);self.assertEqual(row['bytes_total'],size)
            target=Path(row['original_destination']);self.assertEqual(target.name,'Example - 2026-09 - Model.zip');self.assertEqual(digest(target),sha)
            self.assertEqual(json.loads(row['storage_receipt'])['sources'][0]['size'],size)

class OrganizerNamingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.helper=organizer_tests.OrganizerApplyTests();self.addCleanup(self.helper.doCleanups)
        self.store,self.folder=self.helper.setup_store(self.root)
        self.archive=self.folder/'Example 2026-01 Model A.zip'
        with zipfile.ZipFile(self.archive,'w') as z:z.writestr('model.stl',b'original mesh')
        self.original=self.archive.read_bytes();self.plan=self.helper.preview(self.store,self.folder)
        config=self.store.config();config.update(CONFIG);self.store.atomic_write(self.store.config_path,config)
        self.plan['storage_config']=CONFIG;annotate(self.plan,self.store.history)
        self.store.atomic_write(Organizer(self.store).path,self.plan)
    def start(self):
        with patch('app.organizer_apply.Popen'):return start_application(self.store,{'plan_id':self.plan['id'],'extract_images':False})['application']['id']
    def test_preview_and_apply_preserve_identity_and_next_preview(self):
        self.assertTrue(self.plan['files'][0]['storage_rename_planned']);self.assertEqual(self.archive.read_bytes(),self.original)
        job=self.start();ApplyWorker(self.store,job).execute()
        target=self.folder/'Example 2026-01'/'Example - 2026-01 - Model A.zip'
        self.assertEqual(target.read_bytes(),self.original);self.assertFalse(self.archive.exists())
        with self.store.history.connect() as db:row=dict(db.execute('SELECT * FROM downloads WHERE source_message_id=100').fetchone())
        self.assertEqual(row['filename'],self.archive.name);self.assertEqual(row['original_destination'],str(target));self.assertEqual(row['state'],'downloaded')
        plan={**self.plan,'files':inventory(self.folder)};match_files(plan['files'],plan['attachments'],set());annotate(plan,self.store.history)
        self.assertTrue(plan['files'][0]['already_recorded']);self.assertFalse(plan['files'][0]['storage_rename_planned'])
    def test_collision_preserves_both_files(self):
        target=self.folder/'Example 2026-01'/'Example - 2026-01 - Model A.zip';target.parent.mkdir();target.write_bytes(b'different existing file')
        job=self.start();ApplyWorker(self.store,job).execute()
        result=json.loads((self.root/'data/organizer-apply.json').read_text())
        self.assertEqual(result['releases_review'],1);self.assertEqual(target.read_bytes(),b'different existing file')
        self.assertEqual((target.parent/self.archive.name).read_bytes(),self.original)

    def test_identical_uploads_with_different_image_paths_share_one_archive(self):
        import io
        from PIL import Image
        image=io.BytesIO();Image.new('RGB',(16,16),'red').save(image,format='PNG')
        with zipfile.ZipFile(self.archive,'a') as z:z.writestr('preview.png',image.getvalue())
        self.original=self.archive.read_bytes();other=self.folder/'2026.01 - Model A.zip';other.write_bytes(self.original)
        self.plan=self.helper.preview(self.store,self.folder);self.plan['storage_config']=CONFIG
        annotate(self.plan,self.store.history);self.store.atomic_write(Organizer(self.store).path,self.plan)
        with patch('app.organizer_apply.Popen'):job=start_application(self.store,{'plan_id':self.plan['id'],'extract_images':True})['application']['id']
        ApplyWorker(self.store,job).execute()
        result=json.loads((self.root/'data/organizer-apply.json').read_text());self.assertEqual(result['releases_review'],0,result['message'])
        outputs=list((self.folder/'Example 2026-01').glob('*.zip'));self.assertEqual(len(outputs),1);self.assertEqual(outputs[0].read_bytes(),self.original)
        stored=self.store.history.stored_files(organizer_tests.TOPIC)
        self.assertEqual(len(next(iter(stored.values()))['origins']),2)
        # A later rename must update both Telegram identities, not just the last upload.
        config=self.store.config();config['storage_naming_template']='{artist}_{month}_{model}';self.store.atomic_write(self.store.config_path,config)
        self.plan.update(id='second',files=inventory(self.folder),storage_config={'storage_naming_template':config['storage_naming_template']})
        match_files(self.plan['files'],self.plan['attachments'],set());annotate(self.plan,self.store.history);self.store.atomic_write(Organizer(self.store).path,self.plan)
        job=self.start();ApplyWorker(self.store,job).execute()
        with self.store.history.connect() as db:rows=list(db.execute('SELECT original_destination FROM downloads'))
        self.assertEqual(len(rows),2);self.assertTrue(all(Path(r[0]).name=='Example_2026-01_Model A.zip' for r in rows))
    def test_changed_template_requires_preview(self):
        config=self.store.config();config['storage_naming_template']='{original}';self.store.atomic_write(self.store.config_path,config)
        with self.assertRaisesRegex(ValueError,'naming changed'):self.start()
