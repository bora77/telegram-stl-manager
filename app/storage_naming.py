"""User-selected final archive names, independent of source attachment identity."""
from pathlib import Path
import re
import string
import os
import stat
import errno

DEFAULT_TEMPLATE='{artist} - {month} - {model}'
TOKENS={'artist','month','model','release','original'}

def validate(value):
    if not isinstance(value,str) or len(value)>180 or re.search(r'[\\/<>:"|?*\x00-\x1f]',value):raise ValueError('Use a filename template without folders or reserved characters.')
    if not value:return ''
    fields=[]
    try:
        for _,field,format_spec,conversion in string.Formatter().parse(value):
            if field is not None:
                if field not in TOKENS or format_spec or conversion:raise ValueError()
                fields.append(field)
    except ValueError:raise ValueError('Use only {artist}, {month}, {model}, {release} and {original}.') from None
    if not fields:raise ValueError('Include at least one naming field such as {artist}.')
    return value.strip()

def split_archive(name):
    match=re.search(r'(?i)([._ -]part\d+\.rar|\.(?:7z|zip|rar)\.\d{3,}|\.[rz]\d{2,}|\.tar\.(?:gz|bz2|xz)|\.(?:7z|zip|zipx|rar|tar|gz|bz2|xz|tgz|tbz2|txz))$',name)
    return (name[:match.start()],match[0]) if match else (name,'')

def model(stem,artist,month,release=''):
    value=stem.strip()
    # Match compact spellings without removing artist-like prefixes of model words.
    letters=re.sub(r'[^\w]','',artist)
    artist_re=r'^[\s_!.-]*'+r'[\W_]*'.join(map(re.escape,letters))+r'(?![A-Za-z])' if letters else None
    date_re=None
    if re.fullmatch(r'20\d{2}-\d{2}',month or ''):
        year,mm=month.split('-');date_re=r'^(?:'+r'|'.join(re.escape(a)+r'[-_. ]+'+re.escape(b) for a,b in [(year,mm),(year[2:],mm),(mm,year),(mm,year[2:])])+r')(?!\d)'
    for _ in range(4):
        before=value
        if artist_re:value=re.sub(artist_re,'',value,flags=re.I).strip(' -_.')
        if date_re:value=re.sub(date_re,'',value).strip(' -_.')
        if value==before:break
    label=release.strip()
    if artist_re:label=re.sub(artist_re,'',label,flags=re.I).strip(' -_.')
    if not month and value.casefold()==label.casefold():return ''
    if value.casefold() in ('release','monthly release'):return ''
    return value

def filename(name,artist,month,config,*,release=''):
    template=validate(config.get('storage_naming_template',''))
    if not template:return name
    stem,extension=split_archive(name)
    if not extension:return name
    artist=artist.lstrip('-! ').strip()
    label=release or month or ''
    if label.casefold().startswith(artist.casefold()):label=label[len(artist):].strip(' -_.')
    values={'artist':artist,'month':month or label,'release':label,'original':stem,'model':model(stem,artist,month,release)}
    # Optional fields remove their separator, including templates using underscores.
    pieces=re.split(r'(\s+-\s+|_|\s+·\s+)',template);selected=[];separator=''
    for index,piece in enumerate(pieces):
        if index%2:separator=piece;continue
        rendered=piece.format_map(values).strip()
        if not rendered:continue
        if selected:selected.append(separator)
        selected.append(rendered)
    result=''.join(selected).strip(' -_.')+extension
    if not result or result==extension or re.search(r'[\\/<>:"|?*\x00-\x1f]',result) or len(result.encode())>240:
        raise ValueError('The archive naming template produces an invalid or overly long filename.')
    if result.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]}:raise ValueError('The archive name is reserved on Windows.')
    return result

def names(paths,artist,month,config,*,release=''):
    result=[filename(Path(p).name,artist,month,config,release=release) for p in paths]
    if len({n.casefold() for n in result})!=len(result):raise ValueError('The naming template gives different archive parts the same filename. Keep {model} or {original}.')
    return result

def deliver_stored(source,base,folder,month,name,progress=lambda *args:None,*,release_directory=None):
    """Publish same-directory name changes without copying bytes when supported.

    Keep the old name until the caller commits its receipt and performs cleanup.
    Shares without hard-link support use the normal verified-copy path.
    """
    from app.file_delivery import deliver,mount_identity,digest
    source=Path(source);directory=Path(base)/folder/(release_directory or month)
    if source.parent==directory and name!=source.name and Path(name).name==name and not re.search(r'[\\/\x00-\x1f]',name):
        mounted=mount_identity(base)
        if any(p.is_symlink() for p in (source,*source.parents)):raise ValueError('Stored archive contains a symbolic link.')
        fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        linked=False
        try:
            before=os.stat(source.name,dir_fd=fd,follow_symlinks=False)
            if not stat.S_ISREG(before.st_mode):raise ValueError('Stored archive is not a regular file.')
            try:os.link(source.name,name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False);linked=True
            except OSError as error:
                if error.errno not in (errno.EEXIST,errno.EPERM,errno.EACCES,errno.EOPNOTSUPP,errno.EXDEV,errno.ENOSYS):raise
            if linked:
                after=os.stat(name,dir_fd=fd,follow_symlinks=False)
                if not stat.S_ISREG(after.st_mode) or (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns):raise ValueError('Archive changed during name publication.')
                checksum=digest(directory/name)
                final=os.stat(name,dir_fd=fd,follow_symlinks=False)
                if mount_identity(base)!=mounted or (final.st_dev,final.st_ino,final.st_size,final.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns):raise ValueError('Stored archive changed during verification.')
                os.fsync(fd);progress(after.st_size,after.st_size)
                return directory/name,after.st_size,checksum
        except Exception:
            if linked:os.unlink(name,dir_fd=fd);os.fsync(fd)
            raise
        finally:os.close(fd)
    return deliver(source,base,folder,month,name,progress,release_directory=release_directory)
