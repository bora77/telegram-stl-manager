#!/usr/bin/env python3
"""Fixed bootloader recovery for this worker's code directories only."""
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sys

def recover(root):
    root=Path(root).resolve()
    journal=root/'.worker-update-state.json'
    if not journal.exists():return
    if not (root/'.worker-managed.json').is_file():raise ValueError('Not a managed processing worker.')
    data=json.loads(journal.read_text())
    if data.get('phase') in ('complete','rolled_back'):return
    if data.get('schema')!=1 or not re.fullmatch(r'\.worker-update-backup-[a-f0-9]{32}',data.get('backup','')):raise ValueError('Unsafe update recovery journal.')
    backup=root/data['backup']
    allowed={'app','VERSION','worker-build.json','windows/Worker-Tray.ps1','windows/Worker-Start.ps1','windows/worker.ico'}
    entries=data.get('entries',[])
    if not isinstance(entries,list) or set(entries)-allowed or set(data.get('existed',[]))-set(entries):raise ValueError('Unsafe update recovery paths.')
    for name in entries:
        target=root/name;old=backup/name
        if any(p.is_symlink() for p in (target,old,*old.parents,*target.parents)):raise ValueError('Unsafe update recovery symlink.')
        if old.exists():
            if target.is_dir():shutil.rmtree(target)
            else:target.unlink(missing_ok=True)
            target.parent.mkdir(parents=True,exist_ok=True);os.replace(old,target)
        elif name not in data['existed']:
            if target.is_dir():shutil.rmtree(target)
            else:target.unlink(missing_ok=True)
    data['phase']='rolled_back';temp=journal.with_suffix('.tmp');temp.write_text(json.dumps(data));os.replace(temp,journal)

if __name__=='__main__':
    root=Path(__file__).resolve().parents[1]
    with (root/'.worker-update.lock').open('a') as lock:
        if '--already-locked' not in sys.argv:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:sys.exit(0)
        recover(root)
