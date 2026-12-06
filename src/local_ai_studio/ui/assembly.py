from __future__ import annotations

from pathlib import Path

import streamlit as st

from local_ai_studio.core.errors import LocalAIStudioError
from local_ai_studio.models.assembly import ClipVerification, VerificationReport
from local_ai_studio.models.project import ProjectRecord
from local_ai_studio.services import Services


def render(services: Services, project: ProjectRecord | None) -> None:
    st.title("Assembly")
    _render_tools(services)
    st.divider()

    if project is None:
        st.info("Select a project in the sidebar to verify and assemble clips.")
        return

    _render_readiness(services, project)
    st.divider()
    report = _render_verification(services, project)
    st.divider()
    _render_actions(services, project, report)


def _render_tools(services: Services) -> None:
    st.subheader("FFmpeg tools")
    st.caption(
        f"FFmpeg: `{services.settings.ffmpeg.executable}` | "
        f"ffprobe: `{services.settings.ffmpeg.probe_executable}`"
    )
    if st.button("Check FFmpeg", key="assembly_check_tools"):
        try:
            versions = services.assemblies.check_tools()
        except LocalAIStudioError as exc:
            st.session_state.pop("_assembly_versions", None)
            st.error(str(exc))
        else:
            st.session_state["_assembly_versions"] = versions
    versions = st.session_state.get("_assembly_versions")
    if versions:
        st.success("FFmpeg is available.")
        st.code(
            f"{versions['ffmpeg']}\n{versions['ffprobe']}",
            language="text",
        )


def _render_readiness(services: Services, project: ProjectRecord) -> None:
    st.subheader("Project readiness")
    counts = services.clips.status_counts(project.id)
    total = sum(counts.values())
    columns = st.columns(4)
    columns[0].metric("Clips", total)
    columns[1].metric("Completed", counts.get("completed", 0))
    columns[2].metric("Skipped", counts.get("skipped", 0))
    columns[3].metric(
        "Needs attention",
        total - counts.get("completed", 0) - counts.get("skipped", 0),
    )
    export_fps = services.settings.defaults.export_fps
    interpolation = (
        f" → {export_fps} fps export via motion interpolation"
        if export_fps != project.fps
        else ""
    )
    st.caption(
        f"Source clips: {project.width}x{project.height} at {project.fps} fps"
        f"{interpolation}. Skipped clips are excluded from the final video."
    )


def _render_verification(
    services: Services, project: ProjectRecord
) -> VerificationReport | None:
    st.subheader("Verification")
    st.caption(
        "Every completed clip must exist, be non-empty, contain a video stream, and "
        "match the project resolution and frame rate."
    )
    if st.button("Verify clips", key="assembly_verify"):
        try:
            report = services.assemblies.verify_project(project.id)
        except LocalAIStudioError as exc:
            st.session_state.pop("_assembly_report", None)
            st.error(str(exc))
        else:
            st.session_state["_assembly_report"] = (project.id, report)

    item = st.session_state.get("_assembly_report")
    if not item or item[0] != project.id:
        st.info("Run verification to inspect the clips before assembling.")
        return None

    report: VerificationReport = item[1]
    if report.ready:
        st.success("All non-skipped clips passed verification.")
    else:
        st.error("Verification found issues. Fix the errors below before assembling.")
    _render_report_table(report.clips)
    for warning in report.warnings:
        st.warning(warning)
    return report


def _render_report_table(clips: list[ClipVerification]) -> None:
    if not clips:
        st.caption("No clips in this project.")
        return
    rows = []
    for item in clips:
        media = item.media
        resolution = (
            f"{media.width}x{media.height}"
            if media and media.width is not None and media.height is not None
            else ""
        )
        rows.append(
            {
                "Clip": item.clip_id,
                "Status": item.status,
                "OK": "yes" if item.ok else "no",
                "Resolution": resolution,
                "FPS": f"{media.fps:g}" if media and media.fps is not None else "",
                "Duration": (
                    f"{media.duration_seconds:.2f}s"
                    if media and media.duration_seconds is not None
                    else ""
                ),
                "Size": f"{media.size_bytes} B" if media else "",
                "Errors": " | ".join(item.errors),
                "Warnings": " | ".join(item.warnings),
            }
        )
    st.dataframe(rows, hide_index=True, use_container_width=True)


def _render_actions(
    services: Services,
    project: ProjectRecord,
    report: VerificationReport | None,
) -> None:
    st.subheader("Manifest and final video")
    manifest_path = services.assemblies.manifest_path(project)
    st.caption(
        f"Manifest: `{manifest_path}`. The final MP4 is written to the project's "
        "`exports` folder and never overwrites an existing file."
    )
    if report is not None and not report.ready:
        st.caption("Build and assemble require a successful verification.")

    columns = st.columns(2)
    if columns[0].button("Build manifest", key="assembly_build_manifest"):
        try:
            manifest, path = services.assemblies.create_manifest(project.id)
        except LocalAIStudioError as exc:
            st.error(str(exc))
        else:
            st.success(
                f"Wrote a manifest for {len(manifest.clips)} clip(s) to {path}."
            )

    if columns[1].button(
        "Assemble final video",
        type="primary",
        key="assembly_assemble",
    ):
        with st.spinner("Verifying clips and assembling with FFmpeg..."):
            try:
                result = services.assemblies.assemble(project.id)
            except LocalAIStudioError as exc:
                st.error(str(exc))
            else:
                if result.used_interpolation:
                    mode = (
                        f"interpolated to {result.manifest.export_fps} fps "
                        "(originals unchanged)"
                    )
                elif result.used_reencode:
                    mode = "re-encoded"
                else:
                    mode = "stream-copied"
                st.success(
                    f"Assembled {result.output_path.name} "
                    f"({result.output_size_bytes} bytes, {mode})."
                )

    _render_manifest_download(manifest_path)
    _render_final_video(services, project)


def _render_manifest_download(manifest_path: Path) -> None:
    if not manifest_path.is_file():
        return
    try:
        text = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        st.warning(f"Could not read the manifest: {exc}")
        return
    st.download_button(
        "Download manifest",
        text,
        file_name="manifest.json",
        mime="application/json",
        key="assembly_download_manifest",
    )


def _render_final_video(services: Services, project: ProjectRecord) -> None:
    try:
        manifest = services.assemblies.load_manifest(project.id)
    except LocalAIStudioError as exc:
        st.warning(str(exc))
        return
    if manifest is None or not manifest.final_output:
        return

    output_path = Path(manifest.final_output)
    if not output_path.is_file():
        st.warning(f"The manifest references a missing final video: {output_path}")
        return

    st.subheader("Latest final video")
    st.video(str(output_path))
    st.caption(
        f"`{output_path}` | {manifest.final_output_size_bytes or output_path.stat().st_size} bytes"
    )
