import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from app.organizer_apply import ApplyWorker,start_application,application_status
from app.folder_organizer import Organizer
from tests import test_organizer_apply as fixtures

class FolderApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.helper=fixtures.OrganizerApplyTests();self.addCleanup(self.helper.doCleanups)
        self.store,self.folder=self.helper.setup_store(self.root)
        for month in ('01','02'):self.helper.archive(self.folder/f'Example 2026-{month}.zip')
        self.plan=self.helper.preview(self.store,self.folder)
    def start(self,folder=None):
        payload={'plan_id':self.plan['id'],'extract_images':False}
        if folder is not None:payload['release_folder']=folder
        with patch('app.organizer_apply.Popen'):return start_application(self.store,payload)['application']['id']
    def test_apply_one_folder_then_another_without_touching_other_sources(self):
        original=(self.folder/'Example 2026-02.zip').read_bytes()
        first=self.start('Example 2026-01');ApplyWorker(self.store,first).execute()
        self.assertEqual(self.helper.job(self.store)['files_total'],1)
        self.assertEqual((self.folder/'Example 2026-02.zip').read_bytes(),original)
        self.assertFalse((self.folder/'Example 2026-02').exists())
        self.assertFalse(self.store.history.was_downloaded(101))
        second=self.start('Example 2026-02');ApplyWorker(self.store,second).execute()
        self.assertEqual(self.helper.job(self.store)['files_done'],1)
        self.assertEqual(set(json.loads(Organizer(self.store).path.read_text())['folder_results']),{'Example 2026-01','Example 2026-02'})
    def test_apply_all_skips_completed_folder_scope(self):
        first=self.start('Example 2026-01');ApplyWorker(self.store,first).execute()
        remaining=self.start();job=self.helper.job(self.store)
        self.assertEqual({g['release_directory'] for g in job['groups']},{'Example 2026-02'})
        ApplyWorker(self.store,remaining).execute();self.assertEqual(self.helper.job(self.store)['releases_review'],0)
    def test_unpreviewed_or_unsafe_folder_rejected_before_start(self):
        for folder in ('../outside','missing-folder',''):
            with self.assertRaises(ValueError):self.start(folder)
        with self.assertRaises(ValueError):start_application(self.store,{'plan_id':self.plan['id'],'extract_images':False,'release_folder':None})
        self.assertEqual(len(list(self.folder.glob('*.zip'))),2)
    def test_multiple_archives_in_a_folder_count_as_one_release(self):
        self.helper.archive(self.folder/'Example 2026-01 Extra.zip');self.plan=self.helper.preview(self.store,self.folder)
        job=self.start('Example 2026-01');ApplyWorker(self.store,job).execute()
        state=application_status(self.store)
        self.assertEqual((state['folder_total'],state['folder_done'],state['files_total']),(1,1,2))
