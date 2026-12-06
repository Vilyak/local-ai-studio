# Assembly

The **Assembly** page verifies completed clips, writes a manifest, and
concatenates the clips into a final MP4 with FFmpeg. It does not call ComfyUI.

## Prerequisites

- FFmpeg and ffprobe must be available. By default the app runs `ffmpeg` and
  `ffprobe` from `PATH`; change the executable names in **Settings** if needed.
- Every non-skipped clip must be completed and have a verified output file.
- Completed clips must match the project resolution and frame rate.

Use **Check FFmpeg** on the Assembly page to print both version strings.

## Verification

**Verify clips** runs `ffprobe` for every completed clip and checks:

- the file exists and is not empty;
- a video stream is present;
- width and height match the project;
- frame rate matches the project (within 0.05 fps);
- duration is close to the clip duration (warnings only).

Skipped clips are excluded from verification and assembly. Pending, queued,
generating, failed, or cancelled clips block assembly with a readable error.

## Manifest

**Build manifest** writes `data/projects/<project_id>/exports/manifest.json`.
It contains:

- project ID, title, FPS, width, and height;
- ordered clip entries with chapter/scene/sequence, duration, frames, seed,
  prompt, negative prompt, output path, size, SHA-256, and media probe;
- verification warnings;
- final output path, size, and probe after a successful assembly.

The manifest is rewritten on each build/assembly. Existing final videos are
never overwritten.

## Concatenation

**Assemble final video** runs FFmpeg with the concat demuxer:

1. Stream copy: `-c copy` with `+faststart`.
2. If stream copy fails, re-encode to H.264/AAC (`libx264`, CRF 18,
   `yuv420p`) at the project FPS.

The output is written to
`data/projects/<project_id>/exports/<project_id>_final.mp4`. If that file
already exists, a numbered name such as `<project_id>_final_1.mp4` is used.

The temporary concat list is removed after the attempt. A failed attempt does
not leave a partial final video.

## Settings

- **FFmpeg executable**: command or absolute path (default `ffmpeg`).
- **ffprobe executable**: command or absolute path (default `ffprobe`).
- **Assembly timeout**: maximum seconds for one FFmpeg command (default 3600).

## Troubleshooting

- `FFmpeg was not found`: install FFmpeg, add it to `PATH`, or set the absolute
  path in Settings.
- `ffprobe failed`: the clip is corrupt or is not a media file; re-render it.
- Resolution/frame-rate errors: the clip was rendered with different project
  settings; re-render it or update the project settings before assembly.
- Stream-copy failure followed by a successful re-encode is expected when clip
  timebases or codecs differ; the final video is still valid.

## Manual check

1. Open **Assembly** and click **Check FFmpeg**.
2. Click **Verify clips** and review the table.
3. Click **Build manifest** and inspect `exports/manifest.json`.
4. Click **Assemble final video** and play the result.
5. Assemble again and confirm a unique `_1` filename is created.
