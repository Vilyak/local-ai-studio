from __future__ import annotations

import contextlib
import logging
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from local_ai_studio.core.errors import (
    ComfyUIError,
    ComfyUIUnavailableError,
    LocalAIStudioError,
    RenderError,
)
from local_ai_studio.models.render import RenderJobRecord, RenderJobStatus
from local_ai_studio.services.comfyui_client import ComfyUIClient
from local_ai_studio.services.comfyui_ws import ComfyUIEventStream
from local_ai_studio.services.render_service import (
    RenderService,
    format_execution_error,
    history_failure_message,
    history_is_complete,
    prompt_in_queue,
)


class RenderWorker:
    def __init__(
        self,
        renders: RenderService,
        *,
        client_factory: Callable[[], ComfyUIClient] | None = None,
        event_stream_factory: Callable[[], ComfyUIEventStream] | None = None,
        poll_interval: float | None = None,
        job_timeout: float | None = None,
        grace_polls: int | None = None,
    ):
        self.renders = renders
        self.settings = renders.settings
        self._client_factory = client_factory or renders.client
        self._event_stream_factory = event_stream_factory or self._default_stream
        self.poll_interval = (
            self.settings.render.poll_interval_seconds
            if poll_interval is None
            else poll_interval
        )
        self.job_timeout = (
            self.settings.render.job_timeout_seconds
            if job_timeout is None
            else job_timeout
        )
        self.grace_polls = (
            self.settings.render.history_grace_polls
            if grace_polls is None
            else grace_polls
        )
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._recovery_done = False
        self._last_error: str | None = None
        self._client_id = uuid.uuid4().hex
        self.log = logging.getLogger(__name__)

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def start(self) -> bool:
        with self._lock:
            if self.is_running:
                return False
            self._stop.clear()
            self._recovery_done = False
            self._last_error = None
            self._thread = threading.Thread(
                target=self._run, name="render-worker", daemon=True
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> bool:
        with self._lock:
            thread = self._thread
            self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        return not self.is_running

    def tick(self) -> bool:
        client = self._client_factory()
        if not self._recovery_done:
            self.renders.recover_active_jobs(client)
            self._recovery_done = True
        active = self.renders.get_active_job()
        if active is None:
            active = self.renders.claim_next_job()
        if active is None:
            return False
        if active.status == RenderJobStatus.SUBMITTING:
            self._submit(active, client)
            return True
        if active.status == RenderJobStatus.RUNNING:
            self._monitor(active, client)
            return True
        return False

    def _run(self) -> None:
        self.log.info("Render worker started")
        try:
            while not self._stop.is_set():
                try:
                    self.tick()
                    self._last_error = None
                except ComfyUIUnavailableError as exc:
                    self._last_error = str(exc)
                    self._recovery_done = False
                    self.log.warning("ComfyUI unavailable: %s", exc)
                except Exception as exc:
                    self._last_error = str(exc)
                    self.log.exception("Render worker iteration failed")
                self._stop.wait(self.poll_interval)
        finally:
            self.log.info("Render worker stopped")

    def _submit(self, job: RenderJobRecord, client: ComfyUIClient) -> None:
        current = self.renders.get_job(job.id)
        if current is None or current.status != RenderJobStatus.SUBMITTING:
            return
        try:
            project = self.renders.projects.get_project(job.project_id)
            clip = self.renders.clips.get_clip(job.project_id, job.clip_id)
            if project is None or clip is None:
                raise RenderError(
                    f"Project {job.project_id!r} or clip {job.clip_id!r} no longer exists."
                )
            template = self.renders.workflows.load_workflow()
            mapping = self.renders.workflows.load_mapping()
            if mapping is None:
                raise RenderError(
                    "Workflow mapping is not configured. Set it up on the Workflow page."
                )
            prepared = self.renders.workflows.prepare_for_clip(
                template, mapping, project, clip
            )
            prompt_id = client.submit_prompt(
                prepared.workflow, client_id=self._client_id
            )
        except ComfyUIUnavailableError as exc:
            with contextlib.suppress(RenderError):
                self.renders.release_job(job.id, str(exc))
            raise
        except (LocalAIStudioError, ValueError) as exc:
            self.renders.fail_job(job.id, str(exc), auto_retry=False)
            return

        try:
            self.renders.mark_running(
                job.id, prompt_id, prepared.effective_seed
            )
        except RenderError as exc:
            self.log.warning(
                "Could not mark render job %s as running: %s", job.id, exc
            )
            with contextlib.suppress(ComfyUIError):
                client.interrupt()

    def _monitor(self, job: RenderJobRecord, client: ComfyUIClient) -> None:
        prompt_id = job.comfyui_prompt_id
        if not prompt_id:
            self.renders.fail_job(
                job.id,
                "Render job has no ComfyUI prompt id.",
                auto_retry=False,
            )
            return

        stream = None
        try:
            try:
                stream = self._event_stream_factory()
                stream.connect()
            except ComfyUIUnavailableError:
                stream = None
            deadline = time.monotonic() + self.job_timeout
            last_poll = -1.0
            missing = 0
            while not self._stop.is_set():
                current = self.renders.get_job(job.id)
                if current is None or current.status != RenderJobStatus.RUNNING:
                    return
                now = time.monotonic()
                if now >= deadline:
                    client.interrupt()
                    self.renders.fail_job(
                        job.id,
                        f"Render job {job.id} timed out after "
                        f"{self.job_timeout:g}s and was interrupted.",
                        auto_retry=False,
                    )
                    return
                if now - last_poll >= self.poll_interval:
                    outcome = self._poll_history(job, client)
                    if outcome == "done":
                        return
                    if outcome == "missing":
                        missing += 1
                    else:
                        missing = 0
                    last_poll = now
                    if missing >= self.grace_polls:
                        self.renders.fail_job(
                            job.id,
                            f"ComfyUI no longer knows prompt {prompt_id!r}.",
                            auto_retry=True,
                            interrupted=True,
                        )
                        return
                event = None
                if stream is not None:
                    try:
                        event = stream.recv()
                    except ComfyUIUnavailableError:
                        stream.close()
                        stream = None
                if event is not None:
                    action = self._handle_event(job, event)
                    if action == "done":
                        return
                    if action == "poll":
                        last_poll = -1.0
                elif stream is None:
                    self._stop.wait(min(1.0, max(self.poll_interval, 0.05)))
        finally:
            if stream is not None:
                stream.close()

    def _poll_history(
        self, job: RenderJobRecord, client: ComfyUIClient
    ) -> str:
        prompt_id = job.comfyui_prompt_id
        if not prompt_id:
            return "missing"
        entry = client.get_history(prompt_id)
        failure = history_failure_message(entry)
        if failure:
            self.renders.fail_job(job.id, failure, auto_retry=True)
            return "done"
        if history_is_complete(entry):
            try:
                self.renders.finalize_from_history(job, entry, client)
            except RenderError as exc:
                self.renders.fail_job(job.id, str(exc), auto_retry=False)
            except ComfyUIError as exc:
                self.renders.fail_job(job.id, str(exc), auto_retry=False)
            return "done"
        queue = client.get_queue()
        if prompt_in_queue(queue, prompt_id):
            return "running"
        return "missing"

    def _handle_event(
        self, job: RenderJobRecord, event: dict[str, Any]
    ) -> str:
        event_type = event.get("type")
        data = event.get("data")
        if not isinstance(data, dict):
            data = {}
        event_prompt = data.get("prompt_id")
        if (
            event_prompt
            and job.comfyui_prompt_id
            and event_prompt != job.comfyui_prompt_id
        ):
            return "ignore"
        if event_type == "progress":
            value = data.get("value")
            maximum = data.get("max")
            if (
                isinstance(value, (int, float))
                and isinstance(maximum, (int, float))
                and maximum > 0
            ):
                percent = min(max(float(value) / float(maximum), 0.0), 1.0)
                node = data.get("node")
                text = f"Node {node}: {value}/{maximum}" if node else "Generating"
                self.renders.update_progress(job.id, percent, text)
            return "ignore"
        if event_type == "executing" and data.get("node") is None:
            return "poll"
        if event_type == "execution_error":
            self.renders.fail_job(
                job.id, format_execution_error(data), auto_retry=True
            )
            return "done"
        if event_type == "execution_interrupted":
            current = self.renders.get_job(job.id)
            if current is not None and current.status == RenderJobStatus.CANCELLED:
                return "done"
            self.renders.fail_job(
                job.id,
                "ComfyUI execution was interrupted.",
                auto_retry=True,
                interrupted=True,
            )
            return "done"
        return "ignore"

    def _default_stream(self) -> ComfyUIEventStream:
        return ComfyUIEventStream(
            self.settings.comfyui.url,
            self._client_id,
            timeout=self.settings.render.ws_timeout_seconds,
        )
