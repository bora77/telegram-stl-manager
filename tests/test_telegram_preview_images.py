import io,json,tempfile,unittest,zipfile,hashlib
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from app.telegram_preview_images import PreviewImages,candidates
from app.telegram_cli import CLIError
from app.subscription_store import SubscriptionStore
from tests.test_support import configure_source,TEST_SOURCE

TOPIC=TEST_SOURCE.prefix+'200'
def message(id,name=None,album=0,date=100,caption='',topic=200):
    raw={'ID':id,'PeerID':{'ChannelID':TEST_SOURCE.chat_id},'ReplyTo':{'ForumTopic':True,'ReplyToTopID':topic,'ReplyToMsgID':topic},'GroupedID':album,'Date':date,'FromID':{'UserID':1},'Message':caption}
    if name:raw['Media']={'Document':{'ID':id+1000,'DCID':2,'Size':100,'Attributes':[{'FileName':name}]}}
    else:raw['Media']={'Photo':{'ID':id+1000,'DCID':2,'Sizes':[{'Type':'x','Size':100}]}}
    return {'id':id,'file':name or str(id)+'.jpg','raw':raw}

class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=configure_source(Path(self.tmp.name));self.store=SubscriptionStore(self.root)
        self.base=self.root/'downloads';self.base.mkdir();self.store.atomic_write(self.store.config_path,{'revision':0,'download_directory':str(self.base)})
        self.plan={'id':'plan','base':str(self.base),'creator':'Example','creator_folder':'Example','topic_url':TOPIC,'files':[{'month':'2026-01','release_directory':'Example 2026-01','source_message_id':203}]}
        self.store.atomic_write(self.root/'data/organizer-plan.json',self.plan);self.service=PreviewImages(self.store)
    def test_caption_album_and_nearby_are_distinct(self):
        data={'id':TEST_SOURCE.chat_id,'messages':[message(201,date=99),message(202,'Extra render.zip',album=9),message(203,'Example 2026-01.zip',album=9),message(204,caption='#2026 #Jan'),message(205,caption='#2025 #Dec')]}
        found=candidates(data,TOPIC,'2026-01',TEST_SOURCE)
        self.assertEqual({r['message_id']:r['confidence'] for r in found},{201:'suggested',202:'linked',204:'linked'})
        data['messages'][0]['raw']['ReplyTo']['ReplyToTopID']=999
        with self.assertRaises(CLIError):candidates(data,TOPIC,'2026-01',TEST_SOURCE)
    def test_old_or_different_sender_photo_is_not_guessed(self):
        photo=message(201,date=90);archive=message(203,'Example 2026-01.zip',date=100)
        self.assertEqual(candidates({'id':TEST_SOURCE.chat_id,'messages':[photo,archive]},TOPIC,'2026-01',TEST_SOURCE),[])
        photo['raw'].update(Date=99,FromID={'UserID':2})
        self.assertEqual(candidates({'id':TEST_SOURCE.chat_id,'messages':[photo,archive]},TOPIC,'2026-01',TEST_SOURCE),[])
    def job(self):
        job={**self.service.target('plan','Example 2026-01'),'id':'a'*32,'state':'ready','images':[],'warnings':[]}
        self.service.write(job);return job
    def test_selected_import_is_idempotent_and_preserves_manual_collage(self):
        job=self.job();path=self.service.path(job['id'])/'source.media';photo=io.BytesIO();Image.new('RGB',(64,64),'red').save(photo,format='PNG');path.write_bytes(photo.getvalue())
        self.service.decode(job,{'message_id':201,'name':'Preview.png','render_zip':False,'confidence':'linked','evidence':'Same album'},path);self.service.write(job)
        directory=self.base/'Example'/'Example 2026-01';directory.mkdir(parents=True);manual=directory/'My collage.jpg';manual.write_bytes(b'keep')
        payload={'job':job['id'],'images':[job['images'][0]['id']]};self.assertEqual(self.service.save(payload)['saved'],1);self.service.save(payload)
        self.assertEqual(len(list((directory/'release_images').iterdir())),1);self.assertEqual(manual.read_bytes(),b'keep')
        with self.assertRaises(ValueError):self.service.save({'job':job['id'],'images':['b'*32]})
        self.plan['id']='changed';self.store.atomic_write(self.root/'data/organizer-plan.json',self.plan)
        with self.assertRaises(ValueError):self.service.save(payload)
    def test_render_zip_only_extracts_images_into_safe_generated_paths(self):
        job=self.job();path=self.service.path(job['id'])/'source.media';picture=io.BytesIO();Image.new('RGB',(20,20)).save(picture,format='PNG')
        with zipfile.ZipFile(path,'w') as archive:archive.writestr('../../image.png',picture.getvalue());archive.writestr('model.stl',b'not an image')
        self.service.decode(job,{'message_id':201,'name':'render.zip','render_zip':True,'confidence':'linked','evidence':'Same album'},path)
        self.assertEqual(len(job['images']),1);self.assertFalse((self.root/'image.png').exists())
    def test_target_rejects_stale_unknown_or_foreign_preview(self):
        for id,release in [('old','Example 2026-01'),('plan','../secret'),('plan','Example 2025-01')]:
            with self.assertRaises(ValueError):self.service.target(id,release)

    def test_found_previews_with_download_errors_report_failure_not_absence(self):
        class Client:
            source=TEST_SOURCE
            def _run(self,args,*other,**kwargs):
                if args[1]=='files':
                    Path(args[args.index('--output')+1]).write_text(json.dumps({'id':TEST_SOURCE.chat_id,'messages':[message(201,date=99),message(203,'Example 2026-01.zip')]}))
                else:raise CLIError('DC_ID_INVALID')
            def close(self):pass
        self.service.client_factory=lambda **kw:Client();job=self.job();job.update(state='searching',done=0,total=0)
        self.service.search(job,(self.service.directory/'worker.lock').open('a'))
        result=self.service.status(job['id'])
        self.assertEqual(result['state'],'failed');self.assertIn('were found',result['message']);self.assertIn('DC_ID_INVALID',result['warnings'][0])
