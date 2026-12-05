from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from app.compression import resources
from app.release_images import command,ExtractionError

class CompressionResourceTests(unittest.TestCase):
    def test_auto_uses_available_cores_with_bounded_memory(self):
        with patch('app.compression.hardware',return_value={'available_cpus':32,'available_memory_bytes':32*1024**3}):
            value=resources(7,0,1024**3)
        self.assertEqual(value['threads'],32);self.assertLessEqual(value['memory_limit'],16*1024**3)
        self.assertIn('-ms=1ge',value['flags']);self.assertIn('-mqs=on',value['flags'])
        self.assertTrue(any(':c64m' in flag for flag in value['flags']))
        self.assertFalse(any(':b64m' in flag for flag in value['flags']))
    def test_memory_and_explicit_thread_limits_are_respected(self):
        with patch('app.compression.hardware',return_value={'available_cpus':32,'available_memory_bytes':4*1024**3}):
            value=resources(7,0,1024**3)
            self.assertLess(value['threads'],32);self.assertLessEqual(value['memory_limit'],2*1024**3)
            self.assertEqual(resources(7,1,1024**3)['threads'],1)
        with patch('app.compression.hardware',return_value={'available_cpus':4,'available_memory_bytes':64*1024**3}):
            self.assertEqual(resources(7,32,1024**3)['threads'],4)
    def test_small_inputs_manual_threads_and_other_levels_keep_baseline_layout(self):
        with patch('app.compression.hardware',return_value={'available_cpus':32,'available_memory_bytes':32*1024**3}):
            for level,threads,size in ((7,0,100*1024**2),(7,8,1024**3),(9,0,1024**3)):
                result=resources(level,threads,size)
                self.assertEqual(result['profile'],'baseline');self.assertIn('-ms=off',result['flags'])
    def test_inherited_process_memory_limit_is_not_raised(self):
        with patch('app.compression.hardware',return_value={'available_cpus':32,'available_memory_bytes':32*1024**3}),patch('app.compression.resource.getrlimit',return_value=(2*1024**3,2*1024**3)):
            value=resources(7,0,1024**3)
        self.assertLessEqual(value['memory_limit'],2*1024**3);self.assertLessEqual(value['threads'],4)
    def test_tiny_inputs_and_store_mode_do_not_reserve_large_encoder_memory(self):
        with patch('app.compression.hardware',return_value={'available_cpus':32,'available_memory_bytes':512*1024**2}):
            self.assertLessEqual(resources(7,0,1024)['memory_limit'],256*1024**2)
            self.assertFalse(resources(0,0,1024**3)['solid'])
            with self.assertRaisesRegex(ValueError,'RAM'):resources(9,0,1024**3)
    def test_extraction_cannot_override_the_default_memory_guard(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ExtractionError,'compression memory'):command(['t','unused.7z'],Path(d),lambda:False,memory_limit=8*1024**3)
