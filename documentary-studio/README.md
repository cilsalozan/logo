# Documentary Studio

A local, AI-assisted Windows desktop application for producing documentary-style videos: topic → research →
script & scenes → automatic footage discovery → teleprompter recording → automatic edit → timeline → MP4.

- Architecture & roadmap: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Milestone reports: [1 — Foundation](docs/MILESTONE_1.md) · [2 — Research & Script](docs/MILESTONE_2.md) ·
  [3 — Media Discovery](docs/MILESTONE_3.md) · [4 — Recording Studio](docs/MILESTONE_4.md) ·
  [5 — Automatic Editing](docs/MILESTONE_5.md)

## Status

| Milestone | State |
|---|---|
| 1 Foundation | ✅ complete |
| 2 Research & Script | ✅ complete — AI providers (optional), Wikipedia/web/manual sources, fact review, script & scene editor ; **research assistant** (automatic Wikipedia research, or Claude on claude.ai without an API key) and *Next: write the narration* |
| 3 Media Discovery | ✅ complete — Pexels, Pixabay, Wikimedia Commons, NASA, Internet Archive; ranking, license gate, resumable downloads, local import |
| 4 Recording Studio | ✅ complete — camera/mic selection, preview, level meter, scene-by-scene, continuous and free (no script) recording, teleprompter (docked or own window, mirror, hotkeys), markers, takes; originals read-only, crash recovery |
| 5 Automatic Editing | ✅ complete — local speech recognition (faster-whisper), script alignment with retake removal, deterministic edit planner (mixed / picture-in-picture / presenter-led), footage matched per sentence, NEEDS FOOTAGE slates, date captions, chapter crossfades, versioned timelines |
| 6–9 | planned (see ARCHITECTURE §F); sections are visible and marked "not available yet" |

The finished product is a normal Windows installer (`DocumentaryStudioSetup.exe`, Milestone 9).
Until then there are two ways to run it:

- **Test build (no Python needed):** every push builds a portable Windows version with GitHub Actions and
  publishes it as the pre-release *docstudio-test-build*. Direct download (always the latest build):
  <https://github.com/cilsalozan/logo/releases/download/docstudio-test-build/DocumentaryStudio-windows-test.zip>.
  Unzip it and start
  `DocumentaryStudio.exe`. It is unsigned, so Windows SmartScreen asks for *More info → Run anyway*.
  FFmpeg is included.
- **From source, with one-click updates (fastest for testing):** set up once, then double-click
  `run_windows.bat`. It fetches the newest version from GitHub (`git pull`), updates the components and starts
  the app, in seconds instead of a 300 MB download:

  ```powershell
  winget install Git.Git Python.Python.3.12 Gyan.FFmpeg     # once; then open a new terminal
  git clone -b claude/laughing-knuth-vr9c4n https://github.com/cilsalozan/logo.git
  cd logo\documentary-studio
  .\run_windows.bat                                        # first run takes a few minutes
  ```

  Afterwards just double-click `logo\documentary-studio\run_windows.bat`. Your projects and settings live in
  `Documents\DocumentaryStudio`, separate from the program, so updating never touches them.

## Install (Windows 10/11)

1. Install **Python 3.12+** from python.org (tick "Add python.exe to PATH").
2. Install **FFmpeg** (needed for media thumbnails and metadata, later for editing and rendering):
   `winget install Gyan.FFmpeg` — or download a build and set its path in *Settings → FFmpeg*.
3. In a terminal inside this folder:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
documentary-studio          # or: python -m documentary_studio
```

For footage search, add your free **Pexels** and **Pixabay** API keys in *Settings → Media sources*
(Wikimedia Commons, NASA and Internet Archive need no key).

Optional: to let the app use AI, open *Settings → AI providers* and add Claude API, OpenAI or a local
Ollama model. Without one, everything works manually.

Data is stored in `%USERPROFILE%\Documents\DocumentaryStudio` (override with the `DOCSTUDIO_HOME`
environment variable). Each project is a self-contained folder that can be moved or copied; use
*Projects → Open project folder…* to add it back.

## Tests

```powershell
pytest            # Qt tests run offscreen automatically
ruff check src tests
```

Check an installation: `DocumentaryStudio.exe --self-check report.json` (or `python -m documentary_studio
--self-check`) runs a self-test in a temporary folder and writes a report.

Build the portable folder yourself: `pip install pyinstaller`, put `ffmpeg.exe`/`ffprobe.exe` in
`packaging/ffmpeg/bin/`, then `pyinstaller packaging/documentary_studio.spec --noconfirm` → `dist/DocumentaryStudio/`.

## Keyboard shortcuts

| Shortcut | Action |
|---|---|
| Ctrl+N | New project |
| Ctrl+1 … Ctrl+9 | Switch section |
