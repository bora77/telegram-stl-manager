from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock,patch
from app.activity_control import ActivityControl,read,cancellation,allows_action
from app.subscription_store import SubscriptionStore
from tests.test_support import configure_source


class ActivityTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=configure_source(Path(temporary.name));self.store=SubscriptionStore(self.root)
        self.mmf=Mock();self.gumroad=Mock();self.busy=Mock(return_value=False)
        self.control=ActivityControl(self.store,[self.mmf,self.gumroad],self.busy)

    def test_persistent_off_and_manual_resume_on_enable(self):
        self.assertTrue(self.control.status()['enabled'])
        self.busy.return_value=True;state=self.control.set({'enabled':False})
        self.assertFalse(state['enabled']);self.assertTrue(state['stopping'])
        self.mmf.stop.assert_called_once();self.gumroad.stop.assert_called_once()
        for name in ['stop-request','organizer-stop','collages/backfill-stop']:self.assertTrue((self.root/'data'/name).exists())
        replacement=ActivityControl(self.store,[self.mmf,self.gumroad],self.busy)
        self.assertFalse(replacement.status()['enabled'])
        with self.assertRaisesRegex(ValueError,'stop safely'):replacement.set({'enabled':True})
        self.busy.return_value=False
        self.assertTrue(replacement.set({'enabled':True})['enabled'])
        self.assertTrue((self.root/'data/stop-request').exists());self.mmf.start.assert_not_called()

    def test_off_blocks_new_work_but_keeps_switch_and_stop_actions(self):
        self.control.set({'enabled':False})
        for path in ['/api/run','/api/auto-download/tick','/api/mmf/check','/api/gumroad/download','/api/mmf/upload','/api/organizer/apply','/api/collages/export','/api/local-cleanup','/api/updates/check']:
            self.assertFalse(allows_action(self.root,path),path)
        for path in ['/api/activity-control','/api/stop','/api/mmf/stop']:
            self.assertTrue(allows_action(self.root,path),path)

    def test_fast_off_on_does_not_uncancel_an_existing_operation(self):
        stopped=cancellation(self.root)
        self.assertFalse(stopped());self.control.set({'enabled':False});self.control.set({'enabled':True})
        self.assertTrue(stopped());self.assertFalse(cancellation(self.root)())

    def test_off_prevents_native_telegram_command(self):
        from app.telegram_cli import TelegramCLI
        self.control.set({'enabled':False});client=TelegramCLI.__new__(TelegramCLI);client.root=self.root
        with self.assertRaisesRegex(ValueError,'switched off'):client._run(['stl','files'],self.root,lambda:False)
        client.lock=None;client.child=None

    def test_off_keeps_history_gallery_off_the_nas(self):
        from app.history_view import HistoryView
        self.control.set({'enabled':False});view=HistoryView(self.store)
        try:
            with patch.object(view,'gallery',side_effect=AssertionError('NAS read while off')):
                self.assertEqual(view.cached_gallery({'release':'2026-01','directory':'/missing'},Path('/missing'))[1],'Activities paused')
        finally:view.pool.shutdown()

    def test_malformed_state_fails_closed(self):
        (self.root/'data/activity-control.json').write_text('not json')
        self.assertFalse(read(self.root)['enabled'])
