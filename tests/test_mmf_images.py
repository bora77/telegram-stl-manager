import io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from app.mmf_images import Gallery, image_url, fetch_images,normalize_product_image

class ImagesTests(unittest.TestCase):
    def test_mpo_primary_frame_is_saved_as_ordinary_png(self):
        image=Image.new('RGB',(12,20),'red');image.format='MPO'
        with patch('app.mmf_images.Image.open',return_value=image):data=normalize_product_image(b'mpo fixture')
        with Image.open(io.BytesIO(data)) as decoded:
            self.assertEqual(decoded.format,'PNG');self.assertEqual(decoded.size,(12,20));self.assertEqual(decoded.getpixel((0,0)),(255,0,0))

    def test_invalid_image_does_not_discard_other_gallery_images(self):
        root='https://assets.myminifactory.com/object-images/abc/images/'
        class Client:
            def open(self,path):return io.BytesIO(('<meta property="og:image" content="'+root+'bad.jpg"><img src="'+root+'good.png">').encode())
        content=io.BytesIO();Image.new('RGB',(10,20)).save(content,format='PNG');warnings=[]
        with tempfile.TemporaryDirectory() as d,patch('app.mmf_images.urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect=[io.BytesIO(b'invalid image'),io.BytesIO(content.getvalue())]
            outputs=fetch_images(Client(),[{'object_id':123}],d,warnings=warnings)
            self.assertEqual(len(outputs),1);self.assertEqual(outputs[0].read_bytes(),content.getvalue())
            self.assertEqual(len(warnings),1);self.assertIn('bad.jpg',warnings[0])

    def test_page_gallery_uses_owner_directory_and_deduplicates_thumbnails(self):
        root='https://assets.myminifactory.com/object-images/owner/images/'
        p=Gallery(123)
        p.feed('<meta property="og:image" content="'+root+'cover.jpg">'
               '<img src="'+root+'720X720-cover.jpg">'
               '<img data-src="'+root+'detail.jpg">'
               '<img src="'+root.replace('/owner/','/other/')+'recommendation.jpg">')
        self.assertEqual(p.images(),[root+'cover.jpg',root+'detail.jpg'])
    def test_only_owner_product_and_original_urls(self):
        image='https://assets.myminifactory.com/object-images/abc/images/720X720-cover.png'
        p=Gallery(123)
        p.feed('<script type="application/ld+json">'+json.dumps([{'@type':'Product','sku':'3DO999','image':[image.replace('abc','wrong')]},{'@type':'Product','sku':'3DO123','image':[image,'https://images2.myminifactory.com/plain/'+image]}])+'</script>')
        self.assertEqual(p.images(),[image.replace('720X720-','')])
        for u in ('http://assets.myminifactory.com/object-images/a/images/x.jpg','https://evil.com/x.jpg','https://assets.myminifactory.com/avatars/a.jpg'):
            self.assertIsNone(image_url(u))
    def test_spaces_unicode_and_already_encoded_image_names(self):
        prefix='https://assets.myminifactory.com/object-images/65c6131756a723.13104515/images/'
        self.assertEqual(image_url(prefix+'SPACE BUGS.png'),prefix+'SPACE%20BUGS.png')
        self.assertEqual(image_url(prefix+'SPACE%20BUGS.png'),prefix+'SPACE%20BUGS.png')
        self.assertEqual(image_url(prefix+'Bär.png'),prefix+'B%C3%A4r.png')

    def test_download_validates_image_and_deduplicates_objects(self):
        url='https://assets.myminifactory.com/object-images/abc/images/cover.png'
        class Client:
            calls=0
            def open(self,path):self.calls+=1;return io.BytesIO(('<meta property="og:image" content="'+url+'">').encode())
        b=io.BytesIO();Image.new('RGB',(10,20)).save(b,format='PNG');client=Client()
        with tempfile.TemporaryDirectory() as d,patch('app.mmf_images.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value=io.BytesIO(b.getvalue())
            paths=fetch_images(client,[{'object_id':123},{'object_id':123}],Path(d))
            self.assertEqual(len(paths),1);self.assertEqual(client.calls,1);self.assertEqual(paths[0].read_bytes(),b.getvalue())
if __name__=='__main__':unittest.main()
