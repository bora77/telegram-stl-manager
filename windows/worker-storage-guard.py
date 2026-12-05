"""Refuse removal if configured input files live inside the worker WSL disk."""
import json
from pathlib import Path
import subprocess

config=Path('/home/stl/.config/telegram-stl-worker/settings.json')
if config.exists():
    source=Path(json.loads(config.read_text())['storage'])
    external=source.is_relative_to('/mnt/telegram-stl-share') and Path('/etc/telegram-stl/share.json').exists()
    if not external:
        if not source.exists():raise SystemExit('Cannot verify the input storage location. No environment was removed.')
        kinds=subprocess.check_output(['findmnt','-n','-T',str(source),'-o','FSTYPE'],text=True,timeout=10).split()
        if not any(k in ('cifs','smb3','nfs','nfs4','9p','drvfs') for k in kinds):raise SystemExit('Input storage is inside the worker environment. Move those original files to external storage before uninstalling.')
print('Input storage is external, or the worker was never configured.')
