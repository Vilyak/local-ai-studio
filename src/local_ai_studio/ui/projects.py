from __future__ import annotations

import streamlit as st
from pydantic import ValidationError

from local_ai_studio.core.errors import LocalAIStudioError, ProjectImportError
from local_ai_studio.models.project import ProjectMeta
from local_ai_studio.services import Services
from local_ai_studio.ui.common import flash
from local_ai_studio.utils.validation import format_validation_errors


def render(services: Services) -> None:
    st.title("Projects")

    st.subheader("Import project JSON")
    uploaded = st.file_uploader(
        "ChatGPT-prepared project JSON", type=["json"], key="project_import"
    )
    if st.button("Import project", type="primary", disabled=uploaded is None):
        try:
            try:
                raw_text = uploaded.getvalue().decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ProjectImportError([f"The file is not valid UTF-8: {exc}"]) from exc
            project = services.projects.import_from_text(raw_text, source_name=uploaded.name)
            st.session_state["selected_project_id"] = project.id
            clip_count = len(services.clips.list_clips(project.id))
            flash(f"Imported project {project.id} with {clip_count} clips.")
            st.rerun()
        except ProjectImportError as exc:
            st.error("The project could not be imported.")
            for message in exc.messages:
                st.write(f"- {message}")
        except LocalAIStudioError as exc:
            st.error(str(exc))
    st.caption(
        "Imported clips always start as pending. Runtime fields from the JSON are not trusted."
    )

    with st.expander("Create empty project"):
        with st.form("create_project"):
            first_row = st.columns(2)
            project_id = first_row[0].text_input(
                "Project ID (lowercase letters, digits, _ or -)"
            )
            title = first_row[1].text_input("Title")
            description = st.text_area("Description")
            style = st.text_input("Style")
            second_row = st.columns(2)
            language = second_row[0].text_input("Language", value="en")
            fps = second_row[1].number_input(
                "Generation FPS",
                min_value=1,
                max_value=120,
                value=services.settings.defaults.fps,
                help="Wan 2.2 is trained at 24 fps.",
            )
            third_row = st.columns(2)
            width = third_row[0].number_input(
                "Width",
                min_value=64,
                max_value=4096,
                value=services.settings.defaults.width,
                step=16,
            )
            height = third_row[1].number_input(
                "Height",
                min_value=64,
                max_value=4096,
                value=services.settings.defaults.height,
                step=16,
            )
            submitted = st.form_submit_button("Create project", type="primary")
        if submitted:
            try:
                meta = ProjectMeta(
                    id=project_id,
                    title=title,
                    description=description,
                    language=language,
                    style=style,
                    fps=int(fps),
                    width=int(width),
                    height=int(height),
                )
            except ValidationError as exc:
                for message in format_validation_errors(exc):
                    st.error(message)
            else:
                try:
                    project = services.projects.create(meta)
                except LocalAIStudioError as exc:
                    st.error(str(exc))
                else:
                    st.session_state["selected_project_id"] = project.id
                    flash(f"Created project {project.id}.")
                    st.rerun()

    st.subheader("Projects")
    projects = services.projects.list_projects()
    if not projects:
        st.caption("No projects yet.")
        return

    for project in projects:
        counts = services.clips.status_counts(project.id)
        total = sum(counts.values())
        with st.container(border=True):
            info_column, action_column = st.columns([3, 2])
            with info_column:
                st.markdown(f"**{project.title}**")
                st.caption(
                    f"`{project.id}` | {project.width}x{project.height} @ "
                    f"{project.fps} fps source → "
                    f"{services.settings.defaults.export_fps} fps export | "
                    f"{total} clips | {counts['completed']} completed"
                )
                if project.description:
                    st.write(project.description)
            with action_column:
                buttons = st.columns(3)
                if buttons[0].button("Open", key=f"open_{project.id}"):
                    st.session_state["selected_project_id"] = project.id
                    st.rerun()
                if buttons[1].button("Export JSON", key=f"export_{project.id}"):
                    try:
                        st.session_state[f"export_text_{project.id}"] = (
                            services.exports.export_to_text(project.id)
                        )
                    except LocalAIStudioError as exc:
                        st.error(str(exc))
                if buttons[2].button("Save copy", key=f"save_{project.id}"):
                    try:
                        path = services.exports.export_to_file(project.id)
                    except LocalAIStudioError as exc:
                        st.error(str(exc))
                    else:
                        flash(f"Exported project JSON to {path}")
                        st.rerun()
                export_text = st.session_state.get(f"export_text_{project.id}")
                if export_text:
                    st.download_button(
                        "Download JSON",
                        data=export_text,
                        file_name=f"{project.id}.json",
                        mime="application/json",
                        key=f"download_{project.id}",
                    )
            with st.expander("Delete project record"):
                st.warning(
                    "This removes the project and clip records from SQLite. "
                    "Files in the project folder are kept."
                )
                confirmed = st.checkbox(
                    "I understand", key=f"delete_confirm_{project.id}"
                )
                if st.button(
                    "Delete project record",
                    key=f"delete_{project.id}",
                    disabled=not confirmed,
                ):
                    try:
                        services.projects.delete_project(project.id)
                    except LocalAIStudioError as exc:
                        st.error(str(exc))
                    else:
                        if st.session_state.get("selected_project_id") == project.id:
                            st.session_state.pop("selected_project_id", None)
                        flash(f"Deleted project record {project.id}. Files were kept.")
                        st.rerun()
