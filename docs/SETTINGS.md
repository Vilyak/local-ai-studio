# Settings

The **Settings** page edits the app's persisted `settings.yaml`. Values are
validated before they are written; the file is not changed when validation
fails.

## File location

By default:

```text
config/settings.yaml
```

Set `LOCAL_AI_STUDIO_CONFIG` to use another file. The same environment variable
is honored by the app and by tests.

## Editable values

### ComfyUI

- **URL**: must be an `http://` or `https://` URL. The default is
  `http://127.0.0.1:8188`.
- **Workflow API path**: the API-format workflow JSON used by the render queue.
  Relative paths are resolved from the app folder.
- **Workflow mapping path**: where the Workflow page stores the node mapping.

### Project defaults

- FPS, width, height, and duration used when creating new projects and clips.
- Width and height must be multiples of 16.
- Duration is stored in seconds; frames are calculated with the Wan `4n+1`
  rule.

### Queue and retry

- **Max attempts**: automatic retries per render job (`1` = no automatic retry).
- **Poll interval**: history polling interval while a job runs.
- **WebSocket timeout**: receive timeout for ComfyUI progress events.
- **Job timeout**: hard limit before an active job is interrupted.
- **History grace polls**: consecutive missing-history polls before a job is
  considered lost.

### FFmpeg

- **FFmpeg executable**: command or absolute path used for assembly (default
  `ffmpeg`).
- **ffprobe executable**: command or absolute path used for clip verification
  (default `ffprobe`).
- **Assembly timeout**: maximum seconds for one FFmpeg command (default 3600).

## Saving

Click **Save settings**. The app validates the values and writes YAML while
preserving unknown keys already present in the file. Changes take effect after
the app reruns.

A running render worker keeps the settings it started with. Restart the worker
(or the app) after changing the ComfyUI URL or timing values.

## Workflow path persistence

When you save a mapping on the Workflow page, the workflow API path shown there
is also stored in `settings.yaml`. This keeps the Workflow page and the render
queue on the same file.

## Read-only storage paths

The Settings page displays, but does not edit:

- data folder
- SQLite database
- projects folder
- logs folder

Changing storage locations requires editing `settings.yaml` and restarting the
app.

## Validation

- ComfyUI URL must be a valid HTTP(S) URL.
- FPS is 1-120.
- Width and height are 64-4096 and multiples of 16.
- Duration is positive.
- Retry attempts are 1-10.
- Poll/WebSocket/job timeouts are positive.
- FFmpeg and ffprobe executable names must not be empty.
- Assembly timeout is positive.
- Workflow paths must not be empty.

## Manual check

1. Open **Settings** and change the ComfyUI URL or project defaults.
2. Try an invalid URL or a width that is not a multiple of 16; saving must be
   rejected with a readable error.
3. Save valid values, restart the app, and confirm the new values are shown.
4. Open **Workflow**, load a workflow from a custom path, and save the mapping.
5. Confirm `config/settings.yaml` now contains that `workflow_api_path`.
6. Open **Assembly** and click **Check FFmpeg** to confirm the configured tools
   are available.
