import errno
import unittest
from app.io_retry import retry

class IORetryTests(unittest.TestCase):
    def test_transient_error_recovers_and_announces_retry(self):
        calls=[];notices=[]
        def action():
            calls.append(1)
            if len(calls)<3:raise OSError(errno.EIO,'Temporary NAS failure')
            return 'complete'
        self.assertEqual(retry(action,notice=lambda *args:notices.append(args),delays=(0,0,0)),'complete')
        self.assertEqual(len(notices),2)
    def test_permission_and_full_disk_are_not_retried(self):
        for code in (errno.EACCES,errno.ENOSPC):
            calls=[]
            def action():calls.append(1);raise OSError(code,'permanent')
            with self.assertRaises(OSError):retry(action,delays=(0,0,0))
            self.assertEqual(len(calls),1)
    def test_retry_is_bounded_and_stop_is_respected(self):
        calls=[]
        def action():calls.append(1);raise OSError(errno.EIO,'still failing')
        with self.assertRaises(OSError):retry(action,delays=(0,0,0))
        self.assertEqual(len(calls),4)
        def stop():raise InterruptedError('stop')
        with self.assertRaises(InterruptedError):retry(action,check=stop)
        self.assertEqual(len(calls),4)
