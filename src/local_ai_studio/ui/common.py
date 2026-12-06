from __future__ import annotations

import streamlit as st

from local_ai_studio.models.project import ProjectRecord
from local_ai_studio.services import Services


def render_project_picker(services: Services) -> ProjectRecord | None:
    projects = services.projects.list_projects()
    if not projects:
        st.session_state.pop("selected_project_id", None)
        st.caption("No projects yet. Import one on the Projects page.")
        return None
    project_ids = [project.id for project in projects]
    current = st.session_state.get("selected_project_id")
    index = project_ids.index(current) if current in project_ids else 0
    selected = st.selectbox("Active project", project_ids, index=index)
    st.session_state["selected_project_id"] = selected
    return services.projects.get_project(selected)


def get_selected_project(services: Services) -> ProjectRecord | None:
    project_id = st.session_state.get("selected_project_id")
    if not project_id:
        return None
    project = services.projects.get_project(project_id)
    if project is None:
        st.session_state.pop("selected_project_id", None)
    return project


def flash(message: str, kind: str = "success") -> None:
    st.session_state["_flash"] = (kind, message)


def render_flash() -> None:
    item = st.session_state.pop("_flash", None)
    if item is None:
        return
    kind, message = item
    renderer = getattr(st, kind, st.info)
    renderer(message)
