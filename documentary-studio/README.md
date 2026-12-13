# Documentary Studio

A local, AI-assisted Windows desktop application for producing documentary-style videos: topic → research →
script & scenes → automatic footage discovery → teleprompter recording → automatic edit → timeline → MP4.

- Architecture & roadmap: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Milestone reports: [1 — Foundation](docs/MILESTONE_1.md) · [2 — Research & Script](docs/MILESTONE_2.md)

## Status

| Milestone | State |
|---|---|
| 1 Foundation | ✅ complete |
| 2 Research & Script | ✅ complete — AI providers (optional), Wikipedia/web/manual sources, fact review, script & scene editor |
| 3–9 | planned (see ARCHITECTURE §F); sections are visible and marked "not available yet" |

The finished product is a normal Windows installer (`DocumentaryStudioSetup.exe`, Milestone 9).
Until then, run it from source as below.

## Install (Windows 10/11)

1. Install **Python 3.12+** from python.org (tick "Add python.exe to PATH").
2. Install **FFmpeg** (needed from Milestone 3 on; checked already now):
   `winget install Gyan.FFmpeg` — or download a build and set its path in *Settings → FFmpeg*.
3. In a terminal inside this folder:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
documentary-studio          # or: python -m documentary_studio
```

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

## Keyboard shortcuts

| Shortcut | Action |
|---|---|
| Ctrl+N | New project |
| Ctrl+1 … Ctrl+9 | Switch section |
