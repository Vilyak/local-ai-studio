from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import streamlit as st

from local_ai_studio.core.config import load_settings
from local_ai_studio.core.logging_config import configure_logging
from local_ai_studio.services import build_services
from local_ai_studio.ui import assembly, clips, dashboard, projects, queue, workflow
from local_ai_studio.ui import settings as settings_ui
from local_ai_studio.ui.common import render_flash, render_project_picker

st.set_page_config(page_title="Local AI Studio", layout="wide")

settings = load_settings()
settings.ensure_directories()
configure_logging(settings.logs_path)
services = build_services(settings)

with st.sidebar:
    st.title("Local AI Studio")
    active_project = render_project_picker(services)
    st.divider()
    page = st.radio(
        "Navigation",
        ["Dashboard", "Projects", "Clips", "Queue", "Assembly", "Workflow", "Settings"],
        label_visibility="collapsed",
    )
    st.divider()
    st.caption(f"Data: {settings.data_path}")
    st.caption(f"ComfyUI: {settings.comfyui.url}")

render_flash()
if page == "Dashboard":
    dashboard.render(services, active_project)
elif page == "Projects":
    projects.render(services)
elif page == "Clips":
    clips.render(services, active_project)
elif page == "Queue":
    queue.render(services, active_project)
elif page == "Assembly":
    assembly.render(services, active_project)
elif page == "Workflow":
    workflow.render(services)
else:
    settings_ui.render(services)
