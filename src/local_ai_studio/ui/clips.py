from __future__ import annotations

import os
from pathlib import Path

import streamlit as st
from pydantic import ValidationError

from local_ai_studio.core.errors import LocalAIStudioError
from local_ai_studio.models.clip import ClipDraft, ClipRecord, ClipStatus, ClipUpdate
from local_ai_studio.models.project import ProjectRecord
from local_ai_studio.services import Services
from local_ai_studio.ui.common import flash
from local_ai_studio.utils.validation import format_validation_errors
from local_ai_studio.utils.video import (
    DURATION_PRESETS,
    FrameCalculationError,
    compute_frames,
    is_long_clip,
)


def render(services: Services, project: ProjectRecord | None) -> None:
    st.title("Clips")
    if project is None:
        st.info("No project selected. Open or import a project on the Projects page.")
        return

    all_clips = services.clips.list_clips(project.id)
    if not all_clips:
        st.info("This project has no clips yet. Add one below.")
        _render_add_clip(services, project, all_clips)
        return

    chapters = sorted({clip.chapter for clip in all_clips})
    filter_columns = st.columns([1, 1, 2])
    chapter_choice = filter_columns[0].selectbox(
        "Chapter", ["All"] + [str(chapter) for chapter in chapters]
    )
    status_choice = filter_columns[1].selectbox(
        "Status", ["All"] + [status.value for status in ClipStatus]
    )
    search = filter_columns[2].text_input("Search clip ID or prompt")

    chapter_filter = None if chapter_choice == "All" else int(chapter_choice)
    status_filter = None if status_choice == "All" else [ClipStatus(status_choice)]
    clips = services.clips.list_clips(
        project.id, chapter=chapter_filter, statuses=status_filter
    )
    if search.strip():
        needle = search.strip().casefold()
        clips = [
            clip
            for clip in clips
            if needle in clip.id.casefold()
            or needle in clip.prompt.casefold()
            or needle in clip.negative_prompt.casefold()
        ]

    st.caption(f"Showing {len(clips)} of {len(all_clips)} clips")
    rows = [
        {
            "ID": clip.id,
            "Ch": clip.chapter,
            "Sc": clip.scene,
            "Seq": clip.sequence,
            "Duration": f"{clip.duration_seconds:g}s",
            "Frames": clip.frames,
            "Status": clip.status.value,
            "Prompt": _preview(clip.prompt),
            "Output": "yes" if clip.output_path else "",
        }
        for clip in clips
    ]
    st.dataframe(rows, hide_index=True)

    if not clips:
        st.warning("No clips match the current filters.")
        _render_add_clip(services, project, all_clips)
        return

    selected_id = st.selectbox("Edit clip", [clip.id for clip in clips])
    clip = services.clips.get_clip(project.id, selected_id)
    if clip is None:
        st.error(f"Clip {selected_id!r} could not be loaded.")
        return
    _render_editor(services, project, clip)
    st.divider()
    _render_add_clip(services, project, all_clips)


def _render_editor(services: Services, project: ProjectRecord, clip: ClipRecord) -> None:
    st.subheader(f"Clip {clip.id}")
    metadata_columns = st.columns(4)
    metadata_columns[0].metric("Status", clip.status.value)
    metadata_columns[1].metric("Frames", clip.frames)
    metadata_columns[2].metric("Duration", f"{clip.duration_seconds:g}s")
    metadata_columns[3].metric("Seed", clip.seed)
    st.caption(
        f"Chapter {clip.chapter}, scene {clip.scene}, sequence {clip.sequence} | "
        f"Updated {clip.updated_at:%Y-%m-%d %H:%M:%S}"
    )

    if clip.error_message:
        st.error(clip.error_message)

    if clip.output_path:
        output = Path(clip.output_path)
        if output.exists():
            st.video(str(output))
            if hasattr(os, "startfile") and st.button(
                "Open output folder", key=f"open_folder_{clip.id}"
            ):
                os.startfile(str(output.parent))
        else:
            st.warning(f"Recorded output file is missing: {output}")

    if clip.status == ClipStatus.COMPLETED:
        st.warning(
            "This clip is completed. Its output file is never overwritten, so it "
            "cannot be re-queued."
        )

    current_duration = float(clip.duration_seconds)
    preset_labels = [f"{preset:g}" for preset in DURATION_PRESETS] + ["Custom"]
    if current_duration in DURATION_PRESETS:
        duration_index = DURATION_PRESETS.index(current_duration)
    else:
        duration_index = len(DURATION_PRESETS)
    duration_choice = st.selectbox(
        "Duration preset (seconds)",
        preset_labels,
        index=duration_index,
        key=f"duration_choice_{clip.id}",
    )
    if duration_choice == "Custom":
        duration = float(
            st.number_input(
                "Custom duration (seconds)",
                min_value=0.0625,
                value=current_duration,
                step=0.5,
                format="%.4f",
                key=f"duration_custom_{clip.id}",
            )
        )
    else:
        duration = float(duration_choice)

    frames_preview: int | None = None
    try:
        frames_preview = compute_frames(duration, project.fps)
    except FrameCalculationError as exc:
        st.error(str(exc))
    if frames_preview is not None:
        st.caption(
            f"{frames_preview} source frames at {project.fps} fps (Wan 4n+1)."
        )
        export_fps = services.settings.defaults.export_fps
        if export_fps != project.fps:
            export_frames = round(
                (frames_preview - 1) * export_fps / project.fps
            ) + 1
            st.caption(
                f"Final export: {export_frames} frames at {export_fps} fps via "
                "real motion interpolation; the source clip stays unchanged."
            )
        if is_long_clip(frames_preview):
            st.warning(
                "Experimental: this is beyond Wan's native 121-frame (5s at "
                f"24 fps) window. Quality may drift, and a {frames_preview}-frame "
                "render can run out of memory or take hours on an 8 GB GPU. "
                "Test one clip before queuing the rest."
            )

    prompt = st.text_area(
        "Prompt", value=clip.prompt, height=180, key=f"prompt_{clip.id}"
    )
    negative_prompt = st.text_area(
        "Negative prompt", value=clip.negative_prompt, height=80, key=f"negative_{clip.id}"
    )
    seed = int(
        st.number_input(
            "Seed (-1 = random)",
            value=clip.seed,
            step=1,
            min_value=-1,
            key=f"seed_{clip.id}",
        )
    )

    if st.button(
        "Save changes",
        type="primary",
        disabled=frames_preview is None,
        key=f"save_clip_{clip.id}",
    ):
        changes: dict[str, object] = {}
        if prompt != clip.prompt:
            changes["prompt"] = prompt
        if negative_prompt != clip.negative_prompt:
            changes["negative_prompt"] = negative_prompt
        if seed != clip.seed:
            changes["seed"] = seed
        if abs(duration - current_duration) > 1e-9:
            changes["duration_seconds"] = duration
        if not changes:
            st.info("No changes to save.")
        else:
            try:
                services.clips.update_clip(project.id, clip.id, ClipUpdate(**changes))
            except ValidationError as exc:
                for message in format_validation_errors(exc):
                    st.error(message)
            except LocalAIStudioError as exc:
                st.error(str(exc))
            else:
                flash(f"Saved clip {clip.id}.")
                st.rerun()

    action_columns = st.columns(3)
    if clip.status in {
        ClipStatus.PENDING,
        ClipStatus.FAILED,
        ClipStatus.CANCELLED,
    } and action_columns[0].button("Skip clip", key=f"skip_{clip.id}"):
        try:
            services.clips.skip_clip(project.id, clip.id)
        except LocalAIStudioError as exc:
            st.error(str(exc))
        else:
            flash(f"Skipped clip {clip.id}.")
            st.rerun()
    if clip.status == ClipStatus.SKIPPED and action_columns[0].button(
        "Restore to pending", key=f"restore_{clip.id}"
    ):
        try:
            services.clips.restore_clip(project.id, clip.id)
        except LocalAIStudioError as exc:
            st.error(str(exc))
        else:
            flash(f"Restored clip {clip.id} to pending.")
            st.rerun()

    if (
        clip.status
        in {ClipStatus.PENDING, ClipStatus.FAILED, ClipStatus.CANCELLED}
        and not clip.output_path
        and st.button("Add to render queue", key=f"queue_{clip.id}")
    ):
        try:
            services.renders.enqueue_clip(project.id, clip.id)
        except LocalAIStudioError as exc:
            st.error(str(exc))
        else:
            flash(f"Queued clip {clip.id} for rendering.")
            st.rerun()

    if (
        clip.status
        in {ClipStatus.PENDING, ClipStatus.FAILED, ClipStatus.SKIPPED, ClipStatus.CANCELLED}
        and not clip.output_path
    ):
        with st.expander("Delete clip record"):
            confirmed = st.checkbox("I understand", key=f"delete_clip_confirm_{clip.id}")
            if st.button(
                "Delete clip record",
                key=f"delete_clip_{clip.id}",
                disabled=not confirmed,
            ):
                try:
                    services.clips.delete_clip(project.id, clip.id)
                except LocalAIStudioError as exc:
                    st.error(str(exc))
                else:
                    flash(f"Deleted clip record {clip.id}.")
                    st.rerun()


def _render_add_clip(
    services: Services, project: ProjectRecord, existing_clips: list[ClipRecord]
) -> None:
    with st.expander("Add clip manually"):
        with st.form(f"add_clip_{project.id}"):
            first_row = st.columns(4)
            clip_id = first_row[0].text_input("Clip ID", value=_next_clip_id(existing_clips))
            chapter = first_row[1].number_input("Chapter", min_value=1, value=1, step=1)
            scene = first_row[2].number_input("Scene", min_value=1, value=1, step=1)
            sequence = first_row[3].number_input("Sequence", min_value=1, value=1, step=1)
            second_row = st.columns(2)
            duration = second_row[0].number_input(
                "Duration (seconds)",
                min_value=0.0625,
                value=float(services.settings.defaults.duration_seconds),
                step=0.5,
                format="%.4f",
            )
            seed = second_row[1].number_input(
                "Seed (-1 = random)", min_value=-1, value=-1, step=1
            )
            prompt = st.text_area("Prompt", height=140)
            negative_prompt = st.text_area("Negative prompt", height=70)
            submitted = st.form_submit_button("Add clip", type="primary")
        if submitted:
            try:
                draft = ClipDraft(
                    id=clip_id,
                    chapter=int(chapter),
                    scene=int(scene),
                    sequence=int(sequence),
                    duration_seconds=float(duration),
                    prompt=prompt,
                    negative_prompt=negative_prompt,
                    seed=int(seed),
                )
            except ValidationError as exc:
                for message in format_validation_errors(exc):
                    st.error(message)
            else:
                try:
                    clip = services.clips.add_clip(project.id, draft)
                except LocalAIStudioError as exc:
                    st.error(str(exc))
                else:
                    flash(f"Added clip {clip.id}.")
                    st.rerun()


def _preview(text: str, limit: int = 90) -> str:
    single_line = " ".join(text.split())
    if len(single_line) <= limit:
        return single_line
    return single_line[: limit - 3] + "..."


def _next_clip_id(existing_clips: list[ClipRecord]) -> str:
    highest = 0
    for clip in existing_clips:
        if clip.id.startswith("clip_"):
            suffix = clip.id[len("clip_") :]
            if suffix.isdigit():
                highest = max(highest, int(suffix))
    return f"clip_{highest + 1:03d}"
