"""Bounded signed processing messages on explicitly shared storage."""
import hashlib
import hmac
import json
import os
from pathlib import Path,PurePosixPath
import re
import tempfile

PROTOCOL=2
SPACE='.telegram-stl-processing'
MAX_MESSAGE=8*1024*1024
OPTIONS={'compression_level','compression_threads','volume_bytes','metadata_privacy','stl_cleaner','release_name'}
ACTIONS={'package','extract','convert','analyze','render','thumbnail','verify'}

def journal_write(directory,payload,key,sequence):
    """Immutable snapshots avoid replacing files held by another SMB client."""
    signed_write(Path(directory)/(f'{sequence:020d}.json'),{**payload,'sequence':sequence},key)

def journal_read(directory,key):
    directory=Path(directory)
    for path in sorted(directory.glob('*.json'),reverse=True):
        if not re.fullmatch(r'\d{20}\.json',path.name):continue
        try:
            value=signed_read(path,key)
            if type(value.get('sequence')) is not int or path.stem!=f'{value["sequence"]:020d}':continue
            return value
        except FileNotFoundError:continue
    return None

def identifier(value):
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{32}',value):raise ValueError('Invalid processing identifier.')
    return value

def relative(value):
    if not isinstance(value,str) or not value or len(value)>4096 or re.search(r'[\\\x00-\x1f]',value):raise ValueError('Invalid processing path.')
    path=PurePosixPath(value)
    if path.is_absolute() or any(p in ('','..','.') for p in value.split('/')):raise ValueError('Processing path must stay inside shared storage.')
    return path

def safe_path(root,value,*,exists=True):
    root=Path(root).resolve(strict=True);path=root.joinpath(*relative(value).parts)
    if any(p.is_symlink() for p in (path,*path.parents)):raise ValueError('Processing paths cannot contain symbolic links.')
    resolved=path.resolve(strict=exists)
    if not resolved.is_relative_to(root):raise ValueError('Processing path escaped its configured storage.')
    return path

def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()

def atomic(path,value):
    path=Path(path)
    if any(p.is_symlink() for p in (path,*path.parents)):raise ValueError('Processing files cannot use symbolic links.')
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.'+path.name+'-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(canonical(value));stream.flush();os.fsync(stream.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def signed_write(path,payload,key):
    atomic(path,{'payload':payload,'signature':hmac.new(bytes.fromhex(key),canonical(payload),hashlib.sha256).hexdigest()})

def signed_read(path,key):
    path=Path(path)
    if any(p.is_symlink() for p in (path,*path.parents)) or path.stat().st_size>MAX_MESSAGE:raise ValueError('Invalid processing message file.')
    with path.open('rb') as stream:raw=stream.read(MAX_MESSAGE+1)
    if len(raw)>MAX_MESSAGE:raise ValueError('Processing message is too large.')
    value=json.loads(raw);payload=value.get('payload');signature=value.get('signature','')
    if not isinstance(payload,dict) or not isinstance(signature,str) or not hmac.compare_digest(signature,hmac.new(bytes.fromhex(key),canonical(payload),hashlib.sha256).hexdigest()):
        raise ValueError('Processing message authentication failed.')
    return payload

def validate_request(job):
    if job.get('protocol')!=PROTOCOL or job.get('action') not in ACTIONS:raise ValueError('Unsupported processing operation.')
    for field in ('id','instance','worker','controller'):identifier(job.get(field))
    inputs=job.get('inputs');sources=job.get('sources');images=job.get('images',[]);options=job.get('options',{})
    if not isinstance(inputs,list) or not 1<=len(inputs)<=10000 or not isinstance(sources,list) or not 1<=len(sources)<=10000:raise ValueError('Invalid processing inputs.')
    known=set()
    for item in inputs:
        path=str(relative(item['path']))
        temporary_prefix=f'{SPACE}/{job["controller"]}/{job["worker"]}/inputs/{job["id"]}/'
        owned_output=f'{SPACE}/{job["controller"]}/{job["worker"]}/outputs/'
        owned_inputs=f'{SPACE}/{job["controller"]}/{job["worker"]}/inputs/'
        if (path.split('/')[0]==SPACE and not path.startswith(temporary_prefix) and not (job['action']=='verify' and path.startswith((owned_output,owned_inputs)))) or path.casefold() in known:raise ValueError('Invalid or duplicate processing input.')
        known.add(path.casefold())
        unknown=job['action']=='verify' and item.get('sha256') is None and type(item.get('mtime_ns')) is int and item['mtime_ns']>=0
        if type(item.get('size')) is not int or not 0<=item['size']<=500*1024**3 or not (unknown or re.fullmatch('[a-f0-9]{64}',item.get('sha256') or '')):raise ValueError('Processing input requires an exact size and hash or a verification snapshot.')
    for source in sources:
        if str(relative(source['path'])).casefold() not in known:raise ValueError('Unlisted processing source.')
        if source.get('folder'):relative(source['folder'])
        if source.get('include_prefixes') is not None:
            if not isinstance(source['include_prefixes'],list):raise ValueError('Invalid source selection.')
            for prefix in source['include_prefixes']:relative(prefix)
    if not isinstance(images,list) or any(str(relative(p)).casefold() not in known for p in images):raise ValueError('Unlisted release image.')
    if not isinstance(options,dict):raise ValueError('Invalid processing options.')
    action=job['action']
    if action=='verify':
        if set(options)-{'image_headers'} or type(options.get('image_headers',False)) is not bool:raise ValueError('Invalid verification request.')
        return job
    if action=='extract':
        if set(options)-{'head'} or type(options.get('head')) is not int or not 0<=options['head']<len(inputs):raise ValueError('Invalid extraction selection.')
        return job
    if action=='convert':
        if set(options)-{'head','mode','compression_level','compression_threads','volume_bytes'} or options.get('mode') not in ('geometry','q24','q20','decode') or type(options.get('head')) is not int or not 0<=options['head']<len(inputs):raise ValueError('Invalid mesh conversion options.')
    elif action in ('analyze','render','thumbnail'):
        if set(options)-{'manifest'} or type(options.get('manifest')) is not int or not 0<=options['manifest']<len(inputs):raise ValueError('Invalid image-processing manifest.')
        if inputs[options['manifest']]['size']>128*1024**2:raise ValueError('Image manifest is too large.')
        return job
    elif set(options)-(OPTIONS|{'cotton_level','cotton_sha256'}):raise ValueError('Unsupported processing options.')
    if type(options.get('compression_level')) is not int or options['compression_level'] not in (0,1,3,5,7,9):raise ValueError('Invalid compression level.')
    if type(options.get('compression_threads')) is not int or not 0<=options['compression_threads']<=256:raise ValueError('Invalid CPU limit.')
    if type(options.get('volume_bytes')) is not int or not 1<=options['volume_bytes']<=65536*1024**2:raise ValueError('Invalid volume size.')
    if action=='convert':return job
    if type(options.get('metadata_privacy')) is not bool or options.get('stl_cleaner') not in ('off','delicates','cotton'):raise ValueError('Unsupported processing policy.')
    if options['stl_cleaner']=='cotton' and (type(options.get('cotton_level')) is not int or options['cotton_level'] not in range(6) or not re.fullmatch('[a-f0-9]{64}',options.get('cotton_sha256',''))):raise ValueError('Cotton requires an approved local worker executable.')
    name=options.get('release_name')
    if not isinstance(name,str) or not name.strip() or len(name.encode())>220 or re.search(r'[\\/<>:"|?*\x00-\x1f]',name):raise ValueError('Invalid release filename.')
    return job
