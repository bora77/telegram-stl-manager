# Installation routes

| Action | Windows | Linux (Docker) | macOS (Docker) |
| --- | --- | --- | --- |
| Install | `Install-Windows.cmd` | `bash Install-Linux.sh` | `Install-macOS.command` |
| Start | `Start-Windows.cmd` | `bash Start-Linux.sh` | `Start-macOS.command` |
| Stop | `Stop-Windows.cmd` | `bash Stop-Linux.sh` | `Stop-macOS.command` |
| Update | `Update-Windows.cmd` | `bash Update-Linux.sh` | `Update-macOS.command` |

Extract the complete package first. Generic Docker `.command` names and the
Windows in-app update payload retain legacy filenames for update compatibility;
new users should use the OS-specific launchers above. Windows manual updates use
the Windows ZIP, which includes Update-Windows.cmd. The separate Update ZIP is a
compatibility payload used by already-installed versions.

- **Windows:** use the guided Windows/WSL package below.
- **Linux and macOS:** use **Docker for Linux and macOS**, distributed as
  `Telegram-STL-Manager-Docker.zip`. Follow [the Docker guide](docker/README.md).
- Source checkouts and the internal Linux runtime are maintainer/development
  routes, not a separate user-facing Linux installer. The Docker update launcher updates the existing package while preserving state.

## Windows guided test package

MMF and Gumroad uploads share a persistent queue and run one at a time. Waiting
releases can prepare their archives in a separate, single preparation lane while
another release uploads or completes its bot conversation. Only ready packages
enter the upload lane. Preparation respects each platform's existing task lock.
On failure, the current independent operation may finish; remaining uploads wait
for manual resume.
Release workflows include archive preparation and the chosen bot conversation;
**Release through bot** and **Build and upload** can be queued while other work runs. Waiting
uploads can be removed from their release panels. After a failure or server restart,
review any partially sent release, then use **Resume upload queue** for waiting
entries. Failed/interrupted attempts require a separate Re-upload; they are not
automatically resent. Closing the browser leaves an active upload worker running.

Download and extract `Telegram-STL-Manager-Windows.zip`, then double-click
`Install-Windows.cmd`. This Intel/AMD x64 test package enables WSL when necessary,
imports a dedicated `TelegramSTL` Ubuntu environment, installs its dependencies,
and creates desktop Start/Stop shortcuts. Internet access is needed for Ubuntu
and OS package downloads. Setup requests Windows administrator approval automatically; choose Yes. No right-click or “Run as administrator” is needed;
if Windows needs a restart, setup continues at the next sign-in. An existing
Ubuntu installation and global WSL settings are not modified.

MyMiniFactory is an optional platform, hidden by default. Enable
**Show MyMiniFactory** under **Configuration → Subscriber Distribution channels** and save to
show its tab and account settings. Hidden MMF features do not run automatic
availability checks. Existing MMF sessions and history are retained.

On a fresh installation, only **Configuration** is accessible. Follow its four
steps: **Telegram & artists → Storage settings → Preferences → Review & finish**.
Connect Telegram, import your Table of Contents and choose a writable folder.
Review Preferences and click **Save and review**, then **Finish first-time
configuration**. The final page lists missing or unsaved settings with links
back to the relevant step; finishing stays disabled until they are resolved.
Other tabs remain locked until setup passes validation. MMF is optional; if
you enable it, connect that account too.

The Table of Contents is the group’s artist-index message, containing links to
individual artist topics. In Telegram, check pinned messages or a topic called
“Table of Contents”, “TOC” or “Index”. Find the message listing artists, then
right-click it (or press and hold on a phone) and copy its message link. Paste
that into Configuration and click **Import artists**. Use the index message
link, not a group invite or an individual artist topic. If you cannot find it
or copy its link, ask the group administrator. Your connected account must
already have access to the group.

All application setup is under **Configuration**: Telegram sign-in, the private
Table of Contents link, MMF credentials, and the destination. Under **Download
location**, choose **Local folder** (the default) or **Network share**. Local
storage needs no network credentials; an existing Windows folder such as
`C:\Users\YourName\Downloads` is accepted. For a NAS, select **Network share**
and enter its Windows UNC path, username and password. The dedicated environment restores this connection on application
start. No Linux username, terminal commands, fstab editing or manual dependency
installation is required. Local downloads work without a network share.

Setup displays WSL commands, Ubuntu download progress and speed, and dependency
installation output. Application startup uses a tray icon and saves server
output to logs. Passwords and session contents are not printed.

After installation finishes, close any remaining **Welcome to WSL** window and
completed installer PowerShell windows. The desktop shortcut starts the server in
the background with a Windows notification-area (tray) icon; no PowerShell window
needs to stay open. Double-click the icon to open the app, or right-click for
**Open Telegram STL Manager**, **View logs**, and **Stop and exit**. Windows may
place the icon under the notification-area arrow. Closing the browser leaves the
server and active transfers running; automatic availability checks still require
an open app page. Use the desktop shortcut again after restarting Windows.
Logs are saved under `%LOCALAPPDATA%\TelegramSTLManager\logs`. The app opens in
your normal Windows browser at `http://127.0.0.1:6093`.

The runtime is bundled; Ubuntu is downloaded from Canonical with a pinned SHA-256.
The installer and launcher are unsigned. Use the normal Windows approval prompts;
do not disable Windows security protections.
Use the desktop Stop shortcut before restarting or upgrading; it stops only
`TelegramSTL`, including any unfinished transfers. Do not delete its environment
folder: it contains the local database, settings and staged downloads.

The ZIP’s top level contains only the user-facing `.cmd` launchers and instructions.
Internal scripts, runtime archives and checksums are in `support/`; leave that
folder intact and do not run its files directly.

Use **Uninstall-Windows.cmd** or Windows Settings → Installed apps for removal.
The uninstaller asks for confirmation and preserves configured external download
destinations. Finished downloads inside WSL are copied to Windows Documents and
verified before removal. Development reset/profile-import helpers are not included
in public installer packages.
The uninstaller verifies the registered environment's storage path before removal.

Build with `python3 tools/package-runtime.py` followed by
`python3 tools/package-windows.py`.

## Internal Linux runtime bundle (maintainers / Windows WSL2)

This is the internal payload used by the Windows/WSL package, not the recommended Linux installation. Linux users should use the Docker ZIP. Maintainers can build `telegram-stl-linux-x64.tar.gz`, verify its accompanying SHA-256 file, extract it into a writable directory and run `bash tools/start-runtime.sh`. Open `http://localhost:6093`. The source-only `tools/install-runtime.sh` is a maintainer helper, not a separately tested public Linux installer.

This package includes a relocatable CPython 3.12 runtime, Python's HTTP web server and SQLite database engine, Pillow, pypdf, the compiled Telegram CLI, and 7-Zip with the RAR codec. No separate Python, pip, Go compiler, database server, or web server installation is needed. SQLite databases are created locally on first use; no existing user's database, account session or Telegram source configuration is included. The package uses the [Astral standalone Python distribution](https://github.com/astral-sh/python-build-standalone), with its download SHA-256 pinned in the runtime builder.

The internal runtime targets Linux x86-64 with glibc. Windows users should use the guided Windows ZIP instead of installing this tarball manually. Linux/macOS users should use the Docker package, which builds for x86-64 or ARM64.

First launch creates blank local configuration and a local `downloads` directory. Configure your own Telegram login, approved source/TOC, artist catalog and destination using the setup steps below. The bundled CLI is `.tools/tdl-stl/tdl`; substitute `runtime/python/bin/python3` for `python3` in those steps. You can skip dependency installation and CLI compilation. Keep the application folder writable; private settings and SQLite files live in its `data` directory. Do not replace this directory when upgrading. The CLI's per-user authentication location is described below and must never be distributed.

The availability timer lives in the browser: while the app is open, it requests a metadata-only check at the configured interval (four hours by default; adjustable from 15 minutes to 7 days in Configuration), using saved incremental cursors and the selected creator scopes. Completed or explicitly ignored files are excluded. Auto-download is off by default; Telegram and MMF can each opt in with their saved queue toggle. No scheduled service is installed. Browsers may delay checks while sleeping or suspending tabs; an overdue check runs when the page becomes active again. A check already requested can finish after the tab closes.

Maintainers: `python3 tools/package-runtime.py` builds the bundled archive from the public allowlist and locally built CLI/7-Zip binaries. The builder downloads the pinned Python runtime, Pillow and pypdf wheels; recipients do not need those build-time downloads. The existing source-only package remains available separately.

---

# Advanced source installation (maintainers)

This guide installs the current application: the web interface, customized
Telegram CLI, manual download queue, download history, image extraction and
folder organizer. For an AI-assisted installation, use
[AI-INSTALL-PROMPT.md](AI-INSTALL-PROMPT.md).

Last checked against the source on **2026-09-17**. Linux operation has been
tested on Zorin/Ubuntu 24.04, x86-64. Windows uses **WSL2 with Ubuntu 24.04**.
Use the guided Windows package for normal installation. The manual source
installation below is for developers and advanced troubleshooting.

## 1. Choose the installation route

| Machine | Route |
| --- | --- |
| Ubuntu 24.04 or a compatible Zorin/Mint installation | Follow steps 2–10 in a Linux terminal. |
| Windows 11, or Windows 10 meeting Microsoft's WSL requirements | Complete the Windows preparation below, then steps 2–10 inside Ubuntu. Use your normal Windows browser. |
| Another Linux distribution | Supply the equivalent packages in step 3, or use an Ubuntu 24.04 virtual machine for the same commands. Validate the destination filesystem in step 6. |
| ARM64 Linux / ARM64 Windows with WSL2 | Build the CLI and obtain archive packages for ARM64. Do not reuse this machine's x86-64 binaries. This architecture has not been tested here. |

**Native Windows Python is not supported by the present code.** The workers use
Linux `fcntl`, `resource`, process groups, `findmnt`, directory file descriptors,
and glibc's `renameat2(RENAME_NOREPLACE)`. Installing Windows Python and Windows
7-Zip alone is insufficient. WSL1, arbitrary network-drive mappings and every
Linux/filesystem combination are not claimed to work.

Have an existing Telegram account with access to the approved group, a writable
download destination, and sufficient local disk space. Allow space for the
largest complete archive set, extracted images and any nested archives, plus
the enforced 1 GiB reserve. Source builds also need several GiB for Go and its
module/build caches. An 8 GiB or larger machine is a practical starting point;
the exact requirement depends on the archives. Keep the computer awake during
transfers.

### Windows preparation

In **PowerShell as Administrator**, install WSL2 and Ubuntu:

```powershell
wsl --install -d Ubuntu-24.04
```

Restart Windows if requested. Open **Ubuntu 24.04** from Start and create your
Linux username and password. The Linux username need not be `bora`.

In PowerShell, verify the distribution uses version 2:

```powershell
wsl --list --verbose
```

If it shows version 1, run `wsl --set-version Ubuntu-24.04 2` and wait for the
conversion. If installation is unavailable, follow Microsoft's
[WSL installation instructions](https://learn.microsoft.com/en-us/windows/wsl/install),
which also state the Windows and virtualization prerequisites.

Store the project, SQLite database and staging files **inside Ubuntu's home
directory**, such as `/home/yourname/Projects/telegram-stl`. Use `/mnt/c` only to
bring in an installation archive. Microsoft also recommends keeping Linux
projects on the Linux filesystem for performance.
[WSL filesystem guidance](https://learn.microsoft.com/en-us/windows/wsl/filesystems).

Mount an SMB destination from **inside Ubuntu** using step 6. A working
`\\nas\STL` connection in Windows does not establish that Linux mount. Avoid
using a mapped Windows drive as the application's database or staging location.

## 2. Get the application from Git

Git is the intended distribution route. The repository URL has not been assigned
in this guide yet: replace `REPLACE_WITH_REPOSITORY_URL` with the actual URL
provided by the owner. Use that project's repository, not the upstream `tdl`
repository. The custom CLI source is essential; a stock `tdl` download does not
contain this application's `stl` commands.

On the new Linux machine, or inside Ubuntu on Windows:

```bash
sudo apt-get update
sudo apt-get install -y git ca-certificates
mkdir -p "$HOME/Projects"
cd "$HOME/Projects"
git clone --recurse-submodules 'REPLACE_WITH_REPOSITORY_URL' telegram-stl
cd telegram-stl
git rev-parse HEAD
```

Clone into a new directory. For a private repository, authenticate using your
usual Git credential manager or SSH setup; do not put access tokens in the URL.
Record the commit printed by the last command when reporting an installation.
If you will edit or commit code, enable the bundled privacy check in this clone:

```bash
git config --local core.hooksPath .githooks
```

Before each commit, it checks the staged sources against `tools/source-manifest.json` and rejects private state or locally configured Telegram source details.
Run `python3 tools/check-git.py` to check the index manually.

If the owner specifies a release tag, check it out before continuing and run
`git submodule update --init --recursive` if the repository uses submodules.

### Required source files

The repository supplies the **already modified** `.tools/tdl-stl/src` and
`.tools/tdl-stl/gotd` trees, directly or through pinned submodules, plus
`tools/build-tdl.sh`. Preserve their module/workspace lockfiles and licenses.
Rebuild this CLI when updating a source checkout: upload delivery receipts are
produced by the native binary, so updating Python alone does not enable them.
The on-demand **Get images from Telegram** picker also requires the matching
custom CLI's preview-media support. It uses the existing Telegram account and
Pillow/ZIP tools; no browser automation, screenshot tool or new account is needed.
If using submodules, their commits must include our modifications. Do not apply
the included patches again to already patched sources.

The Git checkout and downloadable archive contain **no configured Telegram
source or real catalog**. Each installation keeps its source IDs, creator links
and folder inventory locally under ignored `data/`. Generated HTML/CSV, history,
logins, jobs and local session notes also stay out of distribution.

### Alternative: downloadable source archive

To prepare a source archive from a complete checkout, run:

```bash
python3 tools/package-release.py
```

This uses the explicit `tools/source-manifest.json` allowlist and checks the selected
files for references to the locally configured source before packaging. It
creates `dist/telegram-stl-source.tar.gz` and refuses to overwrite an existing
archive. Use `--output /path/to/a-new-name.tar.gz` to choose another filename.
Only blank examples are included; it never packages the local `data/` directory,
generated pages, authentication, build caches or compiled binaries.

On the destination, create an empty directory instead of cloning:

```bash
mkdir -p "$HOME/Projects/telegram-stl"
cd "$HOME/Projects/telegram-stl"
tar -xzf /path/to/telegram-stl-source.tar.gz --strip-components=1
```

For a Windows Downloads folder, the archive path might be
`/mnt/c/Users/YourWindowsName/Downloads/telegram-stl-source.tar.gz`.

### Check either installation route

```bash
ls app/catalog_server.py tools/build-catalog.py templates/app-layout.html \
  examples/source.example.json examples/creators.example.json \
  .tools/tdl-stl/src/go.work .tools/tdl-stl/gotd/go.mod
```

Use a fresh directory. If replacing an existing installation, follow the
migration section at the end instead of overwriting its state.

Before the first Git commit or any distribution, run
`python3 tools/package-release.py --check` and review the files being staged.
The project's Git ignore rules allow only public application sources and blank
examples. Do not force-add local data, generated pages, historical notes or the
whole `.tools/` directory. If a repository already contains private material,
ignore rules do not remove it from existing commits or history; clean that
repository before distributing it.

## 3. Install packages and libraries

### Required and optional dependencies

| Component | Version / package | Purpose |
| --- | --- | --- |
| Python | 3.12 tested; use Ubuntu 24.04's `python3` | Web server, workers, database and file handling. |
| Python standard library | `sqlite3`, `fcntl`, `resource`, `ctypes`, `zoneinfo`, `http.server`, `subprocess`, `hashlib`, etc. | Already supplied by the Python/OS packages. Pillow is the additional image library, installed through APT below. |
| pypdf | `pypdf==6.14.2` | Targeted PDF footer-stamp processing during MMF repackaging. |
| Pillow | `python3-pil`, 10.2.0 tested | Collage metadata, thumbnails, previews and JPEG rendering; includes JPEG/PNG/WebP support. |
| DejaVu fonts | `fonts-dejavu-core` | Consistent collage title rendering. |
| SQLite library | Supplied with Python's SQLite module and OS dependencies | Durable history and organization records; no database server. |
| Git | Distribution `git` package | Clone the project, retrieve any submodules and identify the installed commit. |
| `7zip` **and** `7zip-rar` | Tested Ubuntu packages: `23.01+dfsg-11` and `23.01-4` | Archive listing/extraction, including compressed RAR images. |
| `zip` | Distribution package | Rebuild damaged ZIP indexes in temporary copies to recover readable images. |
| glibc and C++ runtime | `libc6`, `libstdc++6`, installed through APT dependencies | Native archive executable/codecs and Linux rename operations. |
| `util-linux` | Distribution package | `findmnt`, `mountpoint` and mount tools. |
| `iproute2` | Distribution package | Local route detection for Auto server comparisons. |
| `tzdata` | Distribution package | The app uses `Europe/Berlin` for release-scope calendar defaults and older saved baselines. |
| `cifs-utils` | Required for SMB/NAS storage | Mounts `//server/share` inside Linux or WSL2. |
| `ca-certificates`, `curl`, `tar`, `coreutils` | Distribution packages | Downloads, certificate validation, extraction and checksum checks during setup. |
| Go | **1.25.8** tested; source currently requires at least 1.25.8 | Build-time only, for the customized CLI. No Go compiler is needed during normal operation. |
| Go modules | Locked by the included module/workspace files | `tdl` v0.20.4, patched `gotd/td` v0.140.0, Cobra/Viper, bbolt and their dependencies are compiled into the executable. |
| systemd user services | `systemd`, `systemd-sysv`, `dbus-user-session` | Optional background startup; foreground operation also works. |
| Node.js | Optional; Node 18+ supports the supplied scope tests | Tests only. The frontend has no npm install or Node server requirement. |
| Modern browser | Firefox, Chromium, Edge, etc. | Web interface at `http://127.0.0.1:6093/`. |

Telegram Desktop, VNC/noVNC, OCR/Tesseract, GTK, AI services and an AI
subscription are not needed to run the current application. Some old GUI scripts
remain in the source tree; they are historical tools, not installation steps.
Collages use Pillow locally; no AI or image-generation service is used.

On **Ubuntu 24.04 / compatible systems**, run:

```bash
sudo apt-get update
sudo apt-get install -y software-properties-common
sudo add-apt-repository -y universe
sudo add-apt-repository -y multiverse
sudo apt-get update
sudo apt-get install -y python3 python3-pip python3-pil fonts-dejavu-core git ca-certificates curl tar coreutils \
  util-linux iproute2 tzdata cifs-utils 7zip 7zip-rar zip
python3 -m pip install --user --break-system-packages pypdf==6.14.2
```

Use a normal Linux account for the application, not root. `sudo` above is for
package installation. Ubuntu supplies RAR decoding through the separate
[7zip-rar package](https://packages.ubuntu.com/noble/7zip-rar); merely seeing RAR
in a file-format listing does not prove its decoder is installed.

Confirm the decoder, image library, font and standard-library support:

```bash
7z i
python3 -c "import pypdf; print(pypdf.__version__)"
python3 -c "from PIL import Image, ImageFont, features; print(Image.__version__); assert features.check('jpg') and features.check('webp'); ImageFont.truetype('DejaVuSans.ttf', 24)"
python3 -c 'import sqlite3, fcntl, resource, ctypes; from zoneinfo import ZoneInfo; print("SQLite", sqlite3.sqlite_version); print(ZoneInfo("Europe/Berlin")); print("renameat2 available:", hasattr(ctypes.CDLL(None), "renameat2"))'
```

In the **Codecs** section of `7z i`, find `Rar1`, `Rar2`, `Rar3` and `Rar5`.
The `renameat2` check must print `True`.

The existing Bora installation uses a private matching pair under
`.tools/7zip/runtime/usr/lib/7zip/`. The application prefers that executable when
it exists, otherwise it uses system `7z`, then `7zz`. The fresh source package
above omits this machine-specific bundle, so your newly installed system packages
are used. A source-only Git checkout should likewise exclude it. If transferring a larger project copy, move an incompatible old
`.tools/7zip/runtime` aside before testing. Never combine an arbitrary old codec
with a different archive executable.

For distributions without these APT packages, install equivalent dependencies
and a 7-Zip build with RAR decoding from the distribution or the
[official 7-Zip download page](https://www.7-zip.org/download.html). Verify the
selected executable with a compressed RAR, then run the filesystem checks below.
An Ubuntu 24.04 VM is the reference fallback if those checks fail.

## 4. Build the customized Telegram CLI

Skip the compiler download only if you already have a compatible Linux Go
compiler and `go version` reports 1.25.8 or newer. A Windows `go.exe` is not the
compiler to use inside WSL. The build script prefers its local Go directory over
`PATH`, so do not carry over a compiler for the wrong architecture.

The following installs the **tested** Go 1.25.8 in the fresh project, without
changing your system Go installation. This is a reproducibility pin, not a claim
that 1.25.8 is the latest version. Release files/checksums are published by
[Go](https://go.dev/dl/).

Run from the project directory:

```bash
case "$(uname -m)" in
  x86_64)
    stl_arch=amd64
    stl_go_sha=ceb5e041bbc3893846bd1614d76cb4681c91dadee579426cf21a63f2d7e03be6
    ;;
  aarch64|arm64)
    stl_arch=arm64
    stl_go_sha=7d137f59f66bb93f40a6b2b11e713adc2a9d0c8d9ae581718e3fad19e5295dc7
    ;;
  *) echo 'This guide covers 64-bit x86 and ARM.'; exit 1 ;;
esac
mkdir -p .tools/tdl-research
stl_go_archive=".tools/go1.25.8.linux-${stl_arch}.tar.gz"
curl --fail --location --output "$stl_go_archive" \
  "https://go.dev/dl/go1.25.8.linux-${stl_arch}.tar.gz"
printf '%s  %s\n' "$stl_go_sha" "$stl_go_archive" | sha256sum --check -
```

Continue only after the checksum prints `OK`. Do not unpack over an existing
`.tools/tdl-research/go` tree:

```bash
tar -xzf "$stl_go_archive" -C .tools/tdl-research
.tools/tdl-research/go/bin/go version
bash tools/build-tdl.sh
.tools/tdl-stl/tdl stl --help
```

The first build downloads the locked Go dependencies and can take several
minutes. The script limits compilation to two CPUs and a 2 GiB Go memory target,
uses `CGO_ENABLED=0`, and installs the result as `.tools/tdl-stl/tdl`.
It writes a binary checksum to `.tools/tdl-stl/build.json`.

Help must list **files**, **servers**, **download** and **serve** under `stl`. An “unknown
command stl” error means this is the wrong binary. Keep
`.tools/tdl-stl/src/go.work`: it connects the local `core` and `extension` modules
and replaces `github.com/gotd/td` with the sibling patched `../gotd` tree.
Do not disable workspace mode or substitute an upstream precompiled `tdl`.

## 5. Initialize private settings and generate the pages

From the project directory, create blank local files:

```bash
python3 tools/init-local.py
```

This creates `data/source.json`, `data/creators.json` and
`data/incoming-folders.json` with private file permissions. Existing files are
kept. The examples contain no live group, topic or creator. Keep the source
fields blank until step 7; the empty web interface and offline tests can run
without a Telegram source.

Generate the pages and check the local code:

```bash
python3 tools/build-catalog.py
python3 -m unittest discover -s tests -t .
```

The page builder should generate three HTML pages and the creators CSV from the
local catalog (initially empty). The test suite uses
temporary fixtures and mocked Telegram calls, without needing Telegram login or production NAS
access. It covers extraction, no-overwrite delivery, history and organizer resume.

Optional JavaScript scope tests:

```bash
sudo apt-get install -y nodejs
node --test tests/selection-rules.test.js
```

These exercise scope defaults, calendar boundaries and folder matching. Browser automation/Playwright is not required
for installation; use the manual UI checks in step 8.

## 6. Configure the destination

### Option A: local Linux storage

Create an ordinary local folder, for example:

```bash
mkdir -p "$HOME/STL-INCOMING"
```

Select its full Linux path in Configuration later. Inside WSL, prefer this Linux
filesystem location over `/mnt/c` for the first functional test.

### Option B: a NAS or another SMB server

Create or obtain a NAS account with read, create, rename and delete access to the
intended STL directory. A dedicated account scoped to those folders is enough;
NAS administration rights are not required for daily use.

Example layout (substitute your own server and folders):

```text
Windows share:       \\nas\STL
Linux mount:         /mnt/stl-share
Download base:       /mnt/stl-share/Incoming
Example destination: .../Example Artist/Example Artist 2026-08/
```

Use your own server, share and Linux account in the procedure below.

1. Create a root-only credential directory, then open a local editor:

   ```bash
   sudo install -d -m 700 /etc/samba/credentials
   sudoedit /etc/samba/credentials/telegram-stl
   ```

   If the credential file already exists, reuse/review it instead of blindly
   replacing it. Enter the following **in the editor**, substituting your own
   values. Add `domain=...` only if your NAS requires a domain.

   ```ini
   username=YOUR_NAS_USERNAME
   password=YOUR_NAS_PASSWORD
   ```

   Save and protect it:

   ```bash
   sudo chown root:root /etc/samba/credentials/telegram-stl
   sudo chmod 600 /etc/samba/credentials/telegram-stl
   ```

   Enter secrets locally; do not paste them into AI chats or shell command
   arguments. This follows the credential-file mechanism documented by
   [mount.cifs](https://manpages.ubuntu.com/manpages/noble/man8/mount.cifs.8.html).

2. Mount the share with your actual Linux UID/GID:

   ```bash
   stl_uid=$(id -u)
   stl_gid=$(id -g)
   sudo mkdir -p /mnt/stl-share
   sudo mount -t cifs '//nas/STL' /mnt/stl-share \
     -o "credentials=/etc/samba/credentials/telegram-stl,uid=${stl_uid},gid=${stl_gid},file_mode=0600,dir_mode=0700,serverino,nosuid,nodev"
   findmnt -T /mnt/stl-share -o TARGET,SOURCE,FSTYPE
   ls -ld '/mnt/stl-share/Incoming'
   ```

   Do not mount over an already mounted path. If the Incoming folder does not
   exist on a new share, create it as the normal application user after mounting.
   `serverino` preserves server-provided file identities used by organizer resume.

   For another NAS, substitute `//YOUR_SERVER/YOUR_SHARE` and use a separate
   mountpoint such as `/mnt/stl-storage`; set Configuration to a directory there.
   Resolve your NAS hostname or use its LAN IP; do not weaken mount checks.
   Leave an unmounted
   mountpoint root-owned and empty so it cannot become an accidental download
   directory.

3. Optionally make the mount persistent. Back up `/etc/fstab`, edit it with
   `sudoedit`, and add one entry if none exists for this mount. Replace `1000`
   below with the outputs of `id -u` and `id -g` respectively:

   ```fstab
   //nas/STL /mnt/stl-share cifs credentials=/etc/samba/credentials/telegram-stl,uid=1000,gid=1000,file_mode=0600,dir_mode=0700,serverino,nosuid,nodev,_netdev,nofail,x-systemd.automount,x-systemd.mount-timeout=15s 0 0
   ```

   On systemd Linux/WSL, run `sudo systemctl daemon-reload` after editing. The
   optional systemd settings are covered in step 9. On a system without systemd,
   use a manual mount for each session or its own supported boot mechanism.

### Check the destination's actual file operations

Before using real releases, run this from the project directory with the chosen
base path as the argument. It creates a unique temporary test directory **inside
that destination**, checks verified delivery and an archive-style rename, then
removes only its own test files. This does not access Telegram or import history.

```bash
python3 - '/mnt/stl-share/Incoming' <<'PY'
from pathlib import Path
import sys, tempfile
from file_delivery import deliver, mount_identity
from organizer_apply import PinnedFolder, identity

base = Path(sys.argv[1]).expanduser().resolve(strict=True)
print('Destination mount:', mount_identity(base)[:3])
with tempfile.TemporaryDirectory(prefix='.telegram-stl-install-', dir=base) as remote:
    with tempfile.TemporaryDirectory(prefix='telegram-stl-install-') as local:
        source = Path(local) / 'check.bin'
        source.write_bytes(b'Telegram STL manager installation check\n')
        target, size, checksum = deliver(source, remote, 'Test Artist', '2026-01', 'check.bin')
        assert target.read_bytes() == source.read_bytes()
        pinned = PinnedFolder(remote, 'Test Artist')
        try:
            record = {'source': '2026-01/check.bin', 'destination': '2026-02/check.bin',
                      'identity': identity(target.stat()), 'move_started': True}
            pinned.move(record)
            assert (Path(remote) / 'Test Artist/2026-02/check.bin').read_bytes() == source.read_bytes()
        finally:
            pinned.close()
print('Destination read/write, verified delivery, rename and cleanup passed.')
PY
```

For local storage, pass `"$HOME/STL-INCOMING"` instead. If the check fails, fix the
mount, permissions or filesystem support before using Apply. If WSL reports CIFS
is unsupported, update WSL and verify its kernel supports CIFS; otherwise use an
Ubuntu VM with direct NAS access. Do not replace no-overwrite renames with
overwriting operations to make a failing filesystem pass.

## 7. Log in to Telegram on this machine

Use your own authorized Telegram account. Configure the one source you intend
to use locally; no source is supplied or inferred by the installer.

1. Open `data/source.json` in a local text editor. Set `chat_id` and
   `toc_message_id` to positive integer IDs from your chosen Table of Contents
   link. A private forum link has the form `https://t.me/c/CHAT_ID/MESSAGE_ID`;
   the first number is the positive chat ID used here, without a `-100` prefix.
   These values are never to be added to source code or Git.
2. Populate `data/creators.json` with the creator topics you authorize from that
   TOC. Each entry in `creators` needs `name`, its full `topic_url`, and
   `within_approved_group: true`. A topic URL must belong to the configured
   chat. For example, this is a **template with placeholders**, not a working
   catalog:

   ```json
   {
     "source": {"name": "Local catalog", "url": "YOUR_TOC_URL"},
     "creators": [
       {"name": "Example Artist", "topic_url": "YOUR_CREATOR_TOPIC_URL", "within_approved_group": true}
     ]
   }
   ```

   Enter the actual URLs only in the private local file. The app does not
   automatically discover a new TOC or join groups; importing a different TOC
   is a local setup step. An empty creator list is valid until you are ready.
3. `data/incoming-folders.json` may keep its empty folder list initially. The
   Configuration page reads the chosen destination's directories at runtime.
4. Run `python3 tools/build-catalog.py` again after changing the local catalog. Do not
   change the configured source while a worker is active. A change of source
   should use a fresh local installation/state directory to keep catalogs,
   subscriptions, transfer receipts and history consistent.

The Python adapter and custom CLI both enforce the configured chat and selected
creator topic. Missing or invalid source configuration blocks content actions;
it does not fall back to a built-in group.

In a real interactive terminal, as the Linux user who will run the server:

```bash
cd "$HOME/Projects/telegram-stl"
umask 077
mkdir -p "$HOME/.local/share/telegram-stl-tdl/data"
chmod 700 "$HOME/.local/share/telegram-stl-tdl" "$HOME/.local/share/telegram-stl-tdl/data"
.tools/tdl-stl/tdl \
  --storage "type=bolt,path=$HOME/.local/share/telegram-stl-tdl/data" \
  -n telegram-stl-trial login -T qr
```

Scan the terminal QR with Telegram on your phone under **Settings → Devices →
Link Desktop Device**. If prompted, enter your two-step verification password
directly in the terminal. Do not send the QR/login code/password to an AI agent.
Successful login is reported in the terminal.

The `telegram-stl-trial` namespace is a retained internal name and must match the
adapter. The current CLI uses its built-in Telegram application configuration;
there is no BotFather token or AI API key to obtain. It connects directly through
the Telegram CLI, so a desktop Telegram window is not required afterward.

Use this command rather than `.tools/tdl/login-trial.py`: that older helper points
to the original trial binary, which the fresh package does not include. Login
again only to replace/repair the login deliberately, with all workers stopped;
`tdl login` can overwrite the selected namespace's existing session.

## 8. Start and configure the web application

From the project directory, run in the foreground first:

```bash
python3 -m app.catalog_server
```

Open **http://127.0.0.1:6093/**. On Windows, use the same URL in your Windows
browser; WSL supports accessing Linux web applications via localhost.
[Microsoft networking guidance](https://learn.microsoft.com/en-us/windows/wsl/networking).

Configure the application:

1. Open **Configuration**, enter the full **Linux** destination path from step 6,
   and save. Choose your own download folder; the app has no predefined NAS.
2. Press **Refresh server list** to check the saved CLI login. Leave each data
   center on **Auto (fastest)** initially. This refresh reads Telegram server
   configuration and does not download an attachment.
3. Open **Artists**, find a creator in the approved catalog, choose a creator
   folder and a scope, then save. For an initial small test, save only one creator
   and choose a recent month whose releases you intend to download.
4. Check that all four navigation links and the shared logo work and that the
   queue shows the saved creator/scope.
5. When ready for actual transfers, click **Download all subscriptions** once.
   This processes all eligible files in the saved scope; it is not a single-file
   diagnostic button. Auto normally reuses recent comparisons for up to six
   hours. Configuration can instead compare at the first large file of each
   artist/month and reuse that choice for its remaining files and parts.
   Those tests use two-second samples per server, plus connection setup; a
   comparison can take more than ten seconds. Another data center or a failed
   connection can require another comparison.
   Set **Target total download speed (MB/s)** in Configuration to your practical
   connection capacity (default 28). The speed gauge appears beside total progress.
   Adaptive mode runs up to three transfers, adding a file after a 30-second
   window below 95% of target and favoring another data center when possible.
   Slow downloads keep running; faster completed releases can be processed first.
   Choose **One file at a time** to stop adding parallel work. Target and mode
   changes apply to an active run within five seconds. This is not a speed cap.
   Allow local space for simultaneous files, queued archive parts and extraction;
   the scheduler reserves active transfers’ remaining sizes plus 2 GiB. It pauses
   new starts when files waiting on disk for processing reach 10% of available
   local space, bounded to 8–100 GiB. Downloading into local staging continues
   independently of extraction and delivery, including files from the same month.
   For a speed-triggered comparison, set **Retest when download speed stays below (MB/s)** in
   Configuration, for example `20`. Zero (the default on a fresh installation)
   disables it. Auto requires at least two minutes below the threshold using
   a 30-second rolling average after each file's first ten seconds. Only active
   download time counts, including across consecutive files; speed recovery
   resets it. Release boundaries and long processing gaps preserve the counter
   and the server choice. The current file finishes before the next suitable
   file triggers this comparison. If the measured average is below half the
   threshold (below 10 MB/s when set to 20), Auto pauses the current file and
   compares immediately, without the two-minute wait. It resumes using chunks
   already saved locally. Overlapping transfers use combined throughput for slowdown checks.
   Both slowdown rules have a ten-minute cooldown and
   require a 10% improvement to switch working servers. Failed comparisons
   keep the previous server.
6. Check download speed, extraction progress, image delivery and archive moves.
   Delivered images belong directly in `creator/YYYY-MM/release_images/`, with
   stable name suffixes to avoid collisions. History persists if releases move
   out of Incoming later.
   If a run stops or fails, **Resume download queue** reuses its saved artist
   checks and pending files. It skips completed identities and reuses verified
   staging; incomplete Telegram files reuse verified chunks. Only unchecked or interrupted
   creator checks run again. Resume keeps the original artists, scopes and
   folders, requires the same source and destination, and uses current server
   settings. Resolve any persistent error before retrying. Use a new
   **Download all subscriptions** run to check all selected creators for new posts.
7. To organize existing files, choose an artist/folder under **Organize folders**
   and run **Preview** first. **Apply ready files** changes the selected folder and
   records matches. It also extracts missing images from already organized
   archives when its image option is checked. Stop/Resume use the saved job.
8. Under **Collages**, open a release with extracted images, drag 5–9 images into
   the numbered grid slots, then drag between slots to swap them. Drafts and
   previews stay local. **Save collage** explicitly writes a new full-size JPEG
   under `creator/YYYY-MM/`, beside the release archives, named `ARTIST-YYYY-MM.jpg`.
   Further saves replace that collage and keep previous versions locally under
   `data/collages/versions/`. See IMAGE-WORKFLOW.md for layouts,
   keyboard controls and retry behavior.

The CLI service starts automatically for a Telegram operation and shares one
login between downloads and organizer previews. Stopping a job cancels only its
own request. Its private Unix socket and log are under the CLI state directory;
it exits after one minute without requests. No additional service installation
or Telegram login is needed. Before logging in again, finish/stop active jobs
and let the idle service exit. During an upgrade from the older CLI, its current
standalone transfer must finish once before the shared service can start.

With Auto-download off, saving subscriptions/settings, logging in, starting the
server and opening pages do not start a download batch. Enabling Auto-download
allows open manager pages to start detected downloads. Organizer plans always
require manual Apply. Choose **From month/year**
or **All (archiving)**. New subscriptions default to the **previous calendar month**;
the selected starting month stays fixed and includes all later releases. Older
saved scopes retain their starting month. Release months are inferred from filenames, not
Telegram posting dates; uncertain names remain review items.

The server listens on loopback and checks the Host/Origin. Keep the documented
localhost URL; opening the machine's LAN IP will not work with these guards.
There is no built-in remote-user authentication. For access from another machine,
use an explicitly configured SSH tunnel to localhost rather than changing the
server binding or removing the guards.

## 9. Optional background startup

### Linux or systemd-enabled Ubuntu in WSL

Install service support if needed:

```bash
sudo apt-get install -y systemd systemd-sysv dbus-user-session
```

For WSL, check `ps -p 1 -o comm=` inside Ubuntu. If it is not `systemd`, merge this
section into `/etc/wsl.conf` without replacing its other settings:

```ini
[boot]
systemd=true
```

Then close your WSL work, run `wsl --shutdown` in PowerShell, and reopen Ubuntu.
This shuts down **all** WSL distributions, so do it only when their other work can
stop. Follow Microsoft's [systemd instructions](https://learn.microsoft.com/en-us/windows/wsl/systemd)
if the user service bus is still unavailable. Systemd services alone do not
guarantee that a WSL instance stays alive.

Stop the foreground server with Ctrl+C **while no worker is running** before
starting the service. Create a user unit using the new machine's project path.
This generator refuses to overwrite an existing unit:

```bash
python3 - <<'PY'
from pathlib import Path
root = Path.cwd().resolve()
assert (root / 'app/catalog_server.py').is_file(), 'Run from the project directory.'
assert not any(c in str(root) for c in '\n\r'), 'Use a project path without line breaks.'
def quote(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$') + '"'
unit = Path.home() / '.config/systemd/user/telegram-stl-catalog.service'
unit.parent.mkdir(parents=True, exist_ok=True)
text = ('[Unit]\nDescription=Telegram STL manager web interface and manual downloader\nAfter=network.target\n\n'
        '[Service]\nType=simple\nWorkingDirectory=' + str(root).replace('%', '%%') + '\n'
        'ExecStart=/usr/bin/python3 -m app.catalog_server' + '\n'
        'UMask=0077\nRestart=on-failure\nRestartSec=3\n\n'
        '[Install]\nWantedBy=default.target\n')
with unit.open('x') as out:
    out.write(text)
print('Created', unit)
PY
systemctl --user daemon-reload
systemctl --user enable --now telegram-stl-catalog.service
systemctl --user status telegram-stl-catalog.service
```

Run these commands as the application user, without `sudo`. This enables the web
server for that user's session. It does not start/resume download or organization
jobs. On a dedicated Linux server, `sudo loginctl enable-linger YOUR_LINUX_USER`
can keep the user's services available after logout; enable that only if desired.

For Windows, Ubuntu must be launched after Windows starts. The simplest approach
is to open Ubuntu and keep that terminal available during work. For a Windows
login shortcut, configure Task Scheduler **At log on**, under your Windows user,
with program `wsl.exe` and arguments:

```text
-d Ubuntu-24.04 --exec /bin/bash -lc "systemctl --user start telegram-stl-catalog.service; exec /usr/bin/sleep infinity"
```

Use the actual distribution name from `wsl --list --verbose`. The long-lived WSL
command keeps an ordinary Linux process running while the service operates.
Keep the task running, disable any automatic execution-time limit for that task,
and test startup after a Windows login. Windows sleep/shutdown still interrupts
work; systemd is not a guarantee against WSL termination. If services are not
wanted, simply run `python3 -m app.catalog_server` in an open Ubuntu terminal instead.

## 10. Backup, migration and troubleshooting

Before travel or disconnecting storage, switch **All activities** (top-right navigation) Off and wait until STOPPING changes to OFF. Checks, transfers, uploads and processing stop through their normal recovery paths. The switch is persistent; turning it On enables new activity but does not resume paused jobs. Use each queue's Resume control when ready. Cached information remains viewable; operations needing destination files require activities On. Finish any application update before changing the switch.

An `Invalid cross-device link` during Telegram cache-to-staging handoff means the two runtime directories are on separate mounts (including isolated or ID-mapped views). The downloader now copies and verifies the file in that case, saves its staging receipt, then removes the original cache payload. Resume the failed queue with the updated code; do not broaden account permissions or move authentication files to address this error.

Completed MMF/Gumroad packaging now clears its verified local packed archive copies. For older leftovers, use **Configuration → Local package cleanup → Check reclaimable space**, review the results, then **Remove verified copies**. Run this while other tasks are idle. Verification runs in the background with progress; unavailable or changed destination copies are kept locally. Site caches, recovery backups, unfinished downloads and final release files are preserved.

For a release that cannot be recovered, stop or finish the Telegram run and use **Mark release broken** on its warning card. The app retains local files and permanently excludes the current unfinished upload identities from retries and future downloads. Newly uploaded replacements remain eligible; completed files are unaffected.

Use **Allow retry** under **Skipped uploads** in the saved run to restore an excluded upload without starting a download immediately.

Download history uses SQLite WAL mode for concurrent readers and writers. Keep application data on local storage. Use SQLite's backup API (as below), or stop the app before copying the complete data directory. Never copy only a live `.sqlite3` file or delete its `-wal`/`-shm` sidecars.

### What lives where

| Location | Contents / handling |
| --- | --- |
| `data/collages.sqlite3`, `data/collages/` | Private collage selections, preview recipes, cached thumbnails and export recovery; keep local and out of Git. |
| `data/source.json`, `data/creators.json`, `data/incoming-folders.json` | Private source IDs, local catalog and folder inventory. Never include in Git or a downloadable release. |
| Project `data/download-history.sqlite3` | Download/import history and image manifests. Back up for continuity. |
| `data/run.json`, `data/download-plans/` | Private download run and completed artist checks for Resume. Keep with the original staging, source and destination; do not publish or transplant unfinished runs. |
| `data/settings.json`, `data/subscriptions.json` | Destination settings, creator choices and scopes. Optional migration; review paths. |
| `data/run.json`, `data/organizer-apply.json`, `data/organizer-jobs/`, `data/organizer-work/` | Machine/job-specific state. Keep for recovery on the original machine. Do not transplant unfinished jobs to a different mount or machine. |
| `data/telegram-servers.json`, `data/telegram-server-speeds.json` | Rebuildable endpoint lists and comparisons; refresh on a new machine. |
| `~/.local/share/telegram-stl-tdl/data` | Private Telegram authentication. Log in afresh on the new machine. |
| `~/.local/share/telegram-stl-tdl/transfers` | Local transfer receipts and payload staging. |
| `~/.local/share/telegram-stl-desktop/staging` | Local release staging; the legacy name does not require Telegram Desktop. |
| `/etc/samba/credentials/telegram-stl` | Private SMB credential file; set up locally on each machine. |
| NAS or selected destination | Original release archives and extracted images. |

To replace a machine while retaining history, finish or deliberately stop current
operations, then stop the old web service. Keep its complete recovery data intact.
Use a fresh clone/source installation on the new machine and transfer a consistent
SQLite backup separately. In the old project directory, the following makes a
new backup file and refuses to overwrite an existing one:

```bash
python3 - <<'PY'
from pathlib import Path
import sqlite3
target = Path('download-history-backup.sqlite3')
with target.open('xb'):
    pass
source = sqlite3.connect('file:data/download-history.sqlite3?mode=ro', uri=True)
destination = sqlite3.connect(target)
try:
    source.backup(destination)
finally:
    destination.close()
    source.close()
print('Created', target)
PY
```

Restore this as `data/download-history.sqlite3` on the new machine **before first
server startup**, or while the new server is stopped; preserve any existing target
database rather than overwriting it. For migration of your own installation, transfer your private source/catalog
files and subscriptions/settings separately if wanted; never include them in
a public release. Review the destination in Configuration. Start a fresh Telegram
login. Keep the old instance stopped when switching the library to the new one.

Historical destination paths remain historical. Deduplication still works after
paths change, but an old split companion may need its recorded path made available
before reuse. Unfinished organizer journals contain device/inode identities and
absolute paths and must not be edited to force them onto a different filesystem.

### Common problems

| Symptom | Check |
| --- | --- |
| Missing or invalid `data/source.json` | Initialize blank local files, then configure your own source privately in step 7. |
| `unknown command stl` | Use/build `.tools/tdl-stl/tdl` from the supplied custom source. |
| Go toolchain is too old or wrong architecture | Check `go.mod`, `go.work` and the local Go directory preferred by the build script. |
| `No module named fcntl` / `resource` | Run Linux Python in WSL2, not native Windows Python. |
| RAR lists normally but extraction says `Unsupported Method` | Verify the executable actually selected by the app has the matching RAR codec. |
| “ambiguous member name or listing” on ordinary RAR metadata | Use the current `release_images.py`, including the empty-final-field fix. |
| `Address already in use` on 6093 | Stop a duplicate foreground server or use the existing service. Do not kill a running worker. |
| Telegram authentication/CLI failure | Check Internet access, group membership and the exact login storage/namespace; renew login interactively while idle. |
| No images for an older completed download | Use organizer Preview, then explicitly Apply with image extraction enabled. |
| NAS unavailable or access denied | Check from inside Linux/WSL, verify the CIFS source and the destination operation test. |
| `renameat2` / unsupported filesystem error | Use supported local Linux storage or a direct CIFS mount that passes step 6; retain no-overwrite semantics. |
| Linux URL works but Windows URL does not | Check WSL localhost forwarding/VPN/firewall configuration without exposing the app to the LAN. |
| Service cannot connect to user bus | Reopen the Linux login session; check systemd and `dbus-user-session`. Foreground launch is an alternative. |
| “File changed since preview” | Preview again for a new plan, or inspect the saved unfinished plan before Resume. Do not discard its journal to hide partial moves. |
| Extraction takes longer on some releases | Nested/solid archives may require substantial decoding; the July speed result is not a guarantee for every archive. |

Useful local diagnostics:

```bash
systemctl --user status telegram-stl-catalog.service
journalctl --user -u telegram-stl-catalog.service -n 50 --no-pager
tail -n 50 data/worker.log
tail -n 50 data/organizer.log
curl --fail http://127.0.0.1:6093/api/queue
```

Logs/queue output can include creator names and file paths. Share only the relevant
error if asking for help; never attach authentication databases or NAS credentials.
See [CATALOG.md](CATALOG.md) for the application workflow and implementation notes.

## Optional processing worker

Telegram downloads create missing collage sets automatically after each completed
artist/month, using extracted images and the existing Auto-fill workflow. Existing
collages and manual drafts are kept. No extra software or setup is required.
The selected processing device also handles this image work. Interrupted collage
work can resume with the saved download run; failed collage creation keeps the
completed archives and reports a warning.

The remote worker is **Beta**, intended for testers; Organize folders is no longer
labelled Beta. Review remote processing results before relying on them regularly.
Organizer Apply/Resume can prepare images from several upcoming releases on a
paired worker. The lookahead is bounded by worker capacity and local space.
Original archives and database records are changed only by the normal ordered
organizer steps. Stop cancels queued preparation; completed verified results can
be reused on Resume. No automatic organizer startup is installed.

CPU processing runs on **This machine** by default. To use another PC, follow
[Processing worker setup](docs/PROCESSING-WORKER.md): create a private pairing file,
install the dedicated worker package, connect the same shared download base and
select a local SSD scratch folder. The Windows worker installer enables WSL if
needed and uses the separate `TelegramSTLWorker` environment. It requires the
normal Windows administrator prompt for prerequisites, but no Telegram/MMF login.
It does not install unattended startup jobs or alter existing manager/WSL/Ollama
setups. Initial configuration stays visible; afterward the Windows worker runs
in the tray. Ordinary console windows can be closed. Use the tray to pause new
jobs, resume, inspect logs, or stop and exit.
Image concurrency is detected automatically from available logical CPUs and
memory, using background-priority compute processes; no manual core configuration is needed. Compression keeps its
separate Auto/thread setting. The tray counts jobs, not worker processes.
The updater-capable worker needs one initial installation. Thereafter it accepts
matching, authenticated code updates from the paired manager only while idle,
restarts itself, and refreshes the tray. Settings and NAS files are preserved.
The tray's **Automatic updates from manager** switch can disable this. Runtime
dependency or bootloader changes require the installer; code updates use no sudo.

Select the worker and offline policy in **Configuration → Processing**, then save.
Archive extraction, mesh conversion, file cleaning, collage analysis/thumbnails/
previews/rendering and release compression use the selected device. Account access,
queue control, file delivery and history stay on the manager. Keep pairing files
outside shared release folders. Worker and manager versions and protocols must
match. When an installer update is required, rerun it; it asks before stopping a running
dedicated worker environment and preserves its settings. The dedicated worker
uninstaller never deletes external storage and refuses removal when original
input files are inside its private WSL disk. No deployment/install on a remote PC
is performed merely by enabling this setting.

## Archive filenames

Organizer jobs run independently of Telegram/MMF/Gumroad queues, with their own
Stop/Resume and progress. Download checks do not clear organizer results or wait
for unrelated organization work. Only competing changes to the same release
files are serialized; software updates still require all workers to be idle.

Storage settings also offers an optional archive naming template. The default
keeps original names. `{artist} - {month} - {model}` gives `Artist - YYYY-MM`
when there is no separate model; extensions and multipart suffixes are retained.
`{release}` and `{original}` are also supported. Existing matched files are
renamed only by organizer Preview → Apply. The preview shows the proposed name;
source filenames/message IDs remain in history. Upload release naming stays
separate from final storage naming. Running jobs retain their saved settings.
Applying a fresh preview automatically shelves any stopped job, keeping its
recovery journal and completed-file history. A running organizer job still blocks another Apply.
Organizer Apply uses the naming template for recognized collages too. Preview
lists the old and new names; Apply preserves image bytes and updates saved sets
and export records. Prepared distribution-release collages are protected from
renaming so existing upload receipts remain valid. Image extraction is unchanged.

## Local collage Auto-fill

Organize folders also offers **Create missing collages** on Apply and Resume
(off by default). It uses the editor’s Auto-fill grouping: multi-image models
get dedicated square collages and single-image models share overview collages,
with up to nine images each. Existing collages and manual drafts are preserved.
Enable image extraction too when the release has no extracted images yet.
Missing images are reported; failed collage creation can be retried with Resume
without repeating successful archive work. Generated collages remain editable.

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

## Optional MyMiniFactory connection

**All Beta features are for testers only: they are incomplete and buggy, and should not be relied on for regular use.**


Open **Configuration → MyMiniFactory account** in the manager and connect with your MMF username/email and
MMF password. Google-only accounts may first need an MMF password from the site's
Forgot password flow. Select creators from Shared with me, Tribes and Frontiers, their destination folders
and starting months, then save and check availability. Start downloads manually, or enable the saved Auto-download toggle on the MMF queue.
The MMF starting month filters each file's last-updated date, including updates
to older collections; release names still determine destination folders. Files
without a usable update date are flagged and excluded unless All (archiving) is
selected. Out-of-scope history stays recorded but is hidden from the queue.
Opening **MMF → Artists** automatically refreshes the creator list without reconnecting,
while showing saved artists immediately and preserving unsaved selections. Frontier pledges, add-ons and sign-up bonuses retain their names.
Routine scans check the current release month and five preceding months. Use
**Check older releases** for earlier dated releases and start their downloads
manually, even if Auto-download is enabled. Cached listings/history are retained.
Undated and ongoing welcome/reward collections stay in routine checks; explicitly
dated older collections require the manual check. The starting-month filter on
file update dates still applies. Routine scans refresh library metadata but skip
older per-model file-list requests. No additional service or dependency is needed.
Release rows distinguish monthly, welcome-pack, ongoing loyalty and other named
collections. For addenda, extract images and save a collage (one image is enough)
for the new file batch before packaging. The editor scopes images and drafts to
that batch; review candidates from shared galleries. Eve routes loyalty rewards
to the creator's Loyalty category, creating it if absent or appending when it
exists. Other named collections use your channel or Custom bot conversation.
Loyalty retries replace incorrectly named older channel uploads once, using Eve's
creator spelling and Loyalty filename/caption prefix. Correct uploads are reused;
local archives are unchanged. Bot format rejections are shown directly.
The same naming applies to channel-only uploads. Creator spelling is cached from
Eve's replies/menu; resolving it does not send files or publish a release.
For Tribe deliveries without release metadata, the library delivery date supplies the month,
not the model creation date. Explicit release months take priority. A real Tribe
membership takes precedence over a duplicate Frontier entry for unrecorded files.
No additional Python libraries, browser runtime, extension, daemon or scheduled
service is required. Python's standard library provides HTTP/TLS, cookie sessions
and SQLite; image extraction uses the package's existing 7-Zip installation.

Sessions and MMF database/partial files live under `data/mmf/`. Treat this directory
as private account data and exclude it from shared packages and Git. The app does
not save your password. Reconnect when MMF expires or invalidates the session.

MMF downloads save original archives under the release’s `MMF sources` folder
and automatically extract images. After creating a collage, **Make release**
builds one 7-Zip set per release, using the configured compression and volume
size (defaults: level 7 and 4000 MiB). Named releases such as Welcome Pack keep
their names. Allow local free space for originals, unpacked contents and output.
Packaging uses the bundled 7-Zip. Local staging files are removed only after
verified delivery and completion recording; delivered originals remain available.

## Docker on macOS and Linux

The optional Docker tester package has a separate [step-by-step guide](docker/README.md).
Install Docker Desktop on macOS, or Docker Engine with Compose on Linux, then
extract `Telegram-STL-Manager-Docker.zip` and run `Install-Linux.sh` (Linux) or `Install-macOS.command` (macOS). First startup
builds the image with visible output. Account configuration remains in the app.
The selected host destination is mapped to `/downloads`; application data uses
the persistent `telegram-stl-manager-data` Docker volume. Do not remove that
volume during updates. Public packages contain no saved credentials or sessions.

## Updating an existing installation

On Windows, open **Configuration → Application updates**. The app checks once
per day while a page is open and shows a red **Update available** link beside
the footer version; **Check for updates** checks immediately. **Install update**
waits for active tasks, pauses new tasks, downloads the GitHub release asset and
verifies its published SHA-256 digest. A visible Windows updater then backs up
the old installation, installs into the existing WSL environment and checks that
the new version starts. If startup fails, it restores the previous application
and saved state. No Git installation, administrator approval or Ubuntu reinstall
is needed. Keep the updater window open until it reports **Update complete**.
The updater blocks another app launch while replacing files. A WSL message
saying **The operation completed successfully** is an intermediate step, not
confirmation that the update is finished.

For versions without the updater, download `Telegram-STL-Manager-Windows.zip`
from this repository's GitHub Releases, extract it into a new folder and run
`Update-Windows.cmd` using the same Windows account as the original installation. Finish
all tasks first and type `UPDATE` when prompted. Do not use Reset or Uninstall.
This bootstrap update also installs the in-app updater for future versions.

Settings, sessions, subscriptions and history are retained. External download
folders, network shares and other WSL distributions are not deleted or replaced.
Private backups remain inside the dedicated distribution under
`/home/stl/telegram-stl-update-backups`; they can contain account data and must not
be shared. Update logs are in
`%LOCALAPPDATA%\TelegramSTLManager\logs\update-*\update.log`.
If interrupted, rerun `Update-Windows.cmd`; the updater recovers its previous transaction
before trying again. Keep backup folders until you have checked the new version.

The default update source is `bora77/telegram-stl-manager`. Public releases need
no login. If using a private fork, Configuration accepts a personal GitHub token
with Contents read access to that repository. Tokens stay in local private data,
are never shipped in packages, and are not forwarded to release download hosts.

In-app installation initially supports managed Windows/WSL installations only.
For Linux, stop the app, back up its `data` directory, extract the new runtime
package into a new directory, transfer your existing `data` directory and keep
the previous runtime for rollback. Preserve the Telegram session directory under
`~/.local/share/telegram-stl-tdl`. For Docker, stop the old container and replace
its image/container while retaining the same persistent volumes and destination
mounts; never remove data volumes when updating.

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

In **Configuration → Storage settings → Target mesh file format**,
choose Off (default), STL → DRC with geometry preservation, 24-bit or 20-bit
precision, or DRC → STL. Telegram converts complete downloaded archive sets
after image extraction and before their final save. MMF/Gumroad upload archives
keep the input mesh formats; their stored copies are converted after a verified
channel-only upload, or after publication in a bot workflow. Storage archives
use a `[DRC]`/`[STL]` suffix. Existing files are not converted retroactively.
Uploaded and stored checksums are tracked separately. Bot forwarding reuses the
verified upload; an explicit local re-upload sends the stored version, as shown
in its dialog. Conversion failure retains the original and the successful upload.
Use Retry storage only to retry without sending files again, or Stop storage to
cancel that processing. MMF/Gumroad source cleanup still waits for publication.
Progress shows file counts/current file and elapsed time. The saved report shows
actual mesh-file sizes and any retained files. For existing matched archives,
Organize folders uses the settings captured by Preview; Preview never converts.
Apply can convert even an already structured/recorded archive. New copies are
verified and recorded before originals are removed. A later preview recognizes
stored copies; changing the target to STL allows an explicit decode Apply.
Resume keeps the saved conversion mode and journal. MMF/Gumroad-managed release
archives keep their release workflow to protect upload receipts. Run a fresh
preview after changing the target format.

No expensive per-file comparison is run. Precision and saving figures in
settings are illustrative estimates.
STL attributes/colour, collisions, failed conversions and non-smaller DRC outputs
retain the original mesh; nested archives are reported and left unchanged.
DRC must be decoded for STL-only slicers. Decoding regenerates STL normals and
headers, so geometry preservation is not byte-for-byte file preservation.
The same mode applies to STL, triangular OBJ and simple mesh-only 3MF. OBJ
companion materials are retained; unsupported features and unsafe/missing
references keep the original OBJ. Only one untransformed millimetre 3MF mesh is
converted; complex projects/assemblies/materials are kept unchanged and reported.
Preserve geometry retains text coordinates that exceed float32 precision.
DRC → STL does not reconstruct OBJ materials or 3MF project settings.
Choose the target format separately from Draco precision. Keep original disables
conversion; Preserve geometry applies to all files. With 20/24-bit modes,
explicit Unsupported/No supports filenames or folders use 15 bits; supported
and unknown files retain the selected precision. Filename/nearest folder labels
win. Otherwise a quick, bounded raft-and-pillars scan can flag likely supports;
no detected raft remains Unknown. Results explain the choice. Existing DRC files
are kept when Draco is selected, or decoded when STL is selected, without an
automatic re-encoding pass.

Installed Windows/WSL and Docker runtimes bundle the official Draco codec and
license. There is no separate end-user install step. For a source checkout,
build it once using `python3 tools/build-draco.py` (CMake and a C++ compiler with
static standard libraries are required). The builder verifies a pinned source
checksum and writes `.tools/draco`; runtime updates include that directory.
Set `CMAKE` when building a Windows runtime package if CMake is not on PATH.
Uninstalling the app removes its bundled codec, not archives on your storage.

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

Auto at level 7 uses the balanced parallel profile for payloads of at least
256 MiB on four or more available logical CPUs: 64 MiB LZMA2 chunks and up to
1 GiB solid groups separated by extension. Smaller/manual/other-level jobs keep
the baseline layout. Available RAM, CPU quotas and competing worker lanes limit
encoder concurrency; the compression address-space guard is calculated for the
chosen resources. Untrusted extraction retains its existing guards. Compression
is lossless, but output size may change. The configured volume size splits the
output; it does not cap total release size.

Numbered addenda sent through Eve select the original release's creator, year and
month, then **Append to release**. Older monthly releases are supported for this
append flow. The tool verifies the existing release and additional-files prompt
before forwarding; it stops if the original release is not found. Welcome Pack
addenda use the Welcome Pack category instead of a month.

## Docker updates on Linux and macOS

Use **Update-macOS.command** on macOS or **`bash Update-Linux.sh`** on Linux from the installed Docker package folder. Keep the app running while it downloads and verifies the release and builds the image. It then blocks new tasks, waits for active work, retains the original data volume and starts the update using a copied volume. Failed startup rolls back; if interrupted, use the same OS-specific Update launcher with `--recover`. Settings, accounts, history and the external download-folder mapping are preserved. No Docker socket or privileged host access is given to the app. Keep the previous volumes and `.updates` recovery files; allow space for a state copy.

Older packages without the launcher/reservation endpoint need one manual package update first, after finishing tasks and stopping the app. Reuse the existing named volume and download folder. After guided updates, preserve `support/data-volume.txt` and `support/download-folder.txt` during manual replacement. See [the Docker guide](docker/README.md) for full recovery instructions. The app shows all release notes newer than the installed version, once per new version, with optional reminders.
