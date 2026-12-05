import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import tarfile
import io
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from app.processing import Processing
from app.processing_protocol import signed_read,signed_write
from app.processing_updates import build,offer,pending,install,read_bundle

ROOT=Path(__file__).resolve().parents[1]

class WorkerUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=Path(self.temp.name)
        self.manager=self.base/'manager';self.manager.mkdir();self.source=self.base/'source';self.source.mkdir()
        shutil.copytree(ROOT/'app',self.source/'app',ignore=shutil.ignore_patterns('__pycache__','image_watermarks.py'))
        (self.source/'windows').mkdir()
        for name in ('Worker-Tray.ps1','Worker-Start.ps1','worker.ico'):shutil.copyfile(ROOT/'windows'/name,self.source/'windows'/name)
        (self.source/'VERSION').write_text('0.2.21')
        self.files=[p.relative_to(self.source) for p in self.source.rglob('*') if p.is_file()]
        self.old=build(self.source,self.base/'old.tar.gz',self.files)
        self.installed=self.base/'installed';shutil.copytree(self.source,self.installed)
        (self.installed/'worker-build.json').write_text(json.dumps(self.old));(self.installed/'.worker-managed.json').write_text('{"role":"processing-worker"}')
        (self.installed/'tools').mkdir()
        for name in ('start-processing-worker.sh','worker-update-recover.py'):shutil.copyfile(ROOT/'tools'/name,self.installed/'tools'/name)
        self.storage=self.base/'storage';self.storage.mkdir();self.scratch=self.base/'scratch';self.scratch.mkdir()
        self.broker=Processing(self.manager);self.pair=self.broker.add('Fixture');self.shared=self.broker.shared(self.storage,self.pair['worker']);self.shared.mkdir(parents=True)
        self.worker=SimpleNamespace(root=self.installed,shared=self.shared,scratch=self.scratch,config=self.pair)
        (self.source/'VERSION').write_text('0.2.22');(self.manager/'VERSION').write_text('0.2.22')
        self.bundle=self.manager/'data/processing/worker-update.tar.gz'
        self.new=build(self.source,self.bundle,self.files)
        offer(self.manager,self.shared,self.broker.worker(self.pair['worker']))
    def test_authenticated_idle_update_preserves_settings_and_rollback_copy(self):
        private=self.base/'settings.json';private.write_text('private fixture')
        value=pending(self.worker);self.assertEqual(value['build'],self.new['id'])
        install(self.worker,value)
        self.assertEqual((self.installed/'VERSION').read_text(),'0.2.22')
        self.assertIsNone(pending(self.worker));self.assertEqual(private.read_text(),'private fixture')
        journal=json.loads((self.installed/'.worker-update-state.json').read_text())
        self.assertEqual((self.installed/journal['backup']/'VERSION').read_text(),'0.2.21')
    def test_tampering_is_rejected(self):
        path=self.shared/'updates/offer.json';data=json.loads(path.read_text());data['payload']['version']='9.9.9';path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,'authentication'):pending(self.worker)
        offer(self.manager,self.shared,self.broker.worker(self.pair['worker'])) # cached publication must not hide a forged offer
        self.assertEqual((self.installed/'VERSION').read_text(),'0.2.21')
    def test_opt_out_and_new_runtime_require_manual_install(self):
        (self.scratch/'updates-disabled').touch();self.assertIsNone(pending(self.worker));(self.scratch/'updates-disabled').unlink()
        path=self.shared/'updates/offer.json';data=signed_read(path,self.pair['key']);data['runtime_abi']=999;signed_write(path,data,self.pair['key'])
        with self.assertRaisesRegex(ValueError,'installer'):pending(self.worker)
    def test_tampered_payload_and_unsafe_members_never_replace_code(self):
        value=pending(self.worker);path=self.shared/'updates'/(value['sha256']+'.tar.gz')
        data=bytearray(path.read_bytes());data[-1]^=1;path.write_bytes(data)
        with self.assertRaisesRegex(ValueError,'checksum'):install(self.worker,value)
        self.assertEqual((self.installed/'VERSION').read_text(),'0.2.21')
        bad=self.base/'unsafe.tar.gz'
        with tarfile.open(bad,'w:gz') as archive:
            info=tarfile.TarInfo('../outside');info.size=1;archive.addfile(info,io.BytesIO(b'x'))
        with self.assertRaisesRegex(ValueError,'Unsafe'):read_bundle(bad)
    def test_update_waits_for_worker_lock(self):
        import fcntl
        with (self.scratch/'worker.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):install(self.worker,pending(self.worker))
        self.assertEqual((self.installed/'VERSION').read_text(),'0.2.21')
    def test_unhealthy_new_code_rolls_back(self):
        actual=subprocess.run
        def run(*args,**kwargs):
            if kwargs.get('cwd')==self.installed:raise subprocess.CalledProcessError(1,args[0])
            return actual(*args,**kwargs)
        with patch('app.processing_updates.subprocess.run',side_effect=run):
            with self.assertRaises(subprocess.CalledProcessError):install(self.worker,pending(self.worker))
        self.assertEqual((self.installed/'VERSION').read_text(),'0.2.21')
        self.assertEqual(json.loads((self.installed/'.worker-update-state.json').read_text())['phase'],'rolled_back')
    def test_launcher_updates_and_restarts_without_touching_pairing_or_pause(self):
        config=self.base/'worker-config.json';saved={'pairing':self.pair,'storage':str(self.storage),'scratch':str(self.scratch),'cotton_directory':''};config.write_text(json.dumps(saved));(self.scratch/'pause').touch()
        child=subprocess.Popen(['bash',str(self.installed/'tools/start-processing-worker.sh'),'--config',str(config)],cwd=self.installed,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        try:
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                if child.poll() is not None:self.fail(child.communicate()[1].decode())
                status=self.scratch/'status.json'
                if (self.installed/'VERSION').read_text()=='0.2.22' and status.exists() and json.loads(status.read_text()).get('running') and not json.loads(status.read_text()).get('updating'):break
                time.sleep(.1)
            else:self.fail('Updated worker did not restart')
            current=json.loads(config.read_text());self.assertEqual(current['pairing'],saved['pairing']);self.assertEqual(current['storage'],saved['storage']);self.assertTrue((self.scratch/'pause').exists())
            (self.scratch/'stop').touch();child.communicate(timeout=10);self.assertEqual(child.returncode,0)
        finally:
            if child.poll() is None:os.killpg(child.pid,signal.SIGTERM);child.communicate(timeout=10)
