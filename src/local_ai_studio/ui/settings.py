from __future__ import annotations

from pathlib import Path

import streamlit as st
from pydantic import ValidationError

from local_ai_studio.core.config import (
    AppSettings,
    ComfyUISection,
    DefaultsSection,
    FFmpegSection,
    RenderSection,
    RetrySection,
    save_settings,
    settings_config_path,
)
from local_ai_studio.services import Services
from local_ai_studio.ui.common import flash
from local_ai_studio.utils.validation import format_validation_errors


def render(services: Services) -> None:
    st.title("Settings")
    settings = services.settings
    config_path = settings_config_path()
    st.caption(f"Settings file: {config_path}")
    st.caption(
        "Changes are saved to YAML and applied after the app reruns. Restart a "
        "running render worker to apply connection and timing changes."
    )
    _render_paths(settings)
    st.divider()

    with st.form("settings_form"):
        st.subheader("ComfyUI")
        url = st.text_input("ComfyUI URL", value=settings.comfyui.url)
        workflow_path = st.text_input(
            "Workflow API path",
            value=str(settings.comfyui.workflow_api_path),
            help="Absolute path or a path relative to the app folder.",
        )
        mapping_path = st.text_input(
            "Workflow mapping path",
            value=str(settings.comfyui.workflow_mapping_path),
        )

        st.subheader("Project defaults")
        default_columns = st.columns(5)
        fps = default_columns[0].number_input(
            "Generation FPS",
            min_value=1,
            max_value=120,
            value=settings.defaults.fps,
            step=1,
            help="Wan 2.2 is trained at 24 fps. Keep this at 24 unless you know why.",
        )
        export_fps = default_columns[1].number_input(
            "Export FPS",
            min_value=1,
            max_value=120,
            value=settings.defaults.export_fps,
            step=1,
            help=(
                "Delivery frame rate. When it differs from generation FPS, "
                "assembly uses real FFmpeg motion interpolation."
            ),
        )
        width = default_columns[2].number_input(
            "Width",
            min_value=64,
            max_value=4096,
            value=settings.defaults.width,
            step=16,
        )
        height = default_columns[3].number_input(
            "Height",
            min_value=64,
            max_value=4096,
            value=settings.defaults.height,
            step=16,
        )
        duration = default_columns[4].number_input(
            "Duration (seconds)",
            min_value=0.0625,
            value=float(settings.defaults.duration_seconds),
            step=0.5,
            format="%.4f",
            help=(
                "10s at 24 fps = 241 source frames. The 30 fps export is 301 "
                "interpolated frames."
            ),
        )

        st.subheader("Queue and retry")
        queue_columns = st.columns(3)
        max_attempts = queue_columns[0].number_input(
            "Max attempts",
            min_value=1,
            max_value=10,
            value=settings.retry.max_attempts,
            step=1,
        )
        poll_interval = queue_columns[1].number_input(
            "Poll interval (seconds)",
            min_value=0.1,
            value=float(settings.render.poll_interval_seconds),
            step=0.5,
            format="%.2f",
        )
        ws_timeout = queue_columns[2].number_input(
            "WebSocket timeout (seconds)",
            min_value=0.1,
            value=float(settings.render.ws_timeout_seconds),
            step=0.5,
            format="%.2f",
        )
        timeout_columns = st.columns(2)
        job_timeout = timeout_columns[0].number_input(
            "Job timeout (seconds)",
            min_value=1.0,
            value=float(settings.render.job_timeout_seconds),
            step=60.0,
            format="%.1f",
        )
        grace_polls = timeout_columns[1].number_input(
            "History grace polls",
            min_value=1,
            value=settings.render.history_grace_polls,
            step=1,
        )

        st.subheader("FFmpeg")
        ffmpeg_columns = st.columns(3)
        ffmpeg_executable = ffmpeg_columns[0].text_input(
            "FFmpeg executable",
            value=settings.ffmpeg.executable,
        )
        ffprobe_executable = ffmpeg_columns[1].text_input(
            "ffprobe executable",
            value=settings.ffmpeg.probe_executable,
        )
        ffmpeg_timeout = ffmpeg_columns[2].number_input(
            "Assembly timeout (seconds)",
            min_value=1.0,
            value=float(settings.ffmpeg.timeout_seconds),
            step=60.0,
            format="%.1f",
        )

        submitted = st.form_submit_button("Save settings", type="primary")

    if not submitted:
        return
    try:
        updated = _build_settings(
            settings,
            url=url,
            workflow_path=workflow_path,
            mapping_path=mapping_path,
            fps=fps,
            export_fps=export_fps,
            width=width,
            height=height,
            duration=duration,
            max_attempts=max_attempts,
            poll_interval=poll_interval,
            ws_timeout=ws_timeout,
            job_timeout=job_timeout,
            grace_polls=grace_polls,
            ffmpeg_executable=ffmpeg_executable,
            ffprobe_executable=ffprobe_executable,
            ffmpeg_timeout=ffmpeg_timeout,
        )
    except ValidationError as exc:
        for message in format_validation_errors(exc):
            st.error(message)
    except ValueError as exc:
        st.error(str(exc))
    else:
        try:
            path = save_settings(updated)
        except (OSError, ValueError) as exc:
            st.error(f"Could not save settings: {exc}")
        else:
            flash(f"Saved settings to {path}.")
            st.rerun()


def _render_paths(settings: AppSettings) -> None:
    st.subheader("Storage")
    rows = [
        {"Item": "Config file", "Path": str(settings_config_path())},
        {"Item": "Data folder", "Path": str(settings.data_path)},
        {"Item": "Database", "Path": str(settings.database_path)},
        {"Item": "Projects", "Path": str(settings.projects_path)},
        {"Item": "Logs", "Path": str(settings.logs_path)},
    ]
    st.dataframe(rows, hide_index=True, use_container_width=True)
    st.caption("Storage paths are fixed at startup and cannot be changed here.")


def _build_settings(
    settings: AppSettings,
    *,
    url: str,
    workflow_path: str,
    mapping_path: str,
    fps: int,
    export_fps: int,
    width: int,
    height: int,
    duration: float,
    max_attempts: int,
    poll_interval: float,
    ws_timeout: float,
    job_timeout: float,
    grace_polls: int,
    ffmpeg_executable: str,
    ffprobe_executable: str,
    ffmpeg_timeout: float,
) -> AppSettings:
    if not workflow_path.strip():
        raise ValueError("Workflow API path must not be empty.")
    if not mapping_path.strip():
        raise ValueError("Workflow mapping path must not be empty.")
    if not ffmpeg_executable.strip():
        raise ValueError("FFmpeg executable must not be empty.")
    if not ffprobe_executable.strip():
        raise ValueError("ffprobe executable must not be empty.")
    return AppSettings(
        root_dir=settings.root_dir,
        app=settings.app,
        paths=settings.paths,
        comfyui=ComfyUISection(
            url=url,
            workflow_api_path=Path(workflow_path),
            workflow_mapping_path=Path(mapping_path),
        ),
        defaults=DefaultsSection(
            fps=int(fps),
            export_fps=int(export_fps),
            width=int(width),
            height=int(height),
            duration_seconds=float(duration),
        ),
        ffmpeg=FFmpegSection(
            executable=ffmpeg_executable.strip(),
            probe_executable=ffprobe_executable.strip(),
            timeout_seconds=float(ffmpeg_timeout),
        ),
        retry=RetrySection(max_attempts=int(max_attempts)),
        render=RenderSection(
            poll_interval_seconds=float(poll_interval),
            ws_timeout_seconds=float(ws_timeout),
            job_timeout_seconds=float(job_timeout),
            history_grace_polls=int(grace_polls),
        ),
    )
