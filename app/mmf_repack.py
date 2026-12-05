"""Verified local MMF repackaging, preserving member names and bounding volumes."""
import json
from pathlib import Path
import re
import shutil
import tempfile
from app.file_delivery import digest
from app.release_images import command, listing, safe_component, member_path, split_input_aliases, extract_mapped_member, ExtractionError, RESERVE, is_archive

VOLUME_BYTES=4000*1024*1024  # 7-Zip's 4000M (MiB) volume size.
COMPRESSION_LEVEL=7
POLICY_VERSION=12


def is_metadata_file(name):
    """Known OS-generated metadata only; never discard arbitrary hidden files."""
    parts=name.replace('\\','/').split('/')
    directories={'__macosx','.spotlight-v100','.trashes','.fseventsd','.temporaryitems','$recycle.bin'}
    filenames={'.ds_store','thumbs.db','ehthumbs.db','desktop.ini'}
    return (any(part.casefold() in directories for part in parts)
            or parts[-1].casefold() in filenames or parts[-1].startswith('._'))


def archive_name(filename):
    stem=re.sub(r'(?i)(\.part\d+\.rar|\.(?:7z|zip|rar)\.\d{3,}|\.tar\.(?:gz|bz2|xz)|\.(?:7z|zip|zipx|rar|tar|gz|bz2|xz|tgz|tbz2|txz))$','',filename)
    return safe_component(stem)+'.7z'


def repack(source,work,identity,progress=lambda *args:None,stopped=lambda:False,*,volume_bytes=VOLUME_BYTES,compression_level=COMPRESSION_LEVEL,sources=None,release_name=None,stl_cleaner="off",cotton_level=0,cotton_directory="",cleaner_progress=None,release_images=None,compression_threads=0,metadata_privacy=True,metadata_progress=None,pdf_progress=None,draco_mode='off',draco_progress=None,storage_only=False,capacity_path=None):
    if type(compression_level) is not int or compression_level not in (0,1,3,5,7,9):raise ValueError('Invalid compression level.')
    if type(compression_threads) is not int or not 0<=compression_threads<=256:raise ValueError('Invalid compression thread count.')
    threading_option='-mmt='+('on' if compression_threads==0 else str(compression_threads))
    if type(metadata_privacy) is not bool:raise ValueError('Choose whether timestamp privacy is enabled.')
    if type(volume_bytes) is not int or volume_bytes<=0:raise ValueError('Invalid volume size.')
    if stl_cleaner not in ('off','delicates','cotton'):raise ValueError('Unknown STL cleaner.')
    cleaner_policy={'mode':stl_cleaner,'cotton_level':cotton_level if stl_cleaner=='cotton' else None}
    from app.draco_conversion import policy,convert_members
    draco_policy=policy(draco_mode,Path(__file__).resolve().parent.parent)
    executable=None
    if stl_cleaner=='cotton':
        from app.stl_cleaner import cotton_executable
        executable=cotton_executable(Path(__file__).resolve().parent.parent,cotton_level,cotton_directory)
        cleaner_policy['executable_sha256']=digest(executable)
    source=Path(source).resolve(strict=True);work=Path(work).resolve();work.mkdir(parents=True,exist_ok=True)
    def free_space():return min(shutil.disk_usage(work).free,shutil.disk_usage(capacity_path).free) if capacity_path else shutil.disk_usage(work).free
    receipt=work/'repack.json';name=safe_component(release_name)+'.7z' if release_name else archive_name(source.name)
    sources=sources or [{'path':source,'folder':''}]
    image_receipts=[]
    for path in release_images or []:
        path=Path(path)
        if path.is_symlink() or not path.is_file():raise ExtractionError('Release image is missing or a symbolic link.')
        image_receipts.append({'path':str(path),'name':safe_component(path.name),'size':path.stat().st_size,'sha256':digest(path)})
    image_receipts.sort(key=lambda r:r['name'])
    if receipt.exists():
        saved=json.loads(receipt.read_text())
        if saved.get('identity')==identity and saved.get('metadata_privacy')==metadata_privacy and saved.get('release_images',[])==image_receipts and saved.get('volume_bytes')==volume_bytes and saved.get('compression_level')==compression_level and saved.get('policy_version')==POLICY_VERSION and saved.get('name')==name and saved.get('stl_cleaner')==cleaner_policy:
            outputs=[]
            for item in saved['outputs']:
                filename=item['name']
                if Path(filename).name!=filename or filename in ('.','..'):raise ExtractionError('Invalid repack receipt.')
                path=work/filename
                if path.is_symlink() or not path.is_file() or path.stat().st_size!=item['size'] or digest(path)!=item['sha256']:break
                outputs.append(path)
            else:
                if outputs and saved.get('storage_only',False)==storage_only and saved.get('draco_policy',{'mode':'off'})==draco_policy:return outputs
    if stopped():raise ExtractionError('Stopped before repackaging; source retained.')
    with tempfile.TemporaryDirectory(prefix='repack-',dir=work) as temporary:
        temporary=Path(temporary);members=temporary/'members';members.mkdir();output=temporary/'packed';output.mkdir()
        all_entries={};release_total=0;prefixes=set();removed=[];pdfs=[]
        for spec in sources:
            prefix=spec['folder']
            if prefix and any(part in ('','.','..') or safe_component(part)!=part for part in prefix.split('/')):raise ExtractionError('Unsafe source folder.')
            if prefix.casefold() in prefixes:raise ExtractionError('Source folders would collide.')
            prefixes.add(prefix.casefold());target_members=members/prefix;target_members.mkdir(parents=True,exist_ok=True)
            original=Path(spec['path']).resolve(strict=True)
            if not is_archive(original.name):
                if not storage_only and is_metadata_file(original.name):
                    removed.append(original.name);continue
                if stopped():raise ExtractionError('Packaging stopped; source retained.')
                target=target_members/safe_component(original.name)
                shutil.copyfile(original,target)
                all_entries[(prefix+'/'+target.name).lstrip('/')]=target.stat().st_size
                continue
            with split_input_aliases(Path(spec['path']).resolve(strict=True),temporary) as (read_source,_):
                progress('unpacking',0)
                _,entries=listing(read_source,temporary,stopped)
                if spec.get('include_prefixes') is not None:
                    allowed=spec['include_prefixes']
                    if any(not any(e['name'].startswith(prefix.rstrip('/')+'/') for e in entries) for prefix in allowed):
                        raise ExtractionError('A selected source is missing from the downloaded repack; preparation stopped.')
                    entries=[e for e in entries if any(e['name'].startswith(prefix.rstrip('/')+'/') for prefix in allowed)]
                if not storage_only:
                    removed.extend({'source':str(spec['path']),'name':e['name']} for e in entries if is_metadata_file(e['name']))
                    entries=[e for e in entries if not is_metadata_file(e['name'])]
                if not entries:continue
                total=sum(e['size'] for e in entries);release_total+=total
                if len(all_entries)+len(entries)>100000 or release_total>500*1024**3:raise ExtractionError('Release exceeds the local repackaging limit.')
                if len(entries)>100000 or total>500*1024**3:raise ExtractionError('Release exceeds the local repackaging limit; source retained.')
                if free_space()<total*2+release_total-total+RESERVE:raise ExtractionError('Not enough local space to unpack and repack the release; source retained.')
                if not entries:raise ExtractionError('Archive contains no files to repackage.')
                mapped={}
                for entry in entries:
                    key=entry.get('disk_name',entry['name']).casefold()
                    if key in mapped:raise ExtractionError('Repackaged filenames would collide.')
                    mapped[key]=entry
                ordinary=[e for e in entries if 'disk_name' not in e]
                include=temporary/'include.txt';include.write_text(''.join(e['name']+'\n' for e in ordinary))
                if ordinary:
                    command(['x','-y','-bsp1','-bb0',threading_option,'-p-','-spd','-scsUTF-8','-o'+str(target_members),'-i@'+str(include),'--',str(read_source)],temporary,stopped,percent=lambda n:progress('unpacking',n),timeout=14400)
                for entry in entries:
                    if 'disk_name' in entry:extract_mapped_member(read_source,entry,member_path(target_members,entry),temporary,stopped,lambda:None)
                for entry in entries:
                    path=member_path(target_members,entry)
                    if path.is_symlink() or not path.is_file() or path.stat().st_size!=entry['size']:raise ExtractionError('Extracted content does not match the source archive.')
                actual={p.relative_to(target_members).as_posix() for p in target_members.rglob('*') if p.is_file()}
                expected={e.get('disk_name',e['name']) for e in entries}
                if actual!=expected or any(p.is_symlink() for p in target_members.rglob('*')):raise ExtractionError('Unexpected content in unpacked release.')
            all_entries.update({(prefix+'/'+e.get('disk_name',e['name'])).lstrip('/'):e['size'] for e in entries})
        for image in image_receipts:
            member='release_images/'+image['name'];target=members/member
            if any(n.casefold()==member.casefold() for n in all_entries):
                if not target.is_file() or digest(target)!=image['sha256']:raise ExtractionError('Release image filename conflicts with archive contents: '+image['name'])
                continue
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(image['path'],target)
            if digest(target)!=image['sha256']:raise ExtractionError('Release image changed during packaging.')
            all_entries[member]=image['size']
        if not all_entries:raise ExtractionError('No release files remain after removing operating-system metadata; source retained.')
        from app.mmf_pdf import clean_pdf
        pdf_names=[] if storage_only else [name for name in all_entries if Path(name).suffix.lower()=='.pdf']
        for index,member_name in enumerate(pdf_names):
            if stopped():raise ExtractionError('Stopped before PDF processing; source retained.')
            progress('processing_pdfs',int(100*index/len(pdf_names)))
            path=members/member_name
            before={'size':path.stat().st_size,'sha256':digest(path)}
            def page_progress(stage,page,total):
                percent=100*(index+((page-1)/max(1,total)+(1 if stage=='verifying' else 0))/2)/len(pdf_names)
                progress('processing_pdfs',round(percent,1))
                if pdf_progress:pdf_progress(member_name,index+1,len(pdf_names),stage,page,total,percent)
            try:result=clean_pdf(path,stopped,page_progress)
            except Exception as error:raise ExtractionError('PDF processing failed for '+member_name+': '+str(error)) from error
            all_entries[member_name]=path.stat().st_size
            pdfs.append({'name':member_name,'before':before,'after':{'size':path.stat().st_size,'sha256':digest(path)},**result})
        if pdf_names:progress('processing_pdfs',100)
        privacy=[]
        if metadata_privacy:
            from app.metadata_privacy import clean_timestamps,SUPPORTED
            eligible=[name for name in all_entries if Path(name).suffix.lower() in SUPPORTED]
            for index,member_name in enumerate(eligible):
                if stopped():raise ExtractionError('Timestamp cleanup stopped; source retained.')
                progress('processing_metadata',int(100*index/max(1,len(eligible))))
                if metadata_progress:metadata_progress(member_name,index,len(eligible))
                path=members/member_name;before={'size':path.stat().st_size,'sha256':digest(path)}
                try:result=clean_timestamps(path,stopped)
                except Exception as error:raise ExtractionError('Timestamp cleanup failed for '+member_name+': '+str(error)+'. Original downloads retained.') from error
                all_entries[member_name]=path.stat().st_size
                privacy.append({'name':member_name,'before':before,'after':{'size':path.stat().st_size,'sha256':digest(path)},**result})
            progress('processing_metadata',100)
        cleaned=[]
        if stl_cleaner!='off':
            from app.stl_cleaner import clean_stl, clean_cotton
            nested=[name for name in all_entries if is_archive(Path(name).name)]
            if nested:
                raise ExtractionError('STL cleaning cannot process nested archives without changing their format: '+nested[0]+'. Unpack nested archives first or turn cleaning off; source retained.')
            stls=[name for name in all_entries if Path(name).suffix.lower()=='.stl']
            for index,member_name in enumerate(stls):
                if stopped():raise ExtractionError('STL cleaning stopped; source retained.')
                path=members/member_name;before={'size':path.stat().st_size,'sha256':digest(path)}
                def update(percent):
                    if cleaner_progress:cleaner_progress(member_name,index,len(stls),percent)
                    else:progress('cleaning_stls',int(100*(index+(percent or 0)/100)/len(stls)))
                update(0)
                try:result=clean_stl(path,update,stopped) if stl_cleaner=='delicates' else clean_cotton(path,executable,update,stopped)
                except Exception as error:raise ExtractionError('STL cleaning failed for '+member_name+': '+str(error)) from error
                all_entries[member_name]=path.stat().st_size
                cleaned.append({'name':member_name,'before':before,'after':{'size':path.stat().st_size,'sha256':digest(path)},**result})
        conversion=convert_members(members,all_entries,draco_mode,Path(__file__).resolve().parent.parent,stopped,
                                   draco_progress or (lambda name,index,total,seconds:progress('converting_meshes',int(100*index/max(1,total)))))
        if draco_mode!='off':
            conversion['nested_archives_unchanged']=[n for n in all_entries if is_archive(Path(n).name)]
        if storage_only and not conversion['converted']:
            staged=work/'repack.json.tmp';staged.write_text(json.dumps({'storage_only':True,'unchanged':True,'draco':conversion,'outputs':[]}));staged.replace(receipt)
            return [source]
        from app.compression import resources
        compression_resources=resources(compression_level,compression_threads,sum(all_entries.values()))
        (work/'compression.json').write_text(json.dumps(compression_resources))
        progress('repacking',0)
        command(['a','-t7z','-mx='+str(compression_level),*compression_resources['flags'],'-mtc=off','-mta=off','-mtm=off','-bsp1','-bb0','-v'+str(volume_bytes)+'b','--',str(output/name),'.'],temporary,stopped,percent=lambda n:progress('repacking',n),timeout=14400,cwd=members,memory_limit=compression_resources['memory_limit'])
        parts=sorted(output.iterdir())
        if not parts or any(p.stat().st_size>volume_bytes for p in parts):raise ExtractionError('Repacked volume size exceeds the configured limit.')
        if len(parts)==1 and parts[0].name==name+'.001':parts[0].rename(output/name);parts=[output/name]
        progress('verifying_archive',0)
        command(['t','-bsp1','-bb0',threading_option,'-p-','--',str(parts[0])],temporary,stopped,percent=lambda n:progress('verifying_archive',n),timeout=14400)
        _,packed_entries=listing(parts[0],temporary,stopped)
        if {e['name']:e['size'] for e in packed_entries}!=all_entries:raise ExtractionError('Repacked contents differ from the extracted release.')
        outputs=[];records=[]
        for path in parts:
            checksum=digest(path);target=work/path.name;path.replace(target);outputs.append(target);records.append({'name':target.name,'size':target.stat().st_size,'sha256':checksum})
        state={'metadata_privacy':metadata_privacy,'privacy':privacy,'release_images':image_receipts,'stl_cleaner':cleaner_policy,'cleaned_stls':cleaned,'pdfs':pdfs,'removed_metadata':removed,'name':name,'compression_level':compression_level,'policy_version':POLICY_VERSION,'volume_bytes':volume_bytes,'identity':identity,'outputs':records}
        state['compression_resources']=compression_resources
        state.update(draco_policy=draco_policy,draco=conversion,storage_only=storage_only)
        staged=work/'repack.json.tmp';staged.write_text(json.dumps(state));staged.replace(receipt)
        return outputs
