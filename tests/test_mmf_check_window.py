import copy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from app.mmf_manager import MMFManager, check_release_month, recent_check_month
from app.mmf_client import MMFError
from app.network_recovery import RecoveryStopped
from app.subscription_store import SubscriptionStore


class WindowTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.store=SubscriptionStore(self.root);self.manager=MMFManager(self.store)
        self.store.atomic_write(self.store.config_path,{'revision':1,'download_directory':str(self.root)})
        self.manager.put('settings',{'subscriptions':[{'id':1,'name':'Artist','folder':'Artist','start_month':''}]})
        self.releases=[{'id':1,'label':'June 2026'}, {'id':2,'label':'July 2026'},
                       {'id':3,'label':'Welcome Pack','createdAt':'2020-01-01'},
                       {'id':4,'label':'Unlabelled'}]
        self.objects=[{'originalId':i,'creatorId':1,'source':'USER_GROUP','type':'object','release':i,'name':'Model '+str(i)} for i in range(1,5)]
        self.calls=[];self.version='2026-12-01T00:00:00Z';self.fail=False
        def fetch(models, stopped):
            for oid in models:
                self.calls.append(oid)
                if self.fail:raise MMFError('network failure')
                yield oid,{'archives':[{'id':oid+100,'size':10,'name':'model.zip','updatedAt':self.version}]}
        self.client=SimpleNamespace(library_objects=self.objects,groups=lambda:[{'id':1,'name':'Artist'}],
                                    metadata=lambda endpoint:self.releases,downloadables_many=fetch,save=lambda:None)
        self.addCleanup(patch.stopall)
        patch('app.mmf_manager.recent_check_month',return_value='2026-07').start()
        patch.object(self.manager,'client',return_value=self.client).start()

    def test_calendar_window_includes_current_and_five_previous_months(self):
        self.assertEqual(recent_check_month(datetime(2026,12,1,tzinfo=timezone.utc)),'2026-07')
        self.assertEqual(recent_check_month(datetime(2027,1,31,tzinfo=timezone.utc)),'2026-08')

    def test_regular_check_skips_old_file_requests_and_preserves_known_old_versions(self):
        self.manager.check(scope='all');original={i['object_id']:i for i in self.manager.get('items')}
        self.calls.clear();self.version='2026-12-02T00:00:00Z'
        self.manager.check(scope='recent')
        self.assertEqual(set(self.calls),{2,3,4})
        current={i['object_id']:i for i in self.manager.get('items')}
        self.assertEqual(set(current),{1,2,3,4});self.assertEqual(current[1]['key'],original[1]['key'])
        self.assertNotEqual(current[2]['key'],original[2]['key']);self.assertFalse(current[1]['auto_check_recent'])
        self.assertEqual(self.manager.get('job')['total'],3)

    def test_historical_check_finds_added_files_without_losing_recent_results(self):
        self.manager.check(scope='all');recent=next(i for i in self.manager.get('items') if i['object_id']==2)
        self.calls.clear();self.version='2026-12-03T00:00:00Z'
        self.manager.check(scope='older')
        self.assertEqual(self.calls,[1]);items=self.manager.get('items')
        self.assertIn(recent['key'],[i['key'] for i in items])
        self.assertEqual(next(i for i in items if i['object_id']==1)['updated_at'],self.version)
        self.assertTrue(self.manager.get('older_checked_at'))

    def test_unscheduled_direct_check_also_defaults_to_recent(self):
        self.manager.check()
        self.assertEqual(set(self.calls),{2,3,4})

    def test_stopped_or_failed_check_keeps_previous_availability(self):
        self.manager.check(scope='all');before=copy.deepcopy(self.manager.get('items'));stamp=self.manager.get('checked_at')
        self.fail=True
        with self.assertRaises(MMFError):self.manager.check(scope='recent')
        self.assertEqual(self.manager.get('items'),before);self.assertEqual(self.manager.get('checked_at'),stamp)
        self.manager.put('stop',True)
        with self.assertRaises(RecoveryStopped):self.manager.check(scope='older')
        self.assertEqual(self.manager.get('items'),before)

    def test_object_with_recent_and_old_entitlements_is_fetched_once(self):
        self.objects.append({**self.objects[0],'release':2})
        self.manager.check(scope='recent')
        self.assertEqual(self.calls.count(1),1)

    def test_older_scan_cannot_be_scheduled(self):
        with self.assertRaisesRegex(MMFError,'manually'):self.manager.start('check',due=True,check_scope='older')

    def test_automatic_download_skips_cached_old_items_but_manual_download_includes_them(self):
        self.manager.session.touch();self.manager.check(scope='all');self.manager.check(scope='recent')
        with patch('app.mmf_manager.subprocess.Popen'):
            self.manager.start('download',recent_only=True)
            self.assertEqual({i['object_id'] for i in self.manager.get('queue')},{2,3,4})
            self.manager.start('download')
            self.assertEqual({i['object_id'] for i in self.manager.get('queue')},{1,2,3,4})


class ReleaseDatesTests(unittest.TestCase):
    def test_ongoing_collection_vs_dated_bonus(self):
        obj={'source':'USER_GROUP','name':'Model','publishedAt':'2020-01-01'}
        self.assertIsNone(check_release_month(obj,{'label':'Welcome Pack','createdAt':'2020-01-01'}))
        self.assertIsNone(check_release_month(obj,{'label':'1 Year Rewards'}))
        self.assertEqual(check_release_month(obj,{'label':'Bonus 2026-02','createdAt':'2020-01-01'}),'2026-02')
        self.assertEqual(check_release_month(obj,{'label':'Campaign Pledge','createdAt':'2024-01-02'}),'2024-01')

    def test_model_dates_and_unknown_dates(self):
        self.assertEqual(check_release_month({'source':'USER_GROUP','publishedAt':'2026-10-12'},{}),'2026-10')
        self.assertEqual(check_release_month({'source':'TRIBE','libraryAddedAt':'2026-09-10','createdAt':'2020-01-01'},{}),'2026-09')
        self.assertIsNone(check_release_month({'name':'Unknown'},{}))
