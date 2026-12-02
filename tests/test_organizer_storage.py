import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from app.organizer_apply import ApplyWorker,start_application,ready_groups
from app.folder_organizer import Organizer,match_files
from app.release_images import listing
from tests import test_organizer_apply as organizer_tests
from tests.test_draco_conversion import mesh,ROOT

@unittest.skipUnless((ROOT/'.tools/draco/build.json').exists(),'Build Draco tools for integration tests.')
class OrganizerStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.helper=organizer_tests.OrganizerApplyTests();self.addCleanup(self.helper.doCleanups)
        self.store,self.folder=self.helper.setup_store(self.root)
        config=self.store.config();config['release_draco_mode']='geometry';self.store.atomic_write(self.store.config_path,config)
        model=self.root/'Model.stl';mesh(model)
        self.archive=self.folder/'Example 2026-09.zip'
        with zipfile.ZipFile(self.archive,'w') as z:z.writestr('Model.stl',model.read_bytes())
        self.bytes=self.archive.read_bytes()

    def preview(self):
        plan=self.helper.preview(self.store,self.folder);config=self.store.config()
        plan['attachments']=[{'source_message_id':100,'message_url':organizer_tests.TOPIC+'/100','filename':self.archive.name,'bytes_total':len(self.bytes)}]
        match_files(plan['files'],plan['attachments'],set())
        plan['storage_mode']=config['release_draco_mode'];plan['storage_config']={k:v for k,v in config.items() if k.startswith('release_compression') or k=='release_volume_mib'}
        self.store.atomic_write(Organizer(self.store).path,plan)
        return Organizer(self.store).status()

    def start(self):
        with patch('app.organizer_apply.Popen'):result=start_application(self.store,{'plan_id':'preview','extract_images':False})
        return result['application']['id']

    def job(self):return json.loads((self.store.root/'data/organizer-apply.json').read_text())

    def test_preview_is_read_only_apply_converts_and_next_preview_recognizes_storage(self):
        plan=self.preview();self.assertEqual(self.archive.read_bytes(),self.bytes)
        self.assertTrue(plan['files'][0]['storage_conversion_planned'])
        job_id=self.start();self.assertEqual(self.archive.read_bytes(),self.bytes)
        ApplyWorker(self.store,job_id).execute();job=self.job()
        self.assertEqual(job['releases_review'],0,job);self.assertEqual(job['groups'][0]['storage']['state'],'complete')
        receipt=job['groups'][0]['storage']['receipt'];stored=Path(receipt['outputs'][0]['destination'])
        self.assertFalse(self.archive.exists());self.assertTrue(stored.is_file())
        _,members=listing(stored,self.root,lambda:False);self.assertEqual([m['name'] for m in members],['Model.drc'])
        self.assertTrue(self.store.history.was_downloaded(100))
        plan=self.preview();row=plan['files'][0]
        self.assertTrue(row['storage_managed']);self.assertTrue(row['already_recorded']);self.assertFalse(row['storage_conversion_planned'])
        self.assertEqual(row['telegram_status'],'matched')

    def test_changed_target_can_decode_managed_storage_copy(self):
        self.preview();job_id=self.start();ApplyWorker(self.store,job_id).execute()
        before=self.job()['groups'][0]['storage']['receipt'];old=Path(before['outputs'][0]['destination'])
        config=self.store.config();config['release_draco_mode']='decode';self.store.atomic_write(self.store.config_path,config)
        plan=self.preview();self.assertTrue(plan['files'][0]['storage_conversion_planned'])
        job_id=self.start();ApplyWorker(self.store,job_id).execute();job=self.job()
        self.assertEqual(job['releases_review'],0,job)
        stored=Path(job['groups'][0]['storage']['receipt']['outputs'][0]['destination'])
        self.assertFalse(old.exists());_,members=listing(stored,self.root,lambda:False)
        self.assertEqual([m['name'] for m in members],['Model.stl'])
        with self.store.history.connect() as db:row=dict(db.execute('SELECT * FROM downloads WHERE source_message_id=100').fetchone())
        self.assertEqual(row['filename'],'Example 2026-09.zip');self.assertEqual(row['bytes_total'],len(self.bytes))

    def test_failed_storage_keeps_original_and_resume_uses_same_plan(self):
        self.preview();job_id=self.start()
        with patch('app.organizer_storage.deliver',side_effect=OSError('NAS write failed')):ApplyWorker(self.store,job_id).execute()
        job=self.job();self.assertEqual(job['releases_review'],1)
        original=self.folder/job['groups'][0]['records'][0]['destination'];self.assertEqual(original.read_bytes(),self.bytes)
        with patch('app.organizer_apply.Popen'):start_application(self.store,{'job_id':job_id},resume=True)
        ApplyWorker(self.store,job_id).execute();job=self.job()
        self.assertEqual(job['releases_review'],0);self.assertFalse(original.exists())

    def test_resume_after_history_commit_does_not_require_removed_originals(self):
        self.preview();job_id=self.start();ApplyWorker(self.store,job_id).execute();job=self.job()
        group=job['groups'][0];group['state']='needs_review';group['error']='Interrupted after committing storage'
        for r in group['records']:r['recorded']=False
        job.update(files_done=0,releases_done=0,releases_review=1);self.store.atomic_write(self.store.root/'data/organizer-apply.json',job)
        with patch('app.organizer_apply.Popen'):start_application(self.store,{'job_id':job_id},resume=True)
        ApplyWorker(self.store,job_id).execute();self.assertEqual(self.job()['releases_review'],0)

    def test_config_change_requires_a_new_preview(self):
        self.preview();config=self.store.config();config['release_draco_mode']='q20';self.store.atomic_write(self.store.config_path,config)
        with self.assertRaisesRegex(ValueError,'format changed'):self.start()
        self.assertEqual(self.archive.read_bytes(),self.bytes)

    def test_release_managed_archive_is_recorded_without_invalidating_upload_file(self):
        import sqlite3
        release=self.folder/'Example 2026-09';release.mkdir();self.archive=self.archive.rename(release/self.archive.name)
        database=self.store.root/'data/mmf/manager.sqlite3';database.parent.mkdir()
        with sqlite3.connect(database) as db:
            db.execute('CREATE TABLE telegram_preparations(id TEXT,data TEXT)')
            db.execute('INSERT INTO telegram_preparations VALUES (?,?)',('release',json.dumps({'folder':'Example','state':'complete','outputs':[{'path':str(self.archive),'size':len(self.bytes)}]})))
        plan=self.preview();self.assertEqual(plan['files'][0]['storage_protected'],'MMF');self.assertFalse(plan['files'][0]['storage_conversion_planned'])
        job_id=self.start();ApplyWorker(self.store,job_id).execute()
        self.assertEqual(self.archive.read_bytes(),self.bytes);self.assertTrue(self.store.history.was_downloaded(100))
