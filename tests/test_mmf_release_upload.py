import json
import fcntl
import threading
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
from tests.test_support import configure_source
from app.subscription_store import SubscriptionStore
from app.mmf_manager import MMFManager
from app.mmf_release_prepare import save as save_plan, rows as plans
from app.mmf_release_upload import start, execute, attempts, save, status, drain, worker_lock
from app.telegram_cli import require_release_collage,CLIError

class FakeCLI:
    def __init__(self,missing_photo=False):self.messages=[];self.uploads=[];self.missing_photo=missing_photo
    def destinations(self):return {'destinations':[{'id':'-123','title':'Example Pad'}]}
    def close(self):pass
    def _run(self,args,*rest,**kwargs):
        if args[:2]==['stl','release-history']:
            Path(args[args.index('--output')+1]).write_text(json.dumps({'id':123,'messages':self.messages}));return
        photo='--photo' in args;path=Path(args[args.index('--path')+1]);self.uploads.append(path.name)
        if not photo:require_release_collage(path)
        assert args[:2]==['stl','release-upload']
        Path(args[args.index('--progress')+1]).write_text(json.dumps({'uploaded':path.stat().st_size,'speed_mbps':5}))
        kwargs.get('tick',lambda:None)()
        if photo and self.missing_photo:return
        self.messages.append({'id':len(self.messages)+1,'file':path.name,'raw':{'PeerID':{'ChatID':123},'Out':True,'Message':args[args.index('--caption')+1],'Media':{'Photo':{'ID':1}} if photo else {'Document':{'Size':path.stat().st_size}}}})

class UploadTests(unittest.TestCase):
    def test_replaced_archive_is_blocked_and_old_receipt_not_reused(self):
        from app.file_delivery import digest
        from app.mmf_release_upload import pad_source
        original=self.archive.read_bytes()
        old=self.begin();execute(self.manager,old,FakeCLI())
        self.plan['outputs'][0].update(size=len(original),sha256=digest(self.archive));save_plan(self.manager,self.plan)
        self.assertIsNotNone(pad_source(self.manager,self.plan['id']))
        self.plan['outputs'][0]['sha256']='0'*64;save_plan(self.manager,self.plan)
        self.assertIsNone(pad_source(self.manager,self.plan['id']))
        row=self.begin();client=FakeCLI()
        with self.assertRaisesRegex(ValueError,'checksum differs'):execute(self.manager,row,client)
        self.assertEqual(client.uploads,[])
        self.archive.write_bytes(b'dummy')
        with self.assertRaisesRegex(ValueError,'differs from its prepared'):self.begin()

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=configure_source(Path(self.temp.name));self.manager=MMFManager(SubscriptionStore(root));store=self.manager.store
        store.atomic_write(store.config_path,{'revision':0,'download_directory':str(root),'release_pad_destination':'-123'})
        self.folder=root/'- Example'/'Example 2026-09';self.folder.mkdir(parents=True)
        self.archive=self.folder/'Example 2026-09.7z';self.archive.write_bytes(b'fake archive for transfer test')
        self.collage=self.folder/'Example-2026-09.jpg';Image.new('RGB',(64,64)).save(self.collage)
        plans(self.manager)
        self.plan={'id':'prepared','state':'complete','title':'Example 2026-09','directory':str(self.folder),'base':str(root),'folder':'- Example','release_folder':self.folder.name,'outputs':[{'path':str(self.archive)}]};save_plan(self.manager,self.plan)
    def begin(self):
        with patch('app.mmf_release_upload.subprocess.Popen'):
            result=start(self.manager,{'preparation_id':'prepared'})
        return next(r for r in attempts(self.manager) if r['id']==result['attempt_id'])
    def test_retry_allowed_for_every_previous_outcome(self):
        for state in ('complete','failed','deleted','interrupted'):
            first=self.begin();first['state']=state;save(self.manager,first)
            second=self.begin();self.assertNotEqual(first['id'],second['id']);self.assertGreater(second['number'],first['number'])
            second['state']='complete';save(self.manager,second)
    def test_collage_is_sent_first_and_each_delivery_recorded(self):
        row=self.begin();client=FakeCLI();execute(self.manager,row,client)
        self.assertEqual(client.uploads,[self.collage.name,self.archive.name]);self.assertEqual(row['state'],'complete');self.assertEqual(len(row['messages']),2);self.assertEqual(row['bytes'],row['total'])
        self.assertTrue(self.archive.exists());self.assertTrue(self.collage.exists())
        execute(self.manager,self.begin(),FakeCLI())
        self.assertEqual(len(attempts(self.manager)),2)
    def test_unverified_collage_blocks_archive_and_allows_retry(self):
        row=self.begin();client=FakeCLI(missing_photo=True)
        with self.assertRaisesRegex(Exception,'verify delivery'):execute(self.manager,row,client)
        self.assertEqual(client.uploads,[self.collage.name]);self.assertEqual(row['state'],'failed')
        self.assertNotEqual(row['id'],self.begin()['id'])
    def test_missing_collage_blocks_start(self):
        self.collage.unlink()
        with patch('app.mmf_release_upload.subprocess.Popen') as launch:
            with self.assertRaisesRegex(Exception,'collage'):start(self.manager,{'preparation_id':'prepared'})
            launch.assert_not_called()

    def test_sent_message_receipt_verifies_renamed_archive_and_records_remote_name(self):
        client=FakeCLI();original=client._run
        def renamed(args,*a,**kw):
            result=original(args,*a,**kw)
            if args[:2]==['stl','release-upload']:
                message=client.messages[-1]
                if '--photo' not in args:message['file']='server_normalized_name.7z'
                progress=Path(args[args.index('--progress')+1]);data=json.loads(progress.read_text());data['sent_message_id']=message['id'];progress.write_text(json.dumps(data))
            return result
        client._run=renamed;row=self.begin();execute(self.manager,row,client)
        self.assertEqual(row['state'],'complete');self.assertEqual(row['messages'][-1]['filename'],'server_normalized_name.7z')
        self.assertEqual(row['files'][-1]['remote_name'],'server_normalized_name.7z')

    def test_wrong_sent_message_receipt_does_not_accept_other_matching_upload(self):
        client=FakeCLI();original=client._run
        def wrong(args,*a,**kw):
            result=original(args,*a,**kw)
            if args[:2]==['stl','release-upload']:
                progress=Path(args[args.index('--progress')+1]);data=json.loads(progress.read_text());data['sent_message_id']=9999;progress.write_text(json.dumps(data))
            return result
        client._run=wrong;row=self.begin()
        with self.assertRaisesRegex(CLIError,'Could not verify delivery'):execute(self.manager,row,client)
        self.assertNotEqual(row['state'],'complete')

    def test_channel_default_uses_successful_upload_even_after_failed_bot_attempt(self):
        from app.mmf_release_prepare import preparation_status
        key='a'*64;self.plan.update(release_key=key,number=0,keys=['A']);save_plan(self.manager,self.plan)
        failed=self.begin();failed['state']='failed';save(self.manager,failed)
        self.assertFalse(preparation_status(self.manager)[key]['packages'][0]['channel_uploaded'])
        good=self.begin();execute(self.manager,good,FakeCLI())
        later={**good,'id':'failed-bot','state':'failed','created_at':good['created_at']+1,'delivery':{'mode':'bot','destination':'@example_bot'}};save(self.manager,later)
        self.assertTrue(preparation_status(self.manager)[key]['packages'][0]['channel_uploaded'])
        save_plan(self.manager,{**self.plan,'id':'addendum','number':1,'keys':['B']})
        self.assertFalse(preparation_status(self.manager)[key]['packages'][1]['channel_uploaded'])
    def test_changed_destination_blocks_before_sending(self):
        row=self.begin();client=FakeCLI();client.destinations=lambda:{'destinations':[]}
        with self.assertRaisesRegex(Exception,'unavailable'):execute(self.manager,row,client)
        self.assertEqual(client.uploads,[])
    def test_stale_attempt_is_interrupted_not_permanently_busy(self):
        row=self.begin();row['state']='uploading';save(self.manager,row);view=status(self.manager)
        self.assertFalse(view['active']);self.assertEqual(view['attempts'][0]['state'],'interrupted')

    def test_waiting_upload_can_be_cancelled_and_resumed(self):
        row=self.begin()
        view=status(self.manager)
        self.assertEqual(view['attempts'][0]['state'],'queued')
        self.assertEqual(view['attempts'][0]['queue_position'],1)
        with patch('app.mmf_release_upload.subprocess.Popen') as launch:
            start(self.manager,{'resume_queue':True});launch.assert_called_once()
        with self.assertRaisesRegex(FileExistsError,'already'):self.begin()
        start(self.manager,{'cancel_queued':row['id']})
        self.assertEqual(attempts(self.manager)[0]['state'],'cancelled')
        self.assertTrue(self.archive.exists())

    def test_workflow_prepares_before_upload_and_keeps_bot_choice(self):
        key='a'*64
        choice={'mode':'bot','destination':'@example_bot','profile':'eve','creator':'Example','month':'2026-09'}
        with patch('app.mmf_release_upload.subprocess.Popen'):
            result=start(self.manager,{'workflow':{'release_key':key,'keys':['A']},'title':'Example','delivery':choice})
        order=[]
        def package(*args,**kwargs):
            self.assertTrue(kwargs['synchronous']);order.append('prepare');return {'preparation_id':'prepared'}
        def upload(owner,row):
            order.append('upload');self.assertEqual(row['delivery'],choice)
            self.assertEqual(row['preparation_id'],'prepared');row['state']='complete';save(owner,row)
        with worker_lock(self.manager).open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            with patch.object(self.manager,'state',return_value={'items':[{'release_key':key,'key':'A','completed':True}]}),patch('app.mmf_release_prepare.start',side_effect=package),patch('app.mmf_release_upload.execute',side_effect=upload):
                drain(self.manager,lock.fileno())
        self.assertEqual(order,['prepare','upload'])

    def test_shared_queue_orders_providers_and_pauses_after_failure(self):
        from app.gumroad_manager import GumroadManager
        other=GumroadManager(self.manager.store)
        plans(other)
        save_plan(other,{**self.plan,'id':'other'})
        with worker_lock(self.manager).open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            with patch('app.mmf_release_upload.subprocess.Popen') as launch:
                first=start(self.manager,{'preparation_id':'prepared'})
                second=start(other,{'preparation_id':'other'})
                launch.assert_not_called()
            self.assertEqual(status(other)['attempts'][0]['queue_position'],2)
            calls=[]
            def failing(owner,row):
                calls.append(owner.provider);raise ValueError('Connection lost')
            with patch('app.mmf_release_upload.execute',side_effect=failing):drain(self.manager,lock.fileno())
            self.assertEqual(calls,['mmf'])
            self.assertEqual(attempts(self.manager)[0]['state'],'failed')
            self.assertEqual(attempts(other)[0]['state'],'queued')
            def success(owner,row):
                calls.append(owner.provider);row['state']='complete';save(owner,row)
            with patch('app.mmf_release_upload.execute',side_effect=success):drain(self.manager,lock.fileno())
            self.assertEqual(calls,['mmf','gumroad'])
            self.assertEqual(attempts(other)[0]['state'],'complete')

    def test_new_workflow_prepares_while_an_upload_is_running(self):
        key='b'*64;prepared=threading.Event();events=[]
        first=self.begin()
        def package(owner,payload,**kwargs):
            events.append('prepare-next')
            save_plan(owner,{**self.plan,'id':'next','release_key':key,'number':0,'keys':['B']})
            prepared.set();return {'preparation_id':'next'}
        def upload(owner,row):
            if row['id']==first['id']:
                events.append('upload-first-start')
                with patch('app.mmf_release_upload.subprocess.Popen') as launch:
                    result=start(owner,{'workflow':{'release_key':key,'keys':['B']},'title':'Next','delivery':{'mode':'pad','destination':'-123'}})
                    self.assertTrue(result['queued']);launch.assert_not_called()
                self.assertTrue(prepared.wait(5),'Next archive must prepare before the current upload finishes')
                events.append('upload-first-end')
            else:
                self.assertEqual(row['preparation_id'],'next');events.append('upload-next')
            row['state']='complete';save(owner,row)
        with worker_lock(self.manager).open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            with patch.object(self.manager,'state',return_value={'items':[{'release_key':key,'key':'B','completed':True}]}),patch('app.mmf_release_prepare.start',side_effect=package),patch('app.mmf_release_upload.execute',side_effect=upload):
                drain(self.manager,lock.fileno())
        self.assertEqual(events,['upload-first-start','prepare-next','upload-first-end','upload-next'])
        self.assertTrue(all(r['state']=='complete' for r in attempts(self.manager)))

    def test_preparation_failure_finishes_current_upload_but_pauses_waiting_uploads(self):
        key='c'*64;failed=threading.Event();first=self.begin();events=[]
        def package(*args,**kwargs):failed.set();raise ValueError('Broken archive')
        def upload(owner,row):
            self.assertEqual(row['id'],first['id']);events.append('first')
            with patch('app.mmf_release_upload.subprocess.Popen'):
                start(owner,{'workflow':{'release_key':key,'keys':['C']},'title':'Next','delivery':{'mode':'pad','destination':'-123'}})
            self.assertTrue(failed.wait(5));row['state']='complete';save(owner,row)
        with worker_lock(self.manager).open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            with patch.object(self.manager,'state',return_value={'items':[{'release_key':key,'key':'C','completed':True}]}),patch('app.mmf_release_prepare.start',side_effect=package),patch('app.mmf_release_upload.execute',side_effect=upload):drain(self.manager,lock.fileno())
        self.assertEqual(events,['first']);self.assertEqual({r['state'] for r in attempts(self.manager)},{'complete','failed'})

class BotCLI(FakeCLI):
    def __init__(self,confirm=True):super().__init__();self.confirm=confirm;self.completed=False;self.pad_messages=[];self.events=[]
    def incoming(self,message,buttons=None):
        m={'id':len(self.messages)+1,'raw':{'PeerID':{'UserID':456},'Out':False,'Message':message}}
        if buttons:m['raw']['ReplyMarkup']={'Rows':[{'Buttons':buttons}]}
        self.messages.append(m)
    def _run(self,args,*rest,**kwargs):
        import base64
        from datetime import datetime
        self.events.append(args[1])
        if args[1] in ('release-upload','release-history') and str(args[args.index('--chat')+1])=='-123':
            bot_messages=self.messages;self.messages=self.pad_messages
            try:return super()._run(args,*rest,**kwargs)
            finally:self.pad_messages=self.messages;self.messages=bot_messages
        if args[1]=='release-forward':
            source=next(m for m in self.pad_messages if m['id']==args[args.index('--message')+1])
            forwarded=json.loads(json.dumps(source));forwarded['id']=len(self.messages)+1;forwarded['raw']['PeerID']={'UserID':456}
            self.messages.append(forwarded)
            if forwarded['raw']['Media'].get('Document'):self.incoming('Your upload looks complete',[{'Text':'Complete','Data':'Y29tcGxldGU='}])
            return
        if args[1]=='release-bot':
            action=args[args.index('--action')+1];value=args[args.index('--value')+1]
            if action=='info':Path(args[args.index('--output')+1]).write_text(json.dumps({'id':456,'bot':True,'title':'Test bot'}))
            elif action=='text':self.incoming('Select creator',[{'Text':'Example'},{'Text':'🟥 This Month','Data':base64.b64encode(b'month').decode()}])
            elif base64.b64decode(value)==b'month':self.incoming('Upload a release for Example. The filename should start with: Example - '+datetime.now().strftime('%y-%m'))
            else:
                self.completed=True
                if self.confirm:self.incoming('Upload done and saved.')
            return
        if args[1]=='release-history':
            Path(args[args.index('--output')+1]).write_text(json.dumps({'id':456,'messages':self.messages}));return
        super()._run(args,*rest,**kwargs)
        self.messages[-1]['raw']['PeerID']={'UserID':456}
        if '--photo' not in args:self.incoming('Your upload looks complete',[{'Text':'Complete','Data':'Y29tcGxldGU='}])

class BotUploadTests(UploadTests):
    def test_channel_only_loyalty_upload_is_named_before_transfer(self):
        from app.mmf_release_flow import creator_key
        self.manager.put('release_bot_settings',{'profile':'eve','destination':'@example_bot'})
        self.manager.put('eve_creator_names',{'@example_bot:'+creator_key('Example'):'Ex ample'})
        row=self.begin();row['delivery'].update(creator='Example',release_kind='loyalty')
        client=FakeCLI();execute(self.manager,row,client)
        self.assertEqual(client.uploads,['Ex ample - Loyalty - 2026-09.jpg','Ex ample - Loyalty - 2026-09.7z'])
        self.assertEqual(row['messages'][-1]['caption'],'Ex ample - Loyalty')
        self.assertTrue(self.archive.exists());self.assertTrue(self.collage.exists())
        from app.mmf_release_upload import pad_source
        self.assertEqual(pad_source(self.manager,self.plan['id'])['id'],row['id'])

    def test_channel_naming_reads_existing_bot_prompt_and_caches_spelling(self):
        from app.mmf_release_upload import channel_naming
        from app.mmf_release_flow import creator_key
        self.manager.put('release_bot_settings',{'profile':'eve','destination':'@example_bot'})
        row={'delivery':{'mode':'pad','creator':'3DArtGuy','release_kind':'loyalty'}}
        class HistoryOnly:
            def _run(self,args,*rest,**kwargs):
                assert args[:2]==['stl','release-history']
                Path(args[args.index('--output')+1]).write_text(json.dumps({'messages':[
                    {'id':1,'raw':{'Out':True,'Message':'Invented - Loyalty'}},
                    {'id':2,'raw':{'Out':False,'Message':'The filename should start with:\n3D Art Guy - Loyalty'}}]}))
        naming=channel_naming(self.manager,row,self.plan,HistoryOnly(),Path(self.temp.name))
        self.assertEqual(naming['creator'],'3D Art Guy')
        self.assertEqual(self.manager.get('eve_creator_names')['@example_bot:'+creator_key('3DArtGuy')],'3D Art Guy')
        self.assertEqual(channel_naming(self.manager,row,self.plan,None,None),naming)

    def test_loyalty_repairs_old_pad_names_once_then_reuses_correct_upload(self):
        import base64
        old=self.begin();old_client=FakeCLI();execute(self.manager,old,old_client)
        client=BotCLI();client.pad_messages=old_client.messages
        original=client._run
        def run(args,*rest,**kwargs):
            if args[1]=='release-bot':
                action=args[args.index('--action')+1];value=args[args.index('--value')+1]
                if action=='text':
                    client.incoming('Select creator',[{'Text':'Ex ample','Data':base64.b64encode(b'creator').decode()}]);return
                if action=='callback':
                    callback=base64.b64decode(value)
                    if callback==b'creator':client.incoming('Select type',[{'Text':'Loyalty','Data':base64.b64encode(b'loyalty').decode()}]);return
                    if callback==b'loyalty':client.incoming('Upload a release for Ex ample. The filename should start with: Ex ample - Loyalty');return
            return original(args,*rest,**kwargs)
        client._run=run
        row=self.begin_bot();row['delivery'].update(release_kind='loyalty',month=None)
        execute(self.manager,row,client)
        self.assertTrue(client.completed)
        self.assertEqual(len(client.uploads),2)
        self.assertTrue(all(name.startswith('Ex ample - Loyalty - ') for name in client.uploads))
        archive=next(m for m in row['messages'] if m['kind']=='archive')
        self.assertEqual(archive['caption'],'Ex ample - Loyalty')
        self.assertEqual(row['files'][-1]['source_name'],self.archive.name)
        self.assertTrue(self.archive.exists())
        client.uploads=[];client.completed=False
        self.archive.unlink();self.collage.unlink()
        again=self.begin_bot();again['delivery'].update(release_kind='loyalty',month=None)
        execute(self.manager,again,client)
        self.assertEqual(client.uploads,[]);self.assertTrue(client.completed)

    def test_eve_rejection_is_reported_without_waiting_for_complete(self):
        from app.mmf_release_flow import BotConversation
        from unittest.mock import Mock
        reply={'id':5,'raw':{'Out':False,'Message':'Your release info does not match the loyalty format, try: Example - Loyalty'}}
        bot=BotConversation(None,None,{'profile':'eve'},lambda label:[reply],Mock())
        with patch('app.mmf_release_flow.time.sleep',side_effect=AssertionError('Should not wait')):
            with self.assertRaisesRegex(ValueError,'Eve rejected.*loyalty format'):bot.finish()

    def test_multiple_collages_upload_before_archives_then_all_forward(self):
        from app.file_delivery import digest
        from app.collage_sets import FORMAT,MANIFEST
        images=[]
        for name,color in (('Example-2026-09-Bikes.jpg','red'),('Example-2026-09-Overview.jpg','blue')):
            path=self.folder/name;Image.new('RGB',(64,64),color).save(path)
            images.append({'filename':name,'size':path.stat().st_size,'sha256':digest(path),'kind':'model' if color=='red' else 'overview','label':'Bikes' if color=='red' else 'Collage'})
        (self.folder/MANIFEST).write_text(json.dumps({'format':FORMAT,'files':images}))
        pad=self.begin();pad_client=FakeCLI();execute(self.manager,pad,pad_client)
        self.assertEqual(pad_client.uploads,[i['filename'] for i in images]+[self.archive.name])
        self.assertEqual([m['kind'] for m in pad['messages']],['collage','collage','archive'])
        self.assertEqual([m['caption'] for m in pad['messages']],[self.plan['title']+' · Bikes',self.plan['title']+' · Collage',self.plan['title']])
        bot=self.begin_bot();client=BotCLI();client.pad_messages=pad_client.messages
        execute(self.manager,bot,client)
        self.assertEqual(client.uploads,[]);self.assertEqual(client.events.count('release-forward'),3)
        self.assertEqual([m['kind'] for m in bot['messages']],['collage','collage','archive'])
        self.assertTrue(client.completed);self.assertEqual(bot['state'],'complete')
        from app.mmf_release_upload import pad_source
        self.assertIsNotNone(pad_source(self.manager,self.plan['id']))
        extra=self.folder/'Example-2026-09-New Model.jpg';Image.new('RGB',(64,64),'green').save(extra)
        images.append({'filename':extra.name,'size':extra.stat().st_size,'sha256':digest(extra)})
        (self.folder/MANIFEST).write_text(json.dumps({'format':FORMAT,'files':images}))
        self.assertIsNone(pad_source(self.manager,self.plan['id']))

    def test_addendum_selects_original_year_month_and_append(self):
        self.check_append_flow(True)

    def test_addendum_refuses_new_release_prompt(self):
        self.check_append_flow(False)

    def check_append_flow(self,existing):
        from app.mmf_release_flow import BotConversation
        client=BotCLI();actions=[]
        def run(args,*rest,**kwargs):
            action=args[args.index('--action')+1];value=args[args.index('--value')+1];actions.append(value)
            stages={
                '/start':('Select creator',[{'Text':'Example','Data':'creator'}]),
                'creator':('Please select a release type:',[{'Text':'Monthly','Data':'monthly'}]),
                'monthly':('Please select a year:',[{'Text':'2024','Data':'year'},{'Text':'2026','Data':'wrong-year'}]),
                'year':('Please select a month:',[{'Text':'June','Data':'month'},{'Text':'July','Data':'wrong-month'}]),
                'month':(('A release for Example - 24-06 already exists. What do you want to do.' if existing else 'Upload a release for Example. Example - 24-06'),[{'Text':'Append to release','Data':'append'}] if existing else []),
                'append':('Upload additional files for Example 1234 The filename should start with: Example - 24-06',[])}
            message,buttons=stages[value];client.incoming(message,buttons)
        client._run=run
        choice={'profile':'eve','creator':'Example','month':'2024-06','append':True,'destination':'@example_bot'}
        conversation=BotConversation(client,Path(self.temp.name),choice,lambda label:client.messages,lambda *args:None)
        if existing:
            conversation.begin();self.assertEqual(actions,['/start','creator','monthly','year','month','append'])
        else:
            with self.assertRaisesRegex(ValueError,'no existing release'):conversation.begin()
            self.assertNotIn('append',actions)

    def test_welcome_pack_selects_creator_and_category_without_month(self):
        from app.mmf_release_flow import BotConversation
        client=BotCLI();actions=[]
        def run(args,*rest,**kwargs):
            action=args[args.index('--action')+1];value=args[args.index('--value')+1];actions.append((action,value))
            if action=='text':client.incoming('Select creator',[{'Text':'Ex ample','Data':'Y3JlYXRvcg=='},{'Text':'This Month','Data':'bW9udGg='}])
            elif value=='Y3JlYXRvcg==':client.incoming('Select category',[{'Text':'Welcome Pack','Data':'d2VsY29tZQ=='},{'Text':'Others','Data':'b3RoZXI='}])
            elif value=='d2VsY29tZQ==':client.incoming('Upload a release for Ex ample. The filename should start with: Ex ample - Welcome Pack')
            else:raise AssertionError('Unexpected action')
        client._run=run
        choice={'profile':'eve','creator':'Example','month':None,'release_kind':'welcome_pack','destination':'@example_bot'}
        conversation=BotConversation(client,Path(self.temp.name),choice,lambda label:client.messages,lambda *args:None)
        conversation.begin()
        self.assertEqual(actions,[('text','/start'),('callback','Y3JlYXRvcg=='),('callback','d2VsY29tZQ==')])
        self.assertEqual(choice['creator'],'Ex ample')
        self.assertTrue(conversation.upload_filename('Welcome Pack.7z').startswith('Ex ample - Welcome Pack'))

    def test_loyalty_selects_standard_category_and_appends_only_when_present(self):
        from app.mmf_release_flow import BotConversation
        for existing in (False,True):
            for numbered_addendum in (False,True):
                client=BotCLI();actions=[]
                def run(args,*rest,**kwargs):
                    value=args[args.index('--value')+1];actions.append(value)
                    if value=='/start':client.incoming('Select creator',[{'Text':'3D Art Guy','Data':'creator'},{'Text':'This Month','Data':'wrong-month'}])
                    elif value=='creator':client.incoming('Please select a release type:',[{'Text':'Monthly','Data':'monthly'},{'Text':'Welcome Pack','Data':'welcome'},{'Text':'Loyalty','Data':'loyalty'},{'Text':'Special','Data':'special'}])
                    elif value=='loyalty':
                        if existing:client.incoming('A release for 3D Art Guy - Loyalty already exists. What do you want to do.',[{'Text':'Append to release','Data':'append'}])
                        else:client.incoming('Upload a release for 3D Art Guy or click paused when there was no release this month. The filename should start with: \n3D Art Guy - Loyalty')
                    elif value=='append':client.incoming('Upload additional files for 3D Art Guy 1234 The filename should start with: 3D Art Guy - Loyalty')
                    else:raise AssertionError('Unexpected loyalty command: '+value)
                client._run=run
                choice={'profile':'eve','creator':'3DArtGuy','month':None,'release_kind':'loyalty','append':numbered_addendum,'destination':'@example_bot'}
                conversation=BotConversation(client,Path(self.temp.name),choice,lambda label:client.messages,lambda *args:None)
                conversation.begin()
                self.assertEqual(actions,['/start','creator','loyalty']+(['append'] if existing else []))
                self.assertEqual(conversation.upload_filename('1 Year Rewards Addendum 1.7z.002'),'3D Art Guy - Loyalty - 1 Year Rewards Addendum 1.7z.002')
                self.assertNotIn('Complete',actions)

    def test_welcome_addendum_follows_direct_or_append_category_prompt(self):
        from app.mmf_release_flow import BotConversation
        for existing in (False,True):
            client=BotCLI();actions=[]
            def run(args,*rest,**kwargs):
                value=args[args.index('--value')+1];actions.append(value)
                if value=='/start':client.incoming('Select creator',[{'Text':'Example','Data':'creator'}])
                elif value=='creator':client.incoming('Select category',[{'Text':'Welcome Pack','Data':'welcome'},{'Text':'Monthly','Data':'monthly'}])
                elif value=='welcome':
                    if existing:client.incoming('A release for Example - Welcome Pack already exists. What do you want to do.',[{'Text':'Append to release','Data':'append'}])
                    else:client.incoming('Upload a release for Example or click paused when there was no release this month.\nThe filename should start with:\nExample - Welcome Pack')
                elif value=='append':client.incoming('Upload additional files for Example 1234\nThe filename should start with:\nExample - Welcome Pack')
                else:raise AssertionError('Unexpected command: '+value)
            client._run=run
            conversation=BotConversation(client,Path(self.temp.name),{'profile':'eve','creator':'Example','month':None,'release_kind':'welcome_pack','append':True,'destination':'@example_bot'},lambda label:client.messages,lambda *args:None)
            conversation.begin()
            self.assertEqual(actions,['/start','creator','welcome']+(['append'] if existing else []))
            self.assertNotIn('Complete',actions)

    def test_welcome_addendum_ignores_prompt_for_another_category(self):
        from app.mmf_release_flow import BotConversation
        client=BotCLI()
        def run(args,*rest,**kwargs):
            value=args[args.index('--value')+1]
            if value=='/start':client.incoming('Select creator',[{'Text':'Example','Data':'creator'}])
            elif value=='creator':client.incoming('Select category',[{'Text':'Welcome Pack','Data':'welcome'}])
            elif value=='welcome':client.incoming('Upload a release for Example. The filename should start with: Example - 26-11')
        client._run=run
        conversation=BotConversation(client,Path(self.temp.name),{'profile':'eve','creator':'Example','month':None,'release_kind':'welcome_pack','append':True,'destination':'@example_bot'},lambda label:client.messages,lambda *args:None)
        with patch('app.mmf_release_flow.time.sleep',side_effect=RuntimeError('Still waiting for the correct category')):
            with self.assertRaisesRegex(RuntimeError,'correct category'):conversation.begin()

    def test_failed_channel_upload_never_starts_bot(self):
        row=self.begin_bot();client=BotCLI();original=client._run
        def run(args,*rest,**kwargs):
            if args[1]=='release-upload':raise ValueError('channel unavailable')
            return original(args,*rest,**kwargs)
        client._run=run
        with self.assertRaisesRegex(ValueError,'channel unavailable'):execute(self.manager,row,client)
        self.assertNotIn('release-bot',client.events)
        self.assertNotIn('release-forward',client.events)

    def test_stale_complete_button_refreshes_before_retry(self):
        from app.mmf_release_flow import BotConversation
        client=BotCLI();client.incoming('Ready',[{'Text':'Complete','Data':'Y29tcGxldGU='}])
        original=client._run;callbacks=[]
        def run(args,*rest,**kwargs):
            if args[args.index('--action')+1]=='callback':
                callbacks.append(args[args.index('--message')+1])
                if len(callbacks)==1:
                    client.incoming('Ready now',[{'Text':'Complete','Data':'Y29tcGxldGU='}])
                    raise ValueError('rpc error code 400: MESSAGE_ID_INVALID')
            return original(args,*rest,**kwargs)
        client._run=run
        conversation=BotConversation(client,Path(self.temp.name),{'profile':'eve','destination':'@example_bot'},lambda label:client.messages,lambda *args:None)
        conversation.finish()
        self.assertEqual(callbacks,[1,2]);self.assertTrue(client.completed)

    def test_completion_retry_sends_no_files_or_start_command(self):
        row=self.begin_bot();client=BotCLI();original=client._run
        def fail_completion(args,*rest,**kwargs):
            if args[1]=='release-bot' and args[args.index('--value')+1]=='Y29tcGxldGU=':raise ValueError('temporary completion error')
            return original(args,*rest,**kwargs)
        client._run=fail_completion
        with self.assertRaisesRegex(ValueError,'temporary completion'):execute(self.manager,row,client)
        self.assertTrue(all(f['state']=='complete' for f in row['files']))
        self.assertTrue(next(r for r in status(self.manager)['attempts'] if r['id']==row['id'])['can_finish'])
        with patch('app.mmf_release_upload.subprocess.Popen'):
            start(self.manager,{'retry_completion':row['id']})
        row=next(r for r in attempts(self.manager) if r['id']==row['id']);client.uploads=[]
        def only_completion(args,*rest,**kwargs):
            self.assertNotIn(args[1],('release-upload','release-forward'))
            if args[1]=='release-bot':self.assertNotEqual(args[args.index('--action')+1],'text')
            return original(args,*rest,**kwargs)
        client._run=only_completion
        execute(self.manager,row,client)
        self.assertEqual(row['state'],'complete');self.assertEqual(client.uploads,[])

    def test_completion_retry_refuses_changed_conversation(self):
        row=self.begin_bot();client=BotCLI();execute(self.manager,row,client)
        row['state']='failed';row['completion_only']=True
        client.messages.append({'id':len(client.messages)+1,'raw':{'PeerID':{'UserID':456},'Out':True,'Message':'/start'}})
        client.completed=False;client.uploads=[]
        with self.assertRaisesRegex(ValueError,'conversation has changed'):execute(self.manager,row,client)
        self.assertFalse(client.completed);self.assertEqual(client.uploads,[])

    def test_existing_pad_release_is_forwarded_without_local_files(self):
        self.check_pad_forwarding(False)

    def test_legacy_addendum_receipt_uses_prepared_caption(self):
        self.check_pad_forwarding(False,True)

    def test_forward_with_visible_attribution_stops_before_archive(self):
        self.check_pad_forwarding(True)

    def check_pad_forwarding(self,attributed,legacy_addendum=False):
        if legacy_addendum:
            self.plan['title']+=' Addendum 1';save_plan(self.manager,self.plan)
        pad=self.begin();execute(self.manager,pad,FakeCLI())
        sent_caption=self.plan['title']
        if legacy_addendum:
            pad['title']=pad['title'].removesuffix(' Addendum 1')
            for message in pad['messages']:message.pop('caption',None)
            save(self.manager,pad)
        self.archive.unlink();self.collage.unlink()
        row=self.begin_bot();client=BotCLI();forwarded=[]
        original=client._run
        def run(args,*rest,**kwargs):
            if args[1]!='release-forward':return original(args,*rest,**kwargs)
            self.assertEqual(args[args.index('--from')+1],pad['destination'])
            message_id=args[args.index('--message')+1]
            index=next(n for n,m in enumerate(pad['messages']) if m['message_id']==message_id)
            forwarded.append(index)
            client.messages.append({'id':len(client.messages)+1,'file':pad['messages'][index]['filename'],
                'raw':{'PeerID':{'UserID':456},'Out':True,'Message':pad['messages'][index].get('caption',sent_caption),
                       'FwdFrom':{'Flags':0,'Imported':False,'SavedOut':False,'FromID':None,'FromName':'','Date':0,
                                  'ChannelPost':0,'PostAuthor':'','SavedFromPeer':None,'SavedFromMsgID':0,
                                  'SavedFromID':None,'SavedFromName':'','SavedDate':0,'PsaType':''},
                       'Media':{'Photo':{'ID':1}} if index==0 else {'Document':{'Size':pad['files'][index]['size']}}}})
            if attributed:client.messages[-1]['raw']['FwdFrom']['FromName']='Original sender'
            if index:client.incoming('Ready',[{'Text':'Complete','Data':'Y29tcGxldGU='}])
        client._run=run
        with patch('app.mmf_release_upload.shutil.copyfile',side_effect=AssertionError('No staging')):
            if attributed:
                with self.assertRaisesRegex(Exception,'verify the forwarded'):execute(self.manager,row,client)
                self.assertEqual(forwarded,[0]);self.assertFalse(client.completed)
                self.assertEqual(client.uploads,[])
                self.assertNotIn('publication',plans(self.manager)[0])
                return
            execute(self.manager,row,client)
        self.assertEqual(forwarded,[0,1]);self.assertEqual(client.uploads,[])
        self.assertEqual(row['source_upload_id'],pad['id'])
        self.assertEqual(row['state'],'complete');self.assertTrue(client.completed)
        self.assertEqual(plans(self.manager)[0]['publication']['method'],'bot_confirmation')

    def test_forward_failure_never_falls_back_to_upload_or_publication(self):
        pad=self.begin();execute(self.manager,pad,FakeCLI())
        row=self.begin_bot();client=BotCLI();original=client._run
        def run(args,*rest,**kwargs):
            if args[1]=='release-forward':raise ValueError('Source message unavailable')
            return original(args,*rest,**kwargs)
        client._run=run
        with self.assertRaisesRegex(ValueError,'Source message unavailable'):execute(self.manager,row,client)
        self.assertEqual(client.uploads,[]);self.assertFalse(client.completed)
        self.assertNotIn('publication',plans(self.manager)[0]);self.assertEqual(row['state'],'failed')

    def test_creator_spacing_and_case_use_bot_spelling_in_prompt(self):
        from app.mmf_release_flow import BotConversation
        from datetime import datetime
        month=datetime.now().strftime('%Y-%m')
        choice={'profile':'eve','creator':'ex AMPLE','month':month,'destination':'@example_bot'}
        client=BotCLI()
        conversation=BotConversation(client,Path(self.temp.name),choice,lambda label:client.messages,lambda *args:None)
        conversation.begin()
        self.assertEqual(choice['creator'],'Example')
        self.assertIn('Upload a release for Example',conversation.last['raw']['Message'])
        self.assertEqual(conversation.upload_filename('Release Addendum 2.7z.001'),'Example - '+month[2:]+' - Release Addendum 2.7z.001')

    def test_ambiguous_creator_rows_stop_before_callback(self):
        from app.mmf_release_flow import BotConversation
        from datetime import datetime
        from unittest.mock import Mock
        choice={'profile':'eve','creator':'Example','month':datetime.now().strftime('%Y-%m')}
        rows=[{'Buttons':[{'Text':name},{'Text':'This Month','Data':'bW9udGg='}]} for name in ('Example','EX AMPLE')]
        message={'id':1,'raw':{'ReplyMarkup':{'Rows':rows}}}
        conversation=BotConversation(None,None,choice,None,lambda *args:None)
        conversation.checkpoint=Mock();conversation.command=Mock()
        conversation.wait=lambda predicate,label:message if predicate(message) else None
        with self.assertRaisesRegex(ValueError,'ambiguous'):conversation.begin()
        conversation.command.assert_called_once_with('text','/start')

    def begin_bot(self):
        from datetime import datetime
        self.plan.update(keys=['A'],release_key='release');save_plan(self.manager,self.plan)
        choice={'mode':'bot','destination':'@example_bot','profile':'eve','creator':'Example','month':datetime.now().strftime('%Y-%m')}
        with patch('app.mmf_release_upload.subprocess.Popen'):
            result=start(self.manager,{'preparation_id':'prepared','delivery':choice})
        return next(r for r in attempts(self.manager) if r['id']==result['attempt_id'])
    def test_verified_bot_conversation_publishes_only_after_confirmation(self):
        row=self.begin_bot();client=BotCLI();execute(self.manager,row,client)
        self.assertTrue(client.completed);self.assertEqual(row['state'],'complete')
        self.assertEqual(plans(self.manager)[0]['publication']['method'],'bot_confirmation')
        self.assertEqual(row['destination'],'456')
        self.assertEqual(client.uploads,[self.collage.name,self.archive.name])
        self.assertEqual(client.events.count('release-forward'),2)
        self.assertLess(max(i for i,e in enumerate(client.events) if e=='release-upload'),client.events.index('release-bot'))
    def test_bot_complete_without_success_does_not_publish(self):
        row=self.begin_bot();client=BotCLI(False)
        ticks=iter([0,0,0,0,0,0,0,0,0,0,1000])
        with patch('app.mmf_release_flow.time.monotonic',side_effect=lambda:next(ticks,1000)),patch('app.mmf_release_flow.time.sleep'):
            with self.assertRaisesRegex(Exception,'expected reply'):execute(self.manager,row,client)
        self.assertNotIn('publication',plans(self.manager)[0]);self.assertEqual(row['state'],'failed')

if __name__=='__main__':unittest.main()
