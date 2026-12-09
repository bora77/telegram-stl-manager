"""Recognize explicit source placeholders, never infer them from absent files."""
from pathlib import Path
import re

def placeholder(name):
    stem=re.sub(r'\.(?:7z|zip|rar|tar(?:\.gz)?)(?:\.\d+)?$','',Path(str(name)).name,flags=re.I)
    return bool(re.search(r'(?:^|[\s_-])no[\s_-]*releases?(?:[\s_-]+this[\s_-]+month)?$',stem,re.I))

def record_is_empty(record):
    if record.get('telegram_status') not in (None,'matched'):return False
    origins=record.get('storage_origins') or [record]
    return bool(origins) and all(placeholder(r.get('filename','')) for r in origins)

def release_is_empty(plan,release):
    if plan.get('intentional_no_release'):return True
    records=[]
    if plan.get('groups') is not None:
        for group in plan['groups']:
            if (group.get('release_directory') or group.get('month'))==release:records.extend(group['records'])
    else:
        for record in plan.get('files',[]):
            folder=record.get('release_directory') or ((record.get('destination') or '').split('/')[0] if '/' in (record.get('destination') or '') else record.get('month'))
            if folder==release:records.append(record)
    return bool(records) and all(record_is_empty(r) for r in records)

MESSAGE='Telegram marks this month as having no release. Images and collages are not required.'
