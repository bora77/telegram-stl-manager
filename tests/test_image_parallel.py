import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from PIL import Image,ImageDraw
from app.image_parallel import hardware,ordered_map,measure_image

def process_identity(value):
    time.sleep(.15)
    return value,os.getpid()

class ImageParallelTests(unittest.TestCase):
    def test_hardware_respects_cpu_affinity_quota_and_memory(self):
        files={'/proc/meminfo':'MemAvailable: 67108864 kB', '/proc/self/cgroup':'0::/test',
               '/sys/fs/cgroup/test/cpu.max':'max 100000','/sys/fs/cgroup/test/memory.max':str(8*1024**3),
               '/sys/fs/cgroup/test/memory.current':str(2*1024**3)}
        def read(path,*args,**kwargs):
            if str(path) not in files:raise FileNotFoundError(str(path))
            return files[str(path)]
        with patch('os.sched_getaffinity',return_value=set(range(32))),patch.object(Path,'read_text',read):
            self.assertEqual(hardware()['image_cpu_target'],32)
            self.assertEqual(hardware()['image_memory_slots'],2)
            files['/sys/fs/cgroup/test/memory.high']=str(4*1024**3)
            self.assertEqual(hardware()['available_memory_bytes'],2*1024**3)
            files['/sys/fs/cgroup/test/cpu.max']='400000 100000'
            self.assertEqual(hardware()['available_cpus'],4)
    def test_analysis_uses_separate_processes_and_preserves_input_order(self):
        with patch('app.image_parallel.hardware',return_value={'image_cpu_target':4,'image_memory_slots':4}):
            result=ordered_map(process_identity,list(range(12)),processes=True)
        self.assertEqual([x[0] for x in result],list(range(12)))
        self.assertGreater(len({x[1] for x in result}),1)
        self.assertNotIn(os.getpid(),{x[1] for x in result})
    def test_concurrent_batches_share_budget(self):
        state={'active':0,'peak':0};lock=threading.Lock();errors=[]
        def task(value):
            with lock:state['active']+=1;state['peak']=max(state['peak'],state['active'])
            time.sleep(.03)
            with lock:state['active']-=1
            return value
        def batch():
            try:self.assertEqual(ordered_map(task,list(range(8))),list(range(8)))
            except Exception as error:errors.append(error)
        with patch('app.image_parallel.hardware',return_value={'image_cpu_target':3,'image_memory_slots':8}):
            threads=[threading.Thread(target=batch) for _ in range(2)]
            for t in threads:t.start()
            for t in threads:t.join(10);self.assertFalse(t.is_alive())
        self.assertFalse(errors);self.assertEqual(state['peak'],3)
    def test_parallel_features_match_serial_and_reject_changed_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            items=[]
            for i in range(4):
                p=Path(tmp)/f'{i}.png';im=Image.new('RGB',(480,640),'white');ImageDraw.Draw(im).ellipse((20+i*20,30,400,600),fill='red');im.save(p);items.append((str(p),None))
            expected=[measure_image(i) for i in items]
            with patch('app.image_parallel.hardware',return_value={'image_cpu_target':4,'image_memory_slots':4}):
                actual=ordered_map(measure_image,items,processes=True)
            self.assertEqual(actual,expected)
            self.assertIn('changed',measure_image((items[0][0],'0'*64))['error'])
    def test_cancellation_releases_budget(self):
        stopped=threading.Event()
        def progress(done,total):stopped.set()
        with self.assertRaises(InterruptedError):ordered_map(process_identity,list(range(20)),stopped.is_set,progress)
        from app import image_parallel
        self.assertEqual(image_parallel._reserved,0)
