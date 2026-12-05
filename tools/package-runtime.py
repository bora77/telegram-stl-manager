#!/usr/bin/env python3
"""Build an offline Linux x64 application package with its own Python runtime."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import sys

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
URL='https://github.com/astral-sh/python-build-standalone/releases/download/20260901/cpython-3.12.14%2B20260901-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz'
SHA256='72748da13197c1fb161e3afeef20a6a385ff24f2165e6e2758e47008e7faba4c'


def main():
    spec=importlib.util.spec_from_file_location('public_package',ROOT/'tools/package-release.py')
    public=importlib.util.module_from_spec(spec);spec.loader.exec_module(public)
    files=public.deployment_files(ROOT,'windows');public.verify(ROOT,files,public.private_markers(ROOT))
    cache=ROOT/'.tools/runtime-cache';cache.mkdir(exist_ok=True)
    runtime=cache/'python-linux-x64.tar.gz'
    if not runtime.exists():urllib.request.urlretrieve(URL,runtime)
    if hashlib.sha256(runtime.read_bytes()).hexdigest()!=SHA256:raise ValueError('Python runtime checksum mismatch')
    binary=ROOT/'.tools/tdl-stl/tdl';build=json.loads((binary.parent/'build.json').read_text())
    if hashlib.sha256(binary.read_bytes()).hexdigest()!=build['binary_sha256']:raise ValueError('Telegram CLI checksum mismatch; rebuild it')
    draco=ROOT/'.tools/draco'
    if not (draco/'build.json').exists():
        subprocess.run(['python3',str(ROOT/'tools/build-draco.py'),'--cmake',os.environ.get('CMAKE','cmake')],check=True)
    draco_build=json.loads((draco/'build.json').read_text())
    for name in ('draco_encoder','draco_decoder'):
        if hashlib.sha256((draco/name).read_bytes()).hexdigest()!=draco_build['files'][name]:raise ValueError('Draco checksum mismatch; rebuild it.')
    with tempfile.TemporaryDirectory(prefix='runtime-build-',dir=ROOT/'dist') as tmp:
        app=Path(tmp)/'telegram-stl';app.mkdir()
        for rel in files:
            target=app/rel;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/rel,target)
        from app.processing_updates import build as build_worker_update,allowed
        worker_files=[p for p in public.public_files(ROOT) if allowed(str(p))]
        public.verify(ROOT,worker_files,public.private_markers(ROOT))
        build_worker_update(ROOT,app/'tools/worker-update.tar.gz',worker_files)
        with tarfile.open(runtime) as archive:archive.extractall(app/'runtime',filter='data')
        python=app/'runtime/python/bin/python3'
        subprocess.run([python,'-I','-m','pip','install','--disable-pip-version-check','--only-binary=:all:','Pillow==11.3.0','pypdf==6.14.2'],check=True)
        shutil.copy2(binary,app/'.tools/tdl-stl/tdl');shutil.copy2(binary.parent/'build.json',app/'.tools/tdl-stl/build.json')
        shutil.copytree(ROOT/'.tools/7zip/runtime',app/'.tools/7zip/runtime',symlinks=True)
        shutil.copytree(draco,app/'.tools/draco')
        (app/'runtime/manifest.json').write_text(json.dumps({'platform':'linux-x86_64','python_url':URL,'python_sha256':SHA256,'pillow':'11.3.0','pypdf':'6.14.2','telegram_cli_sha256':build['binary_sha256'],'draco':draco_build},indent=2)+'\n')
        subprocess.run([python,'-I','-c','import sqlite3,ssl,ctypes,PIL,pypdf; print("Bundled Python, SQLite and Pillow verified")'],check=True)
        for path in app.rglob('__pycache__'):shutil.rmtree(path)
        output=ROOT/'dist/telegram-stl-linux-x64.tar.gz';temp=output.with_suffix('.tmp')
        with tarfile.open(temp,'w:gz') as archive:archive.add(app,arcname='telegram-stl')
        os.replace(temp,output)
        output.with_suffix(output.suffix+'.sha256').write_text(hashlib.sha256(output.read_bytes()).hexdigest()+'  '+output.name+'\n')
        print(output)


if __name__=='__main__':main()
