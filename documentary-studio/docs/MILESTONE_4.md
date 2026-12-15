# Milestone 4 — Recording Studio: report

![Recording Studio while recording](screenshots/8_recording_studio.png)

## Completed functionality

### Devices (`ui/recording/capture.py`)
- **Camera, camera format and microphone** are chosen from the devices Windows reports. The app remembers the
  last choice. *Refresh devices* picks up a webcam or microphone plugged in later.
  - The format list shows each resolution and frame rate the camera offers. The default is 1920×1080 at 30 fps
    when the camera supports it.
- **Live camera preview** and a **microphone level meter** (dBFS, green/yellow/red, with peak hold). You can check
  framing and levels before recording.
  - The camera opens only while the Recording Studio page is shown and is released when you leave it. It stays
    open while a recording is running.
- If Windows blocks the camera, the message points to *Settings → Privacy & security → Camera*.
- Capture uses Qt Multimedia (Windows Media Foundation). It sits behind a `CaptureBackend` interface, so a
  different backend (for example FFmpeg DirectShow) can be added later without touching the page.
- **Microphone-only recording** (voice-over) works when no camera is selected.

### Recording modes
- **Scene by scene.** Select a scene, press **Record (F9)**, read, press **F9** again.
  - A countdown runs first (3 s by default).
  - Every press records a **new take**: `Recording/Scene_001/scene_001_take01_<time>.mkv` (`.mka` for audio only).
  - Takes are numbered per scene, and an existing file is never overwritten.
- **Continuous.** One long recording, `Recording/Continuous/session_<time>_part01.mkv`, for the whole script.
  - When the teleprompter moves to the next scene, a **scene marker** is saved with the time.
  - **Retake (F8)** saves a *retake* marker: "the last sentence was bad". The automatic editor (Milestone 5) uses
    these markers to cut the recording into scenes.
  - **Pause** closes the current part. **Resume** starts the next part file, so nothing is ever appended to a
    finished file.

### Safety of your recordings (`recording/service.py`)
- Takes are written as **Matroska**. Unlike MP4, a Matroska file is still readable when recording stops abruptly
  (power cut, crash).
- **Before** recording starts, the take is registered in the project database. If the app or PC crashes, the take
  is found the next time the project is opened, checked with FFprobe, and kept as **recovered**.
- When a take finishes, FFprobe checks it. A broken file is marked *corrupt* and kept, not deleted.
- **Original recordings are made read-only** as soon as they are finished. The app never edits, moves or deletes
  them. *Reject* only changes the take's status; the file stays on disk and can be restored.
- Free disk space is shown with an estimate of the HD minutes it holds (about 120 MB per minute). Below 2 GB
  free you get a warning before recording.
- Closing the app during a recording is refused until you stop it. A paused recording is finished properly on
  close.
- Everything stays on your computer. Nothing is uploaded.

### Teleprompter (`ui/recording/teleprompter.py`, `recording/teleprompter.py`)
- The script is shown scene by scene, with a header such as *SCENE 1 · TITLE · ON CAMERA / VOICE-OVER*.
- **Speed is in words per minute.** It starts from the project's narration speed, so the teleprompter matches the
  durations planned in the script.
  - A reading line at about a third of the height marks where to read. Text below it is dimmed.
- **Settings:**
  - font size, text width and **mirror mode** (for a beam-splitter glass);
  - *Auto-scroll*, which starts scrolling when recording starts.

  All settings are saved.
- It can be **docked** in the page or opened in its **own window** (*Pop out*) for a second monitor.
- **Keys** (they also work in the pop-out window):

  | Key | Action |
  |---|---|
  | F9 / Ctrl+R | record / stop |
  | Space | scroll / pause |
  | ↑ / ↓ | speed ±10 wpm |
  | Page Down / Page Up | next / previous scene |
  | Home | back to the start |
  | F8 | retake marker (continuous mode) |
  | Ctrl + / Ctrl − | font size |
  | Esc | stop scrolling |

  The mouse wheel scrolls by hand.
- The scene list and the teleprompter stay in sync: clicking a scene jumps the teleprompter there, and scrolling
  into another scene selects it in the list.

### Take management
- The **Takes** panel lists each scene's takes with their length and time.
- **Use this take** chooses the take the editor will use. The first good take is chosen automatically.
- **Reject** a take or **Restore** it. When the chosen take is rejected, the newest remaining good take is chosen.
- **Play** opens the take in your video player. **Show file** opens its folder.
- The scene list shows for each scene: not recorded / take selected / covered by a continuous recording, and its
  estimated length.
  - If the narration was **edited after recording**, the take is marked *script changed since recording*, so you
    know to record it again.
- A scene with a selected take moves to the *Recorded* status in Script & Scenes.

![After a take](screenshots/9_recording_take_saved.png)

## Tests
**93 passed** (up from 83). Ruff lint and format are clean. The new tests cover:
- the teleprompter model: words, reading time, paragraphs, finding the scene at a position;
- take numbering, files never overwritten, originals read-only, automatic selection, reject and restore;
- the *script changed since recording* flag;
- continuous recordings: scene markers, retake markers and the segments built from them;
- crash recovery of a take left as *recording*;
- aborting an empty take, and refusing to start without any device;
- offscreen UI tests:
  - scene mode: 1080p30 default, scene list and teleprompter in sync, a full record and stop that leaves a real
    file;
  - continuous mode markers;
  - teleprompter controls and the pop-out window.

The UI tests use a **fake capture backend** that writes a real one-second Matroska clip with FFmpeg.

## Update 0.4.1, after the first real test

What came up in the first real test, and what changed:

### "I can't press Record"
Record needed a script, but nothing said so.
- **Free recording (no script needed)** is a third Mode. It records right away into `Recording/Free/`. Later, on
  the Takes panel, **Assign to scene…** attaches the take to a scene, so the editor can use it. You can also
  detach it again. The file is never moved or changed.
- A new project now shows a hint above the preview, with two buttons: **Write the script** (opens Script &
  Scenes) and **Record without script** (switches to Free recording).

![No script yet](screenshots/10_recording_no_script_hint.png)

### Every greyed-out button now says why
Hover over a disabled button to see why it is disabled and what to do. For example:
- "choose a camera or a microphone above";
- "approve it first; nothing is downloaded before approval";
- "select a scene in the list first".

This covers Recording Studio, Media Library, Script & Scenes, Research, Projects and the AI provider settings.

### Adding the Pexels / Pixabay key was hard to find
The key fields were only at the bottom of Settings.
- The Media Library now shows **which sources are searched** ("Searching: Wikimedia Commons, NASA, … · not used
  yet: Pexels, Pixabay (free key needed)"). An **Add API key…** hint and a **Media sources & keys…** button open
  the key settings right there.
- **Save & test** stores the key, then checks it at once with a tiny search: "✓ key works" or "✗ key refused".
  Pressing Enter in the field does the same, and **Test** checks a key that is already saved.
- A key pasted with quotes, spaces or a copied `Authorization:` / `Bearer` prefix is cleaned up automatically.

![Media sources hint](screenshots/11_media_sources_hint.png)
![Media sources & keys](screenshots/12_media_sources_dialog.png)

Tests: **96 passed**. The new tests cover:
- free recording, assigning, moving and detaching takes;
- the page without a script;
- the media hint and the key dialog;
- a wrong key and a pasted `Authorization:` prefix.

## Update 0.4.2, your requests

### Teleprompter
- **Click anywhere on the text** to start or pause.
- **Mouse wheel while the text is running changes the speed** (5 wpm per notch). The new speed shows briefly in
  the corner and is saved. While paused, the wheel scrolls by hand.
- **Pop out** opens the teleprompter in its own window. You can resize it freely by dragging its edges. It also
  has **Keep on top**, **Full screen (F11)** and **Dock back**, and remembers its size and position.

![Teleprompter window](screenshots/15_teleprompter_window.png)

### Footage filter (Media Library)
The filter sets which footage may be suggested and used:
- type: videos, images or both;
- **definition**: any, 720p+, 1080p+ or 4K;
- **clip length** in seconds, from and to;
- landscape only;
- only "OK to use" licences;
- hide items whose size the source didn't report.

The filter works in two places:
- **When searching:** results that don't match are never suggested, and the search report says how many were
  left out.
- **In the gallery:** changing the filter hides non-matching suggestions at once. **Approved items always stay
  visible.**

The filter is saved and applies to all projects.

![Footage filter](screenshots/13_media_footage_filter.png)

### Thumbnail prompt
*Script & Scenes → Thumbnail prompt…* builds a ready-to-paste prompt for **Gemini / Imagen**, **Midjourney** or
any image generator.
- **What it uses:**
  - the project title;
  - the main subject, taken from the first scene's visual description or keywords;
  - your headline text;
  - the style you choose (cinematic, bold YouTube, minimal, archival).
- **Include me** adds instructions for using your photo as a reference image.
- **Layout rules built into the prompt:** 16:9 1280×720, readable on a phone, the bottom-right corner kept free for
  the video length, and text spelled exactly.
- **Content rules built into the prompt:** no logos and no misleading imagery.
- **AI suggestions (optional):** with an AI provider set up, *Suggest subject & headlines with AI* proposes a
  subject and 3 headlines, using only your script.
- Nothing is generated or uploaded by the app. You copy the prompt and paste it into the generator yourself.

![Thumbnail prompt](screenshots/14_thumbnail_prompt.png)

Tests: **105 passed**. The new tests cover:
- click and wheel speed control, and the pop-out window controls;
- the filter rules;
- discovery with a filter, and the gallery filter;
- the thumbnail prompt variants, AI suggestions and the dialog.

## Limitations
- **No real camera or microphone has been used yet.** This development environment has none, so real capture
  (Qt Multimedia / Media Foundation) is untested. Your first real recording is the true test. If anything looks
  wrong, please tell me the camera model and what you saw:
  - the camera stays black or isn't listed;
  - there is no sound;
  - the file doesn't play.
- The level meter opens the microphone a second time, for metering only. A few USB microphones don't allow two
  readers at once; then the meter stays flat but recording still works.
- Splitting a continuous recording uses the scene markers only. Sentence-level alignment with Whisper comes in
  Milestone 5, as planned.
- The required check "30 minutes of continuous recording stays in sync" can only be done with a real camera.
  Please try a long take once. Matroska and the per-part files are there to make it safe.
