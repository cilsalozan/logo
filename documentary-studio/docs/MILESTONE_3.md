# Milestone 3 — Media Discovery: report

![Media Library](screenshots/6_media_library.png)

## Completed functionality

### Media sources (`media/providers/`)
Each source is reached only through its official, documented API. Each search result carries its license.

| Source | Key | License handling |
|---|---|---|
| **Pexels** (video + photo) | free personal key | Pexels License → green |
| **Pixabay** (video + photo) | free personal key | Pixabay Content License → green |
| **Wikimedia Commons** | none | read per file from the file's license metadata. CC BY → green, CC BY-SA → amber, NC/ND/unknown → red. Restrictions such as personality rights downgrade green to amber |
| **NASA Image & Video Library** | none | amber: no NASA logo, no implied endorsement, and possible third-party material |
| **Internet Archive** | none | only items that declare a license URL are searched. Licenses are declared by the uploader, so they are at most amber |

- Pexels and Pixabay keys are stored in the **Windows Credential Manager**, never in settings or project files.
  *Settings → Media sources* lets you enable or disable each source and save or remove keys. Each source shows a
  link to where you get the free key.
- If one source fails (bad key, rate limit, malformed reply), the others still run, and the message says which
  source failed and why.

### Discovery engine (`media/discovery.py`, `media/service.py`)
- **Queries are built per scene** from four sources, with duplicate queries removed:
  - the scene's keywords;
  - the items in its visual description;
  - keywords extracted from the narration;
  - optionally, 3–5 English search phrases from the default AI provider. This helps Turkish scenes, because the
    libraries index English. It can be switched off in Settings.
- The scene's footage types decide whether **video or images** come first.
- **Ranking** is transparent and weighted. The main factor is text relevance: how well the result matches the
  keywords, visuals and narration, with keywords counting most. Further factors are:
  - agreement between queries;
  - resolution and clip length;
  - licence;
  - variety of creators.
- **Red licences** (unknown, non-commercial, no-derivatives) are never suggested; the report counts how many were
  skipped. **Duplicates** are removed in three ways: by source ID, by URL, and by a perceptual hash of the
  thumbnail, which catches the same clip uploaded to different sites. Results below a minimum relevance are dropped.
- **If a scene gets no relevant results, it is flagged "needs attention".** Nothing unrelated is shown to fill the gap.
- **Searching a scene again** replaces only the suggestions you haven't reviewed. Approved items stay, and rejected
  items are never suggested again for that scene.
- Up to N suggestions per scene are kept (Settings, default 6). Thumbnails are cached in
  `Project_Data/cache/thumbs`.
- Each scene shows its **coverage**: the length of approved footage (images count as about 5 s) compared with the
  estimated narration length.

### License gate, downloads, import (`media/service.py`, `media/download.py`, `media/probe.py`)
- **Approving an item checks its licence first:**
  - **Red** can never be approved.
  - **Amber** shows its conditions and needs your confirmation. The confirmation is stored.
  - **Green** approves directly.

  Attribution text is generated for every item. **Credits…** lists the attribution for every approved item, in
  scene order, ready to paste into the video description.
- **Nothing is downloaded before it is approved.** After approval the download starts automatically into
  `Media/Scene_XXX/`:
  - it continues from where it stopped (HTTP Range into a `.part` file), retries with backoff, and can be cancelled;
  - the SHA-256 is stored;
  - the download state is saved, so downloads interrupted by closing the app **resume when the project is
    reopened**;
  - a web page returned instead of a media file (a login wall) is refused, not saved as media.
- After download, **FFprobe** reads the real duration, resolution, frame rate and codec, and **FFmpeg** makes a
  thumbnail.
- **Importing your own files** copies them into the project; the originals are never moved or changed.
  - You declare the licence: own material, public domain, CC0, CC BY or CC BY-SA (both need the creator's name),
    files downloaded from Pexels or Pixabay, or unknown. Unknown can never be approved.
  - Files that are already in the project are recognised by checksum and reused, not copied again.
  - Files that aren't media are refused with a clear message.

### Media Library page
- **Scene list** with coverage and status. Scenes that need attention are shown in red.
- **Gallery** of thumbnails with badges: licence state (OK to use / Conditions / Not usable), approved or
  rejected, video length, and download state. Filters: this scene (all / to review / approved / rejected) or the
  whole library.
- **Detail panel**:
  - **video preview** (Qt Multimedia, loaded only when you press Play; it streams the small preview version, or
    plays the local file once downloaded);
  - licence with link, conditions and notes, credit line, and the queries that found the item;
  - download progress;
  - buttons: Approve, Reject, Undo decision, Download/Resume, Cancel, Remove from scene, Source page, Show file.
- **Drag an item onto another scene** to use it there too. An approved item stays approved.
- **Find for all scenes** searches scene by scene with progress and can be stopped. Everything runs in background
  threads, so the UI never freezes.

![Settings: media sources](screenshots/7_settings_media_sources.png)

### Windows test build (early, as requested)
- `packaging/documentary_studio.spec` produces a PyInstaller one-folder build with FFmpeg bundled.
- `DocumentaryStudio.exe --self-check report.json` checks the installed program in a temporary folder, without
  touching your data. It covers:
  - imports;
  - FFmpeg, including an encode;
  - the Windows credential store;
  - a project with a media import and probe;
  - building the whole UI.
- The GitHub Actions workflow `.github/workflows/documentary-studio-windows.yml` runs on every push that changes
  the app. It runs lint and **all tests on Windows**, builds the program, runs the self-check on the built `.exe`,
  and uploads the portable folder as **DocumentaryStudio-windows-test-build** (kept 14 days). Download it from the
  run's *Artifacts*, unzip it, and start `DocumentaryStudio.exe`. It is unsigned, so SmartScreen will ask for
  "More info → Run anyway".

### Database
- Schema **v3** adds two columns: `media_assets.download_error` and `media_assets.preview_url`. Older projects
  are upgraded automatically when opened, after the usual backup. The upgrade is tested.

## Tests
**83 passed** (up from 53), and ruff lint and format are clean. The new tests cover:
- licence classification (CC variants, PD, CC0, unknown → red);
- parsing every source's response format, including picking a 1080p file over 4K and resolving the NASA and
  Internet Archive file lists;
- query building and ranking: red results excluded, relevance order, results merged across queries, diversity;
- the full discovery run: no red items, perceptual duplicate removed, irrelevant result filtered out;
- searching again keeps approved items and never re-suggests rejected ones;
- the "needs attention" flag;
- AI query suggestions;
- keys not written to settings;
- the approval rules (red refused, amber needs confirmation, nothing downloaded before approval);
- downloading into `Media/Scene_001` with FFprobe metadata, resuming a partial download, refusing a login page;
- import copying instead of moving, reuse of duplicates, the attribution requirement, refusing non-media files;
- assign and unassign between scenes, and coverage;
- an offscreen UI test: search, approve, automatic download, assign to another scene;
- the media sources settings card;
- the v1→v3 migration.

The packaged build was also built and self-checked here, on Linux: **passed** (all checks except the credential
store, which this container doesn't have).

## Limitations
- The real APIs (Pexels, Pixabay, Commons, NASA, Internet Archive) have **not been called for real** here, because
  this development environment has no access to them. The tests use mocked responses in the documented formats.
  The first real search is the true test; please tell me if a source returns something odd.
- The test suite and the program have not yet run on Windows. The GitHub Actions workflow is the first time they
  do; see the run result in the message that accompanies this report.
- Relevance is keyword-based and can only use the text the libraries provide (titles, tags, descriptions). It
  can't "see" the footage. You still review and approve every item; nothing is approved automatically.
- Internet Archive and Wikimedia licences are declared by uploaders. The app shows them as they are declared and
  marks them amber, but it can't verify that the uploader held the rights.
- No paid sources are included (e.g. Storyblocks or Getty). They could be added later behind the same interface.
