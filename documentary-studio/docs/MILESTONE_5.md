# Milestone 5 — Automatic Editing: report

![Automatic Edit](screenshots/16_automatic_edit.png)

The new **Automatic Edit** page (in the sidebar, where "Timeline Editor" was) turns your recordings, script
and approved footage into a first edit.

## Completed functionality

### 1 · Speech recognition, on your computer (`editing/transcribe.py`)
- **What it finds:** the app listens to the recordings the edit uses (the selected take of each scene, and every
  continuous recording) and finds the exact time of every word. It uses **faster-whisper**.
- **Privacy and cost:** everything runs locally. Nothing is uploaded, and there is no API and no cost.
- **Model:** the model is downloaded once, the first time you transcribe:
  - **small**, 480 MB: recommended, good for English and Turkish;
  - tiny or base: faster;
  - medium or large-v3-turbo: more accurate.
- **GPU or CPU:** with a usable **NVIDIA GPU** the app uses it automatically, otherwise the CPU. The page says
  which one it uses.
- **Better spelling:** names from your script (Artemis, Orion, Kennedy…) are given to the recogniser, so it spells
  them right.
- **Your files are safe:** the recordings are never changed. A temporary audio copy is made and deleted again.
  The transcript is saved in the project.
- **Control:** progress is shown, **Stop** works between recordings, and **Transcribe again** can redo it with
  a bigger model.

### 2 · Matching the speech to the script (`editing/align.py`)
- Every sentence of the script gets its exact start and end time in the recording. Recognition mistakes hardly
  matter, because the script is known ("novembre" still counts as "November").
- **Repeated sentences:** if you read a sentence twice, the **last reading is used**. The false start is cut out
  automatically.
- **Pauses:** pauses longer than 1 s between sentences are shortened.
- **Unrecognised sentences:** if a sentence can't be recognised, that part of the recording is **kept as it is**
  and the scene is flagged. Speech is never thrown away because of a recognition error.
- **Continuous recordings:** the teleprompter's scene marks give a rough split, and the alignment makes it exact
  to the word.
- **Speed:** an hour of speech aligns in a fraction of a second.

### 3 · The edit planner (`editing/plan.py`)
- **Presenter style** (default from the project), one of:
  - **Mixed:** you on camera for the intro, then footage;
  - **Picture-in-picture:** footage, with you in the corner;
  - **Presenter-led:** you on camera, with cutaways only where a clip clearly fits a sentence.

  Voice-over scenes never show the camera.
- **Matching footage to sentences:** footage is placed **sentence by sentence**. The clip whose title, tags and
  search words best match the sentence is chosen. The Orion clip goes under the Orion sentence, and the
  splashdown image under "returned to Earth".
  - Shot lengths are adjustable (2.5–7 s by default).
  - The same clip is never used twice in a row, and a clip used again continues where it stopped.
  - Images get a slow zoom (Ken Burns effect).
- **Only approved footage of that scene is ever used.** Where it runs out:
  - on-camera scenes show you (this can be switched off);
  - other scenes get a red **NEEDS FOOTAGE** slate, and the scene is listed under *Needs attention*.

  Unrelated or unapproved footage is never put in.
- **Sound:** your voice runs continuously, so cutting to footage never breaks the sound (J/L cuts).
- **Captions:**
  - on-screen text from the script becomes a caption at the start of its scene;
  - **dates you say** become *suggested* date captions.
- **Transitions:** a new chapter starts with a 0.5 s crossfade.
- **The result is predictable:** the same inputs always give the same edit.

### 4 · Versions and review
- **Versions:** every **Generate** creates a new version (v1, v2, …). Older versions are kept, and **Use this
  version** switches back.
- **Timeline view:** the timeline shows scenes, presenter, footage, text and narration. You can zoom.
- **Click a clip** to see what it is, which part of the source it uses, and **why it was chosen** (e.g. "matches
  'orion, spacecraft'").
- **Needs attention** lists everything to fix, per scene. Click an entry to jump to that scene. Examples:
  - "Scene 2 · not recorded yet";
  - "9 s without footage";
  - "the script changed after this take";
  - "2 approved items are not downloaded yet".
- **Nothing is cut on disk:** the timeline only points into your original files.
- **What comes later:** hand editing (trim, move, replace, undo) comes with the **Timeline Editor (Milestone 6)**,
  and the MP4 with **Render (Milestone 7)**.

![Before generating](screenshots/17_automatic_edit_before.png)

### Packaging
- The Windows build now includes the speech recognition. The model itself is not included; it downloads on
  first use.
- New: the Windows CI makes **real speech** with Windows' own voice. It then lets the **built program** download
  the tiny model, transcribe the speech and match it to the script. This checks the whole chain on Windows.

## Tests
**117 passed** (up from 105). Ruff lint and format are clean. The new tests cover:
- **Alignment:**
  - the last reading wins and the false start is cut;
  - a misrecognised word stays with its sentence;
  - an unrecognised sentence keeps its speech;
  - an hour of speech aligns in under 5 s;
  - the name glossary.
- **Planner:**
  - footage matched per sentence, no slivers, deterministic;
  - slate vs presenter when footage runs out;
  - picture-in-picture and presenter-led;
  - chapter crossfade, and unrecorded scenes.
- **Service, on a real project with FFmpeg-made recordings and footage:**
  - v1 before transcription, v2 after;
  - the false start is removed;
  - never the unapproved candidate clip;
  - versions kept and switchable;
  - continuous recording cut at scene marks.
- **Automatic Edit page:** transcribe, generate, inspect items, switch versions.

The test suite uses a simulated recogniser. Real speech recognition is checked by the Windows build itself (see
Packaging).

## Limitations
- **Speed on the CPU:** without an NVIDIA GPU, transcription with *small* takes roughly a third to half of the
  recording's length (a 10-minute recording: about 3–5 minutes). *base* is faster.
- **GPU support:** using the GPU needs NVIDIA's CUDA 12 libraries (cuBLAS/cuDNN), which are not in the test
  build because they are about 1 GB. Without them the app uses the CPU automatically. The installer (Milestone 9)
  will offer them as an optional download.
- **Choosing footage:** the planner matches footage by words (titles, tags, search terms). It can't "see" the
  clips. The *Why* note on every clip makes this easy to check, and you can change everything in Milestone 6.
- **Graphics:** graphics requested in the script (maps, charts) are listed, not yet created.
- **Captions:** date captions are suggestions; you keep or delete them in the Timeline Editor.
- **No preview yet:** the timeline can't be played yet. Preview playback comes with Milestone 6, the MP4 with
  Milestone 7.
