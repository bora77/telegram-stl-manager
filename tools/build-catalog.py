#!/usr/bin/env python3
"""Build a local, searchable review page and CSV from the captured TOC."""
import csv
import html
import json
import re
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.source_scope import load_source
from app.creator_tags import normalize_catalog, sync_database

root = Path(__file__).resolve().parent.parent
roadmap = (root / 'ROADMAP.md').read_text()
upcoming = ''.join('<li><strong>' + html.escape(title) + '</strong><span>' + html.escape(description) + '</span></li>'
    for title, description in re.findall(r'^- \[ \] \*\*(.+?)\*\* — (.+)$', roadmap, re.M))
if not upcoming:upcoming = '<li>No upcoming features announced.</li>'
history = []
for block in re.split(r'^## ', (root / 'CHANGELOG.md').read_text(), flags=re.M)[1:]:
    title, _, body = block.partition('\n')
    notes = re.findall(r'^- (.+)$', body, re.M)
    if notes:
        history.append('<article class="version-entry"><h3>' + html.escape(title.strip()) + '</h3><ul>'
                       + ''.join('<li>' + html.escape(note) + '</li>' for note in notes) + '</ul></article>')
history_html=''.join(history[:4])
if len(history)>4:
    history_html+='<details class="older-releases"><summary>Older releases ('+str(len(history)-4)+')</summary>'+''.join(history[4:])+'</details>'
version=(root/'VERSION').read_text().strip()
if not re.fullmatch(r'\d+\.\d+\.\d+',version):raise ValueError('Invalid application version.')
catalog = json.loads((root / "data/creators.json").read_text())
normalize_catalog(catalog)
sync_database(root,catalog)
inventory = json.loads((root / "data/incoming-folders.json").read_text())
if catalog['creators']:
    source = load_source(root)
    if any(r.get('within_approved_group') and source.topic_id(r.get('topic_url')) is None for r in catalog['creators']):
        raise ValueError('A creator is outside the privately configured source.')
with (root / "data/creators.csv").open("w", newline="") as stream:
    writer = csv.writer(stream)
    writer.writerow(["creator", "status", "tags", "topic_url", "approved_group", "ocr_confidence", "needs_review"])
    for r in catalog["creators"]:
        writer.writerow([r["name"],r.get("status", ""),", ".join(r.get("tags", [])),r["topic_url"],r["within_approved_group"],r.get("ocr_confidence", ""),r.get("needs_review", False)])
template = r'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Telegram STL manager · Subscriptions &amp; Downloads</title><link rel="icon" href="/favicon.svg" type="image/svg+xml">
<style>
*{box-sizing:border-box}body{margin:0;background:#f6f5f9;color:#272332;font:15px system-ui,sans-serif}main{max-width:1440px;margin:48px auto;padding:0 24px}h1{font-size:32px;margin:8px 0}.eyebrow{color:#7651a6;font-weight:700;letter-spacing:.08em;font-size:12px}p{color:#65606e;line-height:1.6}.filters{display:flex;gap:14px;flex-wrap:wrap;margin:28px 0 18px}label{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#655f70}input,select{font:inherit;font-size:15px;border:1px solid #d8d3e0;border-radius:8px;padding:11px;background:white;color:#272332}input{min-width:300px}.table{overflow:auto;background:white;border:1px solid #e3dfe9;border-radius:12px}table{width:100%;border-collapse:collapse;text-align:left}th,td{padding:14px 18px;border-bottom:1px solid #eeeaf2;vertical-align:top}th{font-size:12px;color:#706879;background:#fbfaff}td:first-child{font-weight:600}small{display:block;color:#807787;font-weight:400;margin-top:5px}a{color:#754aaf}summary{cursor:pointer;font-size:12px;color:#706879;font-weight:400;margin-top:8px}code{display:block;font-size:11px;margin-top:8px;overflow-wrap:anywhere;max-width:300px}.badge{white-space:nowrap;font-size:12px}.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:7px}.active_covered{background:#26a85b}.active_not_covered{background:#df5b45}.on_hiatus{background:#69879b}.finished{background:#8b8493}#count{font-size:13px;color:#706879;margin:15px 0}.notice{border-left:3px solid #ae91d0;padding:8px 14px;background:#efebf6;font-size:13px}button{padding:9px 14px;border:1px solid #d8d3e0;border-radius:7px;background:white;cursor:pointer}nav{display:flex;gap:14px;align-items:center;justify-content:flex-end;margin:18px 0}
</style>
<script>(()=>{const update=()=>document.documentElement.dataset.artistView=String(location.hash==='#artists');update();window.addEventListener('hashchange',update)})();</script>
<style>html[data-artist-view=true] #queue-view,html[data-artist-view=true] #availability,html[data-artist-view=true] #mmf-download-controls,html[data-artist-view=true] #mmf-releases{display:none!important}</style>
<main class="app-main">__APP_LAYOUT__
<section id="artists-view" aria-labelledby="artists-tab" hidden>
<div class="artist-controls">
<div class="filters"><label>Search creators<input id="search" type="search" placeholder="Creator name"></label><label>Subscription<select id="subscription-filter" disabled><option value="">All creators</option><option value="subscribed">Subscribed</option><option value="not_subscribed">Not subscribed</option></select></label><div class="tag-filter"><span id="tag-filter-label">Tags</span><details id="tag-picker"><summary id="tag-summary" aria-labelledby="tag-filter-label tag-summary">All tags</summary><div class="tag-menu"><input id="tag-search" type="search" placeholder="Find a tag" aria-label="Find a tag"><div class="tag-menu-heading"><small>Match any selected tag</small><button id="clear-tags" type="button">Clear</button></div><div id="tag-options" role="group" aria-label="Artist tags"></div><small id="tag-empty" hidden>No matching tags</small></div></details></div></div>
<div class="subscription-toolbar"><div><span id="selected-count"></span><small id="saved-summary"></small></div><div class="subscription-buttons"><button id="save-subscriptions" disabled>Save subscriptions</button></div></div>
<style>#save-status.save-error{color:#a12632;background:#fff0f1;border:1px solid #e4acb3;border-left:5px solid #bd283b;border-radius:8px;padding:12px 16px;font-weight:600;overflow-wrap:anywhere}</style>
<p id="save-status" aria-live="polite"></p><datalist id="incoming-folders"></datalist>
</div>
<style>
.artist-controls{background:white;border:1px solid #e3dfe9;border-radius:16px;padding:24px;margin:24px 0}
.artist-controls .filters{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;align-items:start;margin:0}
.artist-controls label{min-width:0;gap:8px;font-size:13px}
.artist-controls input,.artist-controls select{width:100%;min-width:0;height:44px;padding:11px 14px;font-size:14px}
.artist-controls .subscription-toolbar{margin-top:20px;padding:0;background:transparent;border-radius:0}
.subscription-buttons{display:flex;flex-wrap:wrap;gap:12px}
.artist-controls button{height:44px;padding:11px 14px;font-size:14px}
.artist-controls button:disabled,#save-subscriptions:disabled{background:#f3f1f6;color:#908896;border-color:#e3dfe9;cursor:default}
.artist-controls #save-status:empty{display:none}
.tag-filter{min-width:0;font-size:13px;color:#655f70}.tag-filter>span{display:block;margin-bottom:8px}.tag-filter details{position:relative}.tag-filter summary{display:flex;align-items:center;justify-content:space-between;height:44px;margin:0;border:1px solid #d8d3e0;border-radius:8px;padding:11px 14px;font-size:14px;background:white;color:#272332;list-style:none}.tag-filter summary:after{content:"▾"}.tag-filter summary::-webkit-details-marker{display:none}.tag-menu{position:absolute;z-index:20;top:50px;left:0;right:0;min-width:240px;padding:14px;background:white;border:1px solid #d8d3e0;border-radius:12px;box-shadow:0 8px 24px #30204022}.tag-menu-heading{display:flex;justify-content:space-between;align-items:center;gap:8px;margin:8px 0}.tag-menu-heading small{margin:0}.artist-controls #clear-tags{height:30px;padding:4px 10px}#tag-options{max-height:280px;overflow:auto}.artist-controls .tag-option{display:flex;flex-direction:row;align-items:center;gap:9px;padding:7px 2px;font-size:14px;cursor:pointer}.artist-controls .tag-option input{width:18px;height:18px;min-width:18px;padding:0;margin:0}.tag-option span{flex:1}.tag-option small{margin:0}.tag-option:has(input:checked){color:#654091;font-weight:600}

.subscription-toggle{position:relative;display:inline-flex;align-items:center;width:48px;height:44px;vertical-align:middle;cursor:pointer}
.subscription-toggle input[type=checkbox]{position:absolute;inset:0;width:100%;height:100%;margin:0;padding:0;opacity:0;cursor:pointer}
.subscription-track{position:relative;display:block;width:48px;height:28px;border:1px solid #aaa0b5;border-radius:999px;background:#b7aebe;pointer-events:none}
.subscription-track:before{content:"";position:absolute;top:2px;left:2px;width:22px;height:22px;border-radius:50%;background:white;box-shadow:0 1px 3px #27233230}
.subscription-toggle input:checked+.subscription-track{background:#7651a6;border-color:#7651a6}
.subscription-toggle input:checked+.subscription-track:before{transform:translateX(20px)}
.subscription-toggle input:focus-visible+.subscription-track{outline:2px solid #7651a6;outline-offset:3px}
@media(max-width:850px){.artist-controls{padding:20px}.artist-controls .filters{grid-template-columns:1fr}}
</style>
<div id="count" aria-live="polite"></div><div class="table"><table><thead><tr><th>Subscribe</th><th>Creator</th><th>Creator folder</th><th>Download scope</th><th class="artist-info-heading">Info</th></tr></thead><tbody id="rows"></tbody></table></div><nav><button id="previous">Previous</button><span id="page"></span><button id="next">Next</button></nav>
</section>
__QUEUE__
<style>[hidden]{display:none!important}input[type=checkbox]{min-width:0;width:18px;height:18px;accent-color:#7651a6}section{margin:40px 0}.subscription-toolbar{display:flex;gap:16px;align-items:center;justify-content:space-between;flex-wrap:wrap;background:#eeE8f5;border-radius:12px;padding:16px 20px}.table input[type=text]{min-width:200px;width:100%}.table select{width:100%;min-width:220px}.table input[type=month]{min-width:180px;width:100%;margin-top:8px}.table td:nth-child(2){min-width:250px}.table td:nth-child(3){min-width:270px}.table small{max-width:350px;overflow-wrap:anywhere}.table input:disabled,.table select:disabled{background:#f8f7fa;color:#908896}.changed{color:#936217}</style>
</main><script id="catalog-data" type="application/json">__DATA__</script><script id="folder-data" type="application/json">__FOLDERS__</script><script>__RULES__</script><script>
const catalog=JSON.parse(document.getElementById('catalog-data').textContent);
const inventory=JSON.parse(document.getElementById('folder-data').textContent);
for(const folder of inventory.folders)document.getElementById('incoming-folders').append(new Option(folder,folder));
const all=catalog.creators.filter(r=>r.within_approved_group).sort((a,b)=>a.name.localeCompare(b.name));
const search=document.getElementById('search');
let offset=0,filtered=[];let serverReady=false,serverRevision=0,configRevision=0,saving=false;let savedSubscriptions=[];
let selected={};try{const saved=JSON.parse(localStorage.getItem('telegram-stl-selection')||'{}');if(saved&&typeof saved==='object'&&!Array.isArray(saved))for(const [url,r] of Object.entries(saved))if(r&&typeof r==='object')selected[url]=SelectionRules.migrate(r,inventory)}catch{}
__CREATORVIEW__
__DASHBOARD__
__TABS__
</script></html>'''
def app_layout(page):
    layout = (root / 'templates/app-layout.html').read_text()
    layout = layout.replace('__QUEUE_HREF__', '#queue' if page == 'queue' else '/')
    layout = layout.replace('__ARTISTS_HREF__', '#artists' if page == 'queue' else '/#artists')
    layout = layout.replace('__TASK_NOTIFICATIONS__', (root / 'web/task-notifications.js').read_text())
    library=root/'assets/artist-profiles/index.json'
    revision=str(library.stat().st_mtime_ns) if library.exists() else '0'
    layout = layout.replace('__ACTIVITY_CONTROL__',(root/'web/activity-control.js').read_text())
    layout = layout.replace('__ARTIST_PROFILES__', (root / 'web/artist-profiles.js').read_text().replace('__ARTIST_LIBRARY_REVISION__',revision))
    for name in ('queue', 'artists', 'organize', 'collages', 'config', 'mmf', 'gumroad'):
        layout = layout.replace('__CURRENT_' + name.upper() + '__', 'aria-current="page"' if name == page else '')
    return layout


def write_page(name, content):
    content=content.replace('</main>', f'<footer class="app-copyright">v{version} '+(root/'templates/update-footer.html').read_text()+' · <a href="/whats-new">What’s new &amp; upcoming</a> · Copyright © 2026 trumphater77</footer></div></main>')
    # The running server always sees a complete page; no restart is needed.
    pages=root/'data/pages';pages.mkdir(parents=True,exist_ok=True)
    temporary = pages / (name + '.tmp')
    temporary.write_text(content)
    temporary.replace(pages / name)


def collage_gallery():
    return (root/'templates/collage-gallery.html').read_text().replace('__GALLERY_VIEW__',(root/'web/collage-gallery.js').read_text())

def telegram_preview():
    return (root/'templates/telegram-preview.html').read_text().replace('__TELEGRAM_PREVIEW_VIEW__',(root/'web/telegram-preview.js').read_text())

def history_panel(source):
    return (root/'templates/history-panel.html').read_text().replace('__HISTORY_SOURCE__',source).replace('__HISTORY_VIEW__',(root/'web/history-view.js').read_text()).replace('__COLLAGE_GALLERY__',collage_gallery())

def gumroad_page():
    template=(root/'templates/mmf.html').read_text()
    template=re.sub(r'<button[^>]*data-auto-download="mmf".*?</button>','',template)
    template=re.sub(r'<small[^>]*data-auto-download-status="mmf".*?</small>','',template)
    view=(root/'web/mmf-view.js').read_text()
    # Provider-specific strings are rendered before the shared navigation is inserted.
    def adapt(value):
        return (value.replace('MyMiniFactory · Shared with me, Tribes and Frontiers','Gumroad · Purchased library')
                .replace('https://www.myminifactory.com/library','https://gumroad.com/library')
                .replace('MyMiniFactory','Gumroad').replace('MMF','Gumroad').replace('mmf','gumroad'))
    return adapt(template).replace('__APP_LAYOUT__',app_layout('gumroad')).replace('__Gumroad_VIEW__',adapt(view)).replace('__HISTORY_PANEL__',history_panel('GUMROAD'))


pages = {
    'gumroad.html': gumroad_page(),
    'catalog.html': template.replace("__DATA__", json.dumps(catalog, ensure_ascii=False).replace("<", "\\u003c"))
        .replace("__FOLDERS__", json.dumps(inventory, ensure_ascii=False).replace("<", "\\u003c"))
        .replace("__RULES__", (root / "web/selection-rules.js").read_text())
        .replace("__QUEUE__", (root / "templates/queue-panel.html").read_text().replace('__HISTORY_PANEL__',history_panel('Telegram')))
        .replace("__DASHBOARD__", (root / "web/dashboard.js").read_text())
        .replace("__CREATORVIEW__", (root / "web/creator-view.js").read_text())
        .replace("__TABS__", (root / "web/tabs.js").read_text())
        .replace("__APP_LAYOUT__", app_layout('queue')),
    'mmf.html': (root / 'templates/mmf.html').read_text().replace('__APP_LAYOUT__', app_layout('mmf')).replace('__MMF_VIEW__', (root / 'web/mmf-view.js').read_text()).replace('__HISTORY_PANEL__',history_panel('MMF')),
    'configuration.html': (root / 'templates/configuration.html').read_text().replace('__LOCAL_CLEANUP__',(root/'web/local-cleanup.js').read_text()).replace('__APP_LAYOUT__', app_layout('config')),
    'whats-new.html': (root / 'templates/whats-new.html').read_text().replace('__APP_LAYOUT__', app_layout('news')).replace('__UPCOMING_FEATURES__', upcoming).replace('__VERSION_HISTORY__', history_html),
    'organizer.html': (root / 'templates/organizer.html').read_text().replace('__APP_LAYOUT__', app_layout('organize')).replace('__RULES__', (root / 'web/selection-rules.js').read_text()).replace('__COLLAGE_GALLERY__',collage_gallery()).replace('__TELEGRAM_PREVIEW__',telegram_preview()).replace('__ORGANIZER_GALLERY__',(root/'web/organizer-gallery.js').read_text()),
    'collages.html': (root / 'templates/collages.html').read_text().replace('__APP_LAYOUT__', app_layout('collages')).replace('__COLLAGE_VIEW__', (root / 'web/collage-view.js').read_text()),
}
for name, content in pages.items():
    write_page(name, content)
print(f"Built {len(pages)} pages with shared navigation and data/creators.csv with {len(catalog['creators'])} records.")

configuration=root/'data/pages/configuration.html'
configuration.write_text(configuration.read_text().replace('__FIRST_RUN__',(root/'templates/first-run.html').read_text().replace('__SETUP_VIEW__',(root/'web/setup-view.js').read_text())))
