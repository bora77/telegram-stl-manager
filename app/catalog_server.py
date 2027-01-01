#!/usr/bin/env python3
"""Serve only the private catalog preview and its evidence on localhost."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import json
import sqlite3
import io
from urllib.parse import unquote, urlsplit, parse_qs
from app.subscription_store import SubscriptionStore
from app.folder_organizer import Organizer
from app.organizer_apply import start_application
from app.telegram_cli import TelegramCLI, CLIError, server_view
from app.collages import CollageStore
from app.artist_profiles import ArtistProfiles
from app.file_delivery import DeliveryError
import fcntl
import subprocess
import os

ROOT = Path(__file__).resolve().parent.parent
STORE = SubscriptionStore(ROOT)
PROFILES = ArtistProfiles(ROOT)
from app.history_view import HistoryView
HISTORY = HistoryView(STORE)
from app.telegram_preview_images import PreviewImages
PREVIEW_IMAGES = PreviewImages(STORE)
from app.artist_release import ArtistRelease
ARTIST_RELEASE = ArtistRelease(STORE)
from app.mmf_manager import MMFManager
MMF = MMFManager(STORE)
from app.gumroad_manager import GumroadManager
GUMROAD = GumroadManager(STORE)
from app.first_run import FirstRun, ShareResolutionRequired
SETUP = FirstRun(STORE)
from app.availability import Availability
AVAILABILITY = Availability(STORE)
from app.auto_downloads import AutoDownloads
AUTO_DOWNLOADS = AutoDownloads(STORE,AVAILABILITY,MMF)

from app.updater import Updater

def update_busy():
    if AVAILABILITY.running or (SETUP.child and SETUP.child.poll() is None):return True
    queue=STORE.queue()
    if queue.get('active') or queue.get('organizer_active') or MMF.busy() or GUMROAD.busy():return True
    for name in ('worker.lock','organizer-worker.lock','mmf/worker.lock','mmf/upload.lock','mmf/cleanup.lock','gumroad/worker.lock','gumroad/upload.lock','gumroad/cleanup.lock','release-upload-worker.lock','collages/worker.lock','collages/auto-worker.lock','processing/active.lock','telegram-preview-images/worker.lock','local-cleanup.lock'):
        path=ROOT/'data'/name
        if path.exists():
            with path.open('a') as lock:
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:return True
    return False

UPDATER=Updater(ROOT,update_busy)
from app.local_cleanup import LocalCleanup
CLEANUP=LocalCleanup(STORE,update_busy)
from app.activity_control import ActivityControl,enabled as activities_enabled,allows_action
ACTIVITIES=ActivityControl(STORE,(MMF,GUMROAD),lambda:update_busy() or UPDATER.working)

class Handler(SimpleHTTPRequestHandler):
    store = STORE
    root = ROOT
    @property
    def collages(self):
        if not hasattr(self.store,'collages'):self.store.collages=CollageStore(self.store)
        return self.store.collages
    def valid_host(self):
        return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}')
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(self.root), **kwargs)

    def send_head(self):
        if not self.valid_host():
            self.send_error(403)
            return None
        path = unquote(urlsplit(self.path).path)
        if SETUP.setup_required and path not in ('/config','/config/','/configuration.html','/favicon.svg'):
            self.send_response(303);self.send_header('Location','/config#setup-checklist');self.end_headers();return None
        if path == "/":
            self.path = "/catalog.html"
        elif path in ('/config','/config/'):
            self.path='/configuration.html'
        elif path in ('/organize','/organize/'):
            self.path='/organizer.html'
        elif path in ('/gumroad','/gumroad/'):
            self.path='/gumroad.html'
        elif path in ('/mmf','/mmf/'):
            self.path='/mmf.html'
        elif path in ('/collages','/collages/'):
            self.path='/collages.html'
        elif path in ('/whats-new','/whats-new/'):
            self.path='/whats-new.html'
        elif path not in ("/catalog.html", "/favicon.svg", "/data/creators.json", "/data/creators.csv") and not re.fullmatch(r"/data/toc-links/page-\d{3}\.png", path):
            self.send_error(404)
            return None
        served_path=urlsplit(self.path).path
        if served_path.endswith('.html'):
            try:
                content=(self.root/'data/pages'/served_path.lstrip('/')).read_text()
                enabled=self.store.config().get('mmf_beta_enabled') is True
                if self.store.config().get('gumroad_beta_enabled'):content=content.replace('id="gumroad-nav-group" hidden','id="gumroad-nav-group"')
                if enabled:content=content.replace('id="mmf-nav-group" hidden','id="mmf-nav-group"')
            except OSError:
                self.send_error(404);return None
            body=content.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            return io.BytesIO(body)
        if served_path=='/favicon.svg':self.path='/assets/favicon.svg'
        return super().send_head()

    def reply_json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.valid_host():
            self.send_error(403);return
        path=urlsplit(self.path).path
        if path=='/api/updates':
            self.reply_json(UPDATER.status());return
        if SETUP.setup_required and path.startswith('/api/') and path not in ('/api/setup','/api/config','/api/processing','/api/mmf/status','/api/gumroad/status'):
            self.reply_json({'error':'Complete initial setup in Configuration first.','setup_required':True},403);return
        if path=='/api/setup':
            self.reply_json(SETUP.state());return
        if path=='/api/activity-control':
            self.reply_json(ACTIVITIES.status());return
        if not activities_enabled(ROOT) and (path=='/api/history/image' or path=='/api/organizer/collages' or path=='/api/processing' or path.startswith('/api/collages/')):
            self.reply_json({'error':'All activities are switched off. Turn on the master switch to load these files.','activities_paused':True},423);return
        if path=='/api/local-cleanup':
            self.reply_json(CLEANUP.status());return
        if path in ('/api/artist-release','/api/artist-release/image'):
            try:
                query=parse_qs(urlsplit(self.path).query);topic=query.get('topic',[''])[0]
                if path=='/api/artist-release':self.reply_json(ARTIST_RELEASE.status(topic))
                else:
                    data,mime=ARTIST_RELEASE.image(topic,query.get('image',[''])[0])
                    self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            except (OSError,ValueError) as error:self.reply_json({'error':str(error)},400)
            return
        if path in ('/api/telegram-preview/status','/api/telegram-preview/image'):
            try:
                query=parse_qs(urlsplit(self.path).query);id=query.get('job',[''])[0]
                if path.endswith('/status'):self.reply_json(PREVIEW_IMAGES.status(id))
                else:
                    data,mime=PREVIEW_IMAGES.image(id,query.get('image',[''])[0])
                    self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            except (OSError,ValueError) as error:self.reply_json({'error':str(error)},400)
            return
        if path in ('/api/history','/api/history/image','/api/history/thumbnail','/api/organizer/collages'):
            try:
                query=parse_qs(urlsplit(self.path).query)
                if path=='/api/history':self.reply_json(HISTORY.view(query))
                elif path=='/api/organizer/collages':self.reply_json(HISTORY.organizer_gallery(query.get('plan',[''])[0],query.get('release',[''])[0]))
                else:
                    data,mime=(HISTORY.thumbnail if path=='/api/history/thumbnail' else HISTORY.image)(query.get('id',[''])[0])
                    self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            except (OSError,ValueError,sqlite3.Error,DeliveryError) as error:self.reply_json({'error':str(error)},400)
            return
        if path=='/api/processing':
            from app.processing import Processing
            try:self.reply_json(Processing(self.root).view(self.store.config()['download_directory']))
            except (OSError,ValueError) as error:self.reply_json({'error':str(error)},400)
            return
        if path in ('/api/artist-profiles','/api/artist-profiles/image'):
            try:
                name=parse_qs(urlsplit(self.path).query).get('name',[''])[0]
                profiles=PROFILES
                if path.endswith('/image'):
                    data,mime=profiles.image(name)
                    self.send_response(200);self.send_header('Content-Type',mime)
                    self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
                else:self.reply_json(profiles.info(name))
            except (ValueError,OSError) as error:self.reply_json({'error':str(error)},400)
            return
        if path in ('/api/mmf/progress','/api/gumroad/progress'):
            self.reply_json((GUMROAD if path.startswith('/api/gumroad') else MMF).progress_state());return
        if path in ('/api/mmf','/api/mmf/status','/api/gumroad','/api/gumroad/status'):
            result=(GUMROAD if path.startswith('/api/gumroad') else MMF).state(filesystem=False)
            if path.endswith('/status'):
                result={k:v for k,v in result.items() if k not in ('items','folders','creators')}
            self.reply_json(result);return
        if path in ('/api/mmf/folders','/api/gumroad/folders'):
            manager=GUMROAD if path.startswith('/api/gumroad') else MMF
            config=self.store.config_view();manager.put('view_folders',{'base':config['download_directory'],'folders':config['folders']})
            self.reply_json({'folders':config['folders']});return
        if path=='/api/auto-download':
            self.reply_json(AUTO_DOWNLOADS.read());return
        if path=='/api/availability':
            self.reply_json(AVAILABILITY.status());return
        if path=='/api/tasks':
            try:self.reply_json(self.store.task_status())
            except (OSError,ValueError):self.reply_json({'error':'Task status is temporarily unavailable.'},503)
            return
        if path.startswith('/api/collages/'):
            try:
                query=parse_qs(urlsplit(self.path).query)
                if path=='/api/collages/auto-fill':
                    from app.collage_auto import status
                    self.reply_json(status(self.collages,query.get('id',[''])[0]));return
                if path=='/api/collages/months':self.reply_json({'months':self.collages.months(query.get('folder',[''])[0])});return
                if path=='/api/collages/export':self.reply_json(self.collages.export_status(query.get('id',[''])[0]));return
                parts=path.split('/')
                if len(parts)==5 and parts[3] in ('thumbnail','image','preview','result'):
                    filename=None
                    if parts[3]=='preview':
                        self.collages.preview_data(parts[4]);data=(self.collages.cache/(parts[4]+'-preview.jpg')).read_bytes()
                    elif parts[3]=='result':data,filename=self.collages.result(parts[4])
                    else:data=self.collages.thumbnail(parts[4],large=parts[3]=='image')
                    self.send_response(200);self.send_header('Content-Type','image/jpeg');self.send_header('Content-Length',str(len(data)))
                    if filename:self.send_header('Content-Disposition','attachment; filename="'+filename+'"')
                    self.end_headers();self.wfile.write(data);return
                self.reply_json({'error':'Unknown collage request.'},404)
            except (ValueError,OSError,DeliveryError) as error:self.reply_json({'error':str(error)},400)
            return
        if path == '/api/organizer':
            self.reply_json(Organizer(self.store).display_status());return
        if path in ('/api/subscriptions','/api/queue','/api/config'):
            try:
                self.reply_json(self.store.config_view() if path.endswith('config') else self.store.read() if path.endswith('subscriptions') else self.store.queue())
            except (OSError,ValueError):
                self.reply_json({'error':'Saved settings could not be read.'},500)
            return
        super().do_GET()

    def do_POST(self):
        with UPDATER.gate:
            if UPDATER.reserved and self.path not in ('/api/updates/docker','/api/stop','/api/mmf/stop','/api/gumroad/stop','/api/organizer/stop'):
                self.reply_json({'error':'An update is pending. Wait for it to finish before starting new tasks.'},409);return
            self.handle_post()

    def handle_post(self):
        host=self.headers.get('Host')
        if not self.valid_host() or self.headers.get('Origin') != 'http://'+host:
            self.reply_json({'error':'This action must come from the local catalog.'},403);return
        if self.path=='/api/history/backfill/stop':
            if SETUP.setup_required or SETUP.consent_required():self.reply_json({'error':'Complete setup first.'},403);return
            directory=self.root/'data/collages';directory.mkdir(exist_ok=True)
            (directory/'backfill-stop').touch(mode=0o600)
            self.reply_json({'stopping':True});return
        if self.path=='/api/updates/docker':
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=4096 or self.headers.get('Content-Type')!='application/json':raise ValueError('Invalid Docker update request.')
                payload=json.loads(self.rfile.read(length))
                if not isinstance(payload,dict):raise ValueError('Expected an object.')
                self.reply_json(UPDATER.docker_guard(payload))
            except (ValueError,OSError) as error:self.reply_json({'error':str(error)},400)
            return
        if SETUP.consent_required() and self.path != '/api/setup/acknowledge':
            self.reply_json({'error':'Read and acknowledge the usage notice before continuing.'},403);return
        if SETUP.setup_required and not self.path.startswith('/api/updates/') and self.path not in ('/api/processing/remove','/api/processing/pair','/api/setup/acknowledge','/api/setup/complete','/api/setup/login','/api/setup/answer','/api/setup/source','/api/setup/share','/api/config','/api/mmf/login','/api/gumroad/login','/api/release-pad/destinations','/api/servers/refresh','/api/servers/retest'):
            self.reply_json({'error':'Complete initial setup in Configuration first.','setup_required':True},403);return
        if self.path not in ('/api/activity-control','/api/local-cleanup','/api/artist-release','/api/telegram-preview/search','/api/telegram-preview/save') and self.path not in ('/api/processing/remove','/api/processing/pair','/api/mmf/file-status','/api/gumroad/file-status','/api/auto-download','/api/auto-download/tick','/api/gumroad/save','/api/gumroad/creators','/api/gumroad/check','/api/gumroad/download','/api/gumroad/redownload','/api/gumroad/resume','/api/gumroad/stop','/api/gumroad/prepare','/api/gumroad/images','/api/gumroad/package','/api/gumroad/upload','/api/gumroad/released','/api/gumroad/finish','/api/gumroad/release','/api/updates/check','/api/updates/install','/api/updates/settings','/api/release-pad/destinations','/api/artist-profiles','/api/setup/acknowledge','/api/setup/complete','/api/setup/login','/api/setup/answer','/api/setup/source','/api/setup/share','/api/mmf/login','/api/gumroad/login','/api/mmf/save','/api/mmf/creators','/api/mmf/check','/api/mmf/download','/api/mmf/redownload','/api/mmf/resume','/api/mmf/stop','/api/mmf/prepare','/api/mmf/images','/api/mmf/package','/api/mmf/upload','/api/mmf/released','/api/mmf/finish','/api/mmf/release','/api/availability/check','/api/subscriptions','/api/config','/api/run','/api/run/resume','/api/run/ignore','/api/stop','/api/organizer/confirm-match','/api/organizer/preview','/api/organizer/stop','/api/organizer/apply','/api/organizer/resume','/api/organizer/repair','/api/servers/refresh','/api/servers/retest','/api/collages/set','/api/collages/auto-fill','/api/collages/open','/api/collages/selection','/api/collages/layout','/api/collages/preview','/api/collages/export'):
            self.reply_json({'error':'Unknown action.'},404);return
        if self.headers.get('Content-Type','').split(';')[0] != 'application/json':
            self.reply_json({'error':'Expected JSON.'},415);return
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0 < length <= (7_000_000 if self.path=='/api/artist-profiles' else 1_000_000):raise ValueError('Invalid request size.')
            payload=json.loads(self.rfile.read(length))
            if not isinstance(payload,dict):raise ValueError('Expected an object.')
            if self.path=='/api/activity-control':
                self.reply_json(ACTIVITIES.set(payload));return
            if not allows_action(ROOT,self.path):
                self.reply_json({'error':'All activities are switched off. Turn on the master switch to continue.','activities_paused':True},423);return
            if self.path=='/api/local-cleanup':
                self.reply_json(CLEANUP.start(payload));return
            if self.path=='/api/artist-release':
                self.reply_json(ARTIST_RELEASE.start(payload));return
            if self.path in ('/api/telegram-preview/search','/api/telegram-preview/save'):
                self.reply_json(PREVIEW_IMAGES.start(payload) if self.path.endswith('/search') else PREVIEW_IMAGES.save(payload));return
            if self.path=='/api/processing/pair':
                from app.processing import Processing
                self.reply_json(Processing(self.root).add(payload.get('name')));return
            if self.path=='/api/processing/remove':
                from app.processing import Processing
                if self.store.config().get('processing_device')==payload.get('worker_id'):raise ValueError('Select This machine and save configuration before forgetting this worker.')
                if any(m.busy() and m.get('job',{}).get('action')=='package' for m in (MMF,GUMROAD)):raise FileExistsError('Wait for packaging to finish before forgetting a worker.')
                self.reply_json(Processing(self.root).remove(payload.get('worker_id')));return
            if self.path in ('/api/mmf/file-status','/api/gumroad/file-status'):
                manager=GUMROAD if self.path.startswith('/api/gumroad') else MMF
                self.reply_json(manager.refresh_visible_files(payload.get('release_keys')));return
            if self.path in ('/api/auto-download','/api/auto-download/tick'):
                self.reply_json(AUTO_DOWNLOADS.tick() if self.path.endswith('/tick') else AUTO_DOWNLOADS.save(payload));return
            if self.path.startswith('/api/updates/'):
                action=self.path.rsplit('/',1)[1]
                self.reply_json(UPDATER.save(payload) if action=='settings' else UPDATER.start(action));return
            if self.path=='/api/release-pad/destinations':
                client=TelegramCLI(root=self.root)
                try:
                    result=client.destinations()
                    self.store.atomic_write(self.root/'data/release-pad-destinations.json',result)
                    self.reply_json(result)
                finally:client.close()
                return
            if self.path=='/api/artist-profiles':
                self.reply_json(PROFILES.save(payload));return
            if self.path.startswith('/api/setup/'):
                action=self.path.rsplit('/',1)[1]
                result=SETUP.acknowledge(payload) if action=='acknowledge' else SETUP.complete(MMF,GUMROAD) if action=='complete' else SETUP.start_login() if action=='login' else SETUP.answer(payload) if action=='answer' else SETUP.configure_source(payload) if action=='source' else SETUP.share(payload)
                self.reply_json(result);return
            if self.path.startswith('/api/gumroad/'):
                action=self.path.rsplit('/',1)[1]
                if not self.store.config().get('gumroad_beta_enabled') and action!='stop':
                    raise ValueError('Enable the Gumroad beta in Configuration first.')
                from app import mmf_release_prepare as prepare, mmf_release_upload as upload, mmf_release_flow as flow
                if action=='release':result=flow.start(GUMROAD,payload)
                elif action=='finish':result=prepare.finish_manually(GUMROAD,payload)
                elif action=='released':result=prepare.confirm_released(GUMROAD,payload)
                elif action=='upload':result=upload.start(GUMROAD,payload)
                elif action in ('prepare','images'):result=prepare.start_images(GUMROAD,payload,from_mmf=action=='images')
                elif action=='package':result=prepare.start(GUMROAD,payload)
                else:result=(GUMROAD.refresh_creators() if action=='creators' else GUMROAD.login(payload) if action=='login' else GUMROAD.save(payload) if action=='save' else GUMROAD.stop() if action=='stop' else GUMROAD.start(action,due=payload.get('due') is True,release=payload.get('release_key')))
                self.reply_json(result);return
            if self.path=='/api/mmf/release':
                from app.mmf_release_flow import start
                self.reply_json(start(MMF,payload));return
            if self.path=='/api/mmf/finish':
                from app.mmf_release_prepare import finish_manually
                self.reply_json(finish_manually(MMF,payload));return
            if self.path=='/api/mmf/released':
                from app.mmf_release_prepare import confirm_released
                self.reply_json(confirm_released(MMF,payload));return
            if self.path=='/api/mmf/upload':
                from app.mmf_release_upload import start
                self.reply_json(start(MMF,payload));return
            if self.path in ('/api/mmf/prepare','/api/mmf/images','/api/mmf/package'):
                from app.mmf_release_prepare import start, start_images
                self.reply_json(start_images(MMF,payload,from_mmf=self.path.endswith('/images')) if self.path.endswith(('/prepare','/images')) else start(MMF,payload));return
            if self.path.startswith('/api/mmf/'):
                action=self.path.rsplit('/',1)[1]
                result=(MMF.refresh_creators() if action=='creators' else MMF.login(payload) if action=='login' else MMF.save(payload) if action=='save' else MMF.stop() if action=='stop' else MMF.start(action,due=payload.get('due') is True,release=payload.get('release_key'),check_scope=payload.get('check_scope','recent')))
                self.reply_json(result);return
            if self.path.startswith('/api/collages/'):
                action=self.path.rsplit('/',1)[1]
                if action=='set':
                    from app.collage_sets import finalize
                    selected_release=self.collages.release(payload.get('release_id'))
                    selected_batch=selected_release.get('batch')
                    if selected_batch:
                        from app.release_batches import collage_context
                        provider=selected_batch['provider']
                        if provider not in ('mmf','gumroad'):raise ValueError('Choose a supported release provider.')
                        collage_context(MMF if provider=='mmf' else GUMROAD,selected_release['folder'],selected_release['month'],selected_batch['id'])
                    result=finalize(self.collages,payload)
                elif action=='auto-fill':
                    from app.collage_auto import start
                    result=start(self.collages,payload)
                elif action=='open':
                    context=images=None
                    if payload.get('batch'):
                        from app.release_batches import collage_context
                        provider=payload.get('provider')
                        if provider not in ('mmf','gumroad'):raise ValueError('Choose a supported release provider.')
                        context,images=collage_context(MMF if provider=='mmf' else GUMROAD,payload.get('folder'),payload.get('month'),payload['batch'])
                    result=self.collages.index(payload.get('folder'),payload.get('month'),context,images)
                elif action=='selection':result=self.collages.save_selection(payload)
                elif action=='layout':result=self.collages.layout(payload)
                elif action=='preview':result=self.collages.preview(payload)
                else:result=self.collages.start_export(payload)
                self.reply_json(result);return
            if self.path.startswith('/api/servers/'):
                with (self.root/'data/operation.lock').open('a') as operation:
                    fcntl.flock(operation,fcntl.LOCK_EX)
                    queue=self.store.queue()
                    if queue['active'] or queue['organizer_active']:raise FileExistsError('Wait for the current Telegram task to finish.')
                    if self.path.endswith('/retest'):
                        self.store.atomic_write(self.root/'data/telegram-server-speeds.json',{})
                    else:
                        client=TelegramCLI(root=self.root)
                        try:client.refresh_servers()
                        finally:client.close()
                    self.reply_json(server_view(self.root));return
            if self.path=='/api/availability/check':
                self.reply_json(AVAILABILITY.start(force=payload.get("force") is True));return
            if self.path.startswith('/api/organizer'):
                organizer=Organizer(self.store)
                if self.path.endswith('/confirm-match'):
                    self.reply_json(organizer.confirm_name_match(payload));return
                if self.path.endswith(('/apply','/resume','/repair')):
                    self.reply_json(start_application(self.store,payload,resume=self.path.endswith(('/resume','/repair')),repair=self.path.endswith('/repair')));return
                self.reply_json(organizer.start(payload) if self.path.endswith('/preview') else organizer.stop());return
            result=(self.store.runs.start(payload) if self.path=='/api/run' else self.store.runs.resume(payload) if self.path=='/api/run/resume' else self.store.runs.ignore_corrupt(payload) if self.path=='/api/run/ignore' else self.store.runs.stop() if self.path=='/api/stop' else self.store.save_config(payload) if self.path.endswith('config') else self.store.save(payload))
            if self.path=='/api/config' and SETUP.setup_required:(self.root/'data/setup-settings-reviewed').touch(mode=0o600)
            self.reply_json(result)
        except subprocess.TimeoutExpired:
            self.reply_json({'error':'The connection timed out. Check network access and try again.'},504)
        except FileExistsError as error:
            self.reply_json({'error':str(error)},409)
        except ShareResolutionRequired as error:
            self.reply_json({'error':str(error),'code':'nas_resolution_required'},400)
        except (ValueError,TypeError,CLIError,DeliveryError) as error:
            self.reply_json({'error':str(error)},400)
        except OSError:
            message='Could not read or save collage files. Check the download folder and reopen the release.' if self.path.startswith('/api/collages/') else 'Could not save subscriptions. Existing settings were preserved.'
            self.reply_json({'error':message},500)

    def end_headers(self):
        self.send_header("Cache-Control", "private, max-age=300" if urlsplit(self.path).path=='/api/artist-profiles/image' else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

if __name__ == "__main__":
    bind = os.environ.get("TELEGRAM_STL_BIND", "127.0.0.1")
    if bind not in ("127.0.0.1", "0.0.0.0"):
        raise ValueError("Unsupported web server bind address.")
    ThreadingHTTPServer((bind, int(os.environ.get("TELEGRAM_STL_PORT","6093"))), Handler).serve_forever()
