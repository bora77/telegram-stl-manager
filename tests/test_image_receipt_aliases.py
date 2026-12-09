import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from app.file_delivery import digest
from app.organizer_apply import ApplyWorker,start_application
from app.folder_organizer import Organizer
from tests import test_organizer_apply as organizer_tests
TOPIC=organizer_tests.TOPIC


class ImageReceiptAliasesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.helper=organizer_tests.OrganizerApplyTests();self.store,self.folder=self.helper.setup_store(Path(self.tmp.name))
        self.images=self.folder/'Example 2026-01'/'release_images';self.images.mkdir(parents=True)
        self.records=[{'filename':'Example 2026-01.zip','size':100}]
    def image(self,name,content=b'picture'):
        path=self.images/name;path.write_bytes(content)
        return {'path':name,'source_path':'inside/preview.jpg','size':len(content),'sha256':digest(path)}
    def test_equal_verified_images_keep_original_names_and_timestamp(self):
        old=self.image('old.jpg');new=self.image('new.jpg')
        original=self.store.history.record_image_extraction(TOPIC,self.records,[old],self.images)
        result=self.store.history.record_image_extraction(TOPIC,self.records,[new],self.images)
        self.assertEqual(result['images'],[old]);self.assertEqual(result['completed_at'],original['completed_at'])
        self.assertEqual(self.store.history.image_extraction(TOPIC,self.records,self.images)['images'],[old])
        self.assertTrue((self.images/'new.jpg').exists()) # No alias deletion can break a draft.
    def test_changed_content_and_changed_multiplicity_are_rejected(self):
        old=self.image('old.jpg');self.store.history.record_image_extraction(TOPIC,self.records,[old],self.images)
        for incoming in [[self.image('different.jpg',b'different')],[self.image('a.jpg'),self.image('b.jpg')]]:
            with self.assertRaises(ValueError):self.store.history.record_image_extraction(TOPIC,self.records,incoming,self.images)
        self.assertEqual(self.store.history.image_extraction(TOPIC,self.records,self.images)['images'],[old])
    def test_actual_files_must_match_both_receipts(self):
        old=self.image('old.jpg');new=self.image('new.jpg');self.store.history.record_image_extraction(TOPIC,self.records,[old],self.images)
        (self.images/'new.jpg').write_bytes(b'tampered')
        with self.assertRaises(ValueError):self.store.history.record_image_extraction(TOPIC,self.records,[new],self.images)
        (self.images/'new.jpg').write_bytes(b'picture');(self.images/'old.jpg').unlink()
        with self.assertRaises((OSError,ValueError)):self.store.history.record_image_extraction(TOPIC,self.records,[new],self.images)
    def test_organize_renamed_archive_reuses_source_images_without_duplicates(self):
        archive=self.folder/'Example 2026-01.zip';self.helper.archive(archive)
        config=self.store.config();config['storage_naming_template']='{artist} - {month} - {model}';self.store.atomic_write(self.store.config_path,config)
        plan=self.helper.preview(self.store,self.folder);plan['storage_config']={'storage_naming_template':config['storage_naming_template']};plan['storage_mode']='off';self.store.atomic_write(Organizer(self.store).path,plan)
        first=self.helper.start(self.store);ApplyWorker(self.store,first).execute()
        self.assertEqual(self.helper.job(self.store)['releases_review'],0)
        names={p.name for p in self.images.iterdir()};self.assertEqual(len(names),2)
        # Older downloader naming receipts did not create an image-cache alias
        # for the renamed archive. Reproduce that exact starting state.
        renamed=next((self.folder/'Example 2026-01').glob('*.zip'))
        alias=self.store.history.image_identity(TOPIC,[{'filename':renamed.name,'size':renamed.stat().st_size}],self.images)[0]
        with self.store.history.connect() as db:db.execute('DELETE FROM image_extractions WHERE identity=?',(alias,))
        for _ in range(2):
            plan=self.helper.preview(self.store,self.folder);plan['storage_config']={'storage_naming_template':config['storage_naming_template']};plan['storage_mode']='off';self.store.atomic_write(Organizer(self.store).path,plan)
            with patch('app.organizer_apply.Popen'):result=start_application(self.store,{'plan_id':plan['id'],'extract_images':True,'create_collages':True})
            with patch('app.organizer_apply.extract_images',side_effect=AssertionError('Must reuse original image receipt')) as extraction,patch('app.organizer_collages.generate_ready'):
                ApplyWorker(self.store,result['application']['id']).execute();extraction.assert_not_called()
            job=self.helper.job(self.store);self.assertEqual(job['state'],'completed',job.get('message'));self.assertEqual(job['releases_review'],0)
            self.assertTrue(job['groups'][0]['images_reused']);self.assertEqual({p.name for p in self.images.iterdir()},names)
