import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from PIL import Image
from app.organizer_apply import ApplyWorker,start_application
from app.collages import CollageStore
from tests import test_organizer_apply as organizer_tests

class OrganizerCollageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.helper=organizer_tests.OrganizerApplyTests();self.addCleanup(self.helper.doCleanups)
        self.store,self.folder=self.helper.setup_store(self.root)
        self.archive=self.folder/'Example 2026-01.zip'
        photo=io.BytesIO();Image.new('RGB',(480,640),'red').save(photo,format='PNG')
        with zipfile.ZipFile(self.archive,'w') as z:z.writestr('Model A/preview.png',photo.getvalue());z.writestr('Model.stl','kept')
        self.plan=self.helper.preview(self.store,self.folder)

    def start(self,enabled=False):
        with patch('app.organizer_apply.Popen'):
            result=start_application(self.store,{'plan_id':self.plan['id'],'extract_images':True,'create_collages':enabled})
        return result['application']['id']

    def job(self):return json.loads((self.store.root/'data/organizer-apply.json').read_text())
    def target(self):return self.folder/'Example 2026-01'/'Example - 2026-01.jpg'

    def test_opt_in_single_image_square_collage_and_repeated_run_keeps_it(self):
        job_id=self.start(True);self.assertFalse(self.target().exists())
        ApplyWorker(self.store,job_id).execute();job=self.job()
        self.assertEqual(job['state'],'completed',job.get('message'))
        self.assertEqual(job['collage_summary']['created'],1,job.get('collage_results'))
        with Image.open(self.target()) as image:self.assertEqual(image.width,image.height)
        self.assertEqual(job['collage_coverage']['Example 2026-01'],{'state':'present','count':1})
        original=self.target().read_bytes();self.plan=self.helper.preview(self.store,self.folder)
        job_id=self.start(True);ApplyWorker(self.store,job_id).execute()
        self.assertEqual(self.target().read_bytes(),original);self.assertEqual(self.job()['collage_summary']['existing'],1)

    def test_disabled_default_does_not_create_collage(self):
        job_id=self.start();ApplyWorker(self.store,job_id).execute()
        self.assertFalse(self.target().exists())
        self.assertEqual(self.job()['collage_coverage']['Example 2026-01'],{'state':'missing','count':0})

    def test_multiple_model_cards_and_shared_overview_are_saved_as_a_set(self):
        from app.collage_sets import read,paths
        photo=io.BytesIO();Image.new('RGB',(640,480),'blue').save(photo,format='PNG')
        with zipfile.ZipFile(self.archive,'a') as z:z.writestr('Model A/second.png',photo.getvalue())
        self.plan=self.helper.preview(self.store,self.folder)
        def suggestions(collages,job,*args):
            image=job['image_ids'][0]
            job.update(state='complete',result={'uncertain':False,'cards':[
                {'id':'a'*32,'name':'Model A','kind':'model','enabled':True,'layout':'featured','images':job['image_ids'][:2],'labels':{},'uncertain':False},
                {'id':'b'*32,'name':'Release Overview','kind':'overview','enabled':True,'layout':'rows','images':[image],'labels':{image:'Model B'},'uncertain':False}]})
        job_id=self.start(True)
        from app.organizer_collages import MissingCollageStore
        original=MissingCollageStore.deliver_export;calls=[]
        def fail_second(store,*args):
            calls.append(1)
            if len(calls)==2:raise ValueError('Temporary destination failure')
            return original(store,*args)
        with patch('app.organizer_collages.suggest',side_effect=suggestions),patch.object(MissingCollageStore,'deliver_export',fail_second):ApplyWorker(self.store,job_id).execute()
        self.assertEqual(self.job()['collage_failed'],1)
        first=list(self.target().parent.glob('*.jpg'));self.assertEqual(len(first),1)
        before=first[0].read_bytes()
        with patch('app.organizer_apply.Popen'):start_application(self.store,{'job_id':job_id},resume=True)
        with patch('app.organizer_collages.suggest',side_effect=suggestions):ApplyWorker(self.store,job_id).execute()
        self.assertEqual(first[0].read_bytes(),before)
        result=self.job()['collage_results']['Example 2026-01'];self.assertEqual(result.get('collage_count'),2,result)
        directory=self.target().parent;manifest=read(directory)
        self.assertEqual([f['label'] for f in manifest['files']],['Model A','Collage'])
        self.assertEqual(self.job()['collage_coverage']['Example 2026-01'],{'state':'present','count':2})
        for path in paths(directory):
            with Image.open(path) as image:self.assertEqual(image.width,image.height)
        opened=CollageStore(self.store).index('Example','Example 2026-01')
        self.assertEqual(len(opened['selection']['cards']),2)

    def test_existing_collage_is_never_replaced(self):
        self.target().parent.mkdir();self.target().write_bytes(b'existing user collage')
        job_id=self.start(True);ApplyWorker(self.store,job_id).execute()
        self.assertEqual(self.target().read_bytes(),b'existing user collage')
        self.assertEqual(self.job()['collage_summary']['existing'],1)

    def test_enable_on_resume_includes_already_completed_release(self):
        job_id=self.start();ApplyWorker(self.store,job_id).execute()
        job=self.job();job['state']='stopped';self.store.atomic_write(self.store.root/'data/organizer-apply.json',job)
        with patch('app.organizer_apply.Popen'):start_application(self.store,{'job_id':job_id,'create_collages':True},resume=True)
        ApplyWorker(self.store,job_id).execute();self.assertTrue(self.target().exists())

    def test_no_images_does_not_fail_organization(self):
        with zipfile.ZipFile(self.archive,'w') as z:z.writestr('model.stl','no images')
        self.plan=self.helper.preview(self.store,self.folder)
        job_id=self.start(True);ApplyWorker(self.store,job_id).execute();job=self.job()
        self.assertEqual(job['state'],'completed');self.assertEqual(job['releases_review'],0)
        self.assertEqual(job['collage_summary']['no_images'],1);self.assertFalse(self.target().exists())

    def test_manual_draft_is_preserved(self):
        job_id=self.start();ApplyWorker(self.store,job_id).execute()
        collages=CollageStore(self.store);opened=collages.index('Example','Example 2026-01')
        payload={**opened['selection'],'release_id':opened['release']['id'],'revision':opened['revision'],'images':[opened['images'][0]['id']]}
        collages.save_selection(payload)
        job=self.job();job['state']='stopped';self.store.atomic_write(self.store.root/'data/organizer-apply.json',job)
        with patch('app.organizer_apply.Popen'):start_application(self.store,{'job_id':job_id,'create_collages':True},resume=True)
        ApplyWorker(self.store,job_id).execute()
        self.assertFalse(self.target().exists());self.assertEqual(self.job()['collage_summary']['draft'],1)
        self.assertEqual(collages.index('Example','Example 2026-01')['revision'],1)

    def test_optional_failure_can_retry_without_reorganizing_archives(self):
        job_id=self.start(True)
        with patch('app.organizer_collages.suggest',side_effect=ValueError('Image analysis unavailable')):ApplyWorker(self.store,job_id).execute()
        job=self.job();self.assertEqual(job['files_done'],1);self.assertEqual(job['collage_failed'],1)
        archive=self.target().parent/self.archive.name;original=archive.read_bytes()
        with patch('app.organizer_apply.Popen'):start_application(self.store,{'job_id':job_id},resume=True)
        ApplyWorker(self.store,job_id).execute();self.assertTrue(self.target().exists());self.assertEqual(archive.read_bytes(),original)

    def test_waits_for_all_archive_groups_in_a_release(self):
        extra=self.folder/'Example 2026-01 extra.zip';photo=io.BytesIO();Image.new('RGB',(640,480),'blue').save(photo,format='PNG')
        with zipfile.ZipFile(extra,'w') as z:z.writestr('Model B/preview.png',photo.getvalue())
        self.plan=self.helper.preview(self.store,self.folder)
        job_id=self.start(True);ApplyWorker(self.store,job_id).execute()
        result=self.job()['collage_results']['Example 2026-01']
        self.assertEqual(result['selected_images'],2)

    def test_stop_during_analysis_resumes_without_redoing_archive_work(self):
        from app.collage_auto import features
        def stop_after_feature(data):
            value=features(data);(self.store.root/'data/organizer-stop').touch();return value
        job_id=self.start(True)
        with patch('app.collage_auto.features',side_effect=stop_after_feature):ApplyWorker(self.store,job_id).execute()
        job=self.job();self.assertEqual(job['state'],'stopped');self.assertEqual(job['files_done'],1);self.assertFalse(self.target().exists())
        with patch('app.organizer_apply.Popen'):start_application(self.store,{'job_id':job_id},resume=True)
        ApplyWorker(self.store,job_id).execute();self.assertTrue(self.target().exists())

    def test_concurrent_saved_file_is_not_overwritten(self):
        from app.organizer_collages import MissingCollageStore
        original=MissingCollageStore.deliver_export
        def competing_save(store,output,release,job,progress,phase):
            self.target().write_bytes(b'user saved this while analysis ran')
            return original(store,output,release,job,progress,phase)
        job_id=self.start(True)
        with patch.object(MissingCollageStore,'deliver_export',competing_save):ApplyWorker(self.store,job_id).execute()
        self.assertEqual(self.target().read_bytes(),b'user saved this while analysis ran')
        self.assertEqual(self.job()['files_done'],1);self.assertEqual(self.job()['collage_failed'],1)
