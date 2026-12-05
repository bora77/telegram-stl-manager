import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid
import zipfile
from PIL import Image
from app.processing import Processing
from app.processing_worker import Worker
from app.processing_protocol import PROTOCOL,journal_read,journal_write,signed_write
from app.processing_tasks import context
from app.subscription_store import SubscriptionStore
from tests.test_support import configure_source

class CpuWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.store=SubscriptionStore(configure_source(self.root/'controller'))
        self.base=self.root/'nas';self.base.mkdir()
        self.broker=Processing(self.store.root);self.pair=self.broker.add('Worker')
        config=self.store.config();config.update(download_directory=str(self.base),processing_device=self.pair['worker'],processing_fallback='wait');self.store.atomic_write(self.store.config_path,config)
        self.worker=Worker(self.pair,self.base,self.root/'ssd',root=self.store.root)
        self.thread=threading.Thread(target=self.worker.run,daemon=True);self.thread.start()
        self.addCleanup(self.close)
        deadline=time.time()+5
        while not self.broker.online(self.base,self.pair['worker'])['online']:
            if time.time()>deadline:self.fail('Worker not ready')
            time.sleep(.05)
    def close(self):self.worker.closing.set();self.thread.join(timeout=10)
    def test_extract_from_local_staging_runs_on_worker_and_preserves_provenance(self):
        from app.release_images import extract_images
        source=self.root/'download.zip';stream=io.BytesIO();Image.new('RGB',(32,48),'red').save(stream,format='PNG')
        with zipfile.ZipFile(source,'w') as archive:archive.writestr('Model/preview.png',stream.getvalue())
        original=source.read_bytes();warnings=[];provenance={};work=self.root/'extracted'
        result=extract_images(source,work,warnings=warnings,provenance=provenance,processing=context(self.store,inputs=[source]))
        self.assertEqual(len(result),1);self.assertEqual(result[0].read_bytes(),stream.getvalue());self.assertEqual(source.read_bytes(),original)
        self.assertTrue(provenance);self.assertTrue((work/'remote-extraction/remote-job.json').exists())
    def test_collage_analysis_preview_thumbnail_and_export_use_worker(self):
        from app.collages import CollageStore
        from app.collage_auto import execute,features
        folder=self.base/'Artist'/'Artist 2025-01'/'release_images';folder.mkdir(parents=True)
        Image.new('RGB',(480,640),'red').save(folder/'Goblin.png')
        collages=CollageStore(self.store);opened=collages.index('Artist','Artist 2025-01');image_id=opened['images'][0]['id']
        thread_ids=[]
        def feature(data):thread_ids.append(threading.get_ident());return features(data)
        job={'id':uuid.uuid4().hex,'release_id':opened['release']['id'],'image_ids':[image_id],'seed':0,'state':'running','done':0,'total':1}
        with patch('app.collage_auto.features',side_effect=feature):execute(collages,job)
        self.assertEqual(job['state'],'complete',job.get('message'));self.assertTrue(thread_ids);self.assertNotIn(threading.get_ident(),thread_ids)
        self.assertTrue(collages.thumbnail(image_id))
        payload={**opened['selection'],'images':[image_id],'release_id':opened['release']['id']}
        with patch('app.collages.render',side_effect=AssertionError('Rendering must stay on the worker')):
            preview=collages.preview(payload)
            with patch('app.collages.subprocess.Popen'):export=collages.start_export({'preview_id':preview['id']})
            collages.run_export(export['id'])
        result=collages.export_status(export['id']);self.assertEqual(result['state'],'completed',result['message'])
        with Image.open(folder.parent/result['filename']) as image:self.assertEqual(image.width,image.height)
    def test_immutable_status_does_not_replace_an_open_snapshot(self):
        directory=self.root/'journal';key=self.pair['key']
        journal_write(directory,{'message':'old'},key,1)
        with (directory/'00000000000000000001.json').open('rb') as old:
            before=old.read();journal_write(directory,{'message':'new'},key,2);old.seek(0);self.assertEqual(old.read(),before)
        self.assertEqual(journal_read(directory,key)['message'],'new')
    def test_mesh_conversion_runs_on_worker(self):
        from tests.test_draco_conversion import ROOT,mesh
        if not (ROOT/'.tools/draco/build.json').exists():self.skipTest('Draco codec unavailable')
        from app.storage_conversion import prepare
        self.worker.capabilities['convert']=True;self.worker.heartbeat()
        source=self.root/'Model.stl';mesh(source)
        archive=self.root/'Release.zip'
        with zipfile.ZipFile(archive,'w') as z:z.write(source,'Model.stl')
        original=archive.read_bytes();config={**self.store.config(),'release_compression_level':0}
        outputs,report=prepare(archive,self.root/'converted','test','geometry',config,processing=context(self.store,inputs=[archive]))
        self.assertTrue(report['converted']);self.assertTrue(outputs[0].exists());self.assertEqual(archive.read_bytes(),original)

    def test_paused_worker_queues_then_runs_independent_archive_and_preview_jobs(self):
        # Two long archive jobs must not prevent a short editor preview from starting.
        (self.worker.scratch/'pause').touch()
        entered={name:threading.Event() for name in ('a','b','c')};release=threading.Event()
        def execute(job):
            entered[job['id'][0]].set()
            release.wait(5)
        try:
            with patch.object(self.worker,'package',side_effect=execute):
                for name,action in (('a','extract'),('b','extract'),('c','render')):
                    job={'protocol':PROTOCOL,'action':action,'id':name*32,'instance':self.worker.instance,
                         'worker':self.pair['worker'],'controller':self.pair['controller'],'version':self.worker.version,
                         'inputs':[{'path':'fixture.zip','size':1,'sha256':'0'*64}],
                         'sources':[{'path':'fixture.zip','folder':''}],'images':[],
                         'options':{'manifest':0} if action=='render' else {'head':0}}
                    signed_write(self.worker.shared/'requests'/(job['id']+'.json'),job,self.pair['key'])
                self.assertFalse(entered['a'].wait(.7))
                (self.worker.scratch/'pause').unlink()
                for event in entered.values():self.assertTrue(event.wait(3),'An independent job was blocked')
                release.set()
                time.sleep(.6)
        finally:release.set()

    def test_worker_cli_pause_resume_and_stop(self):
        from app.processing_worker import main
        config=self.root/'worker-settings.json';config.write_text(json.dumps({'scratch':str(self.worker.scratch)}))
        def call(flag):
            output=io.StringIO()
            with patch('sys.argv',['worker','--config',str(config),flag]),patch('sys.stdout',output):main()
            return json.loads(output.getvalue())
        self.assertTrue(call('--status')['running'])
        self.assertTrue(call('--pause')['paused'])
        self.assertFalse(call('--resume-worker')['paused'])
        call('--stop-worker');self.thread.join(timeout=5)
        self.assertFalse(self.thread.is_alive());self.assertFalse(call('--status')['running'])

    def test_renamed_request_cannot_start_the_same_job_twice(self):
        called=threading.Event()
        job={'protocol':PROTOCOL,'action':'extract','id':'a'*32,'instance':self.worker.instance,
             'worker':self.pair['worker'],'controller':self.pair['controller'],'version':self.worker.version,
             'inputs':[{'path':'fixture.zip','size':1,'sha256':'0'*64}],
             'sources':[{'path':'fixture.zip','folder':''}],'images':[],'options':{'head':0}}
        with patch.object(self.worker,'package',side_effect=lambda job:called.set()):
            signed_write(self.worker.shared/'requests'/('b'*32+'.json'),job,self.pair['key'])
            self.assertFalse(called.wait(.8))
        self.assertTrue(self.thread.is_alive())
