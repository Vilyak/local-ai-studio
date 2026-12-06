from __future__ import annotations

import threading

import streamlit as st

from local_ai_studio.core.errors import LocalAIStudioError
from local_ai_studio.models.clip import ClipStatus
from local_ai_studio.models.project import ProjectRecord
from local_ai_studio.models.render import (
    RETRYABLE_RENDER_STATUSES,
    RenderJobRecord,
    RenderJobStatus,
)
from local_ai_studio.services import Services
from local_ai_studio.services.render_worker import RenderWorker
from local_ai_studio.ui.common import flash

_WORKERS: dict[str, RenderWorker] = {}
_WORKERS_LOCK = threading.Lock()


def get_worker(services: Services) -> RenderWorker:
    key = str(services.settings.database_path.resolve())
    with _WORKERS_LOCK:
        worker = _WORKERS.get(key)
        if worker is None:
            worker = RenderWorker(services.renders)
            _WORKERS[key] = worker
    return worker


def render(services: Services, project: ProjectRecord | None) -> None:
    st.title("Render Queue")
    worker = get_worker(services)
    _render_worker_controls(worker)

    active = services.renders.get_active_job()
    if active is not None:
        _render_active(services, active)

    _render_enqueue(services, project)
    queued = services.renders.list_jobs(
        statuses=[RenderJobStatus.QUEUED], limit=200
    )
    _render_queued(services, queued)
    recent = services.renders.list_jobs(limit=50)
    _render_recent(services, recent)


def _render_worker_controls(worker: RenderWorker) -> None:
    st.subheader("Worker")
    columns = st.columns([1, 1, 1, 2])
    if columns[0].button(
        "Start worker", disabled=worker.is_running, key="queue_start_worker"
    ):
        worker.start()
        st.rerun()
    if columns[1].button(
        "Stop worker", disabled=not worker.is_running, key="queue_stop_worker"
    ):
        worker.stop()
        st.rerun()
    if columns[2].button("Refresh", key="queue_refresh"):
        st.rerun()
    columns[3].caption(
        f"Worker: {'running' if worker.is_running else 'stopped'}"
    )
    if worker.last_error:
        st.warning(worker.last_error)
    st.caption(
        "Only one ComfyUI generation runs at a time. Jobs are stored in SQLite and "
        "survive app restarts."
    )


def _render_active(services: Services, job: RenderJobRecord) -> None:
    st.subheader("Active job")
    with st.container(border=True):
        st.markdown(
            f"**{job.clip_id}** in `{job.project_id}` "
            f"(job {job.id}, attempt {job.attempt}/{job.max_attempts})"
        )
        st.caption(
            f"Status: {job.status.value} | Prompt ID: {job.comfyui_prompt_id or '-'} "
            f"| Started: {_format_time(job.started_at)}"
        )
        st.progress(
            min(max(job.progress, 0.0), 1.0),
            text=job.progress_text or job.status.value,
        )
        if job.error_message:
            st.warning(job.error_message)
        if st.button("Interrupt active job", key=f"queue_interrupt_{job.id}"):
            try:
                services.renders.cancel_job(
                    job.id, services.renders.client()
                )
            except LocalAIStudioError as exc:
                st.error(str(exc))
            else:
                flash(f"Interrupted render job {job.id}.")
                st.rerun()


def _render_enqueue(
    services: Services, project: ProjectRecord | None
) -> None:
    st.subheader("Queue clips")
    if project is None:
        st.info("Select a project in the sidebar to queue its clips.")
        return
    pending = services.clips.list_clips(
        project.id, statuses=[ClipStatus.PENDING]
    )
    failed = services.clips.list_clips(
        project.id, statuses=[ClipStatus.FAILED, ClipStatus.CANCELLED]
    )
    st.caption(
        f"Project `{project.id}`: {len(pending)} pending, {len(failed)} failed/cancelled."
    )
    if st.button(
        f"Queue {len(pending)} pending clip(s)",
        type="primary",
        disabled=not pending,
        key="queue_enqueue_pending",
    ):
        try:
            jobs = services.renders.enqueue_pending(project.id)
        except LocalAIStudioError as exc:
            st.error(str(exc))
        else:
            flash(f"Queued {len(jobs)} clip(s) for rendering.")
            st.rerun()
    st.caption(
        "Failed jobs can be retried from the recent jobs list. Completed clips are "
        "never re-rendered or overwritten."
    )


def _render_queued(services: Services, jobs: list[RenderJobRecord]) -> None:
    st.subheader(f"Queued jobs ({len(jobs)})")
    if not jobs:
        st.caption("No queued jobs.")
        return
    rows = [
        {
            "Job": job.id,
            "Project": job.project_id,
            "Clip": job.clip_id,
            "Attempt": f"{job.attempt}/{job.max_attempts}",
            "Created": _format_time(job.created_at),
            "Note": _preview(job.error_message or "", 80),
        }
        for job in jobs
    ]
    st.dataframe(rows, hide_index=True, use_container_width=True)
    labels = {
        f"#{job.id} {job.project_id}/{job.clip_id}": job.id for job in jobs
    }
    selected = st.selectbox(
        "Cancel queued job", list(labels), key="queue_cancel_select"
    )
    if st.button("Cancel selected job", key="queue_cancel_button"):
        try:
            services.renders.cancel_job(labels[selected])
        except LocalAIStudioError as exc:
            st.error(str(exc))
        else:
            flash(f"Cancelled render job {labels[selected]}.")
            st.rerun()


def _render_recent(services: Services, jobs: list[RenderJobRecord]) -> None:
    st.subheader("Recent jobs")
    if not jobs:
        st.caption("No render jobs yet.")
        return
    rows = [
        {
            "Job": job.id,
            "Project": job.project_id,
            "Clip": job.clip_id,
            "Status": job.status.value,
            "Attempt": f"{job.attempt}/{job.max_attempts}",
            "Progress": f"{job.progress * 100:.0f}%",
            "Updated": _format_time(job.updated_at),
            "Output": job.output_path or "",
            "Error": _preview(job.error_message or "", 100),
        }
        for job in jobs
    ]
    st.dataframe(rows, hide_index=True, use_container_width=True)

    retryable = [job for job in jobs if job.status in RETRYABLE_RENDER_STATUSES]
    if not retryable:
        return
    labels = {
        f"#{job.id} {job.project_id}/{job.clip_id} ({job.status.value})": job.id
        for job in retryable
    }
    selected = st.selectbox(
        "Retry failed job", list(labels), key="queue_retry_select"
    )
    if st.button("Retry selected job", key="queue_retry_button"):
        try:
            services.renders.retry_job(labels[selected])
        except LocalAIStudioError as exc:
            st.error(str(exc))
        else:
            flash(f"Queued a retry for render job {labels[selected]}.")
            st.rerun()


def _format_time(value) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else ""


def _preview(text: str, limit: int) -> str:
    single_line = " ".join(text.split())
    if len(single_line) <= limit:
        return single_line
    return single_line[: limit - 3] + "..."
