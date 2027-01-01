# Telegram STL Manager — Docker for Linux and macOS

Copyright © 2026 trumphater77

Telegram downloads automatically create missing square collage sets after an
artist/month finishes. They reuse extracted images and the existing Auto-fill;
no extra Docker dependency or service is required. Existing collages and manual
drafts are preserved. Interrupted work stays resumable and completed downloads
are retained if collage creation fails.

Use this package on Linux or macOS. Docker builds the application and its dependencies;
Python, Go, SQLite and 7-Zip do not need separate host installations. The first build
requires internet access, at least 4 GB available to Docker, and room for staged downloads.

Release queues can prepare the next archive while another release uploads or
completes its bot conversation. There is one preparation lane and one serialized
upload lane; no additional service or setup is needed. Leave space for prepared
packages waiting to upload. After an error or restart, review the affected release
and resume the waiting queue manually.

## Launchers

| Action | Linux | macOS |
| --- | --- | --- |
| First installation | `bash Install-Linux.sh` | `Install-macOS.command` |
| Start | `bash Start-Linux.sh` | `Start-macOS.command` |
| Stop | `bash Stop-Linux.sh` | `Stop-macOS.command` |
| Update | `bash Update-Linux.sh` | `Update-macOS.command` |

Install and Start use the same startup routine; installation is needed only once.
On macOS, double-click the `.command` file. If permissions were lost, run it with
`bash` in Terminal. If macOS blocks an unsigned launcher, inspect it and use the
normal Open Anyway approval; do not disable system security.

Legacy `Start.command`, `Stop.command` and `Update.command` remain compatibility
aliases for already-released updaters. If an older updater left only those names,
run a legacy launcher once to restore the OS-specific shortcuts from `support/launchers`.
Use the OS-specific names for new installations.

## First installation

1. Install and start [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/)
   on macOS, or [Docker Engine](https://docs.docker.com/engine/install/) and the
   [Compose plugin](https://docs.docker.com/compose/install/linux/) on Linux.
   Your normal user must be able to run `docker info`; do not run these launchers as root.
2. Extract the complete ZIP into a permanent folder. Keep `support/` intact.
3. Run the Install launcher for your OS and acknowledge the usage notice.
   Linux defaults to `~/Downloads/Telegram STL Manager`; macOS asks for a folder.
   To use another existing writable folder on Linux:

   ```sh
   bash Install-Linux.sh "/path/to/downloads"
   ```

4. Keep the build window open. Your normal browser opens at http://localhost:6093.
5. Complete Configuration: Telegram & artists → Download location → Preferences →
   Review & finish. The selected host folder appears inside the app as `/downloads`;
   keep that as the download base. Save settings and resolve missing requirements
   before clicking Finish first-time configuration.

Mount network shares on the host before selecting them. Docker must have access
and your host user must have write permission. Supplemental host groups are not
passed through to the container. The application uses your UID/GID for its files.
The web port is bound to localhost only; do not expose the current interface to
other computers or give the application a Docker socket or privileged container access.

Only checks made while an app browser page is open are scheduled automatically.
Downloads stay manual unless you enable the provider's Auto-download toggle.
Closing the browser or log window does not stop active work. Stop uses the Stop
launcher; restarting the computer does not automatically start this package.

## Updates and recovery

Optional **Target mesh file format** in Storage settings runs before final saving
for Telegram downloads. MMF/Gumroad upload archives keep original mesh formats;
storage conversion follows a verified channel-only upload or successful bot
publication. Choose geometry-preserving or 24/20-bit STL → DRC, or DRC → STL.
It defaults to Off. Converted stored archives use `[DRC]`/`[STL]` suffixes;
uploaded receipts remain separate. Retry storage only does not upload again.
Progress and mesh-file sizes are recorded; figures
shown before conversion are estimates. Nested archives and unconvertible files
are retained and reported. The Docker build includes pinned official Draco tools
and their license for the target architecture. No host codec, MeshLab or slicer
installation is needed. See INSTALL.md for precision and format limitations.
STL, triangular OBJ and simple mesh-only 3MF share the selected mode. Complex
3MF projects and unsupported OBJ features remain unchanged and are reported.
Keep original disables conversion; Preserve geometry applies to all files.
Quantized modes use 15 bits for explicitly unsupported filenames/folders and
the selected precision for supported or unknown models. Unlabelled files get
a quick raft heuristic; an inconclusive result does not imply unsupported.
Existing DRC files are kept when Draco is the target.
Organize folders applies these settings to existing matched archives only when
you click Apply. Preview is read-only and records the intended mode. Converted
copies remain recognized; changing the target to STL and applying a new preview
can decode them. New copies are verified before unchanged originals are removed,
and interrupted work resumes from its journal. MMF/Gumroad-managed release
archives retain their release workflow.

Storage settings optionally templates archive filenames using {artist}, {month},
{model}, {release} and {original}. Model is omitted when absent; multipart
extensions stay intact. Original names are the default. Existing matched files
change only through a fresh organizer Preview and Apply; download identities
and upload receipts remain separate. No additional dependencies are needed.
Organizer Apply also renames recognized collages and updates their set/export
references without rerendering images. Prepared release collages retain their
names to preserve upload receipts. Preview lists proposed collage name changes.
Applying a fresh organizer preview automatically shelves any stopped job while
preserving its recovery journal and completed-file history. Running organizer jobs still
block a new Apply; Resume continues the current saved plan.
Organizer progress/results and Stop/Resume are separate from download/MMF queues.
Telegram checks can run alongside organization without clearing its results;
only changes to the same release files wait. Updates still wait for all workers.

Organizer Apply and Resume offer **Create missing collages**, off by default.
It uses the editor’s local Auto-fill to save square collage sets: multi-image
models get dedicated collages; single-image models share overviews, up to nine
images per collage. Existing collages and manual drafts are preserved;
missing images or collage failures are reported without undoing archive work.
No additional dependency or AI service is required.

An optional paired processing worker (Beta, for testers) handles archive/image extraction, mesh
conversion, file cleaning, collage analysis/rendering and compression while the Docker
manager retains its queues, accounts, history and uploads. **This machine** remains
the default. Both machines need access to the same download base, mapped to their
own local mount paths. Job traffic is signed data in the shared folder, not a
new exposed web endpoint. See the bundled `docs/PROCESSING-WORKER.md`; do not put
the private pairing file in a release folder or bake it into an image. Select the
device under **Configuration → Processing**. The Windows worker uses its own WSL
environment and runs in the tray after visible setup. Keep manager and worker
versions/protocols matched. No extra container port is required.
Image batches can use available logical CPUs at background priority,
bounded by memory and container quotas. Compression threading remains separate.
The organizer can prepare upcoming release images concurrently on the paired
worker. Its queue is bounded, Stop cancels preparation, and only the manager
performs the normal ordered file moves and history writes.
Content verification is delegated to the paired worker. The controller checks
receipts and filesystem identity; no extra network port is needed. The organizer
can apply one previewed release folder at a time.
Auto level-7 compression uses the balanced 64 MiB chunk profile for eligible large
jobs, respecting CPU quotas and available RAM (including memory.high). Solid
groups are separated by file extension; compression remains lossless and output
volume size is a split size, not a maximum total archive size.
The Docker package includes matching worker code for idle automatic updates over
the paired shared folder. No additional port is opened. The worker verifies signed
offers and file hashes, preserves settings and keeps rollback code. Its tray can
disable automatic updates; runtime dependency changes still need its installer.

Routine MMF checks cover the current release month plus five previous months,
and ongoing/undated collections. Use **Check older releases** for earlier dated
releases, then start their downloads manually. Cached history is retained. The
same behavior applies in Docker, with no additional service or dependency.

Telegram connection-engine closures use bounded automatic download retries.
Stop cancels recovery. A new attempt verifies and reuses saved Telegram chunks,
requesting missing or damaged ranges. Older partial files without a checkpoint
restart from zero. **Restart unfinished** explicitly resets the partial transfer.

After connection retries are exhausted, a later successful scheduled Telegram
scan permits one new bounded retry batch for that saved queue. This runs while a
manager page is open, including when Auto-download for new files is Off. Stop
also cancels a waiting scheduled retry. Manual or incomplete scans, intentional
stops and permanent file errors do not trigger this recovery.

Download queues warn when local staging storage or the final destination is
nearly full. Both are checked before downloading an archive set/release, with
extra room for verified copying when they share a drive. If space is insufficient,
free space on the named drive and use **Resume**; staged data is retained.
For Docker, staging is in the application data volume; the destination is the
configured download-folder mount. Docker Desktop disk capacity can therefore
differ from free space on your host or NAS.

Leave the app running and use the OS-specific Update launcher. It downloads the
latest stable release, verifies its GitHub SHA-256 digest and version, and builds
before stopping the app. It blocks new tasks and waits for active work to finish,
then copies application state to a new volume and starts the updated container.
Accounts, settings, history, user IDs, timezone and the download-folder mapping
are retained. The external download folder is never duplicated or deleted.

A failed startup restores the original image and data volume. After a failed or
interrupted attempt, use the same Update launcher with `--recover`, for example:

```sh
bash Update-Linux.sh --recover
```

On macOS use `bash Update-macOS.command --recover`. Keep `.updates/current`, its
lock and saved volumes until recovery finishes. Previous images, volumes and
package files remain as recovery copies. Allow disk space for an additional copy
of app state, including unfinished local downloads. Updates need no host Python.

Older packages without the updater/reservation endpoint need one manual upgrade:
finish active work, stop the app, extract the new package and use the same download
folder and named data volume. The initial volume is `telegram-stl-manager-data`.
After guided updates, its active replacement is recorded in `support/data-volume.txt`.
Preserve that file and `support/download-folder.txt` when manually replacing a package.
Never run two packages against the same volume or use `docker compose down --volumes`
for an ordinary update.

Keep the application data volume on local storage; the download destination may be a NAS. Download history uses SQLite WAL mode. Use SQLite's backup API for live backups, or stop the container before copying its complete data volume. Do not copy only a live `.sqlite3` file or delete `-wal`/`-shm` sidecars.

Use the top-right **All activities** switch before disconnecting network storage. Wait for STOPPING to become OFF. This setting persists in the data volume. Turning On allows new tasks and scheduled checks again; paused tasks require manual Resume. It does not change host or container network permissions.

Separate mounts for Telegram's transfer cache and processing staging are supported: the downloader verifies a copied payload and saves its staging receipt before removing the cached original. An older run stopped by `Invalid cross-device link` can Resume after updating; no extra container privileges are needed.

Completed MMF/Gumroad packaging removes its verified duplicate local package archives. Use **Configuration → Local package cleanup** to preview and remove older verified leftovers from the data volume while other work is idle. Destination archives, useful site caches, unfinished downloads and recovery backups are kept.

Telegram downloads can stage files while image processing and delivery continue. The waiting-file buffer lives in the data volume and uses 10% of available local space, bounded to 8–100 GiB; normal free-space and split-archive reservations still apply. This buffer does not reserve RAM.

The app announces a new version once, with all release notes since your installed
version. You can close it, request a reminder, or reopen it from the footer.
Updates are optional and Docker control stays on the host.

## Files, removal and documentation

To change the host download folder, stop the app and run the Start launcher with
its new path. This changes the mapping; it does not move existing files. The app
still uses `/downloads` internally.

Stopping/removing the container does not delete external downloads. Removing the
application's data volume deletes its settings, accounts, history and staged work;
back it up before any deliberate full removal. Do not remove recovery volumes casually.

`support/app/` contains only the application, user guides and licence notices.
`support/build/` contains the CLI source needed to build the image; it is not copied
into the running app image. Maintainer instructions, internal TODO files, tests and
package-building utilities are excluded from the runtime. The app's public roadmap
is separate from the maintainer's private TODO.

See `support/app/README.md`, `INSTALL.md` and `AI-INSTALL-PROMPT.md` for account setup,
release workflows and AI-assisted installation. Read `support/app/USAGE-NOTICE.md`
for the required acknowledgment. macOS/ARM64 has not been verified on native hardware.

Use the full Docker update launcher for upload-verification fixes. It rebuilds
the custom Telegram CLI, including sent-message receipts; copying only Python
files into an old container will not update that native component.
The same applies to the organizer's on-demand **Get images from Telegram** picker:
use the full updated image for preview-media support. No desktop browser or
screenshot service is required; the user selects images before they are saved.
