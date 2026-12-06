from __future__ import annotations

import streamlit as st

from local_ai_studio.models.project import ProjectRecord
from local_ai_studio.services import Services


def render(services: Services, project: ProjectRecord | None) -> None:
    st.title("Dashboard")
    if project is None:
        st.info("No project selected. Open or import a project on the Projects page.")
        return

    counts = services.clips.status_counts(project.id)
    total = sum(counts.values())
    completed = counts["completed"]
    failed = counts["failed"]
    pending = counts["pending"]
    skipped = counts["skipped"]
    active = counts["queued"] + counts["generating"]
    remaining = max(total - completed - skipped, 0)

    columns = st.columns(4)
    columns[0].metric("Total clips", total)
    columns[1].metric("Completed", completed)
    columns[2].metric("Failed", failed)
    columns[3].metric("Pending", pending)

    if total:
        st.progress(completed / total, text=f"{completed} of {total} clips completed")
    else:
        st.progress(0.0, text="No clips in this project")
    st.caption(f"Remaining clips (not completed or skipped): {remaining}")
    if active:
        st.info(f"{active} clip(s) are queued or generating.")

    st.subheader(project.title)
    details = st.columns(4)
    details[0].write(f"**ID**\n\n`{project.id}`")
    details[1].write(f"**Resolution**\n\n{project.width}x{project.height} @ {project.fps} fps")
    details[2].write(f"**Language**\n\n{project.language}")
    details[3].write(f"**Clips**\n\n{total}")
    if project.description:
        st.write(project.description)
    if project.style:
        st.caption(f"Style: {project.style}")
    st.caption(f"Project folder: {project.project_dir}")
    st.divider()
    st.info(
        "Rendering is available on the Render Queue page. Start the worker there to "
        "process queued clips one at a time."
    )
