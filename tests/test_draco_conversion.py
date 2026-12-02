import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from app.draco_conversion import convert_members,policy,ConversionStopped
from app.mmf_repack import repack
from app.release_images import listing,command

ROOT=Path(__file__).resolve().parents[1]
def mesh(path,attribute=0):
    faces=[]
    for i in range(400):
        x=i/10
        faces.append(struct.pack('<12fH',0,0,1,x,0,0,x+1,0,0,x,1,0,attribute))
    path.write_bytes(bytes(80)+struct.pack('<I',len(faces))+b''.join(faces))

class PolicyTests(unittest.TestCase):
    def test_running_codec_cancellation_terminates_its_process(self):
        import sys
        import subprocess
        from app.draco_conversion import run
        with tempfile.TemporaryDirectory() as d:
            calls=[0];children=[];real=subprocess.Popen
            def launch(*args,**kwargs):
                child=real(*args,**kwargs);children.append(child);return child
            def stopped():calls[0]+=1;return calls[0]>1
            with patch('app.draco_conversion.subprocess.Popen',side_effect=launch):
                with self.assertRaises(ConversionStopped):run([sys.executable,'-c','import time; time.sleep(20)'],Path(d),stopped,lambda seconds:None)
            self.assertIsNotNone(children[0].poll())

    def test_off_does_not_require_codec_and_bad_modes_fail(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(policy('off',d),{'mode':'off'})
            for mode in ('wrong',None,True):
                with self.assertRaises(ValueError):policy(mode,d)
            with self.assertRaisesRegex(ValueError,'not installed'):policy('geometry',d)

@unittest.skipUnless((ROOT/'.tools/draco/build.json').exists(),'Build the pinned Draco tools for native integration tests.')
class ConversionTests(unittest.TestCase):
    def test_unsupported_uses_q15_but_supported_unknown_and_overrides_keep_setting(self):
        from app.draco_conversion import run as actual_run
        for mode,label,bits,inspect in [('q24','Part_unsupported.stl',15,False),('q20','Part_supported.stl',20,False),
                                       ('q24','Part.stl',24,True),('geometry','Part_unsupported.stl',0,False)]:
            path=self.members/label;path.write_bytes(self.original);path.with_suffix('.drc').unlink(missing_ok=True)
            with patch('app.mesh_supports.detect_raft',return_value={'state':'unknown','method':'raft','reason':'No clear raft.'}) as raft,patch('app.draco_conversion.run',wraps=actual_run) as codec:
                result=convert_members(self.members,{label:len(self.original)},mode,ROOT)
                self.assertEqual(result['converted'][0]['position_bits'],bits)
                args=codec.call_args.args[0];self.assertEqual(args[args.index('-qp')+1],bits)
                self.assertEqual(raft.called,inspect)
            path.unlink(missing_ok=True);path.with_suffix('.drc').unlink(missing_ok=True)

    def test_existing_drc_is_not_requantized(self):
        path=self.members/'Existing.drc';path.write_bytes(b'DRACO existing payload')
        with patch('app.draco_conversion.run') as codec:
            result=convert_members(self.members,{path.name:path.stat().st_size},'q24',ROOT)
        codec.assert_not_called();self.assertEqual(result['already_target'],1)
        self.assertEqual(path.read_bytes(),b'DRACO existing payload')

    def obj(self,name='Model.obj',decimal='0.5'):
        path=self.members/name
        lines=[]
        for i in range(400):
            x=i
            lines.extend([f'v {x} 0 0',f'v {x+1} 0 0',f'v {x} {decimal} 0',f'f {i*3+1} {i*3+2} {i*3+3}'])
        path.write_text('\n'.join(lines)+'\n');return path

    def three_mf(self,name='Model.3mf',transform='',extras=False):
        from app.mesh_inputs import CORE
        path=self.members/name
        vertices=''.join(f'<vertex x="{x}" y="{y}" z="0"/>' for i in range(400) for x,y in ((i,0),(i+1,0),(i,1)))
        triangles=''.join(f'<triangle v1="{i*3}" v2="{i*3+1}" v3="{i*3+2}"/>' for i in range(400))
        xml=f'<model xmlns="{CORE}" unit="millimeter"><resources><object id="1" type="model"><mesh><vertices>{vertices}</vertices><triangles>{triangles}</triangles></mesh></object></resources><build><item objectid="1" {transform}/></build></model>'
        with zipfile.ZipFile(path,'w') as z:
            z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
            z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" Target="/3D/3dmodel.model"/></Relationships>')
            z.writestr('3D/3dmodel.model',xml)
            if extras:z.writestr('Metadata/project.config','keep project')
        return path

    def test_obj_and_simple_3mf_share_modes(self):
        for mode in ('geometry','q24','q20'):
            for kind in ('obj','3mf'):
                path=self.obj() if kind=='obj' else self.three_mf()
                target=path.with_suffix('.drc');target.unlink(missing_ok=True)
                entries={path.name:path.stat().st_size}
                r=convert_members(self.members,entries,mode,ROOT)
                self.assertEqual(len(r['converted']),1,(mode,kind,r))
                self.assertEqual(r['converted'][0]['source_format'],kind)
                self.assertTrue(target.is_file())

    def test_complex_3mf_and_higher_precision_obj_are_retained(self):
        for transform,extras in [('transform="1 0 0 0 1 0 0 0 1 5 0 0"',False),('',True)]:
            path=self.three_mf(transform=transform,extras=extras);before=path.read_bytes()
            r=convert_members(self.members,{path.name:len(before)},'q20',ROOT)
            self.assertEqual(len(r['converted']),0);self.assertEqual(len(r['skipped']),1);self.assertEqual(path.read_bytes(),before)
        path=self.obj(decimal='0.123456789012345');before=path.read_bytes()
        r=convert_members(self.members,{path.name:len(before)},'geometry',ROOT)
        self.assertIn('float32',r['skipped'][0]['reason']);self.assertEqual(path.read_bytes(),before)
        path.write_text('v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\nmtllib ../../private.mtl\n')
        r=convert_members(self.members,{path.name:path.stat().st_size},'q20',ROOT)
        self.assertIn('Unsafe',r['skipped'][0]['reason'])
        path=self.members/'broken.3mf';path.write_bytes(b'not a zip')
        r=convert_members(self.members,{path.name:path.stat().st_size},'q20',ROOT)
        self.assertEqual(len(r['skipped']),1)

    def test_obj_and_simple_3mf_preserve_all_ordered_triangle_coordinates(self):
        for kind in ('obj','3mf'):
            path=self.obj('Object.obj') if kind=='obj' else self.three_mf('Simple.3mf')
            entries={path.name:path.stat().st_size}
            converted=convert_members(self.members,entries,'geometry',ROOT)
            self.assertEqual(len(converted['converted']),1)
            decoded=convert_members(self.members,entries,'decode',ROOT)
            self.assertEqual(len(decoded['converted']),1)
            data=path.with_suffix('.stl').read_bytes();self.assertEqual(struct.unpack('<I',data[80:84])[0],400)
            for i in range(400):
                vertices=struct.unpack('<9f',data[84+i*50+12:84+i*50+48])
                self.assertEqual(vertices,(i,0,0,i+1,0,0,i,.5 if kind=='obj' else 1,0))

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.work=Path(self.tmp.name);self.members=self.work/'members';self.members.mkdir()
        self.source=self.members/'Model.stl';mesh(self.source)
        self.original=self.source.read_bytes();self.entries={'Model.stl':len(self.original)}

    def test_preserve_geometry_then_decode_with_no_runtime_roundtrip(self):
        events=[]
        r=convert_members(self.members,self.entries,'geometry',ROOT,progress=lambda *a:events.append(a))
        self.assertEqual(len(r['converted']),1);self.assertEqual(list(self.entries),['Model.drc'])
        self.assertLess(r['output_bytes'],r['input_bytes']);self.assertEqual(events[-1][1:3],(1,1))
        r=convert_members(self.members,self.entries,'decode',ROOT)
        self.assertEqual(len(r['converted']),1);self.assertEqual(list(self.entries),['Model.stl'])
        decoded=self.source.read_bytes()
        self.assertEqual(decoded[80:84],self.original[80:84])
        for offset in range(84,len(decoded),50):self.assertEqual(decoded[offset+12:offset+48],self.original[offset+12:offset+48])

    def test_quantized_modes_are_recorded_and_produce_drc(self):
        for mode,bits in [('q24',24),('q20',20)]:
            self.source.write_bytes(self.original);(self.members/'Model.drc').unlink(missing_ok=True)
            self.entries={'Model.stl':len(self.original)}
            r=convert_members(self.members,self.entries,mode,ROOT)
            self.assertEqual(r['policy']['position_bits'],bits);self.assertEqual(len(r['converted']),1)

    def test_collision_attributes_invalid_and_cancellation_keep_originals(self):
        collision=self.members/'model.DRC';collision.write_bytes(b'keep')
        self.entries['model.DRC']=4
        r=convert_members(self.members,self.entries,'geometry',ROOT)
        self.assertEqual(len(r['skipped']),1);self.assertEqual(collision.read_bytes(),b'keep');self.assertEqual(self.source.read_bytes(),self.original)
        collision.unlink();self.entries.pop('model.DRC');mesh(self.source,attribute=1)
        r=convert_members(self.members,self.entries,'geometry',ROOT)
        self.assertIn('attribute',r['skipped'][0]['reason'])
        self.source.write_bytes(b'broken STL');self.entries['Model.stl']=10
        r=convert_members(self.members,self.entries,'q20',ROOT)
        self.assertEqual(len(r['converted']),0);self.assertEqual(self.source.read_bytes(),b'broken STL')
        with self.assertRaises(ConversionStopped):convert_members(self.members,self.entries,'q20',ROOT,stopped=lambda:True)

    def test_repack_changes_only_staged_meshes_and_cache_tracks_mode(self):
        source=self.work/'source.zip'
        with zipfile.ZipFile(source,'w') as z:
            z.writestr('Models/Model.stl',self.original);z.writestr('Notes/readme.txt','Keep names');z.writestr('nested.zip',b'leave nested archive alone')
        before=source.read_bytes();out=self.work/'packed'
        a=repack(source,out,'same',draco_mode='geometry',compression_level=0)
        _,entries=listing(a[0],self.work,lambda:False)
        self.assertIn('Models/Model.drc',[e['name'] for e in entries]);self.assertEqual(source.read_bytes(),before)
        receipt=json.loads((out/'repack.json').read_text());self.assertEqual(receipt['draco']['nested_archives_unchanged'],['nested.zip'])
        self.assertEqual(len(receipt['draco']['converted']),1)
        b=repack(source,out,'same',draco_mode='off',compression_level=0)
        _,entries=listing(b[0],self.work,lambda:False)
        self.assertIn('Models/Model.stl',[e['name'] for e in entries]);self.assertNotIn('Models/Model.drc',[e['name'] for e in entries])

    def test_make_release_preserves_upload_format_and_snapshots_storage_mode(self):
        from PIL import Image
        from app.subscription_store import SubscriptionStore
        from app.mmf_manager import MMFManager,releases
        from app.mmf_release_prepare import start,rows,execute,preparation_status
        from app.file_delivery import digest
        root=self.work/'app';manager=MMFManager(SubscriptionStore(root));base=self.work/'nas'
        folder=base/'Artist'/'Artist 2026-11';folder.mkdir(parents=True)
        source=folder/'source.zip'
        with zipfile.ZipFile(source,'w') as z:z.writestr('Model.stl',self.original)
        original=source.read_bytes()
        item={'key':'version','creator_id':1,'creator':'Artist','folder':'Artist','object_id':1,'archive_id':1,'object_name':'Model','filename':'source.zip',
              'release':'November 2026','release_id':'nov','size':source.stat().st_size,'repack':{'id':'one','kind':'original_archives','outputs':[{'path':str(source),'size':source.stat().st_size,'sha256':digest(source)}],'images':[]}}
        releases([item]);Image.new('RGB',(64,64),'blue').save(folder/'Artist-2026-11.jpg')
        with manager.db() as db:db.execute('INSERT INTO completed VALUES (?,?)',('version',json.dumps(item)))
        config={'download_directory':str(base),'release_draco_mode':'geometry'}
        with patch.object(manager.store,'config',return_value=config),patch.object(manager,'state',return_value={'items':[]}),patch('app.mmf_release_prepare.Popen'),patch.object(manager,'progress',wraps=manager.progress) as updates:
            start(manager,{'release_key':item['release_key']});plan=rows(manager)[0]
            self.assertEqual(plan['storage_mode'],'geometry');self.assertEqual(plan['draco_mode'],'off')
            config['release_draco_mode']='off' # The already queued job keeps its setting.
            execute(manager,plan)
            self.assertEqual(len((plan.get('draco') or {}).get('converted',[])),0)
            self.assertFalse(any(c.kwargs.get('phase')=='converting_meshes' for c in updates.call_args_list))
            self.assertNotIn('draco',preparation_status(manager)[item['release_key']]['packages'][0])
        self.assertEqual(source.read_bytes(),original)
        _,entries=listing(Path(plan['outputs'][0]['path']),self.work,lambda:False)
        self.assertTrue(any(e['name'].endswith('/Model.stl') for e in entries))
        self.assertFalse(any(e['name'].endswith('.drc') for e in entries))
