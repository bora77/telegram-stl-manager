from pathlib import Path
import json
import tempfile
import threading
import time
import unittest
import zipfile
import subprocess
import sys
import signal
from unittest.mock import patch
from app.processing import Processing,remote_repack,acknowledge
from app.processing_worker import Worker
from app.processing_protocol import PROTOCOL,signed_read,signed_write,validate_request,journal_read,journal_write
from app.file_delivery import digest

class ProcessingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.controller=self.root/'controller';self.controller.mkdir()
        self.storage=self.root/'shared';self.storage.mkdir();self.scratch=self.root/'ssd'
        self.broker=Processing(self.controller);self.pair=self.broker.add('Workstation')
        self.worker=Worker(self.pair,self.storage,self.scratch,root=self.controller)
        self.source=self.storage/'Artist'/'Release.zip';self.source.parent.mkdir()
        with zipfile.ZipFile(self.source,'w') as archive:archive.writestr('model.stl',b'original mesh contents')
        self.options={'compression_level':0,'compression_threads':1,'volume_bytes':1024*1024,'metadata_privacy':False,'stl_cleaner':'off','release_name':'Artist 2026-01'}
    def dispatch(self,*,fallback='wait',stopped=lambda:False,progress=lambda *args:None):
        return remote_repack(self.controller,self.storage,self.pair['worker'],fallback,[{'path':self.source,'folder':''}],[],
            [{'path':str(self.source),'size':self.source.stat().st_size,'sha256':digest(self.source)}],self.root/'packed','identity',self.options,progress,stopped)
    def test_signed_message_rejects_modification(self):
        path=self.root/'message.json';signed_write(path,{'value':1},self.pair['key'])
        value=json.loads(path.read_text());value['payload']['value']=2;path.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError,'authentication'):signed_read(path,self.pair['key'])
    def test_worker_in_separate_process_and_default_manager_state_stays_private(self):
        from app.processing_worker import ROOT
        (self.controller/'VERSION').write_text((ROOT/'VERSION').read_text())
        pairing=self.root/'private-pairing.json';pairing.write_text(json.dumps(self.pair))
        child=subprocess.Popen([sys.executable,'-m','app.processing_worker','--pairing-file',str(pairing),'--storage',str(self.storage),'--scratch',str(self.scratch),'--config',str(self.root/'worker-settings.json')],cwd=ROOT,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            deadline=time.time()+10
            while not self.broker.online(self.storage,self.pair['worker'])['online']:
                if child.poll() is not None:self.fail('Worker process exited: '+child.stderr.read().decode())
                if time.time()>deadline:self.fail('Worker process did not become ready')
                time.sleep(.1)
            outputs=self.dispatch();self.assertTrue(outputs[0].is_file())
            self.assertNotIn(self.pair['key'],json.dumps(self.broker.view(self.storage)))
            self.assertFalse((self.scratch/'data/download-history.sqlite3').exists())
        finally:
            child.send_signal(signal.SIGINT)
            try:child.communicate(timeout=10)
            except subprocess.TimeoutExpired:child.kill();child.communicate()

    def test_worker_ack_does_not_remove_changed_output(self):
        self.worker.heartbeat()
        job={'protocol':PROTOCOL,'action':'package','id':'b'*32,'instance':self.worker.instance,'worker':self.pair['worker'],'controller':self.pair['controller'],'version':'development',
             'inputs':[{'path':'Artist/Release.zip','size':self.source.stat().st_size,'sha256':digest(self.source)}],'sources':[{'path':'Artist/Release.zip','folder':''}],'images':[],'options':self.options}
        self.worker.package(job)
        result=journal_read(self.worker.shared/'responses'/job['id'],self.pair['key'])
        self.assertEqual(json.loads((self.scratch/'status.json').read_text())['jobs'],{})
        path=self.worker.shared/'outputs'/job['id']/result['outputs'][0]['name'];path.write_bytes(b'changed later')
        signed_write(self.worker.shared/'ack'/(job['id']+'.json'),{'id':job['id'],'instance':job['instance'],'published':True},self.pair['key'])
        with self.assertRaisesRegex(ValueError,'changed'):self.worker.cleanup()
        self.assertEqual(path.read_bytes(),b'changed later');self.assertTrue(self.source.exists())

    def test_cancelled_worker_keeps_originals(self):
        job={'protocol':PROTOCOL,'action':'package','id':'c'*32,'instance':self.worker.instance,'worker':self.pair['worker'],'controller':self.pair['controller'],'version':'development',
             'inputs':[{'path':'Artist/Release.zip','size':self.source.stat().st_size,'sha256':digest(self.source)}],'sources':[{'path':'Artist/Release.zip','folder':''}],'images':[],'options':self.options}
        signed_write(self.worker.shared/'cancel'/(job['id']+'.json'),{'id':job['id'],'instance':job['instance'],'cancelled':True},self.pair['key'])
        self.worker.package(job)
        result=journal_read(self.worker.shared/'responses'/job['id'],self.pair['key']);self.assertEqual(result['state'],'cancelled');self.assertTrue(self.source.exists())
    def test_offline_fallback_is_explicit(self):
        self.assertIsNone(self.dispatch(fallback='local'))
        stop=threading.Event()
        with self.assertRaisesRegex(ValueError,'stopped'):self.dispatch(progress=lambda *args:stop.set(),stopped=stop.is_set)
        self.assertTrue(self.source.exists())
    def test_worker_packages_and_acknowledgement_cleans_only_temporary_outputs(self):
        thread=threading.Thread(target=self.worker.run,daemon=True);thread.start()
        self.addCleanup(lambda:(self.worker.closing.set(),thread.join(timeout=10)))
        deadline=time.time()+5
        while not self.broker.online(self.storage,self.pair['worker'])['online']:
            if time.time()>deadline:self.fail('Worker did not become ready')
            time.sleep(.05)
        original=self.source.read_bytes();outputs=self.dispatch()
        self.assertEqual(len(outputs),1);self.assertTrue(outputs[0].is_file());self.assertEqual(self.source.read_bytes(),original)
        from app.release_images import listing
        _,members=listing(outputs[0],self.root,lambda:False);self.assertEqual([m['name'] for m in members],['model.stl'])
        # A caller publishes a separate retained output before acknowledging.
        final=self.storage/'Artist'/'Final.7z';final.write_bytes(outputs[0].read_bytes())
        acknowledge(self.controller,self.storage,self.root/'packed')
        deadline=time.time()+5
        while outputs[0].exists() and time.time()<deadline:time.sleep(.05)
        self.assertFalse(outputs[0].exists());self.assertTrue(final.exists());self.assertEqual(self.source.read_bytes(),original)

    def test_make_release_dispatches_to_selected_worker_and_publishes_normally(self):
        from PIL import Image
        from app.subscription_store import SubscriptionStore
        from app.mmf_manager import MMFManager,releases
        from app.mmf_release_prepare import start,rows
        from app.collages import collage_filename
        store=SubscriptionStore(self.controller);manager=MMFManager(store)
        config=store.config();config.update(download_directory=str(self.storage),processing_device=self.pair['worker'],processing_fallback='wait',release_compression_level=0,release_metadata_privacy=False)
        store.atomic_write(store.config_path,config)
        folder=self.storage/'Artist'/'Artist 2025-01';folder.mkdir()
        Image.new('RGB',(64,64),'blue').save(folder/collage_filename({'folder':'Artist','month':folder.name}))
        item={'key':'A','creator_id':1,'creator':'Artist','folder':'Artist','object_id':1,'archive_id':1,'object_name':'Model','filename':'Model.zip','release':'January 2025','release_id':'r','size':self.source.stat().st_size,'updated_at':'now','completed_at':1,
              'repack':{'id':'manifest','kind':'original_archives','outputs':[{'path':str(self.source),'size':self.source.stat().st_size,'sha256':digest(self.source)}],'images':[]}}
        releases([item]);
        with manager.db() as db:db.execute('INSERT INTO completed VALUES (?,?)',('A',json.dumps(item)))
        thread=threading.Thread(target=self.worker.run,daemon=True);thread.start();self.addCleanup(lambda:(self.worker.closing.set(),thread.join(timeout=10)))
        deadline=time.time()+5
        while not self.broker.online(self.storage,self.pair['worker'])['online']:
            if time.time()>deadline:self.fail('Worker not ready')
            time.sleep(.05)
        with patch.object(manager,'state',return_value={'items':[]}),patch('app.mmf_release_prepare.repack',side_effect=AssertionError('Manager should not compress this remote job')):
            start(manager,{'release_key':item['release_key']},synchronous=True)
        plan=rows(manager)[0];self.assertEqual(plan['state'],'complete');self.assertEqual(plan['processing_device'],self.pair['worker'])
        self.assertTrue(Path(plan['outputs'][0]['path']).is_file());self.assertTrue(self.source.exists())
    def test_worker_rejects_path_escape_and_extra_commands(self):
        job={'protocol':PROTOCOL,'action':'package','id':'a'*32,'instance':self.worker.instance,'worker':self.pair['worker'],'controller':self.pair['controller'],'version':'development',
             'inputs':[{'path':'../private.txt','size':1,'sha256':'0'*64}],'sources':[{'path':'../private.txt','folder':''}],'images':[],'options':self.options}
        with self.assertRaises(ValueError):validate_request(job)
        job['inputs'][0]['path']='Artist/Release.zip';job['sources'][0]['path']='Artist/Release.zip';job['options']={**self.options,'command':'anything'}
        with self.assertRaisesRegex(ValueError,'Unsupported processing options'):validate_request(job)
    def test_forged_heartbeat_does_not_mark_worker_online(self):
        self.worker.heartbeat();path=max((self.worker.shared/'heartbeats'/self.worker.instance).glob('*.json'))
        data=json.loads(path.read_text());data['signature']='0'*64;path.write_text(json.dumps(data))
        self.assertFalse(self.broker.online(self.storage,self.pair['worker'])['online'])
    def test_signed_completion_from_another_instance_is_rejected(self):
        self.worker.heartbeat()
        def inject(*args):
            requests=list((self.worker.shared/'requests').glob('*.json'))
            if not requests:return
            job=signed_read(requests[0],self.pair['key'])
            journal_write(self.worker.shared/'responses'/job['id'],{'id':job['id'],'instance':'f'*32,'state':'complete','outputs':[]},self.pair['key'],time.time_ns())
        with self.assertRaisesRegex(ValueError,'another job'):self.dispatch(progress=inject)
        self.assertTrue(self.source.exists())
    def test_source_change_never_produces_a_successful_result(self):
        job={'protocol':PROTOCOL,'action':'package','id':'a'*32,'instance':self.worker.instance,'worker':self.pair['worker'],'controller':self.pair['controller'],'version':'development',
             'inputs':[{'path':'Artist/Release.zip','size':self.source.stat().st_size,'sha256':'0'*64}],'sources':[{'path':'Artist/Release.zip','folder':''}],'images':[],'options':self.options}
        with patch('app.mmf_repack.repack',side_effect=AssertionError('Do not package changed inputs')):self.worker.package(job)
        result=journal_read(self.worker.shared/'responses'/('a'*32),self.pair['key'])
        self.assertEqual(result['state'],'failed');self.assertIn('checksum',result['message']);self.assertTrue(self.source.exists())
