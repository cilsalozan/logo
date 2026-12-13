# Milestone 1 — Foundation: report

## Completed functionality

| Area | What works |
|---|---|
| App shell | PySide6 main window, dark theme, sidebar with the 9 sections from spec §16, a top bar showing the open project and its current production stage, window geometry remembered, Ctrl+N / Ctrl+1…9 shortcuts |
| Settings | `settings.json` (Pydantic, written atomically). A corrupt file is kept as `settings.corrupt.json`, not deleted. Settings page covers the projects folder, ffmpeg/ffprobe paths, default language/duration and narration WPM |
| Logging & recovery | Rotating log in `<data>/logs`. Unhandled exceptions are logged and shown in a dialog. A rotating backup of `project.db` (last 10) is taken every time a project is opened |
| Database | `app.db` holds the registry, AI provider configs, jobs and MCP tasks. Each project has its own `Project_Data/project.db` with the **full schema** from ARCHITECTURE §C (16 tables). WAL mode, foreign keys and busy timeout are on. A migration runner refuses databases from newer app versions |
| Project manager | Create: validated input, an ASCII Windows-safe folder name (Turkish letters transliterated, reserved names handled, unique suffix), the standard folder tree, the DB, the `project.json` manifest and the registry entry. Creation is atomic: the project is built in a temp folder and renamed into place. Also: list, open, edit and save metadata; import or re-locate a moved folder; remove from the list (files kept); detect a missing project folder; restore missing subfolders |
| Status tracking | `get_status` computes per-stage progress (research, script, media, recording, editing, render) and scene counts from real DB data. The dashboard shows this |
| System check | Detects FFmpeg/FFprobe (setting → bundled → PATH), version, encoders, and NVENC through a real test encode. Runs in a background thread |
| Background work | `run_in_background` helper: the UI never blocks, results arrive on the UI thread, and results for destroyed widgets are ignored safely |

## Tests

`pytest` gives **29 passed**, and `ruff check` is clean. The tests cover:

- folder sanitising
- schema, PRAGMAs and relationships
- the migration version guard
- the rule that research facts must reference a source
- the full project lifecycle: restart persistence, duplicates, moved project, import, remove-from-list
- status computation
- FFmpeg output parsing and the real FFmpeg probe
- offscreen UI tests: navigation, open/edit/save, dialog validation, background check

## Limitations / not yet implemented

- Research, Script & Scenes, Media Library, Recording Studio, Timeline Editor and Render & Export are
  placeholder pages labelled with their milestone. They have no non-functional buttons.
- The persistent `JobManager` (job table → worker with lease/heartbeat) is in the schema but not implemented
  yet. Milestone 3 brings it in, together with downloads.
- The AI provider config table exists, but there is no UI or keyring integration yet (Milestone 2).
- Development and testing happened on Linux, with the UI running offscreen. All code paths are cross-platform,
  but the app has not yet been run on Windows hardware: the camera, NVENC and Explorer integration need a
  real Windows test.
- Two app instances opening the same project are not prevented yet. WAL keeps that safe at the DB level, and
  a project lock file is planned for Milestone 4, when recording starts writing files.

## Next: Milestone 2 (awaiting approval)

AI provider abstraction (Null / Claude API / OpenAI / Ollama, keys in Windows Credential Manager),
Wikipedia/Wikidata/URL-import research sources, the research review UI with verification states, the script
editor, the scene splitter with duration estimates, and scene approval.
