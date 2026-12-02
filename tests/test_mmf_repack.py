import os
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from app.mmf_repack import repack, archive_name, VOLUME_BYTES
from app.release_images import listing, command, ExtractionError

class RepackTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
    def source(self):
        source=self.root/'Artist Original Release.zip'
        with zipfile.ZipFile(source,'w') as archive:
            archive.writestr('Supported/Original Model.stl',os.urandom(12000))
            archive.writestr('Unsupported/Original Model.stl',os.urandom(9000))
        return source
    def test_release_archive_omits_member_timestamps(self):
        source=self.source();before=source.read_bytes()
        outputs=repack(source,self.root/'timestamps','timestamps')
        details=command(['l','-slt','--',str(outputs[0])],self.root,lambda:False)
        members=details.split('----------',1)[1]
        for line in members.splitlines():
            if line.startswith(('Created =','Modified =','Accessed =')):
                self.assertEqual(line.split('=',1)[1].strip(),'')
        self.assertEqual(source.read_bytes(),before)

    def test_names_small_archive_and_receipt(self):
        source=self.source();outputs=repack(source,self.root/'work','version')
        self.assertEqual([p.name for p in outputs],['Artist Original Release.7z'])
        _,entries=listing(outputs[0],self.root,lambda:False)
        self.assertEqual({e['name'] for e in entries},{'Supported/Original Model.stl','Unsupported/Original Model.stl'})
        with patch('app.mmf_repack.command',side_effect=AssertionError('should reuse verified outputs')):
            self.assertEqual(repack(source,self.root/'work','version'),outputs)
        self.assertTrue(source.exists());self.assertEqual(VOLUME_BYTES,4000*1024*1024)
    def test_compression_change_rebuilds_cached_archive(self):
        source=self.source();work=self.root/'work'
        repack(source,work,'version')
        with patch('app.mmf_repack.command',wraps=command) as commands:
            outputs=repack(source,work,'version',compression_level=0,volume_bytes=4096)
        additions=[call.args[0] for call in commands.call_args_list if call.args[0][0]=='a']
        self.assertEqual(len(additions),1)
        self.assertIn('-mx=0',additions[0]);self.assertIn('-v4096b',additions[0])
        self.assertTrue(all(p.stat().st_size<=4096 for p in outputs))
        self.assertEqual(json.loads((work/'repack.json').read_text())['compression_level'],0)
        with patch('app.mmf_repack.command',side_effect=AssertionError('cached output must be reused')):
            self.assertEqual(repack(source,work,'version',compression_level=0,volume_bytes=4096),outputs)

    def test_split_volumes_and_integrity(self):
        outputs=repack(self.source(),self.root/'work','version',volume_bytes=4096)
        self.assertGreater(len(outputs),1)
        self.assertTrue(all(p.stat().st_size<=4096 for p in outputs))
        self.assertEqual(outputs[0].name,'Artist Original Release.7z.001')
        command(['t','-p-','--',str(outputs[0])],self.root,lambda:False)
    def test_split_source_is_repacked_as_one_archive(self):
        source=self.source();split=repack(source,self.root/'split','v',volume_bytes=4096)
        outputs=repack(split[0],self.root/'merged','v2')
        self.assertEqual(outputs[0].name,'Artist Original Release.7z')
        _,entries=listing(outputs[0],self.root,lambda:False);self.assertEqual(len(entries),2)
    def test_corrupt_source_and_stop_keep_original(self):
        source=self.root/'bad.zip';source.write_bytes(b'not an archive')
        with self.assertRaises(ExtractionError):repack(source,self.root/'bad-work','v')
        self.assertTrue(source.exists())
        source=self.source()
        with self.assertRaises(ExtractionError):repack(source,self.root/'stop-work','v',stopped=lambda:True)
        self.assertTrue(source.exists())
    def test_unsafe_member_is_confined(self):
        source=self.root/'unsafe.zip'
        with zipfile.ZipFile(source,'w') as z:z.writestr('../../escape.stl',b'solid')
        outputs=repack(source,self.root/'safe','v')
        _,entries=listing(outputs[0],self.root,lambda:False)
        self.assertTrue(entries[0]['name'].startswith('__renamed_'))
        self.assertFalse((self.root/'escape.stl').exists())
    def test_metadata_removed_and_real_content_kept(self):
        from app.mmf_repack import POLICY_VERSION
        source=self.root/'metadata.zip'
        keep=['Models/part.stl','Images/preview.jpg','Instructions.pdf','LICENSE.txt','README.md','.artist-settings','Models/.keep']
        garbage=['__MACOSX/Models/._part.stl','.DS_Store','Models/._part.stl','Models/.ds_store','Thumbs.db','Folder/Desktop.ini','.Spotlight-V100/index']
        with zipfile.ZipFile(source,'w') as archive:
            from tests.test_mmf_pdf import pdf, BODY
            document=self.root/'fixture.pdf';pdf(document,BODY)
            from PIL import Image
            picture=self.root/'fixture.jpg';Image.new('RGB',(16,16),'blue').save(picture)
            for name in keep+garbage:archive.writestr(name,document.read_bytes() if name.endswith('.pdf') else picture.read_bytes() if name.endswith('.jpg') else b'preserved contents')
        original=source.read_bytes()
        work=self.root/'cleaned';output=repack(source,work,'cleanup')[0]
        _,entries=listing(output,self.root,lambda:False)
        self.assertEqual({e['name'] for e in entries},set(keep))
        self.assertEqual(source.read_bytes(),original)
        receipt=json.loads((work/'repack.json').read_text())
        self.assertEqual({r['name'] for r in receipt['removed_metadata']},set(garbage)-{'__MACOSX/Models/._part.stl','Models/._part.stl'})
        # An archive receipt made before cleanup was introduced must not be reused.
        receipt['policy_version']=POLICY_VERSION-1;(work/'repack.json').write_text(json.dumps(receipt))
        with patch('app.mmf_repack.command',side_effect=ExtractionError('rebuild required')):
            with self.assertRaisesRegex(ExtractionError,'rebuild required'):repack(source,work,'cleanup')

    def test_metadata_only_source_retained_without_empty_package(self):
        source=self.root/'empty.zip'
        with zipfile.ZipFile(source,'w') as archive:archive.writestr('.DS_Store',b'metadata')
        with self.assertRaisesRegex(ExtractionError,'No release files remain'):repack(source,self.root/'empty-work','empty')
        self.assertTrue(source.is_file())

    def test_archive_names(self):
        self.assertEqual(archive_name('Original.part01.rar'),'Original.7z')
        self.assertEqual(archive_name('Original.7z.001'),'Original.7z')
        self.assertEqual(archive_name('Original.tar.gz'),'Original.7z')

if __name__=='__main__':unittest.main()
