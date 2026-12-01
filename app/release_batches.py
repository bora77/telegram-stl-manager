"""Exact file-version batches and image ownership for distribution releases."""
import hashlib
import json
import re
from pathlib import Path


def release_type(name, month=None):
    if re.search(r'\bwelcome[\s_-]*pack\b', name, re.I):return 'welcome_pack'
    if not month and re.search(r'\b(loyalty|rewards?|bonus)\b|\b\d+\s*(months?|years?)\b',name,re.I):return 'loyalty'
    return 'monthly' if month else 'collection'


def batch(manager, group, plans):
    if not group:return None
    key=group[0]['release_key'];history=[p for p in plans if p['release_key']==key and p['state']=='complete']
    issued={k for p in history for k in p['keys']}
    fresh=[i for i in group if i['key'] not in issued]
    if not fresh:return None
    keys=sorted({i['key'] for i in fresh});number=max((p['number'] for p in history),default=-1)+1
    from app.mmf_manager import month_for
    name=group[0].get('release') or group[0]['release_folder']
    kind=release_type(name,group[0].get('release_month') or month_for('',name))
    return {'id':hashlib.sha256(json.dumps([manager.provider,key,keys]).encode()).hexdigest(),
            'provider':manager.provider,'release_key':key,'keys':keys,'number':number,'kind':kind,
            'required':number>0 or kind!='monthly','title':group[0]['release_folder']+(f' Addendum {number}' if number else '')}


def matches(receipt, context):
    saved=receipt.get('batch') if receipt else None
    return isinstance(saved,dict) and saved.get('id')==context['id']


def validate_collage(directory, context):
    from app.collage_sets import read, paths
    receipt=read(directory)
    if context and context['required'] and not matches(receipt,context):
        raise ValueError('Prepare this batch’s images and save its own collage or single image before making the release.')
    if receipt:paths(directory)
    return receipt


def candidate_images(group, prepared):
    """Use archive provenance first; exclude explicitly different months.

    Undated images remain review candidates, never a claim of model ownership.
    """
    from app.mmf_manager import month_for
    keys={i['key'] for i in group};records={}
    for item in group:
        for r in item.get('repack',{}).get('images',[]):records[r['path']]=r
    if set(prepared.get('keys',[]))==keys:
        for r in prepared.get('images',[]):records[r['path']]=r
    months={m for i in group if (m:=month_for(i.get('filename',''),''))}
    result=[]
    for r in records.values():
        name=r.get('original_name') or r.get('member_path') or Path(r['path']).name
        month=month_for(name,'')
        if months and month and month not in months:continue
        result.append(r)
    return result


def collage_context(manager, folder, month, expected_id):
    from app.mmf_release_prepare import downloaded,rows
    group=[i for i in downloaded(manager) if i.get('folder')==folder and i.get('release_folder')==month]
    # Honor the same currently selected file scope as packaging.
    current={i['key'] for i in manager.scoped_items(manager.get('items',[])) if i.get('folder')==folder and i.get('release_folder')==month}
    if current:group=[i for i in group if i['key'] in current]
    context=batch(manager,group,rows(manager))
    if not context or context['id']!=expected_id:raise ValueError('The release batch changed. Reopen its collage editor from the queue.')
    fresh=[i for i in group if i['key'] in context['keys']]
    images=candidate_images(fresh,manager.get('prepared_images:'+context['release_key'],{}))
    return context,images
