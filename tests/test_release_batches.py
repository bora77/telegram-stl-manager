import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from app.release_batches import batch,release_type,candidate_images,validate_collage
from app.collages import CollageStore,output_filename
from app.collage_sets import finalize,MANIFEST
from app.mmf_release_upload import plan_collages
from tests.test_collages import fixture


class BatchTests(unittest.TestCase):
    def test_eve_filename_strips_only_leading_creator_and_is_idempotent(self):
        from app.mmf_release_flow import BotConversation
        bot=BotConversation(None,None,{'profile':'eve','creator':'3D Art Guy','release_kind':'loyalty'},None,None)
        expected='3D Art Guy - Loyalty - 1 Year Rewards Addendum 1.7z.002'
        for name in ('3DArtGuy 1 Year Rewards Addendum 1.7z.002',
                     '3D Art Guy - 1 Year Rewards Addendum 1.7z.002',
                     '3D Art Guy - Loyalty - 3DArtGuy 1 Year Rewards Addendum 1.7z.002',expected):
            self.assertEqual(bot.upload_filename(name),expected)
        self.assertEqual(bot.upload_filename('3DArtGuyExtra.7z'),'3D Art Guy - Loyalty - 3DArtGuyExtra.7z')
        self.assertEqual(bot.upload_filename('Model by 3DArtGuy.7z'),'3D Art Guy - Loyalty - Model by 3DArtGuy.7z')

    def test_custom_named_collection_allows_missing_month(self):
        from app.mmf_release_flow import BotConversation
        from unittest.mock import Mock
        bot=BotConversation(Mock(),Path('.'),{'creator':'Artist','month':None,'title':'Loyalty'},Mock(),Mock())
        with patch.object(bot,'checkpoint'),patch.object(bot,'command') as command:
            bot.steps(['send: {title} {month}'])
            command.assert_called_once_with('text','Loyalty ')

    def test_unmapped_named_collection_is_blocked_before_queueing(self):
        from app.mmf_release_flow import start
        item={'key':'A','release_key':'r','creator':'Artist','release':'Campaign',
              'release_folder':'Artist Campaign','release_month':None,'completed':True}
        manager=SimpleNamespace(state=lambda **kw:{'items':[item]})
        with patch('app.mmf_release_upload.start') as upload:
            with self.assertRaisesRegex(ValueError,'no standard Eve route'):
                start(manager,{'release_key':'r','keys':['A'],'mode':'bot','bot':'@example_bot','profile':'eve'})
            upload.assert_not_called()

    def test_collection_types_and_exact_version_delta(self):
        self.assertEqual(release_type('3DArtGuy 1 Year Rewards'),'loyalty')
        self.assertEqual(release_type('Welcome Pack'),'welcome_pack')
        self.assertEqual(release_type('October 2026 Standard Rewards','2026-10'),'monthly')
        self.assertEqual(release_type('Digital Files + Stretchgoals'),'collection')
        group=[{'key':k,'release_key':'r','release':'1 Year Rewards','release_folder':'Artist 1 Year Rewards'} for k in ('A','B')]
        manager=SimpleNamespace(provider='mmf')
        first=batch(manager,group,[]);self.assertEqual(first['keys'],['A','B']);self.assertEqual(first['number'],0)
        prior=[{'id':'p','release_key':'r','state':'complete','number':0,'keys':['A']}]
        next_batch=batch(manager,group,prior)
        self.assertEqual(next_batch['keys'],['B']);self.assertEqual(next_batch['number'],1)
        self.assertNotEqual(first['id'],next_batch['id']);self.assertTrue(next_batch['required'])
        self.assertIsNone(batch(manager,group[:1],prior))

    def test_images_filter_old_month_and_ignore_stale_preparation(self):
        group=[{'key':'new','filename':'October2026Reward_Model.zip','repack':{'images':[
            {'path':'/images/oct.jpg','original_name':'October2026Model.jpg'},
            {'path':'/images/sep.jpg','original_name':'September2026Model.jpg'},
            {'path':'/images/unknown.jpg'}]}}]
        prepared={'keys':['old'],'images':[{'path':'/images/stale.jpg'}]}
        self.assertEqual({i['path'] for i in candidate_images(group,prepared)}, {'/images/oct.jpg','/images/unknown.jpg'})

    def test_batch_drafts_single_image_exports_and_old_package_receipts(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);store,images=fixture(root);collages=CollageStore(store)
            context={'id':'a'*64,'number':1,'provider':'mmf','release_key':'r','keys':['B'],
                     'kind':'loyalty','required':True,'title':'Example Addendum 1'}
            opened=collages.index('Example','2026-08',context,[{'path':str(images/'image-2.jpg')}])
            self.assertEqual(len(opened['images']),1)
            self.assertNotEqual(opened['release']['id'],collages.index('Example','2026-08')['release']['id'])
            with self.assertRaisesRegex(ValueError,'own collage'):validate_collage(images.parent,context)
            payload={**opened['selection'],'release_id':opened['release']['id'],'images':[opened['images'][0]['id']]}
            preview=collages.preview(payload)
            self.assertIn('Addendum 1',preview['filename'])
            with patch('app.collages.subprocess.Popen'):job=collages.start_export({'preview_id':preview['id']})
            collages.run_export(job['id'])
            self.assertEqual(collages.export_status(job['id'])['state'],'completed')
            finalize(collages,{'release_id':opened['release']['id'],'export_ids':[job['id']]})
            receipt=validate_collage(images.parent,context)
            self.assertEqual(receipt['batch']['keys'],['B'])
            # A different batch has its own draft and cannot reuse this receipt.
            other={**context,'id':'b'*64,'number':2,'keys':['C']}
            with self.assertRaisesRegex(ValueError,'own collage'):validate_collage(images.parent,other)
            separate=collages.index('Example','2026-08',other,[{'path':str(images/'image-3.jpg')}])
            self.assertFalse(any(separate['selection']['images']))
            self.assertNotEqual(output_filename(collages.release(separate['release']['id']),{}),preview['filename'])
            # Old package receipts keep selecting the original images even if
            # the directory's current collage manifest belongs to a later batch.
            (images.parent/MANIFEST).write_text(json.dumps({**receipt,'batch':other,'files':[]}))
            plan={'base':str(images.parents[2]),'directory':str(images.parent),'collage_set':receipt}
            paths=plan_collages(plan,images.parent/'release.7z')
            self.assertEqual(paths[0].name,preview['filename'])
            paths[0].write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'changed'):plan_collages(plan,images.parent/'release.7z')
