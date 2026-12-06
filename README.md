# Local AI Studio

Local Windows desktop app for importing ChatGPT-prepared stickman video projects,
managing clips, rendering them through ComfyUI, and assembling them with FFmpeg.

**Current status: Phase 6 — packaging and troubleshooting.**
The app can queue clips, run a background worker, submit one ComfyUI generation
at a time, monitor progress over WebSocket plus history polling, download
verified outputs, retry failures, and recover after restarts. A Settings page
persists validated configuration, and saving a workflow mapping also stores the
workflow path used by the render queue. The Assembly page verifies completed
clips with `ffprobe`, writes a manifest, and concatenates them into a final MP4
with FFmpeg. A portable release package, installer script, and troubleshooting
guides are included.

## Phase 1 features

- Import a ChatGPT-prepared project JSON with Pydantic validation.
- Readable validation errors for malformed JSON, duplicate clip IDs, invalid
  durations, unsupported schema versions, and missing fields.
- SQLite persistence for projects and clips.
- Original imported JSON is stored unchanged in the project folder.
- Clip editing: prompt, negative prompt, seed, and duration (with Wan 4n+1
  frame validation).
- Manual clip creation, skip/restore, and safe deletion of unused clips.
- Project creation, project record deletion (files are kept), and JSON export
  (download or versioned file in the project `exports/` folder).
- Streamlit UI bound to `127.0.0.1` with Dashboard, Projects, and Clips pages.
- Structured JSON logs in `logs/app.log`.

## Phase 2 features

- Local ComfyUI HTTP client: connection check, queue/history lookup, prompt
  submission, interrupt, and readable errors including ComfyUI `node_errors`.
- Load any ComfyUI **API-format** workflow without hardcoded node IDs.
- Workflow inspector showing every node, input type, value preview, and link
  source.
- Workflow page for testing the connection, selecting nodes/inputs, validating,
  and saving the mapping to `config/workflow_mapping.json`.
- Strict text-to-video validation: image loaders or image inputs on the active
  generation path are rejected; disconnected image nodes are ignored.
- Validation of missing nodes/inputs, linked (non-literal) inputs, sampler/latent
  connectivity, width/height multiples of 16, and Wan `4n+1` frame counts.
- Deep-copy prompt, negative prompt, frame, width, height, and seed substitution
  with `-1` seed randomization. The source workflow template is never modified.
- No workflow JSON is shipped: use your own exported Wan workflow. See
  `docs/WORKFLOW_SETUP.md`.

## Phase 3 features

- Persistent render queue in SQLite (`render_jobs`) with one active ComfyUI
  generation at a time.
- Background worker started from the Render Queue page; jobs survive app
  restarts.
- Per-clip queue button on the Clips page and bulk queueing for pending clips.
- WebSocket progress events with history polling as the authoritative
  completion/error source.
- Output download from ComfyUI `/view` into
  `data/projects/<project_id>/clips/`, with non-empty file verification and
  unique filenames.
- Completed clips are never re-rendered or overwritten.
- Failure handling: readable errors, bounded automatic retries
  (`retry.max_attempts`), manual retry, cancellation of queued jobs, and
  interrupting the active job.
- Restart recovery: checks ComfyUI history and queue; resumes running jobs,
  finalizes completed ones, and interrupts jobs whose prompts are unknown.
- Render Queue page with worker controls, active job progress, queued jobs,
  recent jobs, and retry/cancel actions.
- See `docs/RENDERING.md`.

## Phase 4 features

- **Settings** page for editing ComfyUI URL/paths, project defaults, retry
  attempts, and render timing values.
- Settings are validated with Pydantic and saved to `config/settings.yaml`;
  unknown keys in the YAML file are preserved.
- ComfyUI URL must be HTTP(S); default width/height must be multiples of 16.
- Saving a workflow mapping also persists the workflow API path, so the render
  queue and Workflow page use the same file.
- Read-only display of data, database, projects, and logs paths.
- See `docs/SETTINGS.md`.

## Phase 5 features

- **Assembly** page for checking FFmpeg/ffprobe and verifying a project before
  concatenation.
- Every completed clip is checked for a non-empty file, a video stream, project
  resolution, and project frame rate; skipped clips are excluded.
- JSON manifest with clip metadata, SHA-256 hashes, media probes, warnings, and
  the final output path, written to the project's `exports/manifest.json`.
- FFmpeg concat with stream copy first; automatic H.264/AAC re-encode fallback
  when stream copy fails.
- Final MP4 is written to `data/projects/<project_id>/exports/` with a unique
  name, so an existing final video is never overwritten.
- See `docs/ASSEMBLY.md`.

## Phase 6 features

- `install.bat` / `install.ps1` create the virtual environment and install
  dependencies without administrator rights.
- `scripts/package.ps1` runs tests and lint, builds a clean portable folder and
  zip under `dist/`, and excludes local data, logs, caches, and workflow files.
- Release package includes a generated `config/settings.yaml` from
  `config/settings.example.yaml`.
- Troubleshooting and packaging guides: `docs/TROUBLESHOOTING.md` and
  `docs/PACKAGING.md`.

## Requirements

- Windows 10/11.
- Python 3.12 (Python 3.11 is also supported by the code).
- No cloud services, API keys, or OpenAI integration.
- Phases 2-5 need a local ComfyUI instance when you test the connection or
  render. Project editing, queue management, assembly of already-rendered clips,
  tests, and lint do not require it.
- FFmpeg and ffprobe are required for the Assembly page. Both are detected on
  this machine; the executable names can be changed in Settings.

## Setup

Run `install.bat`, or install manually:

```powershell
cd D:\Workspace\local-ai-studio
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

## Run

Double-click `start.bat`, or run:

```powershell
.\.venv\Scripts\python -m streamlit run app.py
```

Use the virtual environment interpreter. The global `python` command does not
have the project dependencies installed.

Open http://127.0.0.1:8501. The Streamlit server is configured to bind only to
`127.0.0.1`. Set the `LOCAL_AI_STUDIO_CONFIG` environment variable to use an
alternative `settings.yaml` (useful for tests or portable installs).

## Packaging

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\package.ps1 -Version 0.1.0
```

This runs tests and lint, then creates `dist/local-ai-studio-0.1.0/` and a zip.
See `docs/PACKAGING.md` for install/upgrade details and
`docs/TROUBLESHOOTING.md` for common problems.

## Import format

See `examples/sample_project.json` and `schemas/project.schema.json`.

- `schema_version` must be `1.x` (currently `1.0`).
- Project and clip IDs must be lowercase and match
  `^[a-z0-9][a-z0-9_-]{0,63}$`.
- Clip IDs must be unique within a project.
- Imported clips always start as `pending`; runtime state from the JSON
  (`status`, output paths) is not trusted.
- Unknown fields are preserved and exported back.

### Duration and frames

Default FPS is 16. Frames are calculated as:

```text
frames = duration_seconds * fps + 1
(frames - 1) % 4 == 0
```

Supported presets at 16 FPS: 5 s = 81 frames, 7.5 s = 121, 10 s = 161,
15 s = 241. Non-integer frame counts and frame counts that violate the Wan
pattern are rejected. Clips longer than 161 frames show a VRAM warning.

## Data layout

```text
data/
├── database/
│   └── studio.db              # single app database (projects, clips, render jobs)
└── projects/
    └── <project_id>/
        ├── project.json       # original imported JSON, never rewritten
        ├── clips/             # downloaded ComfyUI render outputs
        ├── exports/           # project JSON exports, manifest.json, final MP4
        ├── audio/
        ├── subtitles/
        ├── thumbnails/
        └── logs/
```

A single SQLite database keeps cross-project queue and recovery state simple.
Per-project folders hold the original import and all media.

Deleting a project from the UI removes only its SQLite records; files in
`data/projects/<project_id>/` are kept.

## Workflow files

```text
config/
├── settings.yaml             # app configuration
├── workflow_api.json         # your API-format workflow (you provide it)
└── workflow_mapping.json     # written by the Workflow page
```

The app never ships or rewrites a workflow template. Full setup and
troubleshooting: `docs/WORKFLOW_SETUP.md`. Render queue behavior:
`docs/RENDERING.md`.

## Tests and lint

```powershell
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m ruff check .
```

The test suite covers import validation, duplicate IDs, frame calculation,
database migrations and transactions, clip CRUD, skip/restore, export/import
round-trips, the ComfyUI client (mocked HTTP), WebSocket event parsing, workflow
inspection, mapping validation, strict T2V checks, value substitution, render
queue transitions, worker submission/monitoring/recovery/retry, output
download/verification, settings persistence/validation, FFmpeg verification,
manifest generation, assembly command fallback, and Streamlit smoke tests. No
GPU or ComfyUI server is required.

## Phase 1 manual check

1. Start the app and open the Projects page.
2. Import `examples/sample_project.json`.
3. Open the Clips page: three clips with 81/121/161 frames.
4. Edit a prompt, seed, and duration; save and verify the frame count updates.
5. Skip and restore a clip.
6. Export the project JSON (download and saved copy).
7. Restart the app; the project and edits must still be present.

## Phase 2 manual check

1. Start ComfyUI locally and open the Workflow page.
2. Click **Test connection**; the ComfyUI version and device should appear.
3. Export your working T2V workflow with **Save (API Format)** and enter its
   path. The node inspector must list your graph.
4. Map the positive/negative prompt, video latent frame/width/height, and sampler
   seed inputs, then validate.
5. Save the mapping and confirm `config/workflow_mapping.json` was created.
6. Deliberately map a linked input or add an image loader on the active path;
   validation must reject it with a readable message.

## Phase 3 manual check

1. Configure and validate the workflow mapping first.
2. Start ComfyUI and open the Render Queue page; click **Start worker**.
3. Queue one pending clip from the Clips page, or all pending clips from the
   Render Queue page.
4. Watch the active job move through submitting/running and progress events.
5. Verify the clip is completed, the output plays on the Clips page, and the
   file exists under `data/projects/<project_id>/clips/`.
6. Stop and restart the app while a job is running; restart the worker and
   verify recovery from ComfyUI history/queue.
7. Queue a clip while ComfyUI is stopped; the job must stay queued with a
   readable "not reachable" error.
8. Cancel a queued job and interrupt an active job; verify the clip states.

## Phase 4 manual check

1. Open **Settings** and change the ComfyUI URL or project defaults.
2. Try an invalid URL or a width that is not a multiple of 16; saving must be
   rejected with a readable error.
3. Save valid values, restart the app, and confirm the new values are shown.
4. Open **Workflow**, load a workflow from a custom path, and save the mapping.
5. Confirm `config/settings.yaml` now contains that `workflow_api_path`.

## Phase 5 manual check

1. Render or otherwise place completed clip files for a project, or use a test
   project with synthetic MP4s.
2. Open **Assembly**, click **Check FFmpeg**, and confirm both version strings.
3. Click **Verify clips**; all non-skipped clips must pass.
4. Click **Build manifest** and inspect `exports/manifest.json`.
5. Click **Assemble final video**; the final MP4 must play and be listed in the
   manifest.
6. Assemble again and confirm the second output gets a unique name instead of
   overwriting the first.

## Phase 6 manual check

1. Run `install.bat` in a clean copy of the project.
2. Confirm `.venv` and `config/settings.yaml` exist and the app starts with
   `start.bat`.
3. Build a package with
   `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\package.ps1 -Version 0.1.0`.
4. Confirm `dist/local-ai-studio-0.1.0.zip` contains no `data/`, `logs/`,
   `.venv`, or local workflow files.
5. Extract the zip to a clean folder, run `install.bat`, then `start.bat`.
6. Import a sample project, restart, and confirm persistence.

## Roadmap

- Phase 3: persistent sequential render queue, background worker, WebSocket
  monitoring, recovery, retry. **Done.**
- Phase 4: settings and workflow setup refinements. **Done.**
- Phase 5: FFmpeg verification, manifest, concatenation. **Done.**
- Phase 6: packaging, installer, and troubleshooting guides. **Done.**

Real ComfyUI end-to-end verification is deferred until the final integration
step; all tests use mocked HTTP/WebSocket and synthetic workflows. Real FFmpeg
assembly with Wan outputs also remains to be validated during that integration.
