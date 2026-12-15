# Documentary Studio — Architecture & Development Plan

Status: **Design v1** (accompanies Milestone 1). Target: Windows 10/11, Python 3.12+, PySide6, local-first.

This document covers:

- **A.** System architecture
- **B.** Folder structure
- **C.** Database schema
- **D.** Module interfaces
- **E.** Dependencies
- **F.** Roadmap
- **G.** Risks
- **H.** Initial implementation plan

It also has a section on how the media, recording and editing modules work together (§ I), with the emphasis on timing.

---

## 0. Spec analysis — key decisions

| Topic | Decision | Why |
|---|---|---|
| Where the data lives | **One SQLite DB per project** (`Project_Data/project.db`), plus a small **app DB** (`app.db`) for the project registry, AI provider configs, MCP tasks and the job queue. | Projects become portable: you can copy a folder to an external drive or another PC. If a DB gets corrupted, the damage stays inside one project. Backing up a project means copying its folder. |
| Source of truth for edits | The timeline is **non-destructive**. Clips point into the original files with in/out points. Originals are never rewritten. | Spec §10, §18, §21.12. |
| Units of time | Integer **microseconds** (`*_us`) everywhere. Frame snapping happens only at render. | No float drift. Works for any frame rate. |
| The master clock | Inside a scene, the **narration audio decides the timing**. Visuals are fitted to the narration, never the other way round. | This is how real documentary editing works, and it makes automatic editing deterministic (§ I). |
| AI | AI is an optional add-on behind a `LLMProvider` interface. The **NullProvider** (no AI, manual and template-based) is always available. Claude Desktop does its work *through MCP tools*. The app never calls a Claude subscription itself. | Spec §4. |
| Background work | Business logic does not depend on Qt. Long work runs as **Jobs** (thread pool or subprocesses). Network-bound jobs use asyncio and httpx. The UI watches jobs through a Qt signal bridge. | This keeps the UI from freezing. The MCP process and the GUI can share the same job queue. |
| Secrets | API keys are kept in the **Windows Credential Manager** (via `keyring`). They are never stored in SQLite or JSON. | Spec §19. |
| Rendering | FFmpeg. The renderer **renders each scene to its own segment, then joins them (concat)**. | Filter graphs stay small. Progress is easy to report. Cancelling is clean. A re-render after an edit only redoes the scenes that changed. |
| Speech recognition | **faster-whisper** (CTranslate2), running on CUDA on the RTX 3060. | It is about 4× faster than openai-whisper, does not need PyTorch, gives word-level timestamps, and handles Turkish and English. |

---

## A. System architecture

```
┌──────────────────────────────── Presentation (PySide6) ─────────────────────────────────┐
│ Dashboard │ Projects │ Research │ Script&Scenes │ Media │ Recording │ Timeline │ Render │ Settings │
│                 ViewModels / Qt adapters (signals, models, JobBridge)                   │
└──────────────────────────────────────────┬──────────────────────────────────────────────┘
                                           │ calls service interfaces (no SQL, no FFmpeg in UI)
┌──────────────────────────────── Application services ───────────────────────────────────┐
│ ProjectService  ResearchService  ScriptService  MediaDiscoveryService  DownloadManager  │
│ RecordingService  TeleprompterController  AudioService  EditPlanner  TimelineService     │
│ SubtitleService  RenderService  JobManager  EventBus                                     │
└───────┬────────────────┬──────────────────┬─────────────────┬───────────────────────────┘
        │                │                  │                 │
┌───────▼──────┐ ┌───────▼────────┐ ┌───────▼───────┐ ┌───────▼──────────────────┐
│ Persistence  │ │ AI providers   │ │ Media         │ │ System adapters          │
│ SQLAlchemy   │ │ Null / Claude  │ │ providers     │ │ FFmpeg/FFprobe, NVENC,   │
│ app.db +     │ │ API / OpenAI / │ │ Pexels,Pixabay│ │ Qt Multimedia capture,   │
│ project.db   │ │ Ollama         │ │ Wikimedia,NASA│ │ faster-whisper, keyring  │
│ + manifests  │ │                │ │ InternetArch. │ │ filesystem               │
└──────────────┘ └────────────────┘ └───────────────┘ └──────────────────────────┘

┌──────────────── MCP server (separate process, stdio, launched by Claude Desktop) ───────┐
│ Thin adapter: MCP tool ⇄ the same application services. It queues heavy jobs (render,   │
│ download, transcription) in app.db; a worker (the GUI, or `docstudio worker`) runs them.│
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

**Layering rules**

1. `ui` may import `services`, `schemas` and `core`. It must never import `db.models` directly; it gets Pydantic DTOs instead.
2. `services` may import `db`, `providers` and `system`. They must not import Qt. That lets them be tested headless and reused by MCP.
3. Providers (AI, media, capture, encoder) are interfaces with registries, so new ones can be added without changing services.
4. The `EventBus` is a plain in-process publish/subscribe system, e.g. `project.updated`, `job.progress` and `scene.status_changed`. The UI bridges it to Qt signals.

**Module map** (spec §3, letters A–Q)

| Spec module | Package |
|---|---|
| A Desktop UI | `ui/` |
| B Project Manager | `projects/` |
| C AI Provider Manager | `ai/` |
| D Research Engine | `research/` |
| E Script & Scene Generator | `script/` |
| F Media Discovery | `media/providers/`, `media/discovery.py`, `media/service.py` |
| G Download Manager | `media/download.py` |
| H Teleprompter | `recording/teleprompter.py` + `ui/pages/recording/` |
| I Recording Studio | `recording/` |
| J Audio Processing | `audio/` |
| K Automatic Editing | `editing/planner/` |
| L Timeline Editor | `editing/timeline.py` + `ui/pages/timeline/` |
| M Subtitles | `subtitles/` |
| N Rendering | `render/` |
| O MCP Server | `mcp_server/` |
| P Local Database | `db/` |
| Q Logging & Recovery | `core/logging_setup.py`, `projects/backup.py`, `core/jobs.py` |

---

## B. Folder structure

### Source tree

```
documentary-studio/
├── pyproject.toml
├── requirements.txt
├── README.md
├── docs/ARCHITECTURE.md, MILESTONE_1.md, ...
├── src/documentary_studio/
│   ├── __main__.py            # `python -m documentary_studio`
│   ├── app.py                 # bootstrap: paths, logging, DB, services, UI
│   ├── config.py              # AppPaths, AppSettings (pydantic, settings.json)
│   ├── core/                  # errors, ids, time utils, events, jobs, logging
│   ├── db/                    # engine/session factories, models (app + project), migrations
│   ├── projects/              # schemas, folder layout, ProjectService, backups, status
│   ├── ai/                    # LLMProvider protocol, registry, null/claude/openai/ollama
│   ├── research/              # SourceProviders (Wikipedia, Wikidata, URL import, web search)
│   ├── script/                # ScriptService, scene splitter, duration estimator
│   ├── media/
│   │   ├── providers/         # pexels, pixabay, wikimedia, nasa, internet_archive (local import lives in service.py)
│   │   ├── discovery/         # query builder, ranker, dedupe
│   │   ├── licenses.py        # license normalization + risk classification
│   │   ├── download.py        # resumable downloader
│   │   └── thumbnails.py      # ffmpeg thumbnails / preview clips, phash
│   ├── recording/             # capture devices, recorder, markers, teleprompter model
│   ├── audio/                 # loudness normalize, denoise, ducking plans
│   ├── subtitles/             # whisper transcription, alignment, SRT
│   ├── editing/               # EditPlan IR, planner policies, timeline model, undo stack
│   ├── render/                # ffmpeg graph builder, encoders (x264/NVENC), render jobs
│   ├── system/                # ffmpeg discovery, GPU checks, device enumeration
│   ├── mcp_server/            # FastMCP tool definitions
│   └── ui/                    # main window, theme, pages/, widgets/, Qt bridges
└── tests/
```

### Per-user data tree

The default location is `%USERPROFILE%\Documents\DocumentaryStudio`. It can be changed with the `DOCSTUDIO_HOME` environment variable or in Settings.

```
DocumentaryStudio/
├── app.db                     # registry, AI configs, MCP tasks, job queue
├── settings.json
├── logs/documentary_studio.log (rotating)
├── cache/                     # thumbnails/previews of *unapproved* candidates, model cache
└── Projects/
    └── The_Return_of_Humanity_to_the_Moon/
        ├── project.json       # human-readable manifest (id, title, schema version) — recovery aid
        ├── Research/  Sources/  Script/
        ├── Media/Scene_001/ Scene_002/ ... Media/_Unassigned/
        ├── Recording/         # ORIGINAL takes — never modified
        ├── Audio/             # processed derivatives (normalized narration, music)
        ├── Subtitles/ Graphics/ Timeline/ Exports/
        └── Project_Data/
            ├── project.db
            └── backups/project-YYYYmmdd-HHMMSS.db (last 10, created on open)
```

Paths are stored **relative to the project root** in the DB, so a moved project still works. Paths are checked for Windows reserved names, illegal characters and the `MAX_PATH` limit.

---

## C. Database schema

All IDs are `CHAR(32)` UUID4 hex strings. Every table also has `created_at` and `updated_at` columns (UTC). SQLite runs with `PRAGMA journal_mode=WAL`, `foreign_keys=ON` and `busy_timeout=5000`.

### app.db

| Table | Key columns |
|---|---|
| `schema_meta` | key, value (`schema_version`) |
| `project_registry` | id (= project id), title, path (absolute), last_opened_at, pinned |
| `ai_provider_configs` | id, provider_type (`null`,`claude_api`,`openai`,`ollama`), display_name, model, base_url, enabled, is_default, secret_ref (keyring key name — **never the key**), options_json |
| `mcp_tasks` | id, tool_name, project_id?, input_json, status, result_json, error, job_id? |
| `jobs` | id, kind (`download`,`render`,`transcribe`,…), project_id?, payload_json, status (`queued`,`running`,`succeeded`,`failed`,`cancelled`), progress (0–1), message, claimed_by, heartbeat_at, attempts, error |

### project.db (one per project)

```
projects 1─┬─* sources ─────────────* research_items (fact/claim/date/quote)
           ├─* scripts (versioned) 1─* scenes
           ├─* media_assets *─1 media_licenses        (asset ↔ scene via scene_media)
           ├─* recording_sessions 1─* recordings 1─* recording_markers
           ├─* audio_assets
           ├─* timelines (versioned) 1─* timeline_items
           ├─* subtitle_files
           └─* render_jobs
```

| Table | Key columns |
|---|---|
| `schema_meta` | key, value |
| `projects` | id, title, topic, target_duration_s, language (`en`,`tr`,…), style, audience, instructions, presentation_style (`mixed`,`pip`,`presenter_led`), stage, folder_name |
| `sources` | id, project_id, url, title, publisher, author, published_at, accessed_at, source_type (`official`,`scientific`,`government`,`museum`,`news`,`encyclopedia`,`other`), reliability (1–5), snapshot_path, notes |
| `research_items` | id, project_id, source_id, kind (`fact`,`date`,`quote`,`claim`,`figure`), text, event_date, verification (`verified`,`single_source`,`contradicted`,`uncertain`), contradicts_item_id, approved |
| `scripts` | id, project_id, version, title, status (`draft`,`approved`), full_text, generated_by (`manual`,`template`,provider id), is_current |
| `scenes` | id, script_id, project_id, **stable_key** (`scene_001`, never reused), order_index, title, narration_text, est_duration_us, visual_description, search_keywords_json, footage_types_json, on_screen_text, graphics_json, presenter_mode (`on_camera`,`voice_over`,`intro_then_vo`,`auto`), chapter_start (bool), source_refs_json, status, narration_hash, approved |
| `media_licenses` | id, code (`pexels`,`pixabay`,`cc0`,`pdm`,`pd`,`pd-usgov`,`cc-by-4.0`,`cc-by-sa-4.0`,`cc-by-nc-…`,`nasa`,`own`,`unknown`…), name, url, commercial_ok, modifications_ok, attribution_required, share_alike, risk (`green`,`amber`,`red`), notes |
| `media_assets` | id, project_id, kind (`video`,`image`,`audio`,`graphic`), origin (`provider`,`local`,`generated`), provider, provider_asset_id, original_url, page_url, creator, creator_url, license_id, attribution_text, title, description, tags_json, duration_us, width, height, fps, codec, file_format, local_path, thumbnail_path, preview_path, phash, file_size, sha256, download_status, downloaded_at, approval (`candidate`,`approved`,`rejected`), license_acknowledged (bool), download_error, preview_url (v3) |
| `scene_media` | scene_id, asset_id, relevance, rank, query_used, approval, pinned, in_us?, out_us? (preferred sub-range) |
| `recording_sessions` | id, project_id, mode (`scene`,`continuous`), camera_id, mic_id, resolution, fps, started_at, ended_at, notes |
| `recordings` | id, session_id, scene_id? (scene mode), take_number, kind (`av`,`audio_only`), file_path (original, read-only), wav_path?, duration_us, is_selected_take, status (`ok`,`rejected`,`corrupt`), transcript_json (word timings), alignment_json |
| `recording_markers` | id, recording_id, t_us, kind (`scene_start`,`scene_end`,`paragraph`,`pause`,`resume`,`retake_flag`), scene_id?, payload_json |
| `audio_assets` | id, project_id, kind (`narration_processed`,`music`,`sfx`), source_recording_id?, path, lufs, peak_db, license_id? |
| `timelines` | id, project_id, version, name, generated_by (`planner`,`user`), planner_params_json, is_current, approved_for_render |
| `timeline_items` | id, timeline_id, track (`main`,`presenter`,`broll`,`graphics`,`narration`,`music`,`sfx`,`text`), start_us, duration_us, ref_type (`asset`,`recording`,`audio`,`text`,`slate`), ref_id, src_in_us, src_out_us, scene_id, volume_db, transition_in_json, transition_out_json, effects_json (ken burns, scale), text_json, locked, flags_json (`needs_attention`) |
| `subtitle_files` | id, project_id, timeline_id?, language, path, style_json, is_corrected |
| `render_jobs` | id, project_id, timeline_id, settings_json (res, fps, crf/cq, encoder), output_path, status, progress, eta_s, log_path, error, started_at, finished_at |

Migrations use a small in-house runner: an ordered list of `(version, fn)` applied in a transaction, with the version stored in `schema_meta`. The DB is backed up before any migration. Alembic is not needed because each DB is local and owned by the app.

---

## D. Module interface definitions

These are the actual signatures to implement. Pydantic v2 DTOs live in each package's `schemas.py`.

```python
# core/jobs.py
class JobContext(Protocol):
    def progress(self, fraction: float, message: str = "") -> None: ...
    @property
    def cancelled(self) -> bool: ...
class JobManager:
    def submit(self, kind: str, fn: Callable[[JobContext], T], *, project_id: str | None = None) -> JobHandle: ...
    def cancel(self, job_id: str) -> None: ...
    def subscribe(self, cb: Callable[[JobEvent], None]) -> Unsubscribe: ...

# projects/service.py   (implemented in M1)
class ProjectService:
    def create_project(self, data: ProjectCreate) -> ProjectSummary: ...
    def list_projects(self) -> list[ProjectSummary]: ...
    def open_project(self, project_id: str) -> ProjectHandle: ...
    def import_project_folder(self, folder: Path) -> ProjectSummary: ...
    def update_project(self, project_id: str, changes: ProjectUpdate) -> ProjectDetails: ...
    def get_status(self, project_id: str) -> ProjectStatus: ...
    def remove_from_registry(self, project_id: str) -> None: ...   # never deletes files

# ai/base.py   (implemented in M2 — providers are synchronous and always called from worker threads;
#               asyncio is reserved for high-fan-out media search in M3)
class LLMProvider(Protocol):
    id: str; capabilities: set[Literal["text","json","web_search","vision"]]
    async def complete(self, req: LLMRequest) -> LLMResponse: ...          # messages, system, json_schema?
    async def health(self) -> ProviderHealth: ...
class AIProviderManager:
    def default(self) -> LLMProvider: ...      # NullProvider if nothing configured
    def for_task(self, task: Literal["research","script","queries","ranking"]) -> LLMProvider: ...

# research/base.py
class SourceProvider(Protocol):
    async def search(self, query: str, lang: str, limit: int) -> list[SourceCandidate]: ...
    async def fetch(self, url: str) -> FetchedDocument: ...   # text + metadata, respects robots.txt
class ResearchService:
    async def research(self, project_id: str, plan: ResearchPlan, ctx: JobContext) -> ResearchReport: ...
    def add_source(...); def add_item(...); def mark_verification(...)
    def detect_contradictions(self, project_id: str) -> list[Contradiction]: ...  # same subject, differing date/number

# script/service.py
class ScriptService:
    async def generate(self, project_id: str, provider: LLMProvider) -> ScriptVersion: ...
    def split_into_scenes(self, script_id: str, strategy: Literal["headings","paragraphs","llm"]) -> list[SceneDTO]: ...
    def update_scene(self, scene_id: str, changes: SceneUpdate) -> SceneDTO: ...  # preserves media/recordings
    def estimate_duration_us(self, text: str, lang: str, wpm: float | None = None) -> int: ...

# media/providers/base.py
class MediaProvider(Protocol):
    id: str; requires_api_key: bool; kinds: set[MediaKind]
    async def search(self, q: MediaQuery) -> list[MediaCandidate]: ...    # includes license info + preview urls
    def normalize_license(self, raw: dict) -> LicenseInfo: ...
class MediaDiscoveryService:
    async def discover_for_scene(self, scene_id: str, ctx: JobContext, per_scene: int = 5) -> list[ScoredCandidate]: ...
    def approve(self, asset_id: str, scene_id: str, *, acknowledge_license: bool = False) -> None: ...
    def reject(self, asset_id: str, scene_id: str) -> None: ...
    def add_local_file(self, path: Path, scene_id: str | None, license: LicenseInfo) -> MediaAssetDTO: ...
class DownloadManager:
    def enqueue(self, asset_id: str) -> JobHandle: ...    # resumable (HTTP Range), sha256 verified

# recording/
class CaptureBackend(Protocol):          # QtMultimediaBackend (default), FfmpegDshowBackend (fallback)
    def list_cameras(self) -> list[DeviceInfo]; def list_microphones(self) -> list[DeviceInfo]
    def start(self, out_path: Path, cfg: CaptureConfig) -> None; def pause(); def resume(); def stop() -> RecordingResult
class RecordingService:
    def begin_session(self, project_id: str, mode: Literal["scene","continuous"], cfg: CaptureConfig) -> SessionDTO: ...
    def start_take(self, session_id: str, scene_id: str | None) -> TakeDTO: ...
    def add_marker(self, recording_id: str, kind: MarkerKind, t_us: int, scene_id: str | None = None) -> None: ...
    def finish_take(self, take_id: str) -> TakeDTO: ...            # ffprobe validation, never overwrite
    def select_take(self, take_id: str) -> None: ...
    def segment_continuous(self, recording_id: str) -> list[SceneSegment]: ...   # markers + whisper alignment
class TeleprompterController:            # pure model, the view is a Qt widget/window
    def load(self, scenes: list[SceneDTO]); def jump_to_scene(i); def set_speed(wpm); def tick(dt_s) -> PrompterState
    on_scene_changed / on_paragraph_changed callbacks → RecordingService.add_marker

# subtitles/ & audio/
class Transcriber(Protocol):
    def transcribe(self, audio: Path, lang: str | None, ctx: JobContext) -> Transcript: ...  # words with t0,t1,prob
def align_script(transcript: Transcript, scenes: list[SceneDTO]) -> Alignment: ...   # token-level sequence alignment
def build_srt(alignment, max_chars=42, max_lines=2, max_dur_s=6) -> str
class AudioService:
    def analyze(path) -> LoudnessInfo; def normalize(path, target_lufs=-16) -> Path; def denoise(path) -> Path

# editing/
class PresenterPolicy(Protocol):   # MixedPolicy (default), PipPolicy, PresenterLedPolicy
    def decide(self, scene: SceneContext) -> list[PresenterSpan]: ...
class EditPlanner:
    def plan(self, project_id: str, params: PlannerParams) -> EditPlan: ...      # pure function of DB state
    def to_timeline(self, plan: EditPlan) -> TimelineDTO: ...                     # new version, never overwrites
class TimelineService:            # command pattern → undo/redo
    def apply(self, timeline_id: str, cmd: TimelineCommand) -> TimelineDTO: ...  # Move/Trim/Split/Delete/Replace/SetVolume/AddText/AddTransition
    def undo(self, timeline_id: str); def redo(self, timeline_id: str)

# render/
class Encoder(Protocol):   # X264Encoder, NvencEncoder
    def args(self, quality: Quality) -> list[str]; def available(self) -> bool
class RenderService:
    def start(self, timeline_id: str, settings: RenderSettings) -> JobHandle: ...
    def status(self, render_id: str) -> RenderStatus: ...
    def cancel(self, render_id: str) -> None: ...

# mcp_server/server.py  (FastMCP, stdio)
@tool create_project(input: ProjectCreate) -> ProjectSummary
@tool get_project_status(project_id) -> ProjectStatus
@tool start_research / add_research_source / add_research_fact / search_research_sources
@tool generate_documentary_script / submit_script(project_id, text)   # Claude writes, app stores
@tool generate_scene_plan / update_scene
@tool search_scene_media / download_media_asset / approve_media_asset   (approve requires license ack field)
@tool prepare_recording_session / get_recording_status
@tool prepare_initial_timeline / generate_subtitles / start_render / get_render_status
@tool list_pending_tasks   # tasks the app delegated to "the MCP assistant"
```

**How Claude Desktop fits in.** Claude Desktop is the *thinking* client. It searches the web, reads, writes the script and suggests search queries. Every result is passed to the app as **structured data through MCP tools**: `add_research_source`, `submit_script`, `update_scene(search_keywords=…)`. The app checks and stores that data. For example, it refuses facts that have no `source_id`. If no AI is connected, the same screens still work by hand or from templates.

---

## E. Dependencies

| Package | Purpose | Licence / cost |
|---|---|---|
| Python 3.12+ | runtime | free |
| PySide6 ≥ 6.7 (incl. QtMultimedia) | UI, camera/mic preview & recording (FFmpeg backend on Windows) | LGPL, free |
| SQLAlchemy ≥ 2.0 | ORM | MIT |
| pydantic ≥ 2.7 | DTOs, settings, MCP schemas | MIT |
| httpx | async HTTP for providers and downloads | BSD |
| keyring | Windows Credential Manager for API keys | MIT |
| platformdirs | user folders | MIT |
| opencv-python-headless | frame analysis, scene-cut detection, phash helpers | Apache-2 |
| numpy, sounddevice | audio level meter, WAV capture fallback | BSD/MIT |
| faster-whisper (+ CUDA 12 cuDNN wheels) | transcription and word timestamps | MIT (models are downloaded once, about 1.5 GB for large-v3) |
| imagehash, Pillow | perceptual de-duplication, thumbnails | BSD/HPND |
| mcp (official Python SDK) | MCP server | MIT |
| anthropic / openai SDKs (optional) | paid API providers | **paid per token**, opt-in |
| ollama (optional, external app) | local LLM | free |
| **FFmpeg + FFprobe** (external, gyan.dev "full" build) | render, probe, thumbnails, NVENC | GPL build, free; installed separately or bundled |
| pytest, pytest-qt, ruff, mypy | dev | free |
| PyInstaller | Windows packaging | GPL with bootloader exception |

Free API keys are needed for **Pexels** and **Pixabay**. **Wikimedia Commons**, the **NASA Image & Video Library** (`images-api.nasa.gov`) and **Internet Archive** need no key. General web search has **no free, keyless, ToS-compliant API**, so there are three options:

1. Claude Desktop does the searching through MCP (free with the user's subscription).
2. Use the Brave Search API free tier (a key is needed).
3. Run a local SearXNG.

Wikipedia and Wikidata are always available.

---

## F. Development roadmap

The milestones are the ones in the spec. Each one ends with tests, docs and a report, and **waits for approval** before the next.

| # | Milestone | Deliverables | Exit criteria |
|---|---|---|---|
| 1 | Foundation | App shell, navigation, settings, logging, app DB + project DB (full schema), project create/open/import/edit/remove-from-list, folder layout, manifest, backups, FFmpeg/NVENC health check, dashboard with real status | Tests green; a project survives restart; the UI works offscreen |
| 2 | Research & Script | AI provider abstraction + Null/Claude API/OpenAI/Ollama, Wikipedia/Wikidata/URL-import sources, research review UI, contradiction detection, script editor, scene splitter, duration estimator, scene approval, MCP-ready service methods | A script can be built from approved research with no AI; scenes can be edited without losing linked data |
| 3 | Media Discovery | Provider interface + 5 providers, query builder, ranker, dedupe, gallery, license panel & risk badges, resumable downloads, drag-and-drop scene assignment, local import | 3–5 ranked candidates per scene on a sample project; nothing can be approved without license info |
| 4 | Recording Studio | Device selection, preview, VU meter, scene-mode and continuous-mode recording, teleprompter (window or docked, mirror mode, hotkeys), markers, retakes, take management | 30 min continuous recording stays in sync; originals are read-only |
| 5 | Automatic Editing | Whisper transcription + script alignment, EditPlan IR, presenter policies, B-roll fitting, overlays, versioned timeline generation, needs-attention flags | Deterministic plan for a sample project; no unrelated footage gets placed |
| 6 | Timeline Editor | Track view (QGraphicsView), clip ops, command-based undo/redo, proxy preview playback | All listed ops work and undo |
| 7 | Subtitles & Rendering | SRT generation/editor/styles, loudness normalisation, ducking, per-scene render + concat, NVENC, progress/ETA/cancel; **publishing package** (title, description with credits and chapters, tags, thumbnail) and optional **YouTube upload on explicit click** (user's own Google OAuth client, uploaded as *private*; never automatic) | A 15-min 1080p30 render finishes; output matches the timeline |
| 8 | MCP | FastMCP server, tool schemas, job queue hand-off, Claude Desktop config instructions, connection test; **AI-generated clips** (e.g. Higgsfield through Claude Desktop): scene, duration, AI-written or manual prompt → generated clip imported into the Media Library, labelled AI-generated | Claude Desktop can take a project from topic to render-ready |
| 9 | Testing & Packaging | Integration tests, perf, PyInstaller onedir, installer, user docs | Clean install on a fresh Windows 11 VM |

### Distribution (Milestone 9)

1. **PyInstaller (one-folder build).** Python, PySide6, Qt's multimedia FFmpeg backend and all dependencies are
   frozen into `DocumentaryStudio\DocumentaryStudio.exe`. The user does not install Python.
2. **FFmpeg** (a Windows GPL build from github.com/BtbN/FFmpeg-Builds) is bundled in `_internal\ffmpeg\bin`. Its
   licence file is included. The system check already looks there first.
3. **Inno Setup installer** `DocumentaryStudioSetup.exe`:
   - per-user install with no admin rights needed;
   - Start-menu and desktop shortcuts and an uninstaller;
   - optional "Claude Desktop integration", which writes the MCP server entry;
   - the uninstaller never deletes projects in `Documents\DocumentaryStudio`.
4. **Whisper models** are not bundled, because they are large. They download on first use, with progress and a
   size warning.
5. **Built by GitHub Actions** on a Windows runner for every tagged release. The installer is attached to the
   release, so no build tools are needed on the user's PC.
6. **Code signing.** Without a code-signing certificate, Windows SmartScreen shows an "unknown publisher" warning
   on first launch ("More info → Run anyway"). Removing it needs a certificate, which costs roughly USD 200–400
   per year. It's optional; this is the user's decision.

Updates: a new installer installs over the old version. Databases migrate automatically, with a backup.

**Test builds (since Milestone 3).** `.github/workflows/documentary-studio-windows.yml` runs on every push that
changes the app, on a Windows runner:
1. lint and the full test suite on Windows;
2. a PyInstaller build from `packaging/documentary_studio.spec`, with FFmpeg bundled;
3. `DocumentaryStudio.exe --self-check`, which checks imports, FFmpeg, the credential store, a project with a media
   import, and the whole UI (offscreen) inside a temporary folder;
4. the unsigned portable folder is uploaded as a run artifact (kept 14 days).

Milestone 9 adds the Inno Setup installer on top of this same build.

---

## G. Main technical risks

| Risk | Impact | Mitigation |
|---|---|---|
| **A/V sync in long webcam recordings.** Webcams drop frames and use variable frame rates. | Lip-sync drift in continuous mode | Record with the Qt FFmpeg backend and constant-frame-rate settings. Validate each take with ffprobe. At ingest, conform to CFR (`-fps_mode cfr`) into a *derived* file. Narration timing always comes from the audio clock. |
| Qt Multimedia capture limits: codec control, and pause is backend-dependent | Feature gaps | Hide it behind the `CaptureBackend` interface. Fallback: an FFmpeg `dshow` capture subprocess with a Qt preview from a separate low-res stream. Pause in continuous mode = a marker plus a new segment file, which is always safe. |
| Media licensing is ambiguous, especially for Internet Archive and Wikimedia files without licence metadata | Legal | License normalisation gives each asset a risk level. Red assets can't be approved. Amber ones need an explicit acknowledgement. Attribution text is generated automatically. NASA material is flagged for logo/insignia and third-party rules. |
| Bad relevance from keyword search | Too much manual review | Combine LLM-generated queries (when available), rule-based noun-phrase queries and provider-specific vocabulary. Rank by text overlap with the scene narration, plus optional local CLIP embedding similarity on thumbnails (GPU) from M3.5. The user always approves. |
| Scene boundary detection in continuous recordings | Bad cuts | Teleprompter markers give a coarse boundary (±2 s). Whisper word alignment against the script refines it to word precision. The UI lets the user drag boundaries. |
| FFmpeg filter-graph complexity and performance on long timelines | Render failures | Render each scene to a mezzanine file, then concat. Use a generated, golden-tested graph builder. Use NVENC for intermediates. |
| NVENC availability, which varies with driver and FFmpeg build | Render failure | Probe `ffmpeg -encoders`, then try a 1-frame test encode. Fall back to libx264 automatically. |
| Whisper resource use (VRAM 12 GB on 3060 OK; CPU fallback slow) | Slow subtitle generation | faster-whisper with int8_float16; models `large-v3-turbo` (GPU) / `small` (CPU); run as a background job |
| Two processes (GUI + MCP) writing SQLite at once | Lock errors | WAL mode, short transactions, busy_timeout, and a job-queue lease with heartbeat |
| Scope creep in the timeline editor | Delay | Build a basic, reliable editor in M6 and push advanced features to later milestones |
| Windows path issues (MAX_PATH, OneDrive-synced Documents folder locking files) | IO errors | Sanitise names, keep paths short, use relative DB paths, warn if the root is under OneDrive |

---

## H. Initial implementation plan (Milestone 1)

1. `pyproject.toml` (src layout), `requirements.txt`, `python -m documentary_studio` entry point.
2. `config.py`: `AppPaths` (resolves root from `DOCSTUDIO_HOME`, then settings, then Documents) and an `AppSettings` Pydantic model persisted to `settings.json` with an atomic write.
3. `core/logging_setup.py`: a rotating file log plus `sys.excepthook`, so crashes are logged and shown in a dialog.
4. `db/`: two declarative bases (`AppBase`, `ProjectBase`), **full schema from §C**, an engine factory with the PRAGMAs, and a migration runner.
5. `projects/`: `ProjectCreate`/`ProjectUpdate`/`ProjectSummary` DTOs, folder name sanitiser, `ProjectFolderLayout`, and `ProjectService`. Creation works like a transaction: build the project in `.creating-*` and rename it into place on success. It writes a `project.json` manifest and takes a rotating SQLite backup on open. `get_status` computes the per-stage status from real DB counts.
6. `system/ffmpeg.py`: finds ffmpeg/ffprobe (setting → bundled → PATH), parses the version, lists encoders, and runs the NVENC test encode.
7. `ui/`: dark theme, sidebar with the 9 sections, top bar with the current project and stage, Dashboard (pipeline status, recent projects, system health in a background thread), Projects page (table, New/Open/Import/Remove, metadata editor with Save), and Settings (projects folder, FFmpeg path, health check). Sections from later milestones show a clearly labelled **"Not available yet — Milestone N"** panel, with no fake controls.
8. Tests: DB/migrations, sanitiser, the project lifecycle (create → restart → open → update → import), status computation, FFmpeg output parsing, and an offscreen UI smoke test.

---

## I. How the pieces work together: timing, scenes, presenter and B-roll

### I.1 The scene is the contract

Each scene has a **stable key** (`scene_001`), and every downstream artifact points to it:

- media links (`scene_media`)
- recordings and markers
- timeline items (`scene_id`)
- subtitle cues

Editing the script changes the scene's `narration_text` and `narration_hash`. It never deletes a scene's links. If the hash changes after a take was recorded, the take is marked **"script changed since recording"**. Nothing is thrown away.

### I.2 Three levels of narration timing (best available wins)

1. **Estimated:** words ÷ WPM. The defaults are 150 wpm for English and 130 for Turkish, and they can be calibrated from the user's own takes. This is used before recording, for script length and media budgeting ("this scene needs about 38 s of visuals").
2. **Recorded:** the length of the selected take, or of the continuous-recording segment.
3. **Aligned:** Whisper word timestamps, aligned to the script. Each script sentence gets an exact `[t0, t1]`. This is what the edit planner uses.

### I.3 Recording drives the timeline

- **Scene mode:** a take = one scene. The selected take's audio becomes that scene's narration clip.
- **Continuous mode:** one original file, kept as it is. The teleprompter emits a `scene_start` marker whenever the user moves to a new scene (hotkey, or auto-scroll crossing a scene heading). After recording, Whisper alignment adjusts each boundary to the nearest sentence start, and pauses and retakes are detected (repeated sentences: the last good reading wins). Each scene gets a **virtual segment** (`src_in_us`/`src_out_us`) of the same original file. Nothing is cut on disk.

The user always records on camera (or audio-only for VO-only projects). **One recording gives both the A-roll and the voice-over.** When the edit cuts away to B-roll, the presenter's audio keeps playing underneath (J/L-cuts), so audio and video stay in sync automatically.

### I.4 The edit planner (deterministic, scene-by-scene)

```
for scene in approved scenes (order):
  narration = aligned sentences of the selected take (or estimated spans if not yet recorded → placeholder audio)
  presenter_spans = Policy.decide(scene)       # Mixed: on-camera for the first sentence(s) ≥3 s if
                                               # scene.presenter_mode ∈ {on_camera, intro_then_vo} or
                                               # chapter_start or first/last scene; user overrides win
  visual_slots = narration span − presenter_spans, split at sentence boundaries,
                 then subdivided to shot lengths 2.5–7 s (video) / 4–6 s (images, Ken Burns)
  for slot in visual_slots:
      candidates = scene's APPROVED assets ranked by relevance(slot.sentence_text, asset.tags/title/query)
                   − repetition_penalty(usage_count, last_used_distance)
      pick best; choose src in-point (skip first/last 0.5 s, prefer the user's pinned sub-range,
                 avoid hard cuts detected by OpenCV scene-cut analysis)
      if none fit → place a "NEEDS FOOTAGE" slate + flag scene.needs_attention   (never random footage)
  overlays: on_screen_text; dates/numbers in sentence → date/stat lower-third suggestions
  transitions: hard cuts within scene; 0.5 s crossfade on chapter boundaries
audio: narration track (processed derivative), music bed with ducking keyframes under narration (−18 dB), sfx
output: new Timeline version (old versions and manual edits retained)
```

Example from the spec: *"On November 16, NASA launched the Space Launch System."*

1. Presenter on camera for the opening sentence.
2. Cut to the best approved "SLS launch" clip, timed to the sentence.
3. A close-up "Orion" clip for the next slot.
4. A date lower-third "16 November 2022" on the sentence that contains it.
5. The narration continues as voice-over.
6. A crossfade into the next chapter.

### I.5 How media discovery feeds the planner

Discovery runs **per scene**:

1. It builds queries from the keywords, the visual description, and noun phrases or entities in each narration sentence.
2. It searches every enabled provider and removes duplicates by URL and perceptual hash.
3. It ranks results by relevance to the *scene* and the *sentences*.

Implemented in Milestone 3: queries come from the keywords, the visual description, keywords extracted from the
narration and (optionally) English phrases suggested by the default AI provider. The ranking is transparent: text
relevance, agreement between queries, resolution and clip length, licence risk, and diversity of creators.
Results below a minimum relevance are dropped, and a scene left with nothing is flagged *needs attention*.

The `scene_media` link keeps track of **which queries** a candidate matched. Matching single narration *sentences*
to clips is done by the planner in Milestone 5, once the narration timing is known; it uses those queries to put
the "Orion spacecraft" clip under the sentence about Orion. The coverage meter compares the approved footage duration with the visual time the scene needs, so a shortage is visible before editing starts.

### I.6 How recording is implemented (Milestone 4)

- **Files.** Takes are Matroska (`.mkv`, or `.mka` for audio only), because a Matroska file can still be read after
  a crash, which MP4 can't. File names are reserved before recording and never reused. Scene mode writes
  `Recording/Scene_NNN/scene_NNN_takeNN_<ts>.mkv`; continuous mode writes
  `Recording/Continuous/session_<ts>_partNN.mkv`, one new part after every pause.
- **Crash safety.** The `recordings` row is created with status `recording` *before* capture starts.
  `RecordingService.recover_interrupted()` runs when a project is first opened in the Recording Studio. It probes
  each such file and sets it to `recovered` or `corrupt`. A finished take is probed, then `chmod` read-only. The
  service never deletes a take that has data; rejecting a take is a status change.
- **Markers.** Continuous recordings get a `scene_start` marker at 0 and whenever the teleprompter enters another
  scene. `retake_flag` comes from F8. `continuous_segments()` turns the markers into coarse scene ranges. Milestone 5
  refines them with transcription and alignment.
- **Selection.** A scene's *selected* take is what the edit planner uses. The first good take is chosen automatically.
  `narration_hash_at_record` detects scripts edited after recording.
- **Capture backend.** `CaptureBackend` (Qt signals: started/stopped/failed/level/duration) is implemented by
  `QtCaptureBackend` (QMediaCaptureSession + QMediaRecorder, H.264/AAC 48 kHz). The level meter reads a separate
  QAudioSource. Tests inject a fake backend that writes a real clip with FFmpeg.
- **Teleprompter.** The model (`recording/teleprompter.py`) is Qt-free: blocks, reading time, finding the scene at
  a position. The view scrolls a QTextDocument at *px per word × wpm*, so the speed setting means the same as the
  script's duration estimates.

### I.7 How automatic editing is implemented (Milestone 5)

- **Transcription** (`editing/transcribe.py`): faster-whisper, local. FFmpeg writes a 16 kHz mono WAV *copy* into
  `Project_Data/cache/audio`, which is deleted after use. Models download once into `<app data>/models/whisper/`.
  - It uses CUDA (`int8_float16`) when an NVIDIA GPU and its libraries are present, otherwise the CPU (`int8`).
    A GPU failure at the first inference retries on the CPU.
  - Proper names from the script are passed as an initial prompt, which helps the spelling.
  - The VAD filter skips silence.
  - Results are stored in `recordings.transcript_json`.
- **Alignment** (`editing/align.py`): the transcript's words are matched to the script's tokens as sequences.
  - **Retakes:** matching runs on the *reversed* sequences, so the last reading of a repeated sentence wins.
  - **Long recordings** are split at *anchors* (4-grams unique on both sides, chained by longest increasing
    subsequence). An hour of speech aligns in well under a second.
  - **Sentence edges:** misrecognised words at the edges of a sentence are included only if the script has
    unmatched words there.
  - **Kept ranges:** `keep_ranges` turns the sentence timings into the parts of the recording the edit keeps. It
    cuts pauses over 1 s and false starts between sentences. If a sentence was not recognised, everything between
    its neighbours is kept, so speech is never dropped because of a recognition error.
- **Planner** (`editing/plan.py`): a pure function over `SceneInput`s (narration timing, approved and
  downloaded footage, presenter mode). The policies:
  - **mixed:** intro on camera, then footage;
  - **pip:** footage, with the presenter in a corner;
  - **presenter_led:** on camera, with a cutaway only where a clip clearly fits.

  How shots are built:
  - Shots split at sentence starts, then into pieces between `min_shot_s` and `max_shot_s`. Slivers under 1 s
    go to the next shot.
  - A clip is chosen by how well its words match the sentence's words, plus its discovery relevance, minus a
    penalty for repeats. Never the same clip twice in a row.
  - A clip that is used again continues where it stopped last time.
  - Images get a Ken Burns effect.

  Where footage runs out:
  - In on-camera scenes the presenter is shown (if the option is on).
  - Otherwise a `NEEDS FOOTAGE` slate is placed and the scene is flagged.
  - Unapproved or other scenes' footage is never used.

  Captions and transitions: spoken dates become *suggested* captions, and chapters get a 0.5 s crossfade.
- **Timelines** (`editing/service.py`): every generation writes a new `timelines` version (`is_current`).
  - The items only reference the sources, with in/out points.
  - The scene report (timing level, attention, info) is stored in `planner_params_json`.
  - Narration timing per scene comes from, in this order: (1) the selected take, transcribed and aligned, or
    else its speech bounds from FFmpeg's silence detection; (2) a continuous recording, aligned, or else cut at
    the teleprompter marks; (3) an estimate from words per minute.
- **Testing in CI:** the Windows workflow synthesises speech with Windows' SAPI voice. The *built* program then
  transcribes it with the `tiny` model and aligns it with the script (`--self-check … --speech-test`).
