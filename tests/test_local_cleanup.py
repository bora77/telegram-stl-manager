import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from types import SimpleNamespace
from app.local_cleanup import clean_plan,LocalCleanup


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.base=self.root/'destination';self.base.mkdir()
        self.plan={'id':'a'*64,'state':'complete','base':str(self.base),'folder':'Artist','release_folder':'Artist 2026-01','title':'Artist 2026-01'}
        content=b'verified archive';self.sha=hashlib.sha256(content).hexdigest()
        self.final=self.base/'Artist/Artist 2026-01/release.7z';self.final.parent.mkdir(parents=True);self.final.write_bytes(content)
        self.local=self.root/'data/mmf/release-preparation'/self.plan['id']/'packed/release.7z';self.local.parent.mkdir(parents=True);self.local.write_bytes(content)
        (self.local.parent/'repack.json').write_text(json.dumps({'outputs':[{'name':self.local.name,'size':len(content),'sha256':self.sha}]}))
        self.plan['outputs']=[{'path':str(self.final),'size':len(content),'sha256':self.sha}]
        self.store=SimpleNamespace(root=self.root,config=lambda:{'download_directory':str(self.base)},atomic_write=lambda p,d:Path(p).write_text(json.dumps(d)))

    def test_only_verified_archive_duplicate_is_removed(self):
        thumbnail=self.root/'data/thumbnail.jpg';thumbnail.write_bytes(b'keep')
        pending=self.root/'data/mmf/staging/source.zip';pending.parent.mkdir();pending.write_bytes(b'keep')
        preview=clean_plan(self.root,'mmf',self.plan)
        self.assertTrue(self.local.exists());self.assertEqual(preview['files'],1)
        result=clean_plan(self.root,'mmf',self.plan,delete=True)
        self.assertEqual(result['removed_bytes'],len(b'verified archive'))
        self.assertFalse(self.local.exists());self.assertTrue(self.final.exists());self.assertTrue(thumbnail.exists());self.assertTrue(pending.exists())
        self.assertTrue((self.local.parent/'repack.json').exists())

    def test_missing_or_changed_final_keeps_local(self):
        self.final.write_bytes(b'wrong')
        with self.assertRaises(ValueError):clean_plan(self.root,'mmf',self.plan,delete=True)
        self.assertTrue(self.local.exists());self.final.unlink()
        with self.assertRaises(FileNotFoundError):clean_plan(self.root,'mmf',self.plan,delete=True)
        self.assertTrue(self.local.exists())

    def test_symlinks_and_incomplete_plans_are_not_cleaned(self):
        self.plan['state']='pending';self.assertEqual(clean_plan(self.root,'mmf',self.plan,delete=True)['files'],0)
        self.plan['state']='complete';self.local.unlink();self.local.symlink_to(self.final)
        with self.assertRaises(OSError):clean_plan(self.root,'mmf',self.plan,delete=True)
        self.assertTrue(self.final.exists())

    def test_apply_requires_preview_and_rejects_changes(self):
        db=sqlite3.connect(self.root/'data/mmf/manager.sqlite3');db.execute('CREATE TABLE telegram_preparations(data TEXT)');db.execute('INSERT INTO telegram_preparations VALUES(?)',(json.dumps(self.plan),));db.commit();db.close()
        service=LocalCleanup(self.store,lambda:False)
        with self.assertRaises(ValueError):service.start({'action':'apply','id':'unknown'})
        service.start({'action':'preview'})
        def finish():
            for _ in range(100):
                result=service.status()
                if result['phase'] not in ('checking','removing'):return result
                time.sleep(.01)
            self.fail('Cleanup did not finish')
        preview=finish();self.assertEqual(preview['phase'],'ready')
        self.local.write_bytes(b'changed archive')
        service.start({'action':'apply','id':preview['id']});result=finish()
        self.assertEqual(result['freed_bytes'],0);self.assertTrue(self.local.exists())
        self.assertIn('changed since preview',result['releases'][0]['message'])
