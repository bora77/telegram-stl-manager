#!/usr/bin/env python3
"""Build a credential-free Windows worker from the existing bundled runtime."""
import argparse
import hashlib
import importlib.util
import io
import tarfile
import tempfile
from pathlib import Path
import zipfile
import sys

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))

def build(root,runtime,output):
    root=Path(root);runtime=Path(runtime);output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    spec=importlib.util.spec_from_file_location('public_files',root/'tools/package-release.py');public=importlib.util.module_from_spec(spec);spec.loader.exec_module(public)
    files=public.public_files(root);public.verify(root,files,public.private_markers(ROOT))
    source=[p for p in files if p.parts[0]=='app' or p.as_posix() in ('VERSION','COPYRIGHT.md','USAGE-NOTICE.md','tools/start-processing-worker.sh','tools/worker-update-recover.py','windows/share-helper.py','windows/worker-storage-guard.py','windows/Worker-Tray.ps1','windows/Worker-Start.ps1','windows/worker.ico')]
    if any('watermark' in p.name for p in source):raise ValueError('Paused image research must be excluded from a worker build.')
    from app.processing_updates import build as build_update
    from app.processing_protocol import canonical
    manifest=build_update(root,output.parent/'worker-update.tar.gz',files)
    with tempfile.TemporaryDirectory(prefix='stl-worker-package-') as tmp:
        payload=Path(tmp)/'telegram-stl-linux-x64.tar.gz'
        with tarfile.open(runtime,'r:gz') as original,tarfile.open(payload,'w:gz') as target:
            for entry in original:
                if not entry.name.startswith(('telegram-stl/runtime/python/','telegram-stl/.tools/7zip/runtime/','telegram-stl/.tools/draco/')):continue
                target.addfile(entry,original.extractfile(entry) if entry.isfile() else None)
            for path in source:target.add(root/path,arcname='telegram-stl/'+path.as_posix(),recursive=False)
            data=canonical(manifest);entry=tarfile.TarInfo('telegram-stl/worker-build.json');entry.size=len(data);target.addfile(entry,io.BytesIO(data))
        support=['Worker-Install.ps1','Worker-Start.ps1','Worker-Tray.ps1','Worker-Uninstall.ps1','Worker-bootstrap.sh','worker.ico']
        launchers=['Install-Worker-Windows.cmd','Start-Worker-Windows.cmd','Uninstall-Worker-Windows.cmd']
        with zipfile.ZipFile(output.with_suffix('.tmp'),'w',compression=zipfile.ZIP_DEFLATED) as archive:
            for name in launchers+support:archive.write(root/'windows'/name,'Telegram-STL-Worker/'+('' if name in launchers else 'support/')+name)
            archive.write(root/'USAGE-NOTICE.md','Telegram-STL-Worker/support/USAGE-NOTICE.md')
            archive.write(root/'docs/PROCESSING-WORKER.md','Telegram-STL-Worker/README.md')
            archive.write(payload,'Telegram-STL-Worker/support/'+payload.name)
            archive.writestr('Telegram-STL-Worker/support/'+payload.name+'.sha256',hashlib.sha256(payload.read_bytes()).hexdigest()+'  '+payload.name+'\n')
        output.with_suffix('.tmp').replace(output)
    output.with_suffix(output.suffix+'.sha256').write_text(hashlib.sha256(output.read_bytes()).hexdigest()+'  '+output.name+'\n')
    print(output)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,default=ROOT);parser.add_argument('--runtime',type=Path,default=ROOT/'dist/telegram-stl-linux-x64.tar.gz');parser.add_argument('--output',type=Path,default=ROOT/'dist/Telegram-STL-Processing-Worker-Windows.zip');args=parser.parse_args()
    build(args.root,args.runtime,args.output)
