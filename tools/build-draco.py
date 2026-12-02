#!/usr/bin/env python3
"""Build pinned, standalone Draco tools for the current runtime architecture."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

COMMIT='052a31124c75e64dfbf4f9bc0df066e626aeef41'
SHA256='aa0ed6e6704ad6a8d05c53bb22ee1776cba2029a1038bbba0a0203375d9eb8cd'
ROOT=Path(__file__).resolve().parent.parent

def build(output,cmake='cmake',cache=None):
    output=Path(output);cache=Path(cache or ROOT/'.tools/runtime-cache');cache.mkdir(parents=True,exist_ok=True)
    archive=cache/'draco-source.tar.gz'
    if not archive.exists():
        temporary=archive.with_suffix('.download')
        urllib.request.urlretrieve(f'https://github.com/google/draco/archive/{COMMIT}.tar.gz',temporary)
        if hashlib.sha256(temporary.read_bytes()).hexdigest()!=SHA256:raise ValueError('Draco source checksum mismatch.')
        temporary.replace(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest()!=SHA256:raise ValueError('Draco source checksum mismatch.')
    with tempfile.TemporaryDirectory(prefix='draco-build-',dir=cache) as directory:
        directory=Path(directory)
        with tarfile.open(archive) as source:source.extractall(directory,filter='data')
        src=directory/('draco-'+COMMIT);dest=directory/'build'
        subprocess.run([cmake,'-S',str(src),'-B',str(dest),'-DCMAKE_BUILD_TYPE=Release',
                        '-DBUILD_SHARED_LIBS=OFF','-DCMAKE_EXE_LINKER_FLAGS=-static'],check=True)
        subprocess.run([cmake,'--build',str(dest),'--target','draco_encoder','draco_decoder','--parallel','2'],check=True)
        output.mkdir(parents=True,exist_ok=True)
        receipt={'source_commit':COMMIT,'source_sha256':SHA256,'architecture':platform.machine(),'files':{}}
        for name in ('draco_encoder','draco_decoder'):
            subprocess.run([str(dest/name),'-h'],check=True,stdout=subprocess.DEVNULL)
            shutil.copyfile(dest/name,output/name);(output/name).chmod(0o755)
            receipt['files'][name]=hashlib.sha256((output/name).read_bytes()).hexdigest()
        shutil.copyfile(src/'LICENSE',output/'LICENSE')
        (output/'build.json').write_text(json.dumps(receipt,indent=2)+'\n')

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',default=str(ROOT/'.tools/draco'))
    parser.add_argument('--cmake',default='cmake');parser.add_argument('--cache')
    args=parser.parse_args();build(args.output,args.cmake,args.cache)
