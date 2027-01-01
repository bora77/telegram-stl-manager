# Prompt for an AI agent: install Telegram STL Manager

Telegram downloads automatically create missing square collage sets from extracted
images after an artist/month completes. This reuses the organizer's Auto-fill and
the selected processing device; no extra dependency or configuration is needed.
Existing collages and manual drafts are preserved. Stop/Resume keeps partial
collage work and completed downloads; collage errors are reported without deleting
or redownloading successful archives.

MMF and Gumroad share a persistent upload queue. Waiting entries show their position
and may prepare archives in one separate lane while the upload lane handles
another release. Uploads and bot conversations stay sequential. A platform's
existing download/preparation task must finish before its next preparation starts.
Failures pause new uploads; an independent operation already running may finish.
Workflows include preparation plus bot delivery when submitted with **Release through bot**
or **Build and upload**. These actions can be queued while other work runs
and can be removed. After failure or server restart, the user must resume waiting
uploads manually and review partially sent attempts before separately re-uploading
them. Closing the browser does not stop an active upload worker. Do not resume or
upload content as an installation test without explicit authorization.

Reviewed against the current source and Docker update workflow on **2026-11-26**.
Always use the instructions bundled with the selected release; a source checkout
can contain newer work than the latest downloadable package.

Copy the prompt below into an agent with terminal/filesystem access on the
**destination machine**. Supply the release package or repository and its
`INSTALL.md`; Docker users also need `docker/README.md` (the Docker package's
`README.md`). Leave unknown preferences blank. Never include passwords, login
codes, QR tokens, session files or private account data in the prompt.
Local maintainer instructions and internal TODO files are not shipped. Use this
prompt and the selected package's INSTALL.md for installation.

Project: https://github.com/bora77/telegram-stl-manager
Latest release: https://github.com/bora77/telegram-stl-manager/releases/latest

---

Install the existing Telegram STL Manager on this machine. Follow the matching
release's `INSTALL.md` and packaged instructions. This is installation and
configuration, not a request to rewrite the application. Prefer the packaged
installer over a source build. Complete all independent setup, let me perform
required local login/admin steps, and verify the installation.

My preferences:

- Release: [latest stable release, or a specified version/package].
- Operating system and architecture: [detect if unspecified].
- Installation: [new installation, or update an existing installation].
- Download destination: [local folder, or network share and folder].
- Optional MyMiniFactory: [disabled unless requested].
- Existing data: [preserve current settings/history, or a supplied backup].

I authorize installing the required software for the chosen route and checking
my destination using a uniquely named temporary test directory. Reuse answers
already supplied. Ask for missing information, local administrator/login steps,
or a reboot that could interrupt other work. Do not ask me to paste secrets into
chat. Do not uninstall, reset, delete a data volume or replace existing private
state to fix an installation error.

## 1. Choose the correct route

Use the OS-specific launcher names: Install/Start/Stop/Update-Windows.cmd on
Windows, Install/Start/Stop/Update-Linux.sh on Linux, and
Install/Start/Stop/Update-macOS.command on macOS. Generic Docker names and the
separate Windows Update ZIP remain compatibility interfaces for older updaters.
Never remove them from an existing installation merely to tidy its directory.

**Windows Intel/AMD x64 — default for Windows testers**

- New installation: obtain `Telegram-STL-Manager-Windows.zip` from the official
  release, verify its published checksum, and extract the entire ZIP into a new
  folder. Double-click `Install-Windows.cmd` as the normal Windows user. It requests
  administrator approval automatically; no manual right-click elevation is
  needed. I must approve the Windows prompt.
- The installer enables WSL when necessary, downloads/imports its own Ubuntu
  environment named `TelegramSTL`, installs dependencies and creates shortcuts.
  If a reboot is required, coordinate it with me; setup continues at sign-in.
  Do not separately install Ubuntu, create a Linux user, edit fstab, build Go,
  install Python or install a database/web-server service for this route.
- This is a Windows launcher backed by WSL2, not a native Windows executable.
  Preserve unrelated WSL distributions and global settings. The package is an
  unsigned test build. Do not disable Windows security protections.
- Keep installation output visible. Leave `support/` intact and do not run its
  internal scripts directly. After installation completes, close leftover
  Welcome to WSL and completed installer PowerShell windows.
- Use the desktop shortcut to start the app. Its tray icon keeps the server
  running without an open PowerShell window. Double-click the tray icon to open
  the browser; right-click for View logs or Stop and exit. The icon may be under
  the notification-area arrow. Start the shortcut again after restarting the PC.
- Existing installation: use the app's optional updater, or the separate
  `Telegram-STL-Manager-Windows.zip` and `Update-Windows.cmd`, as described below. Do not
  run a reset or treat an update as a fresh installation.

**Linux and macOS — Docker package**

- Use `Telegram-STL-Manager-Docker.zip` for both platforms. There is no separate
  user-facing native Linux installer. The Linux runtime tarball is an internal
  Windows/WSL payload or maintainer tool, not the default Linux installation.
- Use Update-Linux.sh or Update-macOS.command for guided updates after installation. Never expose the host Docker socket
  or enable privileged mode to implement updates.

- Use the Docker tester package and its guide. macOS uses Docker Desktop;
  Linux uses Docker Engine with Compose. Obtain missing releases from the
  maintainer rather than inventing an image name or downloading an unrelated app.
- Run `bash Install-Linux.sh` on Linux or `Install-macOS.command` on macOS; choose a writable host folder,
  and allow required Docker folder access. Keep `/downloads` as the app's base;
  it maps to that chosen host folder. The package builds the required runtime.
- Keep build output visible. Closing the attached log window does not stop the
  container; use `Stop-Linux.sh` or `Stop-macOS.command`. Preserve the active named volume recorded in
  `support/data-volume.txt` (initially `telegram-stl-manager-data`) and retained
  rollback volumes. Never use `docker compose down --volumes` for an update.
- Mount network shares on the host before passing them to Docker. Confirm the
  share is actually connected. Do not represent Mac/ARM or NAS behavior as
  tested on this machine unless it has been verified here.

**Source installation — only when explicitly requested for development**

Maintainer manifests are in `tools/source-manifest.json` and `tools/distribution.json`.
The bundled Windows/WSL runtime starts through `tools/start-runtime.sh`; normal
users should use the OS-specific package launchers rather than these internal files.

Follow the source-build sections of `INSTALL.md`, including the matching Python,
Pillow, pinned pypdf, Go, custom Telegram CLI and 7-Zip/RAR requirements. Preserve
`.tools/tdl-stl/src`, `.tools/tdl-stl/gotd`, workspace/lockfiles and licenses; a
stock tdl binary is not a substitute. Use `tools/build-tdl.sh`. Check actual RAR
decoding, not just archive listing. Use `tools/init-local.py` and
`tools/build-catalog.py`, then `python3 -m app.catalog_server`. Do not build or
install these components separately when the selected package already includes
them. Do not install OCR, VNC, Telegram Desktop or an AI API as dependencies.
When updating a source checkout, rebuild the custom CLI as well as updating Python
code. Upload verification relies on the native binary's sent-message receipts.
The organizer's on-demand Telegram image picker needs that CLI's preview-media
support too. It uses the existing account; no AI, Telegram Desktop or screenshot
dependency is needed. Images are imported only after explicit user selection.

## 2. Complete setup in the browser

Open `http://127.0.0.1:6093` in the normal host browser. A fresh installation
allows only Configuration until setup is complete:

1. Connect my own Telegram account using the app's login workflow. I enter any
   code or password locally; never expose session files or authentication data.
2. Configure my private Table of Contents/source and import its artist catalog
   through the UI. Explain that the TOC is the artist-index message with links
   to artist topics. Help me find it in pinned messages or a Table of Contents,
   TOC or Index topic. I copy the message link by right-clicking (or pressing
   and holding on a phone), paste it into Configuration, then click Import
   artists. Use the index message, not a group invite or individual artist topic.
   If it cannot be found or its link copied, ask the group administrator; my
   connected account must already have access.
   No Telegram group or catalog is built in. Do not enumerate,
   join, message or scrape other chats as an installation test.
3. Choose Local folder or Network share. Windows accepts local Windows paths;
   a mapped network drive is **not** a local disk, regardless of its drive
   letter. Use Network share and the UNC path for NAS storage. Enter credentials
   locally in Configuration. Do not assume a particular server, username or
   mount point. For Docker, follow its host-mount procedure instead.
4. Follow the four setup steps: Telegram & artists → Storage settings →
   Preferences → Review & finish. Click Save and review in Preferences, then
   Finish first-time configuration on the final page. Resolve every missing
   or unsaved setting listed there using its link back to the relevant step.
   Other pages stay locked until validation passes. MMF is optional,
   hidden by default; connect that account if I choose to enable it.

Keep application state, SQLite and staging in the package-managed Linux
filesystem or Docker volume. Do not move them onto the network destination.
Preserve destination identity checks, verified delivery and no-overwrite
protection. Test writes only in a disposable test directory, never against real
creator files. Never delete the configured download destination during setup,
update, troubleshooting or uninstall.

## 3. Verify normal operation without starting content jobs

**Configuration → Processing** must default to **This machine**. The optional processing
worker is a separate manual installation, documented in `docs/PROCESSING-WORKER.md`.
Do not install or pair one unless requested. Never include a pairing key, worker
settings, account sessions or NAS credentials in a public package. Windows workers
use the dedicated `TelegramSTLWorker` distro and normal administrator prerequisite
approval; do not reuse the manager distro or an unrelated SSH/tunnel account.
Input storage must be external/shared, scratch storage local, and versions matched.
No unattended startup task or listening network port is needed. Windows setup
configures visibly, then starts a tray worker with Start, Pause, Resume, logs and
Stop and exit; ordinary console windows may be closed afterward. Linux's manual
launcher remains foreground. Heavy archive/image extraction, mesh conversion,
file cleaning, collage analysis/thumbnails/previews/rendering and compression use
the selected worker. Account access, queue control, delivery and history stay on
the manager. Test with fixtures, not real user archives. Verify the worker protocol
and capabilities before enabling it; never silently change the user's device or
fallback preference. Standard local installations remain unaffected.
Verify automatic image concurrency respects CPU affinity/container quota and
available memory, allowing available CPUs at background priority. Do not change 7-Zip's
separate compression-thread setting or add P-core affinity configuration.
The tray must show Ready with no jobs and update promptly after job completion.
With remote processing selected, validate that content hashing and image-header
checks execute on the worker. The manager authenticates proof metadata and owns
file moves/database commits. Deferred image publication must verify the whole
batch before publishing, and must preserve sources on failure. Only explicit
local fallback may compute content checks locally. Apply folder must never widen
to the entire artist or include another folder during Resume.
Verify organizer extraction-ahead work is bounded and confined to the current
approved plan. It must not move files or write download history ahead of the main
organizer. Stop must cancel pending work, and Resume may reuse completed results
only after input identities and output hashes validate. Never resume a real user's
stopped organizer as an installation test.
Installed workers receive matching code-only updates from their paired manager
when idle, with signed offers, checksum validation, import checks and rollback.
Preserve pairing/share/scratch/pause settings. Do not copy raw development trees
as updates: package builders generate the reviewed bundle. Source checkouts must
not auto-update. New runtime dependencies or bootloader changes require an
explicit runtime ABI increment and a new installer, never remote sudo commands.
The tray provides an opt-out; ordinary updates refresh its code and app icon too.

The optional remote processing worker is Beta. Organize folders is no longer Beta.
Verify the organizer page loads using fixtures only; do not Apply
changes to existing user archives as an installation test.
Organizer status, Stop/Resume and results are independent of download/MMF queues.
Telegram availability checks may run while organizing; preserve release-level
file locks and the requirement that all workers be idle for an application update.
Its optional **Create missing collages** checkbox (Apply or Resume, default off)
saves square collage sets using the same Auto-fill grouping as the editor:
multi-image models get dedicated collages; single-image models share overviews,
up to nine images each. Existing collages and manual drafts are preserved. Missing images and
collage errors are reported separately; Resume retries failures without repeating
completed archive work. Do not enable or run it against user files as a setup test.

**All Beta features are for testers only: they are incomplete and buggy, and should not be relied on for regular use.**


- Confirm the web page loads and the displayed version matches the chosen
  release. Verify Telegram Queue/Artists, Organize folders, Collages and
  Configuration; MMF navigation appears only if Show MyMiniFactory is enabled under Configuration → Subscriber Distribution channels.
- MMF supports Shared with me, Tribes and Frontiers archive downloads.
  Routine scans check the current release month and five preceding months.
  **Check older releases** checks earlier dated releases manually. Historical
  detections require a manual download action even when Auto-download is enabled.
  Older cached listings/history are retained. Undated and ongoing welcome/reward
  collections stay in routine checks; explicitly dated older collections age out.
  Library metadata still refreshes; older per-model file-list requests are skipped.
  Release types distinguish monthly releases, welcome packs and ongoing loyalty
  or named collections. Addenda require their own batch collage or single image.
  Queue links scope the editor to the new file versions; shared galleries need
  review. Eve uses its Loyalty category for loyalty rewards, creating or appending
  according to the bot's reply. Other named collections use the release channel
  or Custom bot flow. No additional dependency is required.
  Loyalty retries replace incompatible old channel uploads once with Eve's
  canonical creator/Loyalty filename and caption. Correct uploads are reused;
  local archive names remain unchanged. Format rejections appear directly.
  Channel-only loyalty uploads use the same naming, resolving and caching creator
  spelling from Eve's replies/menu without sending files or publishing a release.
  MMF's month-limited scope uses each file's last-updated date, not its release
  name. Late additions to old collections qualify; folder placement keeps the
  original release. Undated files are flagged and require All (archiving).
  Out-of-scope download history is retained but hidden from the queue. Opening
  MMF Artists refreshes creators directly from MMF, showing saved artists immediately
  and preserving unsaved selections. It does not start a file check or download. Frontier collections keep their names.
For Tribe deliveries without release metadata, the library delivery date supplies the month,
not the model creation date. Explicit release months take priority. A real Tribe
membership takes precedence over a duplicate Frontier entry for unrecorded files.
- Confirm saved configuration and any existing subscriptions/history survive.
  Fresh installations must contain no previous user's sessions or private data.
- Downloads default to manual; organization remains manual. Do not enable
  Auto-download without the user's request. Do not click Download detected,
  Resume, Apply, upload or publish as a test unless I authorize that actual
  content operation and scope. A download can process multiple subscriptions.
- Availability checks are metadata-only and triggered by an open browser at
  the configurable interval. They do not start downloads. Telegram and visible
  MMF queues have their own checks. Do not add cron, Task Scheduler or a daemon
  to perform recurring checks. Closing the browser does not stop a running job.
- Release folders use the application's current artist/month naming and retain
  named packs/bonuses. Images go in the release's flat `release_images` folder;
  do not introduce a different layout during installation.
- Keep localhost binding and Host/Origin checks. Do not expose the app to the
  LAN/Internet to work around browser access problems.
- Use temporary fixtures for any source-build tests. Report the tests actually
  performed; do not claim platforms, accounts or shares were verified otherwise.

## 4. Updates, recovery and diagnostics

Updates are optional. The app shows a modal once per new version containing all
release notes newer than the installed version, with Close and Remind me tomorrow.
The red Update available footer link reopens those notes; Update instructions
links to Configuration. Nothing installs automatically. Check for updates and
Install update are available in Configuration on managed Windows installations.
Public GitHub releases require no GitHub login or shared access token.

For an older version without the updater, download the official Windows ZIP,
verify its checksum, extract the entire ZIP into a new folder, then double-click
`Update-Windows.cmd` using the same normal Windows account and type UPDATE. Finish or
stop active jobs first. No administrator elevation, reset or reinstall is needed.
Keep the update window open until **Update complete: v...** appears. WSL's
**The operation completed successfully** is an intermediate message, not final
completion. The updater blocks competing app launches during file replacement,
backs up settings/sessions/history and restores the previous version if its
startup check fails. External download destinations are not removed.

If installation/update fails, read the actual error and inspect logs instead of
repeating destructive setup. Windows logs are under
`%LOCALAPPDATA%\TelegramSTLManager\logs`: startup folders contain `server.log`
and `server-errors.log`; update folders contain `update.log`. The tray's View
logs opens its startup log folder. After rollback, include both the failed
startup and restored startup logs when diagnosing. Keep private logs local;
share only relevant, reviewed excerpts, never backup archives or sessions.

On Linux/macOS Docker, use the host-side OS-specific Update launcher and preserve
state/volumes; older packages need the documented one-time manual upgrade. Do not
claim the Windows in-app installer applies there. Restore
user-supplied history backups only with the app stopped and existing state
backed up. Do not transplant unfinished jobs with machine-specific paths and
file identities onto another machine without the documented migration process.

Download history uses SQLite WAL mode. Keep app data on local storage. Back up through SQLite's backup API or copy the complete data directory with the app stopped; never copy only a live `.sqlite3` file or delete its `-wal`/`-shm` sidecars.

## 5. Hand over

Explain the persistent **All activities** switch at the top right: Off blocks new jobs and scheduled checks, and stops running work safely. Wait for OFF (not STOPPING) before disconnecting storage. On does not automatically resume paused jobs; use queue Resume controls. Keep the saved per-platform auto-download settings. The switch is application task control, not a system-wide firewall.

Telegram cache and processing staging can occupy separate mounts. The downloader handles `EXDEV` with a verified copy and durable staging receipt before removing the cache payload. For an older failed run, use updated code and Resume; do not weaken ownership/permission checks or duplicate credentials as a workaround.

Explain **Configuration → Local package cleanup** for old completed-package leftovers: Check reclaimable space, review the verified results, then Remove verified copies. The manager checks final destination archives and deletes only matching local packed copies. Never treat site caches, recovery backups or unfinished downloads as eligible. Future successful MMF/Gumroad packaging clears its own verified local packed copies automatically.

Explain **Mark release broken** when handling unrecoverable Telegram releases: after the run stops, it excludes the current unfinished upload identities for that artist/month from retries and future scans, retaining local files. It does not claim successful downloads or exclude newly uploaded replacements. Never mark a decoder crash as proof that the source archive is corrupt.

The saved run's **Skipped uploads → Allow retry** action restores an excluded upload without immediately starting downloads.

Telegram transfers stage files independently of extraction and delivery, including files from the same month. The waiting-file buffer uses disk space, not RAM: 10% of available local space, bounded to 8–100 GiB, with transfer/split-archive reservations and free-space checks still enforced.

Give me the installed version, browser URL, startup/stop method, download
location, verification results and any remaining local step. Explain how to
select artists and save subscriptions, check availability, and manually start
downloads. The finished app must work without an AI agent, Telegram Desktop or
an open Windows PowerShell window.

Make only changes necessary for installation. Keep account data, private source
links, catalogs and credentials out of Git and distributable packages. Use the
project's distribution allowlist and privacy check when packaging; never weaken
those checks to include local configuration.

Network-share paths may include a trailing backslash, as copied from Windows
Explorer. Connection errors appear directly below **Connect and use this folder**.
If connection fails, correct the details and retry; the entered password stays
in the form for that retry and is cleared after a successful connection.

NAS connection diagnostics distinguish hostname resolution, access denial,
unreachable hosts, timeouts and SMB compatibility errors without displaying
raw credential-bearing output. For a hostname-resolution error, retry with
the NAS LAN IP address. Windows updates refresh the installed NAS helper;
rollback restores the previous helper, while saved share credentials remain intact.

After a successful NAS connection, Configuration reloads and shows the saved
network path and username with a saved-share indicator. The password field
is intentionally blank; it is not returned to the browser.

On Windows, NAS connection first resolves the name inside WSL, then tries the
Windows resolver automatically if needed. If both fail, the connection form
asks for the NAS LAN IPv4 address and keeps the share and subfolder unchanged.
Automatically resolved names are looked up again on reconnect; they are not
permanently replaced by a cached IP. A manually entered IP is saved in the path.

On both Telegram and MMF artist pages, leaving a creator folder blank when
saving uses the artist’s name below the configured download base. Characters
that are invalid in folder names are made safe. Explicit folder choices are
preserved; saving subscriptions does not start downloads or create folders.

MMF release delivery is configured from **Make release** in MMF Queue. Choose
the configured Telegram release channel, a bot conversation, or Just mark as
finished. Bot delivery requires its @username and conversation settings; the Eve
quick flow covers this/last month and automatically selects the Welcome Pack
category for named Welcome Packs, for creators in its initial menu. Use Custom
conversation for other menus, older months or other named collections. See README.md,
“Choosing a release destination”, before configuring bot automation.

## Local collage Auto-fill

In the collage editor, **Auto-fill** analyzes images from the selected archive
filter (or the whole release) and creates collage cards. Multi-image model/sets
get dedicated collages with a featured lead image; single-image models share
overview cards. Each collage contains at most nine images. No AI service,
model download or additional dependency is
used. Analysis runs in a background worker with progress; repeated runs reuse
cached image measurements. Source archive/folder evidence and filenames guide
grouping. Group-shot filename hints take precedence for the featured image.
Without one, visual composition estimates several sizeable subjects and
deprioritizes fragmented parts sheets. If the evidence is weak, image quality
provides the fallback. These are heuristics, so review uncertain
choices under **Why these images?**. **Shuffle** changes alternatives and fallback
choices; **Undo auto-fill** restores the previous grid. The saved JPG changes only
when the user clicks **Save collage** or **Save selected collages**. Source files are not modified.
For a collage set, edit each card's model/set name, title and image labels, then
use **Save selected collages**. Only cards checked **Include in upload** enter
the saved upload set. Release delivery sends all selected collages before the
archives and forwards that same set to the bot; unrelated JPGs are excluded.

## Network interruptions and recovery

Telegram connection-engine closures also enter the bounded download retry flow.
An explicit Stop cancels recovery. Incomplete Telegram transfers retain a chunk
checkpoint across retries and restarts. Resume verifies the saved chunks and
requests missing or damaged ranges. Older partial files without a checkpoint
restart from zero. **Restart unfinished** explicitly requests a fresh transfer.

Transient read/download failures retry up to four times with visible reconnect
status and short, cancellable waits. Partial MMF/Gumroad downloads resume using
validated byte ranges and server validators when available; refreshed requests
resolve the current network route and obtain fresh download links. A server
that does not support ranges restarts that partial transfer from zero.
Changed-file, authentication and storage-capacity errors require review rather
than repeated retries. If recovery fails, the queue reports an error and retains
staged files for **Resume**. A failed Telegram availability check retains the
previous detections for affected artists and reports the check as incomplete.

Queue pages warn when either the local staging drive or final destination is
nearly full (5% free, bounded between 10 and 50 GiB). Downloads check both drives
before starting an archive set/release, including temporary copy space when they
share a drive. A space shortage stops the run with free/required space; free space
on the named drive, then use **Resume**. Staged data and completed files are kept.
Destination warning checks are cached for up to 30 seconds; transfer checks are
fresh. This applies to Telegram, MMF and Gumroad.

Storage outages do not discard local staged originals or mark an unfinished
transfer complete. Restore the configured share, then Resume. The app does not
force-remount system shares. Uploads, forwarding and bot commands are not blindly
replayed after an uncertain response; check the destination before retrying.

## Optional automatic downloads

Availability checks use fixed clock slots in the application's time zone, shared
by every queue. A four-hour interval means 00:00, 04:00, 08:00, 12:00, 16:00 and
20:00; manual scans do not shift those slots. Fractional intervals use their
corresponding minute boundaries. The first check can run immediately; missed
slots are checked once when a browser page is open again. Docker uses
`STL_TIMEZONE` from its launcher environment for the application clock.

Telegram and MMF each have an independent **Auto-download: Off / On** toggle on
their queue page. Both default to Off and remember their saved state across
browser and server restarts. A manager page must remain open: existing browser
availability checks drive automatic starts, with no new system service or timer.
Enabling a toggle also permits starting already detected, unclaimed files.
MMF must be enabled and connected. Gumroad remains manual.

Turning a toggle off prevents new automatic runs without stopping an active
download. A Telegram run that exhausts retries on connection failures gets one
new bounded retry batch after a later successful scheduled scan, even if no new
files are found and Auto-download is Off. This resumes its saved queue while a
manager page is open. Manual scans, incomplete scans, file-integrity errors and
user-stopped runs do not trigger recovery. Stop also cancels a waiting scheduled
retry; Resume explicitly permits it again. MMF failed/stopped queues still require
manual Resume. Keep the download location accessible. MMF image extraction runs as
usual, but packaging, collages and publishing remain manual. Installation agents
must leave Auto-download off unless the user requests it.

## Optional Gumroad Beta

All Beta features are incomplete and buggy, for testers only. Gumroad is hidden
and disabled by default. Enable **Show Gumroad** in **Configuration → Subscriber Distribution channels**, save, then connect in **Gumroad account** using your Gumroad email
and password. If you normally use Google sign-in, use **Forgot your password?**
on [Gumroad login](https://gumroad.com/login) with the same account email to set
a separate Gumroad password. Enter that password here, not your Google password.
If asked, enter the emailed or authenticator verification code.
The password is used only for sign-in; the session is kept locally under
`data/gumroad/`. No logged-in browser, browser-cookie export, seller API token,
or additional background service is required. Reconnect if Gumroad expires the
session. Website verification or endpoint changes can interrupt this Beta.

Use **Gumroad → Artists** to select purchased-library creators, destination
folders and scope. **Gumroad → Queue** has Download detected, Check for
downloads, Resume, Stop and Manage artists. Checks run on a separate configurable
interval while the manager is open in a browser; downloads only start manually.
Older products are checked again for newly added files. Named products and
collections keep their names when no release month is supplied; purchase dates
are never treated as release dates. Membership updates can use their publication
month. Undated releases remain in scope.

Downloads keep artist filenames in each release's `Gumroad sources` folder,
extract images into a flat `release_images` folder, and use the shared collage
and release-packaging workflow. Account sessions, purchase links and history
stay in the private data directory and must not be included in public packages.
Gumroad uses authenticated website JSON because its public seller API does not
expose the purchased library. No additional Python dependency is required.

### Required usage acknowledgment

Before installation changes begin, read the usage notice and explicitly acknowledge
it (Windows: choose **Yes** in the dialog; Docker launcher (Linux/macOS) or maintainer install helper:
type **I AGREE**). Declining stops installation. Windows may ask again when it
starts elevated prerequisite setup or resumes after a restart. Docker remembers
the installation acknowledgment for that extracted package.

First-time browser configuration separately displays the same notice in a required
modal. Read it, tick the acknowledgment checkbox, and select **Acknowledge and
continue**. Closing the tab declines; setup stays locked. The acknowledgment is
saved locally with its time and notice fingerprint. AI installation agents must
leave these acknowledgments to the user and must not accept on their behalf.
The tool supplies no illegal software, accounts, credentials or third-party access
rights. It uses users’ own accounts (for example, MyMiniFactory) to download content
they have purchased, licensed or otherwise have permission to access; this does
not automatically grant redistribution rights. Private Telegram uploads are intended
for personal cloud backup where permitted by law and the content licence. Sharing
with others requires redistribution permission or another lawful basis; “free” or
“freeware” alone does not establish that permission.
The notice covers lawful use, unauthorized sharing of copyrighted material,
possible file loss or damage, independent backups, acceptance of the free-of-charge
software "AS IS" without warranties, and liability limits subject to applicable law. See `USAGE-NOTICE.md` for the full text.

### Target mesh file format

For **Storage settings → Target mesh file format**, default Off. The optional modes
are geometry-preserving STL → DRC, quantized 24/20-bit STL → DRC, and DRC → STL.
Telegram conversion runs after extracting images from a complete archive set,
before final delivery. MMF/Gumroad Make release keeps original mesh formats;
storage conversion follows verified channel-only upload or successful bot
publication. Keep upload receipts separate from stored outputs. Stored archives
use `[DRC]`/`[STL]` suffixes. Verify/commit new files before removing old archive
copies; retain originals on failure. Retry storage only sends no Telegram files.
Direct re-upload uses the stored version; bot release reuses verified Telegram
messages when available. Preserve normal post-publication source cleanup.
Existing files are converted only through explicit organizer Apply. Preview is
read-only. Archive naming is separately configurable under Storage settings,
defaulting to original names. Templates support {artist}, {month}, {model},
{release}, {original}; model may be absent and multipart extensions are retained.
Existing archives are renamed only after a fresh Preview and Apply, preserving
source identities/history; never run it on user archives as an installation test.
Organizer Apply also renames recognized collage JPGs with that template, keeping
pixels unchanged and updating set manifests/export records. Collages pinned by
prepared distribution releases retain their names. Test this only with fixtures.
Applying a fresh organizer preview automatically shelves a stopped job without
deleting its recovery journal or completed-file records. Running organizer jobs still
block Apply. Resume continues the current saved plan with its original settings.
Mesh conversion Preview is read-only and captures storage settings; require a fresh preview after changing
the target. Apply verifies and records stored copies before removing originals.
Keep original attachment identities; recognize converted copies on later previews.
Resume uses the saved journal and settings, including post-commit interruptions.
MMF/Gumroad release-managed archives retain their release workflow so organizer
conversion cannot invalidate upload receipts. Test Apply only on fixtures unless
the user authorizes changing real folders.
Explain that precision
and saving figures are estimates, not per-file geometry checks. Conversion shows
progress and actual mesh-file sizes. Retain/report attribute-bearing STLs,
collisions, failures and non-smaller DRC outputs; leave nested archives unchanged.
Decoding regenerates normals/headers; it is not byte-identical STL restoration.
No AI, NumPy, MeshLab or slicer is required in the installed app.
Apply the same precision choice to STL, triangular OBJ and simple single-mesh
3MF. Keep complex 3MF projects, transforms, materials and extensions unchanged.
Retain unsupported OBJ features and unsafe/missing material references. Preserve
geometry also retains text coordinates that need more than float32 precision.
DRC → STL restores a printable mesh, not an OBJ material setup or 3MF project.
The target format and Draco precision have separate controls. Off/Keep original
disables conversion; Preserve geometry overrides support rules for all files.
Quantized modes use 15 bits for explicitly unsupported names/folders, and the
selected precision for supported/unknown files. Prefer filename then nearest
folder labels; otherwise perform the bounded raft heuristic. No raft is not
proof of unsupported status. Persist classification reasons and effective bits.
Existing DRC stays unchanged for a Draco target; no automatic recompression.

Packaged Windows/WSL and Docker include pinned official Draco tools and their
license. No extra end-user dependency installation is needed. A source build
uses `python3 tools/build-draco.py` with CMake and a C++ compiler/static libraries,
creating `.tools/draco` after source checksum verification. For runtime packaging,
`CMAKE` can point at a non-PATH CMake executable. Docker compiles for the target
architecture. Updates include the codec; uninstall never removes destination files.
Keep these instructions synchronized with INSTALL.md and README.md.

### Optional STL cleaning during Make release

In **Configuration → Release packaging → STL cleaner during Make release**,
choose **Off** (default), **Delicates-style**, or **Cotton**, then save. Cleaning
runs on all unpacked `.stl` files, including uppercase extensions, during Make
release for MMF and other supported store downloads. Downloaded source archives
are retained unchanged. Each Make release snapshots the saved cleaning choice; a manually started retry
uses the current saved cleaning settings.

Delicates-style is a portable implementation inspired by STL Washer Delicates
1.6.1. It clears headers, normals and attributes, shuffles triangles, translates
the mesh and perturbs coordinates slightly. It fixes the original centring and
unsafe-write behavior. It requires no new dependency. Cotton uses the separately
supplied STL Washer Cotton executables, variants `a0`–`a5`; these are **not bundled**
with public packages. Extract trusted Linux binaries matching the app's x64 or
ARM64 architecture into a folder accessible inside its Linux/WSL/container
environment, mark the executables runnable (`chmod u+x stlwasher-cotton-a*`), and
enter that folder in **Cotton executable folder**. Alternatively place them under
`data/stl-cleaners/x64` or `data/stl-cleaners/arm64` in the application directory
and leave the override blank. Windows drive paths must be expressed as WSL paths;
Docker paths must refer to a folder mounted inside the container. Missing or
incompatible Cotton binaries block enabling Cotton with an actionable error.

Cotton also reduces triangle counts and can remove substantial fine detail.
Both modes alter geometry and placement and can break alignment between separate
parts and supports. No watermark-removal guarantee is made. Processing uses staged
copies, supports cancellation, and rejects empty or structurally invalid/non-finite
output before replacement. This validates file structure, not printability. The
queue shows the current filename, file count and progress; Cotton exposes only
file-level progress and elapsed time, while Delicates also reports progress within
a file. Archives nested inside downloaded archives block cleaning with an explanatory
error rather than silently leaving enclosed STLs unprocessed. Unpack those nested
archives first or keep cleaning off. Cleaning receipts record before/after checksums. Generated release archives
omit member timestamps; original downloads are not rewritten.

STL cleaning is **Beta**, for testers only, under **Configuration → Release packaging**. Beta features stay in their relevant sections rather than a separate Beta section.

The RC-based PDF washer runs during **Make release**, before compression, on
staged copies only. It removes recognized footer-stamp patterns, shows file/page
progress and verifies saved page content. Unrecognized PDFs remain unchanged by
the washer; signed/encrypted or damaged PDFs stop packaging and retain sources.
Organizing does not wash PDFs. Timestamp cleanup below is a separate step.

**Configuration → Release packaging → PDF and image timestamp privacy** defaults
to On. Make release removes known embedded dates from staged PDF, JPEG, PNG and
WebP files, including release images, without recompressing image pixels. It also
removes opaque camera MakerNotes and normalizes staged file times. Attribution,
orientation and colour profiles are retained. Existing prepared archives, other
formats and original downloads are unchanged. This reduces timestamp exposure;
it does not remove every identifying mark. Signed/encrypted PDFs and malformed
metadata stop packaging with an error while retaining sources. File progress is
shown, and the option can be disabled. No new dependency or AI is required.

### Telegram reports LOCATION_INVALID

This means Telegram rejected a file-location request. The downloader tries
smaller requests for the affected range and reports its byte offset if recovery
fails. The file stays incomplete and is never marked downloaded. Try Resume
later, or test the same attachment in Telegram. If that also fails, request a
new upload. Other completed files remain recorded and are skipped on Resume.

For an unfinished Telegram file, stop the run if it is active, then choose
**Restart from zero** on that file. This resets its byte counter and saved
transfer state and starts downloading again without rescanning artists. Old
local staging is retained under `redownload-backups` for recovery; it is not
reused. Completed files remain recorded. After Restart from zero, the main progress
bar counts only files that were unfinished at restart; earlier completed files
remain visible in history and do not inflate the new attempt’s progress.

Use **Restart unfinished** beside Resume to reset every unfinished file in the
saved run and download only those again. It skips earlier completed files and
starts a new progress count for the unfinished work. Stop an active run first.
When releasing a prepared release through a bot, an existing verified upload to
your Telegram release channel is reused. The collage and archives are forwarded
without sender attribution; they are not uploaded again from your computer.
Forwarding failures stop the attempt for review, with no automatic re-upload.
A release without a previous verified channel upload is uploaded to Your Telegram
Release Channel first, then forwarded to the bot. Configure this channel before
starting a bot release. Archive bytes are never uploaded directly to a bot.

If all files reached the bot but final confirmation failed, use **Retry completion**
in the release upload panel. This queues only the completion step, without
restarting the conversation or resending files. Recovery stops if the bot
conversation has since changed. Replaced button messages are refreshed automatically.

After bot-confirmed publication (or explicit confirmation of a verified upload),
the manager removes unchanged source archives included in that package. It keeps
the final release archive, collage, images, and download history. Sources remain
until publication succeeds; changed files or cleanup errors are retained for review.
Manual publication confirmation returns immediately. Source verification and
cleanup run in a separate background worker, with status shown on the release.
The queue shows live cleanup progress, including the current file, bytes checked,
verification speed and sources removed, even when finished releases are filtered out.
The confirmation dialog remains closable and reports a timeout if the server
does not respond; check the saved release status before retrying.

In Configuration → Release packaging, Compression threads defaults to Auto,
using available logical cores within a RAM budget. Select a fixed limit to leave more CPU
capacity for other work. Saved changes apply to subsequent packaging jobs;
running jobs keep their current settings. Compression level remains independent.

Verify Auto level-7 compression uses the balanced profile for eligible larger
payloads, with extension-separated 1 GiB solid groups and **`c64m`** LZMA2 chunks.
`b64m` is not the LZMA2 chunk-size setting. CPU affinity, quotas and available RAM
(including cgroup memory.high) must constrain encoder counts. The compression
memory guard is resource-derived; extraction guards remain separate. Preserve
manual thread/level choices and the configured volume size. Test split outputs
and byte-identical decompressed contents; never equate a split size with a maximum
total release size or promise a universal speed/size improvement.

Numbered addenda sent through Eve select the original release's creator, year and
month, then **Append to release**. Older monthly releases are supported for this
append flow. The tool verifies the existing release and additional-files prompt
before forwarding; it stops if the original release is not found. Welcome Pack
addenda use the Welcome Pack category instead of a month.

## Docker updates on Linux and macOS

Use **Update-macOS.command** on macOS or **`bash Update-Linux.sh`** on Linux from the installed Docker package folder. Keep the app running while it downloads and verifies the release and builds the image. It then blocks new tasks, waits for active work, retains the original data volume and starts the update using a copied volume. Failed startup rolls back; if interrupted, use the same OS-specific Update launcher with `--recover`. Settings, accounts, history and the external download-folder mapping are preserved. No Docker socket or privileged host access is given to the app. Keep the previous volumes and `.updates` recovery files; allow space for a state copy.

Older packages without the launcher/reservation endpoint need one manual package update first, after finishing tasks and stopping the app. Reuse the existing named volume and download folder. After guided updates, preserve `support/data-volume.txt` and `support/download-folder.txt` during manual replacement. See [the Docker guide](docker/README.md) for full recovery instructions. The app shows all release notes newer than the installed version, once per new version, with optional reminders.
