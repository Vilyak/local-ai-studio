# Troubleshooting

## The app does not start

- Run `install.bat` once. It creates `.venv` and installs `requirements.txt`.
- If Python is missing, install Python 3.12 and run `install.bat` again.
- Start from the app folder with `start.bat`, not by double-clicking `app.py`.
- Check `logs/app.log` for structured error messages.

## Port 8501 is already in use

Another Streamlit instance is probably running. Close it, or start on another
port:

```powershell
.\.venv\Scripts\python -m streamlit run app.py --server.port 8502
```

Keep the server bound to `127.0.0.1`.

## ComfyUI is not reachable

- Start ComfyUI locally and confirm it listens on `http://127.0.0.1:8188`.
- Open the **Settings** page and check the ComfyUI URL.
- Use **Workflow → Test connection** for a readable error.
- The app never starts ComfyUI and never modifies its Python environment.

## Workflow mapping is rejected

- Export the workflow from ComfyUI with **Save (API Format)**. UI-format
  workflow JSON is not supported.
- Use a text-to-video workflow. Image loaders or image inputs on the active
  generation path are rejected.
- Map literal inputs for the positive prompt, video latent frame/width/height,
  and sampler seed. Linked inputs cannot be mapped.
- Re-check `docs/WORKFLOW_SETUP.md` and save the mapping again.

## Renders stay queued or fail

- Start the worker on the **Queue** page.
- If ComfyUI is down, jobs remain queued with a readable error.
- Failed jobs can be retried from the Queue page; automatic retries are
  controlled by `retry.max_attempts` in Settings.
- Out-of-memory errors are never retried automatically. Lower the resolution
  (for example 832×480) or use a 5-second / 121-frame clip. The project and
  queue are preserved.
- Do not delete the SQLite database to "fix" a queue; use the UI actions and
  read `logs/app.log` first.

## The clip is too long

- A single clip is capped at 241 frames (10 seconds at 24 fps).
- 15 seconds must be split into 10 s + 5 s; 20 seconds into 10 s + 10 s.
- The 5-second / 121-frame profile is Wan's native window and the safest choice
  on an 8 GB GPU.
- 10-second clips are experimental even on 24 GB cards; quality may drift
  because 241 frames is outside Wan's training window.

## FFmpeg or ffprobe is missing

- Install FFmpeg and ensure both `ffmpeg` and `ffprobe` are on `PATH`.
- Or set absolute executable paths on the **Settings** page.
- Use **Assembly → Check FFmpeg** to verify the configured commands.

## Assembly verification fails

- A completed clip must exist, be non-empty, contain a video stream, and match
  the project width, height, and FPS.
- Re-render a mismatched clip, or correct the project settings before assembly.
- Skipped clips are excluded. Pending/failed clips block assembly.
- See `docs/ASSEMBLY.md`.

## Assembly stream copy fails

The app automatically retries with an H.264/AAC re-encode. This is normal when
clip codecs or timebases differ. The final video is still written; check the
Assembly page message for whether a re-encode was used.

## Final export is 30 fps but sources are 24 fps

This is expected. The default pipeline generates 241 frames at 24 fps and
interpolates to 301 frames at 30 fps during assembly. It uses FFmpeg
`minterpolate`, not an FPS metadata change, and never modifies the source clips.
If interpolation fails or is too slow, set **Export FPS** equal to the
generation FPS and assemble again.

## Data, logs, or configuration

Default locations:

```text
data/database/studio.db
data/projects/<project_id>/
logs/app.log
config/settings.yaml
```

Use `LOCAL_AI_STUDIO_CONFIG` to point the app at another settings file. Back up
`data/` before changing storage paths or moving the app. The app never deletes
project folders when you delete a project record; delete files manually only
after confirming you no longer need them.

## SQLite is locked

Close extra app instances and wait for an active render worker to finish. The
app uses WAL mode and short transactions; do not edit the database with external
tools while the app is running.

## SmartScreen or antivirus warning

The release package is unsigned. Build it yourself or verify the source before
running. Do not disable antivirus protection globally.

## Reset the app without losing projects

- To reset only settings, stop the app and remove or rename
  `config/settings.yaml`; defaults will be used on the next start.
- To reset the queue, use the Queue page actions. Deleting
  `data/database/studio.db` also removes project and clip records; project files
  remain on disk but the app will no longer list them.
