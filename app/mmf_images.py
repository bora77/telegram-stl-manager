"""Fallback to the owning MMF product's gallery when archives have no images."""
import hashlib
import io
import json
from pathlib import Path
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from PIL import Image,ImageOps
from app.mmf_client import MMFError


def image_url(url):
    if not isinstance(url,str):return None
    if '/plain/https://' in url:url='https://'+url.split('/plain/https://',1)[1]
    u=urllib.parse.urlsplit(url);host=u.hostname or ''
    if u.scheme!='https' or u.username or u.password or u.port not in (None,443):return None
    if not (host=='assets.myminifactory.com' or re.fullmatch(r'dl\d+\.myminifactory\.com',host)):return None
    if not re.fullmatch(r'/(?:object-assets|object-images)/[^/]+/images/[^/]+',u.path):return None
    path=urllib.parse.quote(re.sub(r'/\d+[xX]\d+-','/',u.path),safe="/%:@!$&'()*+,;=-._~")
    return urllib.parse.urlunsplit(('https',host,path,'',''))


class Gallery(HTMLParser):
    def __init__(self,object_id):
        super().__init__();self.object_id=object_id;self.urls=[];self.cover=None;self.script=False;self.buffer='';self.page_images=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='meta' and a.get('property')=='og:image':self.cover=image_url(a.get('content'))
        if tag=='img':
            for key in ('src','data-src'):
                url=image_url(a.get(key))
                if url:self.page_images.append(url)
        if tag=='script':self.script=a.get('type')=='application/ld+json';self.buffer=''
    def handle_data(self,data):
        if self.script:self.buffer+=data
    def handle_endtag(self,tag):
        if tag!='script' or not self.script:return
        self.script=False
        try:value=json.loads(self.buffer)
        except ValueError:return
        def visit(value):
            if isinstance(value,list):
                for v in value:visit(v)
            elif isinstance(value,dict):
                if value.get('@type')=='Product' and str(value.get('sku'))=='3DO'+str(self.object_id):
                    images=value.get('image',[]);images=[images] if isinstance(images,str) else images
                    self.urls.extend(u for v in images if (u:=image_url(v)))
                if '@graph' in value:visit(value['@graph'])
        visit(value)
    def images(self):
        owners=self.urls or ([self.cover] if self.cover else [])
        # Only accept images in the owning product's asset directory, excluding recommendations.
        roots={urllib.parse.urlsplit(u).path.rsplit('/',1)[0] for u in owners}
        return list(dict.fromkeys(owners+[u for u in self.page_images if urllib.parse.urlsplit(u).path.rsplit('/',1)[0] in roots]))


class ImageRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        normalized=image_url(newurl)
        if not normalized:raise MMFError('Unexpected MMF image redirect.')
        return super().redirect_request(req,fp,code,msg,headers,normalized)


def normalize_product_image(data):
    """Use the primary photograph in an MPO container without JPEG re-encoding."""
    with Image.open(io.BytesIO(data)) as image:
        if image.width*image.height>40_000_000:raise MMFError('Image exceeds the 40-megapixel limit.')
        if image.format=='MPO':
            image.seek(0)
            output=io.BytesIO();ImageOps.exif_transpose(image).convert('RGB').save(output,format='PNG');data=output.getvalue()
            if len(data)>25_000_000:raise MMFError('Converted primary image exceeds the 25 MB limit.')
    return data


def fetch_images(client,items,work,stopped=lambda:False,progress=lambda *args:None,*,provenance=None,warnings=None):
    work=Path(work);work.mkdir(parents=True,exist_ok=True);outputs=[];seen=set()
    warnings=warnings if warnings is not None else [];failures=[]
    for oid in sorted({i['object_id'] for i in items}):
        if stopped():raise MMFError('Image collection stopped; retry to continue.')
        progress('fetching_images',0)
        with client.open('/object/3d-print-'+str(oid)) as response:
            body=response.read(4_000_001)
            if len(body)>4_000_000:raise MMFError('MMF product page exceeds image lookup limit.')
        gallery=Gallery(oid);gallery.feed(body.decode('utf-8','replace'))
        for url in gallery.images():
            if url in seen:continue
            seen.add(url)
            if stopped():raise MMFError('Image collection stopped; retry to continue.')
            try:
                request=urllib.request.Request(url,headers={'User-Agent':'Telegram-STL-Manager/1.0'})
                with urllib.request.build_opener(ImageRedirects()).open(request,timeout=30) as response:
                    data=response.read(25_000_001)
                if len(data)>25_000_000:raise MMFError('MMF image exceeds 25 MB limit.')
                data=normalize_product_image(data)
                from app.processing_verification import inspect_image_data,remember
                checked=inspect_image_data(data,work)
                if checked.get('reason'):raise MMFError('MMF returned an invalid product image: '+checked['reason'])
                extension={'JPEG':'.jpg','PNG':'.png','WEBP':'.webp'}[checked['format']]
                target=work/(str(oid)+'-'+hashlib.sha256(url.encode()).hexdigest()[:16]+extension)
                tmp=target.with_suffix('.tmp');tmp.write_bytes(data);tmp.replace(target);outputs.append(target)
                if checked.get('sha256'):remember(target,checked['sha256'])
                if provenance is not None:provenance[str(target)]={'object_id':oid,'original_name':urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit('/',1)[-1])}
                progress('fetching_images',len(outputs))
            except (OSError,ValueError,MMFError,Image.DecompressionBombError) as error:
                if stopped():raise MMFError('Image collection stopped; retry to continue.') from error
                message='Skipped MMF image '+str(oid)+'/'+urllib.parse.unquote(url.rsplit('/',1)[-1])+': '+str(error)
                warnings.append(message);failures.append(message)
    if not outputs and failures:raise MMFError('No usable MMF product images could be retrieved. '+'; '.join(failures))
    return outputs
