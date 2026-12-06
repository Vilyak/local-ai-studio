<div align="center">

# Local AI Studio

**From a ChatGPT project JSON to a finished video — entirely on your PC.**

A local-first Windows studio for long-form AI video: structure the project, manage every clip, render through ComfyUI + Wan 2.2, and assemble the final cut with FFmpeg.

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-1.68-FF4B4B?style=flat-square&logo=streamlit&logoColor=white)](https://streamlit.io/)
[![SQLite](https://img.shields.io/badge/SQLite-local-003B57?style=flat-square&logo=sqlite&logoColor=white)](https://sqlite.org/)
[![ComfyUI](https://img.shields.io/badge/ComfyUI-local-8A2BE2?style=flat-square)](https://github.com/comfyanonymous/ComfyUI)
[![FFmpeg](https://img.shields.io/badge/FFmpeg-required-007808?style=flat-square&logo=ffmpeg&logoColor=white)](https://ffmpeg.org/)
[![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?style=flat-square&logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)](LICENSE)

**No cloud. No API keys. No telemetry. Just your GPU.**

</div>

---

## The missing middle of AI video

Most AI video tools stop at “generate a clip.”

Real projects need something else: a structured script, dozens of clips, consistent settings, a queue that survives a reboot, and a final cut that actually plays.

Local AI Studio is built for that messy middle. It keeps the whole pipeline on your machine and treats your project as a project — not a folder full of one-off generations.

```text
ChatGPT project JSON
        │
        ▼
Projects + Clips  ──────────────  SQLite
        │
        ▼
Render Queue  ────────────────  ComfyUI + Wan 2.2
        │
        ▼
Verified clips  ──────────────  ffprobe
        │
        ▼
Assembly  ────────────────────  FFmpeg
        │
        ▼
final.mp4 + manifest.json
```

---

## Why it feels different

### Project-native, not prompt-native
Import a ChatGPT-prepared JSON with project metadata, characters, clip prompts, negative prompts, seeds, and durations. Clips are stored, ordered, edited, and tracked as part of a real project.

### A queue that does not lose work
Every render job lives in SQLite. Close the app, restart the machine, come back later — the queue is still there. Jobs are recovered from ComfyUI history and queue state when the worker starts again.

### One generation at a time — on purpose
Only one ComfyUI generation may be active. This keeps 8 GB GPUs usable, avoids accidental VRAM pile-ups, and makes progress and failures easy to understand.

### Your workflow, your node IDs
The app never ships a workflow and never invents node IDs. Load your own **API-format** ComfyUI workflow, inspect its nodes, and map the literal inputs for prompts, latent dimensions, and seed.

### Strict text-to-video guardrails
The active generation path must be T2V. Image loaders, image inputs, linked inputs, bad frame counts, and mismatched dimensions are rejected with readable errors before a job is queued.

### Verified outputs, not wishful thinking
A clip is marked `completed` only after the downloaded file exists and is non-empty. Assembly goes further: every clip is probed for video stream, resolution, and FPS before FFmpeg touches it.

### Assembly with a safety net
When the export FPS matches the source, FFmpeg uses a fast stream copy, with an automatic H.264/AAC re-encode fallback. When it does not, assembly performs real motion interpolation instead of only rewriting the frame-rate metadata. Source clips stay untouched, and final videos get unique names so they are never overwritten.

### Built to stay local
Streamlit binds to `127.0.0.1`. There is no account, no cloud upload, no API key, and no OpenAI integration. Your project data stays under `data/`.

---

## Quick start

### Requirements

- Windows 10/11
- Python 3.12
- [ComfyUI](https://github.com/comfyanonymous/ComfyUI) running locally
- A working Wan 2.2 TI2V-5B text-to-video workflow
- FFmpeg and ffprobe on `PATH`

### Install

```powershell
git clone https://github.com/Vilyak/local-ai-studio.git
cd local-ai-studio
.\install.bat
.\start.bat
```

Open **http://127.0.0.1:8501**.

Prefer a portable package? Build one:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\package.ps1 -Version 0.1.0
```

The zip appears in `dist/`. It contains an installer and never includes your local projects, logs, venv, or workflow files.

---

## The 6-step workflow

### 1. Start ComfyUI

Run your existing ComfyUI installation and confirm it opens at:

```text
http://127.0.0.1:8188
```

The app does not install, launch, or modify ComfyUI.

> **8 GB note:** ComfyUI documents Wan 2.2 5B as fitting on 8 GB with native
> offloading. That statement applies to the native 121-frame, 1280×704
> template. It is not a guarantee for 241-frame renders.

### 2. Export your workflow in API format

In ComfyUI:

**Workflow → Save (API Format)**

Save it as:

```text
config/workflow_api.json
```

Do not use the regular UI save format.

### 3. Configure and map

Open **Settings**, then **Workflow**:

- set the ComfyUI URL;
- test the connection;
- load your API workflow;
- map the positive prompt, optional negative prompt, video latent frame/width/height, and sampler seed;
- validate and save the mapping.

See [Workflow setup](docs/WORKFLOW_SETUP.md) for the exact steps.

### 4. Import a project

Open **Projects** and import a JSON prepared by ChatGPT, or start with:

```text
examples/sample_project.json
```

All imported clips start as `pending`. Runtime status from the JSON is never trusted.

### 5. Render

Open **Queue**, start the worker, and queue one clip or all pending clips.

Watch progress, retry failures, cancel queued jobs, or interrupt the active one. Outputs land in:

```text
data/projects/<project_id>/clips/
```

### 6. Assemble

Open **Assembly**:

1. **Check FFmpeg**
2. **Verify clips**
3. **Build manifest**
4. **Assemble final video**

The final MP4 lands in:

```text
data/projects/<project_id>/exports/<project_id>_final.mp4
```

A manifest with clip hashes, media probes, and warnings is written alongside it.

---

## The seven pages

| Page | What it does |
|---|---|
| **Dashboard** | Project progress, completion counts, and project details. |
| **Projects** | Import, create, open, export, and safely delete project records. |
| **Clips** | Edit prompts, seeds, and durations; preview outputs; skip or queue clips. |
| **Queue** | Start the worker, monitor jobs, retry failures, cancel or interrupt. |
| **Assembly** | Verify media, build the manifest, and render the final video. |
| **Workflow** | Inspect ComfyUI nodes, map inputs, validate, and save. |
| **Settings** | ComfyUI paths, project defaults, retry timing, and FFmpeg tools. |

---

## Project JSON

```json
{
  "schema_version": "1.0",
  "project": {
    "id": "my_project",
    "title": "My Project",
    "fps": 24,
    "width": 832,
    "height": 480
  },
  "characters": [],
  "clips": [
    {
      "id": "clip_001",
      "chapter": 1,
      "scene": 1,
      "sequence": 1,
      "duration_seconds": 10,
      "prompt": "A complete standalone English text-to-video prompt.",
      "negative_prompt": "blurry, distorted anatomy, low quality",
      "seed": -1
    }
  ]
}
```

## Frame rates, durations, and honest limits

- **Generation is 24 fps.** Wan 2.2 TI2V-5B is a 24 fps model. Its native
  training window is **121 frames (~5 s)**.
- **The default profile is 10 s = 241 frames at 24 fps**, at 832×480. This is
  **experimental**: 241 frames is twice the native window. On an 8 GB
  RTX 2060 SUPER it can be slow, may drift, or may run out of memory. Validate
  one clip on your machine before queueing a whole project.
- **The delivered file is 30 fps: 301 frames for a 10 s clip.** The app
  generates 241 frames at 24 fps and uses FFmpeg `minterpolate` to synthesize
  the extra frames. It never changes only the FPS metadata and never modifies
  the source clip.
- **A single clip is capped at 241 frames.** Split longer scenes:
  15 s = 10 s + 5 s, 20 s = 10 s + 10 s. The 5 s / 121-frame profile remains
  the native, safest fallback.
- **30 fps is an export setting, not a Wan generation mode.** Wan does not
  generate 30 fps natively.
- **No duration is guaranteed until it passes a real render on the target
  hardware.** The app ships no workflow and cannot validate ComfyUI for you.

The Wan `4n+1` rule gives 121 frames for 5 s and 241 for 10 s at 24 fps.
30 fps export frames are calculated separately; they do not need to follow
`4n+1`.

---

## Built with

- **Streamlit** for the local UI
- **SQLite** as the source of truth
- **ComfyUI HTTP + WebSocket** for rendering and progress
- **Pydantic** for strict import and settings validation
- **FFmpeg + ffprobe** for verification and assembly
- **PowerShell** for install and packaging scripts

The test suite covers import validation, database migrations, workflow mapping, strict T2V checks, render queue transitions, worker recovery, output verification, settings, FFmpeg assembly, and Streamlit smoke tests.

```powershell
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m ruff check .
```

**167 tests passing. No GPU or ComfyUI server required for the suite.**

---

## Status

The core app is implemented end to end:

- [x] Project import and SQLite persistence
- [x] Clip management with Wan frame validation
- [x] ComfyUI workflow inspection and T2V mapping
- [x] Persistent render queue with recovery and retries
- [x] Verified output download
- [x] FFmpeg verification, manifest, and assembly
- [x] 24 fps generation with 30 fps interpolated export
- [x] OOM fail-fast with preserved project and queue
- [x] Settings, installer, portable packaging
- [ ] Real 241-frame render on the 8 GB target GPU
- [ ] Real ComfyUI + Wan end-to-end validation on the target machine

The final integration check is intentionally pending: the app ships no workflow, so the owner's local Wan workflow must be validated against their ComfyUI installation. The 10 s / 241-frame profile is not advertised as guaranteed until that test passes.

---

## Documentation

- [Workflow setup](docs/WORKFLOW_SETUP.md)
- [Rendering and queue behavior](docs/RENDERING.md)
- [Assembly and manifest](docs/ASSEMBLY.md)
- [Settings](docs/SETTINGS.md)
- [Packaging](docs/PACKAGING.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)

---

## Contributing

Issues and pull requests are welcome. Keep the project local-first:

- no cloud services or API keys;
- never modify a user's ComfyUI installation;
- never commit `data/`, `logs/`, model files, or personal workflow files;
- run tests and lint before opening a PR;
- keep node IDs and workflow input names out of hardcoded code.

If this project saves you time, a star helps other AI-video builders find it.

---

## License

MIT — see [LICENSE](LICENSE).
