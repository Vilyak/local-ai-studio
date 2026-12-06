from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from local_ai_studio.core.errors import AssemblyError
from local_ai_studio.models.clip import ClipStatus
from local_ai_studio.services import Services
from local_ai_studio.services.assembly_service import parse_frame_rate


class FakeRunner:
    def __init__(
        self,
        *,
        width: int = 832,
        height: int = 480,
        fps: int = 24,
        video: bool = True,
        fail_copy: bool = False,
        fail_reencode: bool = False,
        fail_probe: bool = False,
    ):
        self.width = width
        self.height = height
        self.fps = fps
        self.video = video
        self.fail_copy = fail_copy
        self.fail_reencode = fail_reencode
        self.fail_probe = fail_probe
        self.commands: list[list[str]] = []
        self._output_fps = fps
        self._final_frames: int | None = None

    def __call__(self, command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        self.commands.append(list(command))
        if "-version" in command:
            name = Path(command[0]).name
            return subprocess.CompletedProcess(
                command, 0, f"{name} version synthetic\n", ""
            )
        if "-print_format" in command:
            if self.fail_probe:
                return subprocess.CompletedProcess(command, 1, "", "synthetic probe error")
            path = Path(command[-1])
            return subprocess.CompletedProcess(
                command, 0, json.dumps(self._probe(path)), ""
            )

        reencode = "libx264" in command
        if (reencode and self.fail_reencode) or (not reencode and self.fail_copy):
            return subprocess.CompletedProcess(command, 1, "", "synthetic ffmpeg error")
        if "-vf" in command:
            filter_graph = command[command.index("-vf") + 1]
            for part in filter_graph.split(":"):
                if part.startswith("minterpolate=fps="):
                    self._output_fps = int(part.rsplit("=", 1)[1])
            self._final_frames = (
                int(command[command.index("-frames:v") + 1])
                if "-frames:v" in command
                else None
            )
        else:
            self._output_fps = self.fps
            self._final_frames = None
        output = Path(command[-1])
        output.write_bytes(b"synthetic final video")
        return subprocess.CompletedProcess(command, 0, "", "")

    def _probe(self, path: Path) -> dict:
        final = "_final" in path.stem
        duration = 30.0 if final else 10.0
        fps = self._output_fps if final else self.fps
        frames = self._final_frames if final else 241
        streams = []
        if self.video:
            stream = {
                "codec_type": "video",
                "codec_name": "h264",
                "width": self.width,
                "height": self.height,
                "avg_frame_rate": f"{fps}/1",
                "duration": str(duration),
            }
            if frames is not None:
                stream["nb_frames"] = str(frames)
            streams.append(stream)
        streams.append({"codec_type": "audio", "codec_name": "aac"})
        return {
            "format": {"duration": str(duration)},
            "streams": streams,
        }


def _set_clip(
    services: Services, project_id: str, clip_id: str, **values: object
) -> None:
    assignments = ", ".join(f"{name} = ?" for name in values)
    with services.database.transaction() as connection:
        connection.execute(
            f"UPDATE clips SET {assignments} WHERE project_id = ? AND id = ?",
            (*values.values(), project_id, clip_id),
        )


def _prepare(
    services: Services,
    sample_project: dict,
    completed: tuple[str, ...] = ("clip_001", "clip_002", "clip_003"),
):
    project = services.projects.import_from_text(json.dumps(sample_project))
    paths: dict[str, Path] = {}
    for clip_id in completed:
        path = project.project_dir / "clips" / f"{clip_id}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"video-{clip_id}".encode())
        paths[clip_id] = path
        _set_clip(
            services,
            project.id,
            clip_id,
            status=ClipStatus.COMPLETED.value,
            output_path=str(path.resolve()),
        )
    return project, paths


def _use_runner(services: Services, runner: FakeRunner) -> FakeRunner:
    services.assemblies._runner = runner
    return runner


def test_check_tools_reports_versions(services: Services) -> None:
    runner = _use_runner(services, FakeRunner())

    tools = services.assemblies.check_tools()

    assert "ffmpeg" in tools
    assert "ffprobe" in tools
    assert tools["ffmpeg"].startswith("ffmpeg version")
    assert len(runner.commands) == 2


def test_probe_file_parses_media(
    services: Services, tmp_path: Path
) -> None:
    _use_runner(services, FakeRunner())
    path = tmp_path / "clip_001.mp4"
    path.write_bytes(b"video")

    media = services.assemblies.probe_file(path)

    assert media.width == 832
    assert media.height == 480
    assert media.fps == pytest.approx(24.0)
    assert media.frames == 241
    assert media.duration_seconds == pytest.approx(10.0)
    assert media.video_codec == "h264"
    assert media.audio_codec == "aac"
    assert media.size_bytes == 5


def test_verify_project_ready(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner())
    project, _ = _prepare(services, sample_project)

    report = services.assemblies.verify_project(project.id)

    assert report.ready is True
    assert len(report.clips) == 3
    assert report.errors == []
    assert all(item.ok for item in report.clips)
    assert report.clips[0].media is not None


def test_verify_project_rejects_pending_clip(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner())
    project, _ = _prepare(services, sample_project, completed=("clip_001",))

    report = services.assemblies.verify_project(project.id)

    assert report.ready is False
    assert any("status is pending" in error for error in report.errors)


def test_verify_project_skips_skipped_clip(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner())
    project, _ = _prepare(services, sample_project, completed=("clip_001", "clip_003"))
    _set_clip(services, project.id, "clip_002", status=ClipStatus.SKIPPED.value)

    report = services.assemblies.verify_project(project.id)

    assert report.ready is True
    assert any("skipped clip" in warning for warning in report.warnings)
    manifest, _ = services.assemblies.create_manifest(project.id)
    assert [clip.id for clip in manifest.clips] == ["clip_001", "clip_003"]


def test_verify_project_rejects_missing_output(
    services: Services, sample_project: dict, tmp_path: Path
) -> None:
    _use_runner(services, FakeRunner())
    project, _ = _prepare(services, sample_project)
    _set_clip(
        services,
        project.id,
        "clip_001",
        output_path=str((tmp_path / "missing.mp4").resolve()),
    )

    report = services.assemblies.verify_project(project.id)

    assert report.ready is False
    assert any("does not exist" in error for error in report.errors)


def test_verify_project_rejects_empty_output(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner())
    project, paths = _prepare(services, sample_project)
    paths["clip_001"].write_bytes(b"")

    report = services.assemblies.verify_project(project.id)

    assert report.ready is False
    assert any("empty" in error for error in report.errors)


def test_verify_project_rejects_resolution_mismatch(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner(width=640))
    project, _ = _prepare(services, sample_project)

    report = services.assemblies.verify_project(project.id)

    assert report.ready is False
    assert any("resolution is 640x480" in error for error in report.errors)


def test_verify_project_rejects_fps_mismatch(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner(fps=30))
    project, _ = _prepare(services, sample_project)

    report = services.assemblies.verify_project(project.id)

    assert report.ready is False
    assert any("frame rate is 30" in error for error in report.errors)


def test_verify_project_rejects_missing_video_stream(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner(video=False))
    project, _ = _prepare(services, sample_project)

    report = services.assemblies.verify_project(project.id)

    assert report.ready is False
    assert any("no video stream" in error for error in report.errors)


def test_build_manifest_writes_json(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner())
    project, paths = _prepare(services, sample_project)

    manifest, path = services.assemblies.create_manifest(project.id)

    assert path.is_file()
    assert path.name == "manifest.json"
    assert [clip.id for clip in manifest.clips] == [
        "clip_001",
        "clip_002",
        "clip_003",
    ]
    assert manifest.clips[0].sha256 == hashlib.sha256(
        paths["clip_001"].read_bytes()
    ).hexdigest()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["project_id"] == project.id
    assert len(payload["clips"]) == 3


def test_build_manifest_requires_ready_project(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner())
    project, _ = _prepare(services, sample_project, completed=("clip_001",))

    with pytest.raises(AssemblyError, match="Cannot build the manifest"):
        services.assemblies.build_manifest(project.id)


def test_assemble_stream_copy_when_export_matches_source(
    services: Services, sample_project: dict
) -> None:
    services.settings.defaults.export_fps = 24
    runner = _use_runner(services, FakeRunner())
    project, _ = _prepare(services, sample_project)

    result = services.assemblies.assemble(project.id)

    assert result.output_path.is_file()
    assert result.used_reencode is False
    assert result.used_interpolation is False
    assert result.output_path.parent.name == "exports"
    assert result.manifest.final_output == str(result.output_path)
    assert result.manifest.final_media is not None
    ffmpeg_commands = [
        command
        for command in runner.commands
        if "-version" not in command and "-print_format" not in command
    ]
    assert len(ffmpeg_commands) == 1
    assert "copy" in ffmpeg_commands[0]
    loaded = services.assemblies.load_manifest(project.id)
    assert loaded is not None
    assert loaded.final_output == str(result.output_path)


def test_assemble_interpolates_source_to_export_fps(
    services: Services, sample_project: dict
) -> None:
    runner = _use_runner(services, FakeRunner())
    project, _ = _prepare(services, sample_project)

    result = services.assemblies.assemble(project.id)

    assert result.used_reencode is True
    assert result.used_interpolation is True
    assert result.manifest.fps == 24
    assert result.manifest.export_fps == 30
    assert result.output_media is not None
    assert result.output_media.fps == pytest.approx(30.0)
    assert result.output_media.frames == 903
    ffmpeg_commands = [
        command
        for command in runner.commands
        if "-version" not in command and "-print_format" not in command
    ]
    assert len(ffmpeg_commands) == 1
    command = ffmpeg_commands[0]
    assert any("minterpolate=fps=30" in part for part in command)
    assert "-frames:v" in command
    assert command[command.index("-frames:v") + 1] == "903"
    assert "-r" not in command


def test_assemble_falls_back_to_reencode(
    services: Services, sample_project: dict
) -> None:
    services.settings.defaults.export_fps = 24
    runner = _use_runner(services, FakeRunner(fail_copy=True))
    project, _ = _prepare(services, sample_project)

    result = services.assemblies.assemble(project.id)

    assert result.used_reencode is True
    assert result.used_interpolation is False
    assert result.output_path.is_file()
    ffmpeg_commands = [
        command
        for command in runner.commands
        if "-version" not in command and "-print_format" not in command
    ]
    assert len(ffmpeg_commands) == 2
    assert "libx264" in ffmpeg_commands[1]


def test_assemble_failure_removes_partial_output(
    services: Services, sample_project: dict
) -> None:
    services.settings.defaults.export_fps = 24
    _use_runner(services, FakeRunner(fail_copy=True, fail_reencode=True))
    project, _ = _prepare(services, sample_project)

    with pytest.raises(AssemblyError, match="FFmpeg assembly failed"):
        services.assemblies.assemble(project.id)

    exports = project.project_dir / "exports"
    assert not list(exports.glob("*_final*.mp4"))


def test_interpolation_failure_removes_partial_output(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner(fail_reencode=True))
    project, _ = _prepare(services, sample_project)

    with pytest.raises(AssemblyError, match="motion interpolation failed"):
        services.assemblies.assemble(project.id)

    exports = project.project_dir / "exports"
    assert not list(exports.glob("*_final*.mp4"))


def test_assemble_never_overwrites_final_video(
    services: Services, sample_project: dict
) -> None:
    _use_runner(services, FakeRunner())
    project, _ = _prepare(services, sample_project)

    first = services.assemblies.assemble(project.id)
    second = services.assemblies.assemble(project.id)

    assert first.output_path != second.output_path
    assert first.output_path.is_file()
    assert second.output_path.name == f"{project.id}_final_1.mp4"


def test_parse_frame_rate() -> None:
    assert parse_frame_rate("16/1") == pytest.approx(16.0)
    assert parse_frame_rate("30000/1001") == pytest.approx(29.970, rel=1e-3)
    assert parse_frame_rate("24") == pytest.approx(24.0)
    assert parse_frame_rate("0/0") is None
    assert parse_frame_rate("bad") is None
    assert parse_frame_rate(None) is None


def test_load_manifest_returns_none_when_missing(
    services: Services, sample_project: dict
) -> None:
    project = services.projects.import_from_text(json.dumps(sample_project))

    assert services.assemblies.load_manifest(project.id) is None


def test_probe_file_reports_ffprobe_failure(
    services: Services, tmp_path: Path
) -> None:
    _use_runner(services, FakeRunner(fail_probe=True))
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"video")

    with pytest.raises(AssemblyError, match="ffprobe failed"):
        services.assemblies.probe_file(path)
