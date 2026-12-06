# Rendering and the render queue

Phase 3 adds a persistent, single-worker render queue. The app submits one
ComfyUI generation at a time, monitors it, downloads the verified output, and
recovers unfinished jobs after a restart.

## Prerequisites

1. ComfyUI is running locally (default `http://127.0.0.1:8188`).
2. The API-format workflow is available at `config/workflow_api.json`.
3. The workflow mapping has been validated and saved on the **Workflow** page.
4. The clips are `pending`, `failed`, or `cancelled`; completed clips cannot be
   queued again.

See `WORKFLOW_SETUP.md` for workflow and mapping setup.

## Queue workflow

1. Open **Render Queue**.
2. Click **Start worker**. The worker is a background thread inside the app and
   stops when the app exits.
3. Queue clips:
   - **Clips** page: **Add to render queue** on one clip.
   - **Render Queue** page: **Queue N pending clips** for the whole project.
4. Watch the active job, queued jobs, and recent jobs on the Render Queue page.
   Use **Refresh** to re-read SQLite.
5. Use **Cancel selected job** for queued jobs or **Interrupt active job** for
   the running job.

Jobs are stored in SQLite. Starting the worker again after an app restart
recovers jobs that were submitting or running.

## Status model

Render job statuses:

- `queued`: waiting for the worker.
- `submitting`: claimed by the worker and being sent to ComfyUI.
- `running`: ComfyUI returned a prompt id and generation is in progress.
- `completed`: output file exists, is non-empty, and is recorded on the clip.
- `failed`: generation, validation, or download failed.
- `cancelled`: cancelled by the user.
- `interrupted`: ComfyUI stopped reporting the prompt or the app restarted
  before a prompt id was returned.

Only one job may be `submitting` or `running` at a time. The queue and the
database both enforce this.

## Output files

Outputs are downloaded from ComfyUI's `/view` endpoint into:

```text
data/projects/<project_id>/clips/
```

The filename is derived from the clip id and the ComfyUI output extension.
Existing files are never overwritten: a numeric suffix is added instead. A clip
is marked `completed` only after the downloaded file exists and has a non-zero
size. Completed clips are never queued again.

## Monitoring and recovery

The worker uses both sources:

- ComfyUI WebSocket events for progress, completion, and execution errors.
- `/history/<prompt_id>` polling as the authoritative completion/error source.

If the WebSocket is unavailable, the worker falls back to polling. If ComfyUI
no longer knows a prompt after a grace period, the job is marked interrupted and
may be retried according to `retry.max_attempts`.

On worker start, recovery checks each active job:

- History says completed: download the output and complete the job.
- History says error: fail the job (and retry if attempts remain), except for
  out-of-memory errors, which never retry automatically.
- Prompt is still queued/running: resume monitoring.
- Prompt is unknown: interrupt the job and retry if attempts remain.
- Job has no prompt id: interrupt it; retry manually.

## Retry and cancellation

`retry.max_attempts` in `config/settings.yaml` controls automatic retries
(default `1`, meaning no automatic retry). A retry creates a new job attempt and
keeps the clip error message until the next attempt starts.

Out-of-memory failures are special: the app detects CUDA/PyTorch OOM messages,
never retries them automatically, and preserves the project, clip, and queue.
The job error suggests a lower resolution or a shorter native 5-second clip.
This avoids spending hours on a deterministic failure.

- Queued job cancelled: job becomes `cancelled`; clip returns to `pending`.
- Active job cancelled: the app calls ComfyUI `/interrupt`, then marks the job
  `cancelled` and the clip `cancelled`.
- Failed/cancelled/interrupted jobs can be retried manually from the recent
  jobs list.

## Settings

```yaml
retry:
  max_attempts: 1

render:
  poll_interval_seconds: 2.0
  ws_timeout_seconds: 1.0
  job_timeout_seconds: 21600.0
  history_grace_polls: 3
```

- `poll_interval_seconds`: history polling interval while a job runs.
- `ws_timeout_seconds`: WebSocket receive timeout.
- `job_timeout_seconds`: hard limit before the worker interrupts a job. The
  default is 6 hours because a 241-frame render on an 8 GB GPU can be slow.
- `history_grace_polls`: consecutive missing-history polls before a job is
  considered lost.

## Troubleshooting

- **Workflow mapping is not configured**: save a valid mapping on the Workflow
  page.
- **ComfyUI is not reachable**: start ComfyUI and verify the URL. Jobs stay
  queued; the worker records the error and retries on its next tick.
- **ComfyUI rejected the workflow**: inspect the error on the job; the workflow
  or mapping changed. Re-validate the mapping.
- **No video output was found**: the workflow finished without a video file in
  history. Check the ComfyUI save/output node.
- **Job timed out**: increase `render.job_timeout_seconds` or investigate the
  ComfyUI console. A 241-frame job can legitimately take hours.
- **GPU out of memory**: lower the resolution (for example 832×480) or use a
  5-second / 121-frame clip. The failed job and the rest of the queue are
  preserved; OOM is not retried automatically. The 8 GB claim for Wan 5B
  applies to the native 121-frame template, not 241 frames.
- **A crash happened during submission**: if the app stopped after ComfyUI
  accepted the prompt but before the prompt id was stored, the job is marked
  interrupted on recovery. Check the ComfyUI queue for an orphaned prompt before
  retrying.
- **Output file is missing**: the clip shows a warning on the Clips page. Do not
  delete or move files while jobs are running.

## Current limitations

- The worker runs inside the Streamlit process; closing the app stops it. Jobs
  remain in SQLite and are recovered on the next worker start.
- Only one worker and one ComfyUI generation are supported.
- 10-second / 241-frame clips are experimental: Wan was trained on 121 frames,
  and 8 GB cards may OOM or take hours. Validate one clip before queueing many.
- 30 fps is produced at assembly time by real FFmpeg interpolation, not by Wan.
- The app never installs ComfyUI nodes or models and never modifies the ComfyUI
  installation.
