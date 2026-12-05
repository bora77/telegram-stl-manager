# Optional processing worker (Beta)

For testers only. Remote processing and automatic worker updates are experimental.
Review results before relying on them for regular use.

The manager processes releases on **This machine** by default. A worker is
optional; ordinary installations do not need WSL on a second PC, a network
share, or a worker account.

The selected device handles CPU-heavy work throughout the app: archive/image
extraction, storage mesh conversion, release PDF/image/STL processing, compression,
collage Auto-fill analysis, thumbnails, previews and final collage rendering.
Organizer, Telegram, MyMiniFactory and Gumroad jobs all use this setting.
Account connections, queue control, naming, file delivery, database updates and
publication stay on the manager. The editor remains in your normal browser.

Processing jobs stage inputs onto the worker's local SSD, compute there, and return
verified results through shared storage. Verification-only jobs read shared files
directly without an extra SSD copy. Small images may take longer remotely
because of transfer overhead; cached results avoid repeated computation. Separate
archive, analysis and interactive slots let independent jobs make progress together.
The organizer prepares images from a bounded window of upcoming releases instead
of feeding the worker one archive at a time. Extraction slots adapt to CPUs and
RAM and share capacity with packaging jobs. The existing per-extraction memory
guard remains in force. Only the manager publishes images, moves archives and
records history, in the original order. Stop cancels read-only preparation, and
completed verified preparation can be reused on Resume. No other artist is added
to the run and this does not start a new organizer run automatically.
Image processing can use the logical CPUs available to the runtime. Compute
processes run at background priority. It respects CPU affinity/container
quotas and limits concurrency using available memory. Auto-fill uses separate
processes, while collage tiles and thumbnail jobs run concurrently. Small or
cached batches use fewer workers. This does not change 7-Zip's Auto or explicit
compression-thread setting, and does not pin work to P-cores or E-cores.
For short image batches, the pool is smaller to avoid spending more time starting
processes than processing images. Memory budgeting leaves room for concurrent
archive work and respects container hard/high memory limits.

Auto level-7 compression uses a balanced profile for larger jobs: 64 MiB LZMA2
chunks (`c64m`) inside extension-separated solid groups up to 1 GiB. Encoder
counts and the compression memory allowance adapt to the CPUs and RAM available
to the worker. Smaller jobs, explicit thread limits and other levels keep the
baseline layout. Extraction guards remain unchanged. Output remains lossless,
and the configured part size still permits releases larger than one volume.
Cotton processing requires the same approved cleaner binary installed separately
on the worker; it is never sent as executable job data.

## Pair and install on Windows

1. In the manager, open **Configuration → Processing → Pair a processing
   worker**, give the device a name, and click **Create private pairing file**.
   This does not change the default processing device or start any jobs.
2. Transfer that JSON file privately to the Windows worker PC. It contains a
   worker authentication key. Do not put it in a public release or shared archive
   folder, commit it to Git, or send its contents to an AI agent.
3. Extract the **Processing Worker Windows** ZIP completely. Double-click
   **Install-Worker-Windows.cmd**. Accept the usage notice and Windows administrator
   prompt. Setup installs WSL if necessary, requests a Windows restart when
   required, then continues at sign-in. Installation output remains visible.
4. Setup creates the separate **TelegramSTLWorker** WSL environment and a desktop
   shortcut. Existing manager/Ubuntu environments and other services are not
   replaced. No Windows-startup worker task is installed.
5. In the worker console, enter the pairing JSON's full Windows path, then the
   **same download base folder** the manager uses, as a full network path such as
   `\\server\share\Incoming`. Mapped drives are network storage, not local
   drives; use the UNC path. Enter the share credentials when prompted. These
   stay in this worker's private environment, separately from the pairing key.
6. Accept the default local SSD scratch folder, or choose another suitable local
   Linux folder. Temporary unpacked files stay in the worker's Linux filesystem.
   The launcher also checks physical free space on the Windows drive containing
   the worker's WSL disk. Existing global WSL CPU/RAM limits are not changed.
7. After setup the worker starts in the Windows tray. Ordinary console windows
   can be closed; the tray owns the worker. Back in the manager, click **Refresh worker
   status**, select that worker as **Processing device**, choose the
   offline policy, and **Save configuration**. Try a small release first.

Later, double-click **Start-Worker-Windows.cmd** or the desktop shortcut. Saved
pairing and share settings are reused. Right-click its tray icon for **Start**,
**Pause after current jobs**, **Resume accepting jobs**, **View logs**, or
**Stop and exit**. Pause allows current jobs to finish; Stop cancels them while
retaining originals. No Windows-startup task is installed. The manager does not
need a second Telegram/MMF/Gumroad login on that machine.

The tray counts actual jobs, not worker processes. It shows Ready when no jobs
are underway and refreshes once per second; job start/finish snapshots are written
immediately. A job includes staging and returning its results as well as CPU work.

## Automatic worker updates

After installing an updater-capable worker once, ordinary code updates follow the
paired manager automatically. The manager supplies its matching, packaged worker
code through the existing shared folder, authenticated with the pairing key.
The worker checks for an offered update while running, waits until jobs finish,
verifies its checksum and manifest, checks that the code imports, and restarts
itself. There is no new network listener, remote shell or scheduled Windows task.

Pairing, share credentials, scratch storage, pause state and external files remain
unchanged. The previous code is retained for rollback; interrupted installations
are recovered at startup. The tray icon and tray code refresh with the worker.
Use **Automatic updates from manager** in the tray to opt out or re-enable updates.
Updating does not interrupt an active processing job. The manager's progress text
names the remote host while work is running there.

Updates that change Python, native tools, system libraries or the updater's
bootloader require the installer instead. A changed runtime ABI must be flagged
when building such a release. Source checkouts are never automatically rewritten.

## Offline policy and recovery

- **Wait for the worker** is the default when a remote worker is selected.
- **Process on this machine instead** permits local fallback only before a
  remote job has been dispatched. An in-progress remote job is never silently
  duplicated locally.
- Progress appears in the manager, including SSD staging, processing and return
  to shared storage. A queue's Stop cancels its own processing job, not unrelated
  queues. Original input archives are retained on errors. Interactive image
  requests report an unavailable worker promptly instead of waiting indefinitely.
- If a worker restarts during a job, retry the corresponding action. Compression
  may restart from the beginning; this is not byte-level compression resume.
- A changed/remounted network share requires restarting the worker after restoring
  the correct share. Do not continue against a different filesystem.
- Manager and worker versions and protocols must match. Ordinary code updates
  arrive automatically when enabled. If the worker requests a runtime update,
  rerun the matching installer; it asks before stopping its dedicated environment.
  Pairing and storage settings are retained. Finish active jobs first.
- To revoke a pairing, choose **This machine**, save configuration, stop the
  worker, then use **Forget worker** in Configuration. A new pairing file is
  required before that device can be used again.

Signed job/progress messages use a hidden `.telegram-stl-processing` directory
under the shared download base. Each installation/worker/job has its own area.
The worker accepts only a fixed set of processing operations and validated relative
input paths with sizes and checksums. There is no remote shell or AI dependency,
and no additional listening network port is opened.

The worker performs content verification and writes temporary results to its job
area. The manager authenticates receipts, checks file identity, publishes final
outputs under its normal release lock, commits history, then
acknowledges completion so temporary copies can be cleaned. The worker never
deletes original input paths or edits the manager database. Ordinary filesystem
permissions still apply; the worker should be trusted software on a trusted PC.

Ordinary image extraction requests the available decoder threads instead of a
fixed two-thread limit. On decoder memory errors it retries with fewer threads;
existing extraction memory, path and output-size guards remain. A solid stream
or slow storage can still limit useful CPU parallelism. This is not a promise of
constant CPU utilization. Content hashing and image-header validation also run
on the selected worker; only explicit local fallback permits those checks locally.

## Linux or an existing WSL runtime

Use the matching application source/runtime with Python, Pillow, pypdf, 7-Zip,
Draco (for mesh conversion) and DejaVu fonts
available. Mount the same shared download base first, then run:

```bash
bash tools/start-processing-worker.sh
```

The console asks for pairing, storage and scratch paths on first use and saves
them privately. Advanced users can pass `--pairing-file`, `--storage`, `--scratch`
and `--config`. This manual Linux launcher stays in the foreground: keep its
terminal open, and stop with Ctrl+C. `--status`, `--pause`, `--resume-worker` and
`--stop-worker` control the same configured instance. `--cotton-directory` points
to separately installed approved cleaner binaries when required. It starts only
a worker, not a second manager webserver.

## Removal

On Windows, run **Uninstall-Worker-Windows.cmd**. It checks installation ownership
and refuses removal if configured input archives are inside the private WSL disk.
It removes only the dedicated worker environment and its local settings/cache.
External NAS folders, Windows drives, other WSL distributions and the WSL feature
itself are not removed. A pairing JSON you copied outside the installation remains
where you placed it. Never store personal files inside the dedicated worker disk.

On Linux, stop the worker and remove only its chosen local configuration and
scratch directories after reviewing them. Never delete the shared download base.
