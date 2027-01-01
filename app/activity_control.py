"""Persistent, application-wide pause control; never changes account access."""
import json
from pathlib import Path
import time


def read(root):
    try:
        value=json.loads((Path(root)/'data/activity-control.json').read_text())
        if type(value.get('enabled')) is not bool:raise ValueError('Invalid activity setting')
        value.setdefault('revision',0)
        if type(value['revision']) is not int or value['revision']<0:raise ValueError('Invalid activity revision')
        return value
    except FileNotFoundError:return {'enabled':True,'revision':0}
    except (OSError,ValueError):return {'enabled':False,'revision':-1,'error':'Activity setting could not be read; work is paused.'}


def enabled(root):return read(root)['enabled']


def allows_action(root,path):
    return enabled(root) or path in ('/api/activity-control','/api/stop','/api/organizer/stop','/api/mmf/stop','/api/gumroad/stop')


def require_enabled(root):
    if not enabled(root):raise ValueError('All activities are switched off. Turn on the master switch to continue.')


def cancellation(root,original=lambda:False):
    revision=read(root)['revision']
    def stopped():
        current=read(root)
        return original() or not current['enabled'] or current['revision']!=revision
    return stopped


class ActivityControl:
    def __init__(self,store,providers,busy):self.store=store;self.providers=providers;self.busy=busy
    def status(self):
        value=read(self.store.root)
        value['stopping']=not value['enabled'] and self.busy()
        return value
    def set(self,payload):
        value=payload.get('enabled')
        if type(value) is not bool:raise ValueError('Choose activities On or Off.')
        current=read(self.store.root)
        if value==current['enabled']:return self.status()
        if value and self.busy():raise ValueError('Wait for current activities to stop safely before turning them on again.')
        self.store.atomic_write(self.store.root/'data/activity-control.json',{
            'enabled':value,'revision':current['revision']+1,'changed_at':time.time()})
        if not value:
            # Existing stop markers remain set when enabled again: work must
            # resume through its normal recovery checks, not a second start.
            for name in ('stop-request','organizer-stop','collages/backfill-stop'):
                path=self.store.root/'data'/name;path.parent.mkdir(parents=True,exist_ok=True);path.touch(mode=0o600)
            for provider in self.providers:
                if provider.busy():provider.stop()
        return self.status()
