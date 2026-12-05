import hashlib
import errno
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from app.processing_verification import scope,current,image_delivery_batch
from app.file_delivery import digest,local_digest,deliver
from tests import test_processing_cpu as fixture

class WorkerVerificationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture.CpuWorkerTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.store=self.fixture.store;self.base=self.fixture.base
    def test_content_hashing_runs_on_worker_and_reuses_unchanged_proof(self):
        path=self.base/'archive.bin';path.write_bytes(b'payload'*10000);expected=hashlib.sha256(path.read_bytes()).hexdigest()
        owner=threading.get_ident();calls=[];actual=self.fixture.worker.package
        def verify(job):calls.append(job['action']);return actual(job)
        def guarded(path):
            if threading.get_ident()==owner and Path(path).suffix!='.json':raise AssertionError('Controller must not hash archive contents')
            return local_digest(path)
        with patch.object(self.fixture.worker,'package',side_effect=verify),patch('app.file_delivery.local_digest',side_effect=guarded),scope(self.store):
            self.assertEqual(digest(path),expected);self.assertEqual(digest(path),expected)
        self.assertEqual(calls.count('verify'),1)
    def test_batch_checks_all_images_before_publishing(self):
        sources=[]
        for index in range(2):
            p=self.base/f'source-{index}.png';p.write_bytes(bytes([index])*1024);sources.append(p)
        with scope(self.store):
            current().files(sources)
            with image_delivery_batch():
                targets=[deliver(p,self.base,'Artist','2026-01',p.name)[0] for p in sources]
                self.assertTrue(all(not p.exists() for p in targets))
                # Owned SMB copies get explicit timestamps before the remote
                # snapshot, avoiding provisional client-side write times.
                for item in current().batch.items:
                    self.assertEqual(item['identity'][3]%1_000_000_000,0)
                    self.assertEqual(item['path'].stat().st_mtime_ns,item['identity'][3])
            self.assertTrue(all(p.exists() for p in targets))
        self.assertEqual([p.read_bytes() for p in sources],[p.read_bytes() for p in targets])
    def test_damaged_transfer_is_not_published_or_recorded(self):
        source=self.base/'source.png';source.write_bytes(b'correct')
        with scope(self.store):
            current().files([source])
            with self.assertRaises(ValueError):
                with image_delivery_batch():
                    target=deliver(source,self.base,'Artist','2026-01','image.png')[0]
                    temp=current().batch.items[0]['path'];temp.write_bytes(b'changed')
            self.assertFalse(target.exists());self.assertEqual(source.read_bytes(),b'correct')

    def test_nas_error_after_rename_rechecks_target_on_worker(self):
        from app.file_delivery import rename_no_replace
        from app.io_retry import retry
        source=self.base/'source.png';source.write_bytes(b'correct')
        def uncertain(*args):
            rename_no_replace(*args)
            raise OSError(errno.EIO,'NAS reply lost after rename')
        with scope(self.store),patch('app.file_delivery.rename_no_replace',side_effect=uncertain),patch('app.io_retry.retry',side_effect=lambda op,check,notice:retry(op,check,notice,delays=(0,))):
            current().files([source])
            with image_delivery_batch():target=deliver(source,self.base,'Artist','2026-01','image.png')[0]
            self.assertEqual(target.read_bytes(),b'correct')
