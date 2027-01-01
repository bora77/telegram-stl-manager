# Version history

## 0.2.31

- Add a persistent All activities switch in the top-right navigation. Pause checks, transfers, uploads and processing safely for travel; enable again without automatically resuming paused jobs.

- Fix Telegram downloads failing when the transfer cache and processing folder are on separate mounts. Verify the copied file and save its staging receipt before removing the cache payload.
- Automatically remove redundant local packed archives after successful release delivery. Add Configuration → Local package cleanup for verified older leftovers, preserving site caches, recovery backups and unfinished downloads.
- Repair unambiguous space/underscore differences in split ZIP/7z part names while preserving original Telegram download identities.
- Handle ambiguous ZIP text listings through structured metadata, and distinguish decoder crashes from damaged archive headers.
- Add Mark release broken to exclude current failed uploads from retries, with Allow retry to restore them later.
- Show addendum file counts and source size separately from full-release totals.
- Hide successful completed MMF check panels when idle, while retaining warnings and errors.

Update using the Windows in-app updater or your Docker platform's update launcher. Finish active tasks before updating. Existing settings, sessions and download history are retained.

## 0.2.30

- Show only the most recently downloaded release per artist in the last 30 days.
- Preview the latest posted Telegram release and its pictures from artist information, with cached thumbnails, manual refresh and a zoomable viewer.
- Continue transfers while completed archives are processed, including files from the same month. Process each complete archive set without waiting for the entire month.
- Scale the on-disk processing buffer with available space, up to 100 GiB, while retaining disk-space checks.
- Group download errors by release, show the actual error, and explain when retry controls are unavailable. Place notices below active work.
- Show three queued files by default, with a foldout for the rest.

Update using the Windows in-app updater or your Docker platform's update launcher. Finish active tasks before updating. Existing settings, sessions and download history are retained.

## 0.2.29

- Support MMF gallery pictures stored as MPO files: save their primary picture as a standard PNG for collage creation.
- Keep successfully retrieved gallery images when another image fails, and show a warning for skipped images. Report an error if no usable images could be retrieved.

Update using the Windows in-app updater or your Docker platform's update launcher. Finish active tasks before updating. Existing settings, sessions and download history are retained.

## 0.2.28

- Improve database concurrency so viewing status does not block recording completed downloads and organized files.
- Speed up large organizer jobs by indexing archive-part comparisons and reducing status payloads.
- Load download history promptly while collage discovery runs in the background. Use small cached thumbnails in the list and full-resolution images in the viewer.
- Automatically retrieve clearly linked Telegram release pictures when downloaded archives contain no usable images, then create the missing collage. Existing collages and manual drafts are preserved.
- Clarify backup instructions for SQLite WAL files: use SQLite's backup API or copy the complete application data directory with the app stopped.

Update using the Windows in-app updater or your Docker platform's update launcher. Finish active tasks before updating. Existing settings, sessions and download history are retained.

## 0.2.27

- Fix repeated standalone PDFs being treated as missing archive parts. Resume reuses verified staged downloads while multipart archives retain completeness checks.
- Show only actual downloads in the recent-download history. Organizing existing files still records them for duplicate prevention.
- Offer standalone archive replacement from Organizer, preserving the existing file in a local backup before replacement.
- Suggest matches when filenames differ only by an artist prefix and sizes agree. Require confirmation before processing and recording the match.
- Label unmatched files as No Telegram match or Not recorded, with Review files controls in affected release rows.
- Keep changing organizer operation details below the stable overall-progress display.

Update using the Windows in-app updater or your Docker platform's update launcher. Finish active tasks before updating. Existing settings, sessions and download history are retained.

## 0.2.26

- Keep organizer progress steady while work runs: changing operation messages appear in the details panel instead of popping in and out above the overall percentage.

## 0.2.25

- Repair missing or incomplete archive parts directly from the affected organizer release row, as well as the job panel.
- Show organizer collage thumbnails and compact matching indicators; keep release details collapsed during previews and group processing controls together.
- Retrieve release pictures from Telegram on demand when archives contain no images, with previews, Select all and explicit image selection.
- Recognize intentional No Release placeholders and preserve image extraction records when archives are renamed.
- Improve release upload confirmation and Welcome Pack addendum handling; default to bot release after a successful upload to your release channel.
- Show the latest four versions first, with older history available to expand.

Update using the Windows in-app updater or your Docker platform's update launcher. Finish active tasks before updating. Existing settings, sessions and download history are retained.

## 0.2.24

- Show a compact recent-download history beneath each queue: downloads from the last 30 days, newest first, with artist, release and size beside a collage thumbnail.
- Zoom collage previews with buttons, mouse wheel or touch pinch; drag to pan and use Fit to reset.
- Automatically create missing square collage sets after Telegram downloads finish each artist/month, using the same model grouping as the organizer. Existing user images and manual drafts are preserved.
- Prepare queued release archives while another release uploads or completes its bot conversation. Uploads and bot conversations remain sequential.
- Return to the originating queue and release after saving collages successfully, and prevent delayed responses from restoring stale queue controls.
- Recognize saved images in renamed release folders and keep completed backfill progress out of the normal history view.

Update using the Windows in-app updater or your Docker platform's update launcher. Finish active tasks before updating. Existing settings, sessions and download history are retained. The optional processing worker receives matching code updates from the manager when connected and idle.

## 0.2.23

- Show download history beneath each queue, with the most recently downloaded release per artist, newest completion first, and saved collage previews.
- Prepare queued release archives while another release uploads or completes its bot conversation. Uploads and bot conversations remain sequential.
- Return from a successful collage save to the originating queue and release, restoring pagination and expanding the release.
- Keep newer queue progress from being overwritten by delayed responses, and refresh after release actions reliably.
- Warn before leaving the collage editor during an unfinished save.

## 0.2.22

- Add an optional processing worker (Beta) for another computer, with Windows installation, a tray icon, job status and automatic idle code updates. Processing on this machine remains the default.
- Delegate archive processing, image analysis, collage rendering and content verification to the selected worker. Keep file publication, queues and download history in the main app.
- Improve automatic compression and image parallelism using available CPU and memory, with background priority and bounded recovery from decoder memory limits.
- Process independent organizer archives concurrently and show release-first progress with the current release and processing computer.
- Group organizer results by folder with an Apply folder action, a larger artist heading, simpler summaries and consistent exact file sizes. Organize folders is no longer marked Beta.
- Fix false verification failures caused by cached NAS timestamps, and safely retry temporary storage errors without overwriting existing files.

Update the manager using its optional Windows updater or the Docker update launcher. To use another Windows computer for processing, install the separate worker package and follow the pairing instructions in Configuration. Existing settings and history are retained. Finish active processing before updating; worker runtime changes may require rerunning its installer.

## 0.2.21

- Add configurable storage filename templates for archives and organizer-managed collages. Omit the model section when absent, preserve multipart suffixes, and preview existing-file renames before applying them.
- Clean collage model names by removing repeated artist/month prefixes, archive extensions and image-folder labels. Use consistent spaced filename separators while continuing to recognize older filenames.
- Rename recognized collages without rerendering their images, updating saved-set references. Collages pinned by prepared distribution releases retain their names.
- Safely consolidate identical archives received under different source names while preserving download identities and image history.
- Automatically shelve stopped organizer jobs when applying a fresh preview, retaining their journals and completed-file records.
- Keep organizer status, controls and results independent of download/platform queues. Availability checks can run during organization without hiding its results.
- Fix completed organizer status failing to load after filename-only processing.

Update using the optional in-app updater on Windows, or your Docker platform’s update launcher. Existing settings and history are retained; filename templates are optional and default to keeping original names.

## 0.2.20

- Optionally create missing square collage sets while organizing: multi-image models get dedicated collages and single-image models share overviews, using the same Auto-fill as the editor. Existing collages and manual drafts are preserved; interrupted sets can be resumed.
- Filter the organizer artist dropdown to creators with assigned folders.
- Show release-level collage coverage alongside organizer file counts, including missing collages and total collage images.
- Recognize standalone numbered RAR archives from their actual metadata, avoiding false missing-volume errors in downloads and organization.
- Add optional target mesh formats under Storage settings, including Draco encoding and DRC-to-STL decoding. Keep original is the default; DRC requires decoding for slicers without Draco support.
- Apply storage conversion to Telegram downloads and explicitly organized archives, with saved progress and verified output receipts. Distribution-platform releases retain their original mesh formats for uploading and convert stored copies afterward; failed storage work can be retried without uploading again.

Existing Windows installations can use the optional in-app update. Docker installations use their platform update launcher. Settings, subscriptions and download history are retained.

## 0.2.19

- Distinguish monthly releases, welcome packs, ongoing loyalty rewards and named collections in distribution queues.
- Give addenda their own image selection and collage drafts, with single-image support and saved image receipts for each package.
- Support Eve's Loyalty category, creating or appending according to the bot's reply.
- Use consistent loyalty filenames and captions for channel-only and bot releases, without repeating the artist name. Older incompatible channel uploads are replaced once; compatible uploads are reused.
- Show bot format rejections immediately and clear obsolete workflow errors after a successful retry, preserving attempt history.

## 0.2.18

- Speed up routine MyMiniFactory scans by checking the current release month and five preceding months instead of every past release.
- Add Check older releases for manually finding additions to older collections. Historical downloads remain manual even with Auto-download enabled.
- Keep ongoing welcome packs, loyalty collections and undated releases in routine checks, and retain previously detected files and download history.

## 0.2.15

- Resume incomplete Telegram downloads using saved, checksum-verified chunks across retries and application restarts. Missing or damaged chunks are downloaded again. Older partial files without checkpoints restart from zero.
- Retry unexpected Telegram connection-engine closures automatically, with bounded attempts and Stop support.
- After connection retries are exhausted, a successful later scheduled scan permits one new retry batch for the saved queue. Stop can cancel a waiting retry.
- Keep reused local bytes out of the displayed download speed.

## 0.2.14

- Default new and Auto-fill collage cards to square output, including featured layouts.
- Prefer group-shot filename clues for the featured image, then use visual composition to find plausible overviews and deprioritize parts sheets.
- Explain why a featured image was selected and flag uncertain suggestions for review. Refresh cached image analysis for the improved selection method.

## 0.2.13

- Show prominent low-space warnings for both the local staging drive and final download destination in Telegram, MyMiniFactory and Gumroad queues.
- Check space before downloading archive sets, allowing for split parts, active transfers and temporary copies when staging and destination share a drive. Space errors explain what is needed and retain unfinished work for Resume.
- Keep incomplete archive sets until missing downloads finish, avoiding misleading archive-damage errors.
- Clear stale disk-space and archive warnings after a successful Resume while preserving genuine unresolved errors.

## 0.2.12

- Fix first-time Docker installation to display the renamed Markdown usage notice. OS-specific Install launchers can now complete acknowledgment and continue startup.

## 0.2.11

- Move source/package manifests and the internal runtime launcher into tools/ to keep the project root focused on documentation.
- Update Windows startup, packaging checks and installation guides for the new internal paths. User-facing OS-specific launchers remain unchanged.

## 0.2.10

- Separate public source files from deployed application packages; exclude tests, Git helpers, package builders and obsolete Desktop automation from runtimes.
- Use a dedicated public roadmap for Upcoming features and keep maintainer-only instructions and work history local.
- Add consistent OS-specific Install, Start, Stop and Update launchers, retaining compatibility entry points for older updaters.
- Refresh installation guides and use Markdown for copyright and usage notices without changing their wording.
- Mark Organize folders as Beta and add an auto-filled collage-editor screenshot using demonstration images.

## 0.2.9

- Add a host-side Docker update launcher for Linux and macOS with verified downloads, preserved state volumes, automatic rollback and interrupted-update recovery. Older Docker packages need one manual upgrade to obtain the launcher.
- Show new-release notifications with all changes since the installed version, optional reminders and a link to update instructions.
- Group browser code, templates and supporting guides into dedicated folders; keep generated pages in private application data.
- Add demonstration screenshots, contributor credits and clearer guidance about later additions to older artist releases.

## 0.2.8

- Clarify the project's purpose: subscription downloads, release organization and optional personal archiving in a private Telegram channel. Documentation-only change; downloadable application packages remain at 0.2.7.

## 0.2.7

- Improve packaging-time PDF washing with page progress, signed-document protection and verification of saved content.
- Show the connected Telegram account name, with consistent account status styling and reconnect controls.
- Simplify configuration: contextual Beta labels, clearer STL cleaner explanations and upload-size warnings only above 4000 MiB.
- Remove MyMiniFactory's Beta label while retaining its visibility setting; Gumroad and STL cleaning remain Beta.
- Hide TOC help after a successful import and show a lighter Update artists button for subsequent imports.
- Add the Cults3D importer to Upcoming features.

## 0.2.6

- Add a default-on timestamp privacy option for PDF, JPEG, PNG and WebP files in newly generated release archives.
- Preserve original downloads, image quality and attribution while removing known date metadata from staged copies.
- Show the current file and progress during timestamp cleanup; retain sources if cleanup cannot safely complete.

## 0.2.5

- Retry transient download failures with visible reconnect status and bounded, cancellable waits.
- Resume HTTP transfers with validated ranges and server validators; refresh temporary download links without mixing changed file versions.
- Retain detected Telegram files after incomplete checks and preserve local sources when network-storage writes fail.
- Do not replay uncertain uploads or bot actions automatically.

## 0.2.4

- Load MMF/Gumroad queues from saved status without scanning storage; refresh only visible unfinished releases in the background.
- Skip filesystem checks for finished releases until an explicit action needs their files.
- Align availability checks to shared clock slots across all queues, independent of manual-check times.
- Use consistent next-check and interval status lines across providers.
- Caption dedicated collage images with their model/set name and mixed overviews as Collage; allow the type to be edited.

## 0.2.3

- Create dedicated featured collages for multi-image model sets and shared overviews for single-image models.
- Add editable collage cards, model/set titles, image labels and upload inclusion controls.
- Save explicit collage sets and upload all selected images before archives; forward the same set during bot delivery.
- Keep legacy single-collage releases compatible and reject incomplete or changed collage sets before upload.

## 0.2.2

- Add local, AI-free collage Auto-fill with duplicate removal, source-based grouping, quality preferences and editable fallback selections.
- Show analysis progress and selection explanations, with Shuffle and Undo controls.
- Automatically fill an empty collage when opening Create collage from a release queue; preserve existing drafts and saved images.
- Default new collages to square output and avoid repeating the artist name in generated titles.
- Preserve image provenance during extraction and gallery downloads to improve grouping.

## 0.2.1

- Give Telegram and MMF Auto-download controls the same switch design, aligned with the queue action row.
- Improve Off/On styling and mobile layout while preserving saved settings.

## 0.2.0

- Add independent, saved Auto-download toggles to the Telegram and MMF queues, both off by default.
- Automatically start detected downloads while a manager page is open, using each provider's existing check interval.
- Prevent duplicate automatic starts across tabs and leave failed or stopped runs for manual Resume. Packaging and publishing remain manual.
- Accept the full hostname of the configured local NAS in the mount verification check.

## 0.1.34

- Reorganize the README into platform features, release workflow, setup, troubleshooting and development sections.
- Clarify packaging, publication, addenda and source cleanup, and remove repeated explanations. Application behavior is unchanged.

## 0.1.33

- Use automatic 7-Zip threading by default, with a configurable fixed limit under Release packaging.
- Automatically route Welcome Packs through Eve's Welcome Pack category.
- Send numbered addenda through the original creator/year/month and Append to release, including older months.
- Verify addendum captions correctly when forwarding existing release-channel messages, including older upload receipts.

## 0.1.32

- Show file counts, bytes checked and speed during release input verification.
- Keep progress updates responsive while network storage is busy using a lightweight local status endpoint.
- Use Image-shaped rows as the default for new collages, while preserving saved layouts.
- Support single-image collages with uncropped, proportional preview and export.

## 0.1.31

- Show live source-cleanup progress, current file, verification speed and removal counts; publication confirmation returns immediately.
- Keep confirmation dialogs closable and show a clear timeout message when the server does not respond.
- Queue release workflows and upload to the release channel before anonymously forwarding to a bot; reuse verified channel uploads.
- Recover stale bot buttons and retry completion without resending delivered files.
- Include release gallery images inside prepared archives and exclude obsolete MMF archives from re-downloads and packaging.
- Preserve publication history, clean up verified sources after publication, and keep superseded failed attempts out of finished releases.
- Show archive preparation progress in the release queue and allow existing packages to be re-uploaded independently of new downloads.

## 0.1.30

- Filter MMF downloads by each file's update date, including additions to older collections, while preserving original release folders.
- Recognize existing archive history and show recorded files alongside new release files.
- Collect additional MMF gallery images even when archives already contain pictures.
- Skip invalid MMF file metadata without aborting availability checks.
- Restart unfinished Telegram transfers from zero and report unavailable file chunks more clearly.
- Include artist tag filters, optional STL cleaning, and the initial setup usage notice.


## 0.1.26

- Add an optional Gumroad Beta with account sign-in, verification codes, artist subscriptions, availability checks and manual downloads.
- Organize Gumroad downloads and images with the shared collage and release workflow, including new files added to older releases.
- Explain how Google sign-in users can set a separate Gumroad password for the connector.
- Apply the testers-only warning to all Beta features.
- Fix MMF image downloads with spaces or Unicode characters in their URLs.
- Compact the release filter and center pagination, showing 20 releases per page.

## 0.1.25

- Speed up MMF availability checks with four concurrent model requests and per-model progress, while continuing to detect updates to older releases.

## 0.1.24

- Store MMF originals directly in MMF sources, using readable folders only for filename collisions; preserve duplicate-named archives from the same model.
- Choose channel delivery, a bot conversation, or manual completion from the Make release dialog.
- Reuse prepared archives for re-upload and show bot conversation progress until publication is confirmed.

- Hide empty error messages in the release dialog.

## 0.1.23

- Allow releases published outside the tool to be marked as finished; new file versions reopen them for addenda.
- Enable the full packaging workflow for named Frontier collections, including numbered addenda.
- Align MMF release rows consistently and improve their mobile layout.
- Add a prominent testers-only warning beside MMF Beta activation and in the installation guides.

## 0.1.22

- Fix Tribe releases hidden by older duplicate Shared-with-me entries.
- Prefer actual Tribe membership over duplicate Frontier entries for unrecorded files.
- Use the MMF delivery month when Tribe release metadata is missing, preserving explicit release months and recorded destinations.
- Show when a release month comes from its MMF delivery date.

## 0.1.21

- Added MMF Tribes and Frontiers alongside Shared with me, with duplicate model detection and preserved download history.
- Refresh MMF creators automatically when opening Artists, preserving unsaved selections and showing saved artists if refresh fails.
- Default empty creator folders to the artist name on both artist pages.
- Keep navigation visible above an independently scrolling content area, including on mobile.
- Explain how to find and import the Telegram Table of Contents during setup.

## 0.1.20

- Automatically use Windows name resolution when WSL cannot resolve a NAS hostname.
- Ask for the NAS LAN IPv4 address when automatic resolution fails, preserving the share and subfolder.
- Resolve saved NAS names again on reconnect instead of pinning an automatically discovered address.

## 0.1.19

- Added specific NAS connection diagnostics without exposing raw credentials.
- Remember the network path and username after connection and show a saved-share indicator.
- Refresh the installed NAS helper during Windows updates and restore it on rollback.

## 0.1.18

- Accept network-share paths with a trailing backslash copied from Windows Explorer.
- Show NAS connection errors beside the connection form.
- Keep the entered password available for retry after a failed connection.

## 0.1.17

- Guided first-time configuration through four steps, ending with Review & finish.
- Blocked setup completion for missing or unsaved settings, with links to the relevant step.
- Updated installation guides and improved unavailable-folder validation.

## 0.1.16

- Added a footer link to version history and upcoming features, together on one page.

## 0.1.15

- Added a prominent latest Windows installer link to the project README.
- Updated the AI installation prompt for guided Windows setup, the tray launcher, optional updates and Docker.

## 0.1.14

- Prevented competing app launches while a Windows update replaces application files.
- Improved startup-failure diagnostics and clarified the update completion message.

## 0.1.13

- Added optional Windows updates through Configuration, with a red update notice beside the footer version.
- Added verified downloads, backups, startup checks and rollback for updates.
- Fixed saving verified files to Windows drives when the filesystem rejects the Linux rename operation.

## 0.1.12

- Show incomplete download runs as errors and retain guidance to resume unfinished work.

## 0.1.11

- Moved application code, tests and maintenance tools into dedicated subdirectories.

## 0.1.10

- Added the Windows tray launcher, browser shortcuts and access to logs.
- Clarified that mapped network drives must be configured as network shares.
