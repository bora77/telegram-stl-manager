"""Optional mesh conversion on staged release copies, never original downloads."""
import json
import os
from pathlib import Path
import shutil
import signal
import struct
import subprocess
import tempfile
import time
import zipfile
from app.file_delivery import digest

MODES=('off','geometry','q24','q20','decode')
RESERVE=64*1024*1024

class ConversionStopped(ValueError):pass

def tools(root):
    directory=Path(root)/'.tools/draco'
    try:receipt=json.loads((directory/'build.json').read_text())
    except (OSError,ValueError) as error:raise ValueError('Draco tools are not installed. Update the application package or run tools/build-draco.py.') from error
    result={}
    for name in ('draco_encoder','draco_decoder'):
        path=directory/name
        if not path.is_file() or not os.access(path,os.X_OK) or digest(path)!=receipt.get('files',{}).get(name):
            raise ValueError('Draco tool is missing or its checksum differs: '+name)
        result[name]=path
    return result,receipt

def policy(mode,root):
    if mode not in MODES:raise ValueError('Choose a supported Draco conversion mode.')
    if mode=='off':return {'mode':'off'}
    _,receipt=tools(root)
    from app.mesh_supports import VERSION
    return {'mode':mode,'input_formats_version':2,'support_detection_version':VERSION,'unsupported_position_bits':15,
            'codec':receipt['source_commit'],'binaries':receipt['files'],
            'position_bits':{'geometry':0,'q24':24,'q20':20}.get(mode),
            'compression_level':0 if mode=='geometry' else 8 if mode!='decode' else None}

def has_stl_attributes(path,stopped):
    """Retain binary STLs with attribute bytes that could carry colour data."""
    with path.open('rb') as f:
        header=f.read(84)
        if len(header)!=84 or path.stat().st_size!=84+50*struct.unpack('<I',header[80:])[0]:return False
        while chunk:=f.read(50*16384):
            if stopped():raise ConversionStopped('Mesh conversion stopped; original downloads retained.')
            if any(row[0] for row in struct.iter_unpack('<48xH',chunk)):return True
    return False

def run(args,work,stopped,tick):
    with (work/'codec.log').open('w+b') as log:
        child=subprocess.Popen([str(a) for a in args],stdout=log,stderr=log,start_new_session=True)
        started=time.monotonic()
        try:
            while child.poll() is None:
                if stopped():raise ConversionStopped('Mesh conversion stopped; original downloads retained.')
                if time.monotonic()-started>1800:raise ValueError('Mesh conversion exceeded 30 minutes.')
                if shutil.disk_usage(work).free<RESERVE:raise ValueError('Local staging drive is nearly full during mesh conversion.')
                tick(time.monotonic()-started);time.sleep(.2)
            if stopped():raise ConversionStopped('Mesh conversion stopped; original downloads retained.')
            if child.returncode:
                log.seek(0,2);log.seek(max(0,log.tell()-1600));raise ValueError('Draco conversion failed: '+log.read().decode('utf-8','replace').strip())
        finally:
            if child.poll() is None:
                os.killpg(child.pid,signal.SIGTERM)
                try:child.wait(timeout=3)
                except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()

def convert_members(members,entries,mode,root,stopped=lambda:False,progress=lambda *a:None):
    """Return receipts; retain inputs on conversion failure or name collision."""
    spec=policy(mode,root)
    result={'policy':spec,'converted':[],'skipped':[],'input_bytes':0,'output_bytes':0,'already_target':0}
    if mode=='off':return result
    executables,_=tools(root)
    extensions={'.drc'} if mode=='decode' else {'.stl','.obj','.3mf'}
    result['already_target']=sum(Path(n).suffix.lower()==('.stl' if mode=='decode' else '.drc') for n in entries)
    names=sorted(n for n in entries if Path(n).suffix.lower() in extensions)
    occupied={n.casefold() for n in entries}
    for index,name in enumerate(names):
        if stopped():raise ConversionStopped('Mesh conversion stopped; original downloads retained.')
        path=members/name;target_name=str(Path(name).with_suffix('.stl' if mode=='decode' else '.drc'))
        from app.mesh_supports import named_support,detect_raft
        quantized=mode in ('q24','q20')
        support=named_support(name) if quantized else {'state':'not_checked','method':'override','reason':'Global geometry preservation.' if mode=='geometry' else 'DRC decoding does not requantize.'}
        started=time.monotonic();progress(name,index,len(names),0)
        def skipped(reason):result['skipped'].append({'name':name,'reason':reason})
        if target_name.casefold() in occupied:skipped('Output name already exists; original retained.');continue
        if path.is_symlink() or not path.is_file():raise ValueError('Mesh input is not a regular staged file.')
        if path.suffix.lower()=='.stl' and has_stl_attributes(path,stopped):skipped('STL attribute/colour data present; original retained.');continue
        before=path.stat().st_size
        if shutil.disk_usage(members).free<before+RESERVE:raise ValueError('Not enough local staging space for mesh conversion.')
        with tempfile.TemporaryDirectory(prefix='.draco-',dir=members.parent) as tmp:
            tmp=Path(tmp);output=tmp/('output.stl' if mode=='decode' else 'output.drc')
            try:
                source=path
                if mode!='decode' and path.suffix.lower()=='.stl':
                    from app.stl_cleaner import binary_count,ascii_binary
                    count=binary_count(path)
                    if count is None:
                        with path.open('rb') as f:header=f.read(80)
                        if not header.lstrip().lower().startswith(b'solid'):raise ValueError('Invalid STL header or truncated binary file.')
                        source=tmp/'input.stl';count=ascii_binary(path,source,stopped)
                    if not count:raise ValueError('Empty STL mesh.')
                elif mode!='decode' and path.suffix.lower()=='.obj':
                    from app.mesh_inputs import validate_obj
                    validate_obj(path,members,entries,mode=='geometry',stopped)
                elif mode!='decode' and path.suffix.lower()=='.3mf':
                    from app.mesh_inputs import simple_3mf_to_stl
                    source=tmp/'input.stl'
                    simple_3mf_to_stl(path,source,mode=='geometry',stopped)
                else:
                    with path.open('rb') as f:
                        if f.read(5)!=b'DRACO':raise ValueError('Invalid DRC header.')
                if quantized and support is None:support=detect_raft(source,stopped)
                if stopped():raise ConversionStopped('Mesh conversion stopped; original downloads retained.')
                bits=15 if quantized and support['state']=='unsupported' else spec['position_bits']
                args=[executables['draco_decoder' if mode=='decode' else 'draco_encoder'],'-i',source,'-o',output]
                if mode!='decode':
                    args+=['-cl',spec['compression_level'],'-qp',bits]
                    args+=['-qn','0','-qt','0','-qg','0','--metadata'] if path.suffix.lower()=='.obj' else ['--skip','NORMAL']
                run(args,tmp,stopped,lambda seconds:progress(name,index,len(names),seconds))
                if not output.is_file() or not output.stat().st_size:raise ValueError('Codec returned an empty output.')
                with output.open('rb') as f:header=f.read(84)
                if mode=='decode':
                    if len(header)!=84 or output.stat().st_size!=84+50*struct.unpack('<I',header[80:])[0]:raise ValueError('Decoded STL is incomplete.')
                elif header[:5]!=b'DRACO':raise ValueError('Encoded DRC header is invalid.')
            except ConversionStopped:raise
            except (OSError,ValueError,KeyError,RuntimeError,SyntaxError,struct.error,zipfile.BadZipFile) as error:
                if stopped():raise ConversionStopped('Mesh conversion stopped; original downloads retained.') from error
                skipped(str(error));continue
            after=output.stat().st_size
            if mode!='decode' and after>=before:skipped('DRC is not smaller than this source mesh; original retained.');continue
            record={'source':name,'output':target_name,'before_bytes':before,'after_bytes':after,
                    'source_sha256':digest(path),'output_sha256':digest(output),'seconds':time.monotonic()-started,'source_format':path.suffix.lower()[1:],
                    'position_bits':bits,'support':support}
            output.replace(members/target_name);path.unlink()
            entries.pop(name);entries[target_name]=after;occupied.add(target_name.casefold())
            result['converted'].append(record);result['input_bytes']+=before;result['output_bytes']+=after
        progress(name,index+1,len(names),time.monotonic()-started)
    return result
