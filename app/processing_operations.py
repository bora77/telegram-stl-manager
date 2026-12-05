"""Fixed CPU operations accepted by the optional worker; no arbitrary commands."""
import io
import json
import os
from pathlib import Path
import re
import zipfile
from app.processing_protocol import safe_path,relative,atomic
from app.file_delivery import digest

def archive_inputs(job,paths,work):
    directory=work/'archive-inputs';directory.mkdir(exist_ok=True)
    for spec,path in zip(job['inputs'],paths):
        name=spec.get('filename',path.name)
        if Path(name).name!=name or re.search(r'[\\/\x00-\x1f]',name):raise ValueError('Unsafe archive part name.')
        target=directory/name
        if target.exists():
            if digest(target)!=spec['sha256']:raise ValueError('Different archive inputs use the same filename.')
        else:os.link(path,target)
    return directory/job['inputs'][job['options']['head']].get('filename',paths[job['options']['head']].name)

def bundle(paths,base,output):
    entries=[]
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_STORED) as archive:
        for path in paths:
            name=path.relative_to(base).as_posix();relative(name)
            archive.write(path,name);entries.append({'path':name,'size':path.stat().st_size,'sha256':digest(path)})
    return entries

def manifest(job,paths):
    path=paths[job['options']['manifest']]
    if path.stat().st_size>128*1024**2:raise ValueError('Image manifest is too large.')
    data=json.loads(path.read_text())
    if not isinstance(data,dict):raise ValueError('Invalid image manifest.')
    return data

def image_source(record,paths):
    index=record.get('input')
    if type(index) is not int or not 0<=index<len(paths):raise ValueError('Unlisted image input.')
    path=paths[index]
    if path.stat().st_size>64*1024**2:raise ValueError('Image exceeds worker size limit.')
    return path

def execute(job,paths,work,root,progress,stopped):
    action=job['action'];options=job['options'];result=work/'result';result.mkdir(exist_ok=True)
    receipt={'identity':job['id'],'action':action}
    if action=='verify':
        import hashlib,stat
        files=[];done=0;total=sum(i['size'] for i in job['inputs'])
        for index,(item,path) in enumerate(zip(job['inputs'],paths)):
            if stopped():raise InterruptedError('Verification stopped.')
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
            with os.fdopen(fd,'rb') as stream:
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_size!=item['size'] or ('mtime_ns' in item and before.st_mtime_ns!=item['mtime_ns']):
                    raise ValueError(f"File changed before verification: {path.name} (size {before.st_size}, expected {item['size']}; timestamp {before.st_mtime_ns}, expected {item.get('mtime_ns')}).")
                checksum_state=hashlib.sha256()
                while block:=stream.read(4*1024**2):
                    if stopped():raise InterruptedError('Verification stopped.')
                    checksum_state.update(block);done+=len(block);progress('verifying','Verifying '+path.name,done,total)
                checksum=checksum_state.hexdigest()
                if item.get('sha256') and checksum!=item['sha256']:raise ValueError('File checksum differs from its receipt: '+path.name)
                row={'index':index,'size':before.st_size,'mtime_ns':before.st_mtime_ns,'sha256':checksum}
                if options.get('image_headers'):
                    from PIL import Image
                    row['image']={'width':None,'height':None,'format':None,'reason':''}
                    try:
                        stream.seek(0)
                        with os.fdopen(os.dup(stream.fileno()),'rb') as picture:
                            with Image.open(picture) as image:
                                width,height=image.size
                                if image.format not in ('JPEG','PNG','WEBP') or width*height>40_000_000:raise ValueError('Unsupported image or more than 40 megapixels.')
                                if image.getexif().get(274) in (5,6,7,8):width,height=height,width
                                row['image'].update(width=width,height=height,format=image.format)
                        stream.seek(0)
                        with os.fdopen(os.dup(stream.fileno()),'rb') as picture:
                            with Image.open(picture) as image:image.verify()
                    except (OSError,ValueError,Image.DecompressionBombError) as error:row['image']['reason']='Image cannot be opened: '+str(error)[:120]
                after=path.stat()
                if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns):raise ValueError('File changed during verification.')
                files.append(row)
        output=result/'verification.json';atomic(output,{'files':files});return [output],receipt
    if action=='extract':
        from app.release_images import extract_images
        warnings=[];changes=[];provenance={};head=archive_inputs(job,paths,work)
        def tick(stage,count,total,done,expected):progress('extracting','Extracting release images',done,expected,details={'stage':stage,'count':count,'count_total':total})
        images=extract_images(head,work/'images',tick,stopped,warnings=warnings,name_changes=changes,provenance=provenance)
        output=result/'images.zip';receipt['files']=bundle(images,work/'images/output',output)
        receipt.update(warnings=warnings,name_changes=changes,provenance={p.relative_to(work/'images/output').as_posix():provenance.get(str(p),'') for p in images})
        return [output],receipt
    if action=='convert':
        from app.storage_conversion import prepare
        head=archive_inputs(job,paths,work)
        config={'release_compression_level':options['compression_level'],'release_compression_threads':options['compression_threads'],'release_volume_mib':options['volume_bytes']//1024**2}
        def tick(**kw):progress(kw.get('phase','converting_meshes'),kw.get('message','Converting mesh files'),kw.get('bytes'),kw.get('total'))
        outputs,report=prepare(head,work/'converted',job['id'],options['mode'],config,tick,stopped)
        receipt.update(conversion=report,unchanged=not bool(report['converted']))
        if not report['converted']:
            output=result/'unchanged.json';atomic(output,{'unchanged':True});return [output],receipt
        return outputs,receipt
    data=manifest(job,paths)
    if action=='analyze':
        from app.collage_auto import features,choose,FEATURE_VERSION
        records=data.get('records');seed=data.get('seed',0)
        if not isinstance(records,list) or not 1<=len(records)<=5000 or type(seed) is not int:raise ValueError('Invalid analysis request.')
        candidates=[];updated={};errors=[]
        from app.image_parallel import ordered_map,measure_image
        pending=[];pending_indices=[];measured={}
        for index,record in enumerate(records):
            if not isinstance(record.get('feature'),dict) or record['feature'].get('version')!=FEATURE_VERSION:
                try:pending.append((str(image_source(record,paths)),None));pending_indices.append(index)
                except (OSError,ValueError) as error:measured[index]={'error':str(error)}
        reports=ordered_map(measure_image,pending,stopped,
            lambda done,total:progress('collage_analysis','Analyzing images',done,total),processes=True)
        measured.update(zip(pending_indices,reports))
        for index,record in enumerate(records):
            if stopped():raise ValueError('Image analysis stopped.')
            try:
                feature=record.get('feature')
                if not isinstance(feature,dict) or feature.get('version')!=FEATURE_VERSION:
                    report=measured[index]
                    if report.get('error'):raise ValueError(report['error'])
                    feature=report['feature'];updated[record['id']]=feature
                if (type(feature.get('width')) is not int or type(feature.get('height')) is not int or feature['width']<=0 or feature['height']<=0 or feature['width']*feature['height']>40_000_000
                    or not isinstance(feature.get('pixels'),str) or len(feature['pixels'])!=16384
                    or type(feature.get('dhash')) is not int or not 0<=feature['dhash']<2**64
                    or not re.fullmatch('[a-f0-9]{64}',feature.get('sha256',''))):raise ValueError('Invalid cached image measurements.')
                candidates.append({**record,**feature})
            except (OSError,ValueError) as error:errors.append(str(record.get('name','image'))+': '+str(error))
        if not candidates:raise ValueError('No readable images remain.')
        progress('collage_analysis','Grouping models and removing duplicate images',len(records),len(records))
        output=result/'analysis.json';atomic(output,{'result':choose(candidates,seed,stopped),'features':updated,'warnings':errors})
        return [output],receipt
    if action=='render':
        from PIL import Image,ImageOps
        from app.collage_layout import render,FORMATS,LAYOUTS,COLORS
        records=data.get('records',[]);settings=data.get('settings',{})
        if not isinstance(records,list) or not 1<=len(records)<=9:raise ValueError('Choose one to nine collage images.')
        if settings.get('shape') not in FORMATS or settings.get('layout') not in LAYOUTS or settings.get('theme') not in COLORS:raise ValueError('Invalid collage layout.')
        if not isinstance(settings.get('title'),str) or len(settings['title'])>120:raise ValueError('Invalid collage title.')
        labels=settings.get('labels',{})
        if not isinstance(labels,dict) or len(labels)>9 or any(not isinstance(v,str) or len(v)>80 for v in labels.values()):raise ValueError('Invalid collage labels.')
        sources=[]
        for record in records:
            path=image_source(record,paths)
            with Image.open(path) as image:
                width,height=image.size
                if width*height>40_000_000:raise ValueError('Image exceeds 40 megapixels.')
                if image.getexif().get(274) in (5,6,7,8):width,height=height,width
            sources.append({'id':record['id'],'name':record['name'],'width':width,'height':height,'open':lambda path=path:path.open('rb')})
        progress('rendering','Rendering collage',0,len(records));output=result/'collage.jpg'
        receipt['report']=render(sources,settings,output,preview=data.get('preview') is True,stopped=stopped)
        return [output],receipt
    if action=='thumbnail':
        from PIL import Image,ImageOps
        from app.image_parallel import slots
        record=data.get('record',{});path=image_source(record,paths);output=result/'thumbnail.jpg'
        with slots(1,stopped),Image.open(path) as original:
            if original.width*original.height>40_000_000:raise ValueError('Image exceeds 40 megapixels.')
            image=ImageOps.exif_transpose(original);image.thumbnail((1600,1600) if data.get('large') else (360,300),Image.Resampling.LANCZOS)
            rgba=image.convert('RGBA');canvas=Image.new('RGB',image.size,'#eeeaf2');canvas.paste(rgba,(0,0),rgba);canvas.save(output,'JPEG',quality=88)
            canvas.close();rgba.close();image.close()
        return [output],receipt
    raise ValueError('Unsupported processing operation.')
