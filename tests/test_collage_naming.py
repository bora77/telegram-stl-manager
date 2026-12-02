from pathlib import Path
from types import SimpleNamespace
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from app.collage_naming import rename_month,preview
from app.collage_sets import read,paths,FORMAT
from app.file_delivery import digest
from app.storage_naming import DEFAULT_TEMPLATE
from tests import test_organizer_apply as fixtures

class CollageNamingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        helper=fixtures.OrganizerApplyTests();self.addCleanup(helper.doCleanups);self.store,self.folder=helper.setup_store(self.root)
        self.month='Example 2026-01';self.directory=self.folder/self.month;self.directory.mkdir()
        self.old=self.directory/'Example-2026-01.jpg';self.old.write_bytes(b'unchanged collage pixels')
        self.target=self.directory/'Example - 2026-01.jpg'
        self.job={'base':str(self.folder.parent),'creator_folder':self.folder.name,'storage_config':{'storage_naming_template':DEFAULT_TEMPLATE}}
        self.worker=SimpleNamespace(store=self.store,job=self.job,check=lambda:None,stopped=lambda:False,save=lambda:None,progress=lambda *args:None)

    def test_preview_read_only_then_rename_keeps_pixels_and_manifest(self):
        preview(self.job,[self.month]);self.assertEqual(self.job['collage_name_plan'][self.month][0]['target'],self.target.name)
        self.assertTrue(self.old.exists());self.assertFalse(self.target.exists())
        rename_month(self.worker,self.month)
        self.assertFalse(self.old.exists());self.assertEqual(self.target.read_bytes(),b'unchanged collage pixels')
        self.assertEqual(paths(self.directory),[self.target])
        rename_month(self.worker,self.month);self.assertEqual(paths(self.directory),[self.target])

    def test_collision_does_not_replace_or_remove_files(self):
        self.target.write_bytes(b'user changed collage')
        with self.assertRaisesRegex(ValueError,'different collage'):rename_month(self.worker,self.month)
        self.assertTrue(self.old.exists());self.assertEqual(self.target.read_bytes(),b'user changed collage')

    def test_resume_after_manifest_commit_updates_export_and_removes_old_name(self):
        manifest={'format':FORMAT,'files':[{'filename':self.old.name,'size':self.old.stat().st_size,'sha256':digest(self.old),'export_id':'e','kind':'model','label':'Test model'}]}
        self.store.atomic_write(self.directory/'.collage-set.json',manifest)
        with sqlite3.connect(self.root/'data/collages.sqlite3') as db:
            db.execute('CREATE TABLE releases(id,base,folder,month)');db.execute('CREATE TABLE exports(id,filename,sha256,state,release_id)')
            db.execute('INSERT INTO releases VALUES(?,?,?,?)',('r',self.job['base'],self.folder.name,self.month))
            db.execute('INSERT INTO exports VALUES(?,?,?,?,?)',('e',self.old.name,digest(self.old),'completed','r'))
        real=Path.unlink
        def stop(path,*args,**kwargs):
            if path==self.old:raise OSError('Interrupted cleanup')
            return real(path,*args,**kwargs)
        with patch.object(Path,'unlink',stop),self.assertRaisesRegex(OSError,'Interrupted'):rename_month(self.worker,self.month)
        self.assertTrue(self.job['collage_name_jobs'][self.month]['committed']);self.assertTrue(self.old.exists())
        rename_month(self.worker,self.month);self.assertFalse(self.old.exists())
        self.assertEqual(read(self.directory)['files'][0]['label'],'Test model')
        with sqlite3.connect(self.root/'data/collages.sqlite3') as db:self.assertEqual(db.execute('SELECT filename FROM exports').fetchone()[0],self.target.name)

    def test_prepared_release_collages_are_preserved(self):
        with patch('app.collage_naming.referenced_by_release',return_value=True):rename_month(self.worker,self.month)
        self.assertTrue(self.old.exists());self.assertFalse(self.target.exists())
        self.assertEqual(self.job['collage_name_jobs'][self.month]['state'],'protected')
