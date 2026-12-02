from pathlib import Path
import struct
import tempfile
import unittest
from app.mesh_supports import named_support,detect_raft

def box(lo,hi):
    vertices=[(x,y,z) for z in (lo[2],hi[2]) for y in (lo[1],hi[1]) for x in (lo[0],hi[0])]
    indices=((0,2,3),(0,3,1),(4,5,7),(4,7,6),(0,1,5),(0,5,4),(2,6,7),(2,7,3),(0,4,6),(0,6,2),(1,3,7),(1,7,5))
    return [tuple(vertices[i] for i in face) for face in indices]

def save_stl(path,faces):
    with path.open('wb') as out:
        out.write(bytes(80));out.write(struct.pack('<I',len(faces)))
        for face in faces:out.write(struct.pack('<12fH',0,0,0,*(v for p in face for v in p),0))

class SupportTests(unittest.TestCase):
    def test_explicit_names_most_specific_first(self):
        cases={'Model_unsupported.stl':'unsupported','No Supports/Model.obj':'unsupported',
               'Original STLs/Tracks.stl':'unsupported','PreSupported/Part.3mf':'supported',
               'Unsupported/Part_supported.stl':'supported','Supported/Part-unsupported.stl':'unsupported',
               'Without_Supports/Part.stl':'unsupported','ModelUnSupported.stl':'unsupported',
               'supported-and-unsupported.stl':'unknown'}
        for name,state in cases.items():
            with self.subTest(name=name):self.assertEqual(named_support(name)['state'],state)
        self.assertIsNone(named_support('Supporter studio/Part.stl'))
        self.assertIsNone(named_support('Model.stl'))

    def test_raft_needs_multiple_columns_not_just_a_flat_base(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'mesh.stl'
            base=box((-10,-10,0),(10,10,1));model=box((-8,-8,9),(8,8,18))
            pillars=[]
            for x in (-6,0,6):
                for y in (-6,6):pillars+=box((x-.4,y-.4,1),(x+.4,y+.4,9))
            save_stl(path,base+pillars+model)
            result=detect_raft(path);self.assertEqual(result['state'],'supported',result)
            self.assertEqual(result['method'],'raft');self.assertIn('Likely',result['reason'])
            save_stl(path,base+box((-2,-2,1),(2,2,18)))
            self.assertEqual(detect_raft(path)['state'],'unknown')
            save_stl(path,box((-10,-10,0),(10,10,18)))
            self.assertEqual(detect_raft(path)['state'],'unknown')
            self.assertEqual(detect_raft(path,budget_seconds=0)['state'],'unknown')

    def test_obj_raft_path(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'mesh.obj';faces=box((-10,-10,0),(10,10,1))+box((-8,-8,9),(8,8,18))
            for x in (-6,6):
                for y in (-6,6):faces+=box((x-.4,y-.4,1),(x+.4,y+.4,9))
            with path.open('w') as f:
                for i,face in enumerate(faces):
                    for p in face:f.write('v '+' '.join(map(str,p))+'\n')
                    f.write(f'f {3*i+1} {3*i+2} {3*i+3}\n')
            result=detect_raft(path);self.assertEqual(result['state'],'supported',result)
