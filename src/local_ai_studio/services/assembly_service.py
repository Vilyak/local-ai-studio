from __future__ import annotations

import hashlib
import json
import logging
import subprocess
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from local_ai_studio.core.config import AppSettings
from local_ai_studio.core.errors import AssemblyError
from local_ai_studio.models.assembly import (
    AssemblyManifest,
    AssemblyResult,
    ClipVerification,
    ManifestClip,
    MediaProbe,
    VerificationReport,
)
from local_ai_studio.models.clip import ClipRecord, ClipStatus
from local_ai_studio.models.project import ProjectRecord
from local_ai_studio.services.clip_service import ClipService
from local_ai_studio.services.project_service import ProjectService
from local_ai_studio.utils.paths import atomic_write_text, ensure_dir, ensure_within, unique_path
from local_ai_studio.utils.time import utc_now

CommandRunner = Callable[..., Any]


class AssemblyService:
    def __init__(
        self,
        settings: AppSettings,
        projects: ProjectService,
        clips: ClipService,
        runner: CommandRunner | None = None,
    ):
        self.settings = settings
        self.projects = projects
        self.clips = clips
        self._runner = runner or subprocess.run
        self.log = logging.getLogger(__name__)

    def check_tools(self) -> dict[str, str]:
        return {
            "ffmpeg": self._version(self.settings.ffmpeg.executable, "FFmpeg"),
            "ffprobe": self._version(self.settings.ffmpeg.probe_executable, "ffprobe"),
        }

    def probe_file(self, path: Path) -> MediaProbe:
        path = Path(path)
        if not path.is_file():
            raise AssemblyError(f"Media file does not exist: {path}")
        try:
            size_bytes = path.stat().st_size
        except OSError as exc:
            raise AssemblyError(f"Could not inspect {path.name}: {exc}") from exc
        if size_bytes <= 0:
            raise AssemblyError(f"Media file is empty: {path}")

        command = [
            self.settings.ffmpeg.probe_executable,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
        result = self._run(command, timeout=30)
        if result.returncode != 0:
            raise AssemblyError(
                f"ffprobe failed for {path.name}: {_tail(result.stderr)}"
            )
        try:
            data = json.loads(result.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise AssemblyError(
                f"ffprobe returned invalid JSON for {path.name}: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise AssemblyError(f"ffprobe returned unexpected data for {path.name}.")

        streams = data.get("streams")
        if not isinstance(streams, list):
            streams = []
        video = next(
            (
                stream
                for stream in streams
                if isinstance(stream, dict) and stream.get("codec_type") == "video"
            ),
            None,
        )
        audio = next(
            (
                stream
                for stream in streams
                if isinstance(stream, dict) and stream.get("codec_type") == "audio"
            ),
            None,
        )
        container = data.get("format")
        if not isinstance(container, dict):
            container = {}

        duration = _as_float(container.get("duration"))
        if duration is None and video is not None:
            duration = _as_float(video.get("duration"))
        fps = None
        if video is not None:
            fps = parse_frame_rate(video.get("avg_frame_rate"))
            if fps is None:
                fps = parse_frame_rate(video.get("r_frame_rate"))

        return MediaProbe(
            duration_seconds=duration,
            width=_as_int(video.get("width")) if video else None,
            height=_as_int(video.get("height")) if video else None,
            fps=fps,
            frames=_as_int(video.get("nb_frames")) if video else None,
            video_codec=_as_str(video.get("codec_name")) if video else None,
            audio_codec=_as_str(audio.get("codec_name")) if audio else None,
            size_bytes=size_bytes,
        )

    def verify_project(self, project_id: str) -> VerificationReport:
        project = self._require_project(project_id)
        clips = self.clips.list_clips(project_id)
        if not clips:
            return VerificationReport(
                project_id=project.id,
                errors=["Project has no clips to assemble."],
            )

        verifications = [self._verify_clip(project, clip) for clip in clips]
        errors: list[str] = []
        warnings: list[str] = []
        for item in verifications:
            errors.extend(f"{item.clip_id}: {error}" for error in item.errors)
            warnings.extend(f"{item.clip_id}: {warning}" for warning in item.warnings)

        skipped = [clip for clip in clips if clip.status == ClipStatus.SKIPPED]
        if skipped:
            warnings.append(
                f"{len(skipped)} skipped clip(s) will be excluded from the assembly."
            )
        if not any(
            item.status == ClipStatus.COMPLETED.value and item.ok
            for item in verifications
        ):
            errors.append("No verified completed clips are available to assemble.")

        return VerificationReport(
            project_id=project.id,
            clips=verifications,
            errors=errors,
            warnings=warnings,
        )

    def build_manifest(self, project_id: str) -> AssemblyManifest:
        project = self._require_project(project_id)
        report = self.verify_project(project_id)
        if not report.ready:
            details = "\n".join(report.errors) or "No verified completed clips."
            raise AssemblyError(f"Cannot build the manifest:\n{details}")

        entries: list[ManifestClip] = []
        for verification in report.clips:
            if verification.status == ClipStatus.SKIPPED.value:
                continue
            clip = self.clips.get_clip(project_id, verification.clip_id)
            if clip is None:
                raise AssemblyError(f"Clip {verification.clip_id!r} disappeared.")
            if not clip.output_path:
                raise AssemblyError(f"Clip {clip.id!r} has no output file.")
            path = Path(clip.output_path)
            try:
                size_bytes = path.stat().st_size
                digest = _sha256_file(path)
            except OSError as exc:
                raise AssemblyError(
                    f"Could not read output for clip {clip.id!r}: {exc}"
                ) from exc
            entries.append(
                ManifestClip(
                    id=clip.id,
                    chapter=clip.chapter,
                    scene=clip.scene,
                    sequence=clip.sequence,
                    duration_seconds=clip.duration_seconds,
                    frames=clip.frames,
                    seed=clip.seed,
                    prompt=clip.prompt,
                    negative_prompt=clip.negative_prompt,
                    output_path=str(path),
                    size_bytes=size_bytes,
                    sha256=digest,
                    media=verification.media,
                )
            )

        export_fps = self.settings.defaults.export_fps
        warnings = list(report.warnings)
        if export_fps != project.fps:
            warnings.append(
                f"Final export will interpolate {project.fps} fps source clips to "
                f"{export_fps} fps. Original clips are not modified."
            )

        return AssemblyManifest(
            project_id=project.id,
            title=project.title,
            fps=project.fps,
            export_fps=export_fps,
            width=project.width,
            height=project.height,
            created_at=utc_now(),
            clips=entries,
            warnings=warnings,
        )

    def manifest_path(self, project: ProjectRecord) -> Path:
        try:
            exports_dir = ensure_dir(
                ensure_within(project.project_dir, project.project_dir / "exports")
            )
        except (OSError, ValueError) as exc:
            raise AssemblyError(f"Could not prepare the exports folder: {exc}") from exc
        return exports_dir / "manifest.json"

    def write_manifest(self, manifest: AssemblyManifest) -> Path:
        project = self._require_project(manifest.project_id)
        path = self.manifest_path(project)
        try:
            atomic_write_text(path, manifest.model_dump_json(indent=2) + "\n")
        except OSError as exc:
            raise AssemblyError(f"Could not write {path.name}: {exc}") from exc
        return path

    def create_manifest(self, project_id: str) -> tuple[AssemblyManifest, Path]:
        manifest = self.build_manifest(project_id)
        return manifest, self.write_manifest(manifest)

    def load_manifest(self, project_id: str) -> AssemblyManifest | None:
        project = self._require_project(project_id)
        path = self.manifest_path(project)
        if not path.is_file():
            return None
        try:
            return AssemblyManifest.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValidationError, ValueError) as exc:
            raise AssemblyError(f"Could not read {path.name}: {exc}") from exc

    def assemble(self, project_id: str) -> AssemblyResult:
        project = self._require_project(project_id)
        manifest = self.build_manifest(project_id)
        manifest_path = self.write_manifest(manifest)
        exports_dir = manifest_path.parent
        output_path = unique_path(exports_dir / f"{project.id}_final.mp4")
        concat_path = exports_dir / f".concat_{uuid.uuid4().hex}.txt"
        timeout = self.settings.ffmpeg.timeout_seconds

        export_fps = manifest.export_fps
        interpolate = export_fps != project.fps
        expected_frames = (
            _expected_export_frames(manifest) if interpolate else None
        )

        try:
            try:
                concat_path.write_text(
                    "\n".join(
                        _concat_line(Path(clip.output_path)) for clip in manifest.clips
                    )
                    + "\n",
                    encoding="utf-8",
                )
            except OSError as exc:
                raise AssemblyError(f"Could not write the concat list: {exc}") from exc

            used_reencode = False
            used_interpolation = False
            if interpolate:
                command = _interpolate_command(
                    self.settings.ffmpeg.executable,
                    concat_path,
                    output_path,
                    export_fps,
                    expected_frames,
                )
                used_reencode = True
                used_interpolation = True
                try:
                    result = self._run(command, timeout=timeout)
                except AssemblyError:
                    output_path.unlink(missing_ok=True)
                    raise
                if result.returncode != 0:
                    output_path.unlink(missing_ok=True)
                    raise AssemblyError(
                        "FFmpeg motion interpolation failed: "
                        f"{_tail(result.stderr)}"
                    )
            else:
                command = _copy_command(
                    self.settings.ffmpeg.executable, concat_path, output_path
                )
                try:
                    result = self._run(command, timeout=timeout)
                except AssemblyError:
                    output_path.unlink(missing_ok=True)
                    raise
                if result.returncode != 0:
                    output_path.unlink(missing_ok=True)
                    used_reencode = True
                    command = _reencode_command(
                        self.settings.ffmpeg.executable,
                        concat_path,
                        output_path,
                        project.fps,
                    )
                    try:
                        result = self._run(command, timeout=timeout)
                    except AssemblyError:
                        output_path.unlink(missing_ok=True)
                        raise
                if result.returncode != 0:
                    output_path.unlink(missing_ok=True)
                    raise AssemblyError(
                        f"FFmpeg assembly failed: {_tail(result.stderr)}"
                    )
            if not output_path.is_file():
                raise AssemblyError("FFmpeg did not produce an output file.")
            try:
                output_size = output_path.stat().st_size
            except OSError as exc:
                output_path.unlink(missing_ok=True)
                raise AssemblyError(
                    f"Could not inspect the final output: {exc}"
                ) from exc
            if output_size <= 0:
                output_path.unlink(missing_ok=True)
                raise AssemblyError("FFmpeg did not produce a non-empty output file.")

            try:
                output_media = self.probe_file(output_path)
            except AssemblyError:
                output_path.unlink(missing_ok=True)
                raise
            if output_media.video_codec is None:
                output_path.unlink(missing_ok=True)
                raise AssemblyError("The final output has no video stream.")
            if output_media.fps is None or abs(output_media.fps - export_fps) > 0.05:
                actual = (
                    f"{output_media.fps:g}" if output_media.fps is not None else "unknown"
                )
                output_path.unlink(missing_ok=True)
                raise AssemblyError(
                    f"The final output is {actual} fps, expected {export_fps} fps."
                )

            updated = manifest.model_copy(
                update={
                    "final_output": str(output_path),
                    "final_output_size_bytes": output_size,
                    "final_media": output_media,
                }
            )
            self.write_manifest(updated)
            self.log.info(
                "Assembled project %s into %s (%s bytes, reencoded=%s, "
                "interpolated=%s)",
                project.id,
                output_path,
                output_size,
                used_reencode,
                used_interpolation,
            )
            return AssemblyResult(
                manifest=updated,
                output_path=output_path,
                output_size_bytes=output_size,
                output_media=output_media,
                command=list(command),
                used_reencode=used_reencode,
                used_interpolation=used_interpolation,
            )
        finally:
            concat_path.unlink(missing_ok=True)

    def _verify_clip(self, project: ProjectRecord, clip: ClipRecord) -> ClipVerification:
        if clip.status == ClipStatus.SKIPPED:
            return ClipVerification(
                clip_id=clip.id,
                status=clip.status.value,
                output_path=clip.output_path,
                ok=True,
                warnings=["Skipped; excluded from assembly."],
            )

        errors: list[str] = []
        warnings: list[str] = []
        media: MediaProbe | None = None

        if clip.status != ClipStatus.COMPLETED:
            errors.append(
                f"status is {clip.status.value}; complete or skip the clip first."
            )
        if not clip.output_path:
            errors.append("clip has no output file.")
        elif clip.status == ClipStatus.COMPLETED:
            path = Path(clip.output_path)
            try:
                media = self.probe_file(path)
            except AssemblyError as exc:
                errors.append(str(exc))
            else:
                if media.video_codec is None:
                    errors.append("no video stream was found.")
                if media.width != project.width or media.height != project.height:
                    errors.append(
                        f"resolution is {media.width}x{media.height}, "
                        f"expected {project.width}x{project.height}."
                    )
                if media.fps is None:
                    warnings.append("could not determine the frame rate.")
                elif abs(media.fps - project.fps) > 0.05:
                    errors.append(
                        f"frame rate is {media.fps:g}, expected {project.fps}."
                    )
                if media.duration_seconds is None:
                    warnings.append("could not determine the duration.")
                else:
                    tolerance = max(0.5, 2 / project.fps)
                    if abs(media.duration_seconds - clip.duration_seconds) > tolerance:
                        warnings.append(
                            f"duration is {media.duration_seconds:.2f}s, "
                            f"expected {clip.duration_seconds:.2f}s."
                        )

        return ClipVerification(
            clip_id=clip.id,
            status=clip.status.value,
            output_path=clip.output_path,
            ok=not errors,
            errors=errors,
            warnings=warnings,
            media=media,
        )

    def _require_project(self, project_id: str) -> ProjectRecord:
        project = self.projects.get_project(project_id)
        if project is None:
            raise AssemblyError(f"Project {project_id!r} was not found.")
        return project

    def _version(self, executable: str, label: str) -> str:
        result = self._run([executable, "-version"], timeout=15)
        if result.returncode != 0:
            raise AssemblyError(
                f"{label} is not usable: {_tail(result.stderr) or 'command failed'}"
            )
        lines = (result.stdout or "").strip().splitlines()
        return lines[0] if lines else f"{label} is available."

    def _run(self, command: list[str], timeout: float) -> Any:
        try:
            return self._runner(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise AssemblyError(
                f"{command[0]!r} was not found. Install FFmpeg or update its path in Settings."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise AssemblyError(
                f"{command[0]} timed out after {timeout:g} seconds."
            ) from exc


def parse_frame_rate(value: object) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    numerator, separator, denominator = value.partition("/")
    try:
        if separator:
            denominator_value = float(denominator)
            if denominator_value == 0:
                return None
            rate = float(numerator) / denominator_value
        else:
            rate = float(numerator)
    except ValueError:
        return None
    return rate if rate > 0 else None


def _as_float(value: object) -> float | None:
    if value is None or value == "N/A":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: object) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _as_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _concat_line(path: Path) -> str:
    escaped = path.resolve().as_posix().replace("'", "'\\''")
    return f"file '{escaped}'"


def _copy_command(executable: str, concat_path: Path, output_path: Path) -> list[str]:
    return [
        executable,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_path),
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def _expected_export_frames(manifest: AssemblyManifest) -> int | None:
    total_source_frames = sum(clip.frames for clip in manifest.clips)
    if total_source_frames <= 0 or manifest.fps <= 0:
        return None
    # The app's frame convention includes both endpoints (duration * fps + 1),
    # so scale the intervals and add the endpoint back.
    scaled = (total_source_frames - 1) * manifest.export_fps / manifest.fps
    return int(round(scaled)) + 1


def _reencode_command(
    executable: str,
    concat_path: Path,
    output_path: Path,
    fps: int,
) -> list[str]:
    """Re-encode at the source FPS.

    ``-r`` only duplicates or drops frames; it is not motion interpolation.
    It is used here solely to normalize a stream copy that failed. Real FPS
    conversion goes through :func:`_interpolate_command`.
    """
    return [
        executable,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_path),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def _interpolate_command(
    executable: str,
    concat_path: Path,
    output_path: Path,
    export_fps: int,
    max_frames: int | None,
) -> list[str]:
    """Build a real motion-interpolation command.

    FFmpeg's ``minterpolate`` synthesizes intermediate frames; changing the
    container frame rate alone would only speed up or slow down playback.
    """
    command = [
        executable,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_path),
        "-vf",
        (
            f"minterpolate=fps={export_fps}:"
            "mi_mode=mci:mc_mode=aobmc:vsbmc=1"
        ),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
    ]
    if max_frames is not None and max_frames > 0:
        command.extend(["-frames:v", str(max_frames)])
    command.extend(
        [
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    )
    return command


def _tail(value: object, limit: int = 800) -> str:
    text = str(value or "").strip()
    return text[-limit:]
