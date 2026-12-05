import unittest
from pathlib import Path
from unittest.mock import patch
from app.release_images import command,decoder_threads,ArchiveMemoryError,ArchiveReadError

class DecoderThreadTests(unittest.TestCase):
    def test_available_cores_not_a_fixed_two_thread_limit(self):
        with patch('app.image_parallel.hardware',return_value={'available_cpus':32}):self.assertEqual(decoder_threads(),'-mmt=32')
        with patch('app.image_parallel.hardware',return_value={'available_cpus':4}):self.assertEqual(decoder_threads(),'-mmt=4')
    def test_memory_pressure_retries_lower_thread_counts(self):
        with patch('app.release_images._command_once',side_effect=[ArchiveMemoryError('memory'),ArchiveMemoryError('memory'),'ok']) as run:
            self.assertEqual(command(['x','-mmt=16','-y','archive.7z'],Path('.'),lambda:False),'ok')
        self.assertEqual([next(a for a in c.args[0] if a.startswith('-mmt=')) for c in run.call_args_list],['-mmt=16','-mmt=8','-mmt=4'])
    def test_memory_retry_is_bounded_and_damage_is_not_reclassified(self):
        with patch('app.release_images._command_once',side_effect=ArchiveMemoryError('memory')) as run:
            with self.assertRaises(ArchiveMemoryError):command(['x','-mmt=2','archive.7z'],Path('.'),lambda:False)
            self.assertEqual(run.call_count,2)
        with patch('app.release_images._command_once',side_effect=ArchiveReadError('archive.7z','CRC error')) as run:
            with self.assertRaises(ArchiveReadError):command(['x','-mmt=32','archive.7z'],Path('.'),lambda:False)
            self.assertEqual(run.call_count,1)
