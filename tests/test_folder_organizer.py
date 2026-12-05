from tests.test_support import configure_source
import json
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.folder_organizer import inventory, match_files, Organizer, scan_plan
from app.release_rules import release_month
from app.subscription_store import SubscriptionStore


class OrganizerTests(unittest.TestCase):
    def test_artist_prefixed_month_folders_are_scanned_without_images_or_links(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);dated=root/'Example Artist 2025-07';dated.mkdir()
            (dated/'Undated.7z').write_bytes(b'archive')
            (dated/'collage.jpg').write_bytes(b'image')
            nested=dated/'release_images';nested.mkdir();(nested/'ignored.zip').write_bytes(b'ignored')
            (root/'Example Artist 2025-08').symlink_to(dated,target_is_directory=True)
            rows=inventory(root)
            self.assertEqual(len(rows),1)
            self.assertEqual((rows[0]['source'],rows[0]['month'],rows[0]['destination']),('Example Artist 2025-07/Undated.7z','2025-07','Example Artist 2025-07/Undated.7z'))
            self.assertEqual(rows[0]['action'],'keep')
            self.assertTrue((dated/'Undated.7z').exists())
            self.assertFalse((root/'2025-07').exists())

    def test_existing_month_folder_supplies_missing_archive_date(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/'2024-04';root.mkdir()
            month=root/'2023-03';month.mkdir()
            for path in (month/'Undated release.zip',month/'CreatorDec2023.part1.rar',
                         month/'Artist 2023-04.zip',root/'Undated loose.zip'):
                path.write_bytes(b'archive')
            before={str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
            rows={r['source']:r for r in inventory(root)}
            for name in ('Undated release.zip','CreatorDec2023.part1.rar'):
                row=rows['2023-03/'+name]
                self.assertEqual((row['month'],row['action'],row['destination'],row['reason']),
                                 ('2023-03','keep','2023-03/'+name,''))
            self.assertEqual((rows['2023-03/Artist 2023-04.zip']['month'],rows['2023-03/Artist 2023-04.zip']['action']),('2023-04','move'))
            self.assertIsNone(rows['Undated loose.zip']['month'])
            self.assertEqual(rows['Undated loose.zip']['action'],'review')
            matched=rows['2023-03/Undated release.zip']
            match_files([matched],[{'filename':matched['filename'],'bytes_total':7,'source_message_id':123,
                                   'message_url':'https://t.me/c/123456789/123'}],set())
            self.assertEqual(matched['telegram_status'],'matched')
            self.assertTrue(matched['would_record'])
            self.assertEqual(before,{str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()})

    def test_inventory_ignores_loose_images_and_collages_without_changing_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);month=root/'2026-01';month.mkdir()
            for name in ('Example 2026-01.JPG','Example 2026-01.jfif','Example 2026-01.png',
                         'Example 2026-01.zip','Example 2026-01.7z.001','Example 2026-01.pdf'):
                (root/name).write_bytes(name.encode())
            (month/'Example-2026-01.jpg').write_bytes(b'collage')
            (month/'Example 2026-01.webp').write_bytes(b'cover')
            extracted=month/'release_images';extracted.mkdir()
            (extracted/'preview.jpg').write_bytes(b'extracted image')
            before={str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
            self.assertEqual({row['filename'] for row in inventory(root)},
                             {'Example 2026-01.zip','Example 2026-01.7z.001','Example 2026-01.pdf'})
            self.assertEqual(before,{str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()})

    def test_saved_preview_hides_images_without_changing_plan_or_history(self):
        with tempfile.TemporaryDirectory() as temp:
            store=SubscriptionStore(configure_source(temp));organizer=Organizer(store)
            topic='https://t.me/c/123456789/200'
            row=store.history.register(source_message_id=100,creator='Example',topic_url=topic,
                filename='Example 2026-01.jpg',bytes_total=5,release_month='2026-01')
            store.history.complete(row['id'],destination='/example/2026-01/Example 2026-01.jpg',verified_size=5,sha256=sha256(b'cover').hexdigest())
            store.atomic_write(organizer.path,{'id':'saved','state':'completed','topic_url':topic,
                'files':[{'filename':'Example 2026-01.jpg','size':5,'already_recorded':True},
                         {'filename':'Example 2026-01.zip','size':1024}]})
            before=organizer.path.read_bytes()
            with store.history.connect() as db:history=[dict(r) for r in db.execute('SELECT * FROM downloads')]
            self.assertEqual([f['filename'] for f in organizer.status()['files']],['Example 2026-01.zip'])
            self.assertEqual(organizer.path.read_bytes(),before)
            with store.history.connect() as db:self.assertEqual(history,[dict(r) for r in db.execute('SELECT * FROM downloads')])

    def test_dry_run_inventory_preserves_files_and_flags_conflicts(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'Artist 2024 - May.zip').write_bytes(b'archive')
            (root/'Artist 2024-06.zip').write_bytes(b'archive')
            (root/'Loyalty February-March-April 2025.zip').write_bytes(b'archive')
            (root/'2024-06').mkdir();(root/'2024-06/Artist 2024-06.zip').write_bytes(b'existing')
            before={str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
            plan=inventory(root)
            self.assertEqual({r['action'] for r in plan},{'move','conflict','review','keep'})
            self.assertEqual(before,{str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()})
            self.assertIsNone(release_month('Loyalty February-March-April 2025.zip'))
            self.assertEqual(release_month('AtlanForge - Octobre 2024 - Loyalty.zip'),'2024-10')

    def test_name_and_size_mapping_tolerates_spacing_and_ocr_but_preserves_numbers(self):
        files=[{'filename':'Atlan Forge - 2026-01.7z','size':1048576,'action':'move'},
               {'filename':'Atlan Forge - 2026-02.7z','size':1048576,'action':'move'}]
        rows=[{'filename':'Adan Forge - 2026-01.72','size_text':'1.0 MB'}]
        match_files(files,rows,set())
        self.assertTrue(files[0]['would_record']);self.assertEqual(files[1]['telegram_status'],'unmatched')
        self.assertNotIn('source_message_id',files[0])
        match_files(files,rows,{(files[0]['filename'],1048576)})
        self.assertTrue(files[0]['already_recorded']);self.assertFalse(files[0]['would_record'])
        match_files(files,[dict(rows[0],size_text='3.0 MB')],set())
        self.assertEqual(files[0]['telegram_status'],'size_mismatch')
        self.assertEqual(files[0]['telegram_size'],'3.0 MB')
        self.assertEqual(files[0]['telegram_name'],rows[0]['filename'])
        match_files(files,[dict(rows[0],size_text='°32.3 MB')],set())
        self.assertEqual(files[0]['telegram_status'],'size_unreadable')
        self.assertFalse(files[0]['would_record'])

    def test_clipped_names_with_same_size_are_ambiguous(self):
        files=[{'filename':'Atlan Forge - Loyalty Release Alpha.zip','size':1024,'action':'move'},
               {'filename':'Atlan Forge - Loyalty Release Beta.zip','size':1024,'action':'move'}]
        match_files(files,[{'filename':'Atlan Forge - Loyalty Release...','size_text':'1.0 KB'}],set())
        self.assertTrue(all(f['telegram_status']=='ambiguous' for f in files))
        self.assertFalse(any(f['would_record'] for f in files))

    def test_clipped_archive_and_photo_are_distinguished_by_size(self):
        files=[{'filename':'Atlan Forge - 2022-10 - Reward - Cybernetic Pteranodon.rar','size':383082215,'action':'move'}]
        rows=[{'filename':'Atlan Forge - 2022-10 - Reward - Cyberneti','size_text':'365.3 MB'},
              {'filename':'Atlan Forge - 2022-10 - Reward - Cyberneti...','size_text':'140.5 KB'}]
        match_files(files,rows,set())
        self.assertEqual(files[0]['telegram_status'],'matched')
        self.assertEqual(files[0]['telegram_size'],'365.3 MB')

    def test_scan_uses_one_exact_cli_listing_without_changing_history(self):
        with tempfile.TemporaryDirectory() as temp:
            store=SubscriptionStore(configure_source(temp));organizer=Organizer(store)
            store.atomic_write(organizer.path,{'id':'test','state':'starting','heartbeat':__import__('time').time(),
                'creator_folder':'Example','base':str(Path(temp)/'incoming'),
                'creator':'Example','topic_url':'https://t.me/c/123456789/200','attachments':[],'warnings':[],
                'files':[{'filename':'Example 2026-01.zip','source':'Example 2026-01.zip','size':1024,'action':'move'}]})
            class UI:
                def __init__(self):self.opens=0
                def list_files(self,topic,stopped,status,on_files=None):
                    self.opens+=1;status('Reading exact metadata')
                    files=[{'filename':'Example 2026-01.zip','bytes_total':1024,'source_message_id':1,'message_url':topic+'/1'},
                           {'filename':'Example 2025-12.zip','bytes_total':1024,'source_message_id':2,'message_url':topic+'/2'}]
                    on_files(files[:1])
                    self.partial=organizer.status()
                    return files
                def close(self):pass
            ui=UI()
            with patch('app.folder_organizer.TelegramCLI',return_value=ui):scan_plan(store,'test')
            plan=organizer.status()
            self.assertEqual(ui.opens,1);self.assertEqual(plan['state'],'completed')
            self.assertEqual(ui.partial['state'],'scanning');self.assertEqual(ui.partial['rows_read'],1)
            self.assertEqual(ui.partial['files'][0]['telegram_status'],'matched')
            self.assertTrue(plan['files'][0]['would_record'])
            self.assertEqual(plan['files'][0]['source_message_id'],1)
            with store.history.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM downloads').fetchone()[0],0)

    def test_cli_mapping_uses_exact_bytes_and_never_fuzzy_ocr_names(self):
        files=[{'filename':'Example 2026-01.7z','size':1025,'action':'move'}]
        item={'filename':'Example 2026-01.7z','bytes_total':1024,'source_message_id':1,'message_url':'https://t.me/c/123456789/200/1'}
        match_files(files,[item],set());self.assertEqual(files[0]['telegram_status'],'size_mismatch')
        item['bytes_total']=1025
        match_files(files,[item],set());self.assertTrue(files[0]['would_record'])
        item['filename']='Example 2026-01.72'
        match_files(files,[item],set());self.assertEqual(files[0]['telegram_status'],'unmatched')

    def test_preview_allows_download_start_but_still_requires_manual_apply(self):
        with tempfile.TemporaryDirectory() as temp,patch('app.run_manager.subprocess.Popen') as launch:
            store=SubscriptionStore(configure_source(temp));organizer=Organizer(store)
            with self.assertRaises(ValueError):organizer.start({'dry_run':False})
            store.atomic_write(organizer.path,{'state':'scanning','heartbeat':__import__('time').time()})
            store.atomic_write(store.path,{'version':2,'revision':0,'saved_at':'2026-09-12T12:00:00+00:00','subscriptions':[{'topic_url':'https://t.me/c/123456789/200','download_scope':'from_month'}]})
            self.assertTrue(store.queue()['can_start'])
            store.runs.start({'revision':0,'config_revision':0})
            launch.assert_called_once()
            with self.assertRaises(FileExistsError):store.runs.start({'revision':0,'config_revision':0})


if __name__=='__main__':unittest.main()

class OrganizerDisplayTests(unittest.TestCase):
    def test_check_hides_old_results_but_preserves_active_and_new_jobs(self):
        with tempfile.TemporaryDirectory() as temp:
            store=SubscriptionStore(configure_source(Path(temp)));organizer=Organizer(store)
            old={'id':'preview-old','state':'completed','files':[{'filename':'old.zip'}],
                 'application':{'id':'job-old','state':'completed'}}
            with patch.object(organizer,'status',side_effect=lambda:json.loads(json.dumps(old))):
                organizer.dismiss_finished()
                self.assertEqual(organizer.display_status()['state'],'idle')
                self.assertEqual(organizer.display_status()['files'],[])
                self.assertEqual(organizer.status()['id'],'preview-old') # Durable result retained.
                old['application']['state']='running'
                self.assertEqual(organizer.display_status()['application']['id'],'job-old')
                old['id']='preview-new';old['application']['id']='job-new'
                organizer.dismiss_finished() # Must not dismiss an active job later.
                old['application']['state']='completed'
                self.assertEqual(organizer.display_status()['id'],'preview-new')
                self.assertEqual(organizer.display_status()['application']['id'],'job-new')
                old['state']='scanning';old.pop('application');organizer.dismiss_finished()
                old['state']='completed'
                self.assertEqual(organizer.display_status()['id'],'preview-new')
