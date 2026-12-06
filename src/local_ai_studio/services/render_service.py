from __future__ import annotations

import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

from local_ai_studio.core.config import AppSettings
from local_ai_studio.core.database import Database
from local_ai_studio.core.errors import (
    ComfyUIError,
    RenderError,
    RenderJobNotFoundError,
    RenderOutputError,
    RenderQueueError,
)
from local_ai_studio.models.clip import ACTIVE_CLIP_STATUSES, ClipRecord, ClipStatus
from local_ai_studio.models.project import ProjectRecord
from local_ai_studio.models.render import (
    ACTIVE_RENDER_STATUSES,
    RETRYABLE_RENDER_STATUSES,
    VIDEO_OUTPUT_EXTENSIONS,
    OutputFile,
    RenderJobRecord,
    RenderJobStatus,
)
from local_ai_studio.services.clip_service import ClipService
from local_ai_studio.services.comfyui_client import ComfyUIClient
from local_ai_studio.services.project_service import ProjectService
from local_ai_studio.services.workflow_service import WorkflowService
from local_ai_studio.utils.paths import ensure_dir, ensure_within, unique_path
from local_ai_studio.utils.time import parse_iso, utc_now_iso

_INSERT_JOB = """
    INSERT INTO render_jobs (
        project_id, clip_id, status, attempt, max_attempts, comfyui_prompt_id,
        seed, output_path, error_message, progress, progress_text, created_at,
        started_at, finished_at, updated_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_ACTIVE_RENDER_SQL = "('submitting', 'running')"
_OPEN_RENDER_SQL = "('queued', 'submitting', 'running')"


class RenderService:
    def __init__(
        self,
        database: Database,
        settings: AppSettings,
        projects: ProjectService,
        clips: ClipService,
        workflows: WorkflowService,
    ):
        self.database = database
        self.settings = settings
        self.projects = projects
        self.clips = clips
        self.workflows = workflows
        self.log = logging.getLogger(__name__)

    def client(self) -> ComfyUIClient:
        return ComfyUIClient(self.settings.comfyui.url)

    def enqueue_clip(self, project_id: str, clip_id: str) -> RenderJobRecord:
        project = self.projects.get_project(project_id)
        if project is None:
            raise RenderQueueError(f"Project {project_id!r} does not exist.")
        clip = self.clips.get_clip(project_id, clip_id)
        if clip is None:
            raise RenderQueueError(f"Clip {clip_id!r} does not exist in this project.")
        self._require_enqueueable(clip)
        template, mapping = self._load_workflow()
        self._validate_for_clip(template, mapping, project, clip)

        with self.database.transaction() as connection:
            self._require_enqueueable_row(connection, project_id, clip_id)
            now = utc_now_iso()
            job_id = self._insert_job(
                connection,
                project_id,
                clip_id,
                attempt=1,
                max_attempts=self.settings.retry.max_attempts,
                now=now,
            )
            self._set_clip_queued(connection, project_id, clip_id, now)

        job = self.get_job(job_id)
        if job is None:
            raise RenderError(f"Render job {job_id} was not found after enqueue.")
        self.log.info(
            "Queued clip %s for project %s as job %s",
            clip_id,
            project_id,
            job_id,
            extra={"project_id": project_id, "clip_id": clip_id, "job_id": job_id},
        )
        return job

    def enqueue_pending(self, project_id: str) -> list[RenderJobRecord]:
        project = self.projects.get_project(project_id)
        if project is None:
            raise RenderQueueError(f"Project {project_id!r} does not exist.")
        pending = self.clips.list_clips(project_id, statuses=[ClipStatus.PENDING])
        if not pending:
            return []
        template, mapping = self._load_workflow()
        for clip in pending:
            self._validate_for_clip(template, mapping, project, clip)

        job_ids: list[int] = []
        with self.database.transaction() as connection:
            for clip in pending:
                self._require_enqueueable_row(connection, project_id, clip.id)
                now = utc_now_iso()
                job_ids.append(
                    self._insert_job(
                        connection,
                        project_id,
                        clip.id,
                        attempt=1,
                        max_attempts=self.settings.retry.max_attempts,
                        now=now,
                    )
                )
                self._set_clip_queued(connection, project_id, clip.id, now)

        jobs = [job for job_id in job_ids if (job := self.get_job(job_id)) is not None]
        self.log.info(
            "Queued %d pending clips for project %s",
            len(jobs),
            project_id,
            extra={"project_id": project_id},
        )
        return jobs

    def retry_job(self, job_id: int) -> RenderJobRecord:
        job = self.get_job(job_id)
        if job is None:
            raise RenderJobNotFoundError(f"Render job {job_id} does not exist.")
        if job.status not in RETRYABLE_RENDER_STATUSES:
            raise RenderQueueError(
                f"Only failed, cancelled, or interrupted jobs can be retried; "
                f"job {job_id} is {job.status.value}."
            )
        return self.enqueue_clip(job.project_id, job.clip_id)

    def list_jobs(
        self,
        project_id: str | None = None,
        statuses: list[RenderJobStatus] | None = None,
        limit: int = 100,
    ) -> list[RenderJobRecord]:
        clauses: list[str] = []
        parameters: list[object] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            parameters.append(project_id)
        if statuses:
            placeholders = ", ".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            parameters.extend(status.value for status in statuses)
        sql = "SELECT * FROM render_jobs"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        parameters.append(max(int(limit), 1))
        with self.database.connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [self._row_to_record(row) for row in rows]

    def get_job(self, job_id: int) -> RenderJobRecord | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM render_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def get_active_job(self) -> RenderJobRecord | None:
        with self.database.connect() as connection:
            row = connection.execute(
                f"SELECT * FROM render_jobs WHERE status IN {_ACTIVE_RENDER_SQL} "
                "ORDER BY id ASC LIMIT 1"
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def claim_next_job(self) -> RenderJobRecord | None:
        job_id: int | None = None
        with self.database.transaction() as connection:
            active = connection.execute(
                f"SELECT id FROM render_jobs WHERE status IN {_ACTIVE_RENDER_SQL} LIMIT 1"
            ).fetchone()
            if active is not None:
                return None
            row = connection.execute(
                "SELECT * FROM render_jobs WHERE status = 'queued' ORDER BY id ASC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            job_id = int(row["id"])
            now = utc_now_iso()
            connection.execute(
                """
                UPDATE render_jobs
                SET status = ?, started_at = ?, updated_at = ?, progress = 0,
                    progress_text = ?, error_message = NULL
                WHERE id = ?
                """,
                (
                    RenderJobStatus.SUBMITTING.value,
                    now,
                    now,
                    "Submitting to ComfyUI",
                    job_id,
                ),
            )
            connection.execute(
                """
                UPDATE clips
                SET status = ?, started_at = ?, error_message = NULL, updated_at = ?
                WHERE project_id = ? AND id = ?
                """,
                (
                    ClipStatus.GENERATING.value,
                    now,
                    now,
                    row["project_id"],
                    row["clip_id"],
                ),
            )
        return self.get_job(job_id) if job_id is not None else None

    def mark_running(
        self,
        job_id: int,
        prompt_id: str,
        seed: int | None,
    ) -> RenderJobRecord:
        with self.database.transaction() as connection:
            row = self._require_job_row(connection, job_id)
            status = RenderJobStatus(row["status"])
            if status == RenderJobStatus.RUNNING:
                if row["comfyui_prompt_id"] == prompt_id:
                    return self._row_to_record(row)
                raise RenderQueueError(
                    f"Render job {job_id} is already running with a different prompt id."
                )
            if status != RenderJobStatus.SUBMITTING:
                raise RenderQueueError(
                    f"Render job {job_id} is {status.value}; it cannot start running."
                )
            now = utc_now_iso()
            connection.execute(
                """
                UPDATE render_jobs
                SET status = ?, comfyui_prompt_id = ?, seed = ?, updated_at = ?,
                    progress = 0, progress_text = ?, error_message = NULL
                WHERE id = ?
                """,
                (
                    RenderJobStatus.RUNNING.value,
                    prompt_id,
                    seed,
                    now,
                    "Generating",
                    job_id,
                ),
            )
            connection.execute(
                """
                UPDATE clips
                SET status = ?, comfyui_prompt_id = ?, updated_at = ?
                WHERE project_id = ? AND id = ?
                """,
                (
                    ClipStatus.GENERATING.value,
                    prompt_id,
                    now,
                    row["project_id"],
                    row["clip_id"],
                ),
            )
        job = self.get_job(job_id)
        if job is None:
            raise RenderJobNotFoundError(f"Render job {job_id} does not exist.")
        self.log.info(
            "Render job %s is running with ComfyUI prompt %s",
            job_id,
            prompt_id,
            extra={"job_id": job_id, "prompt_id": prompt_id},
        )
        return job

    def update_progress(self, job_id: int, progress: float, text: str) -> None:
        value = min(max(float(progress), 0.0), 1.0)
        with self.database.transaction() as connection:
            row = self._require_job_row(connection, job_id)
            if RenderJobStatus(row["status"]) not in ACTIVE_RENDER_STATUSES:
                return
            if row["progress_text"] == text and abs(float(row["progress"]) - value) < 0.005:
                return
            connection.execute(
                "UPDATE render_jobs SET progress = ?, progress_text = ?, updated_at = ? "
                "WHERE id = ?",
                (value, text, utc_now_iso(), job_id),
            )

    def complete_job(self, job_id: int, output_path: Path | str) -> RenderJobRecord:
        path = Path(output_path).resolve()
        if not path.is_file():
            raise RenderOutputError(f"Output file does not exist: {path}")
        if path.stat().st_size <= 0:
            raise RenderOutputError(f"Output file is empty: {path}")

        with self.database.transaction() as connection:
            row = self._require_job_row(connection, job_id)
            status = RenderJobStatus(row["status"])
            if status == RenderJobStatus.COMPLETED:
                if row["output_path"] and Path(row["output_path"]).resolve() == path:
                    return self._row_to_record(row)
                raise RenderOutputError(
                    f"Render job {job_id} is already completed with a different output file."
                )
            if status not in ACTIVE_RENDER_STATUSES:
                raise RenderQueueError(
                    f"Render job {job_id} is {status.value}; it cannot be completed."
                )
            clip_row = connection.execute(
                "SELECT status, output_path FROM clips WHERE project_id = ? AND id = ?",
                (row["project_id"], row["clip_id"]),
            ).fetchone()
            if clip_row is None:
                raise RenderError(
                    f"Clip {row['clip_id']!r} no longer exists; refusing to complete job."
                )
            if clip_row["output_path"]:
                existing = Path(clip_row["output_path"]).resolve()
                if existing != path:
                    raise RenderOutputError(
                        f"Clip {row['clip_id']!r} already has a different output file; "
                        "refusing to overwrite it."
                    )
            now = utc_now_iso()
            connection.execute(
                """
                UPDATE render_jobs
                SET status = ?, output_path = ?, progress = 1.0,
                    progress_text = ?, error_message = NULL, finished_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    RenderJobStatus.COMPLETED.value,
                    str(path),
                    "Completed",
                    now,
                    now,
                    job_id,
                ),
            )
            connection.execute(
                """
                UPDATE clips
                SET status = ?, output_path = ?, error_message = NULL,
                    completed_at = ?, updated_at = ?
                WHERE project_id = ? AND id = ?
                """,
                (
                    ClipStatus.COMPLETED.value,
                    str(path),
                    now,
                    now,
                    row["project_id"],
                    row["clip_id"],
                ),
            )
        job = self.get_job(job_id)
        if job is None:
            raise RenderJobNotFoundError(f"Render job {job_id} does not exist.")
        self.log.info(
            "Render job %s completed: %s",
            job_id,
            path,
            extra={
                "job_id": job_id,
                "project_id": job.project_id,
                "clip_id": job.clip_id,
                "output_path": str(path),
            },
        )
        return job

    def fail_job(
        self,
        job_id: int,
        message: str,
        *,
        auto_retry: bool = True,
        interrupted: bool = False,
    ) -> RenderJobRecord:
        if is_out_of_memory_message(message):
            # OOM is deterministic for the same clip and settings. Retrying
            # burns hours and can leave ComfyUI in a bad state, so fail fast
            # while preserving the project, clip, and queue.
            auto_retry = False
            message = add_oom_guidance(message)
        new_job_id: int | None = None
        with self.database.transaction() as connection:
            row = self._require_job_row(connection, job_id)
            status = RenderJobStatus(row["status"])
            if status not in ACTIVE_RENDER_STATUSES:
                return self._row_to_record(row)
            now = utc_now_iso()
            terminal = (
                RenderJobStatus.INTERRUPTED
                if interrupted
                else RenderJobStatus.FAILED
            )
            connection.execute(
                """
                UPDATE render_jobs
                SET status = ?, error_message = ?, progress_text = ?,
                    finished_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    terminal.value,
                    message,
                    "Interrupted" if interrupted else "Failed",
                    now,
                    now,
                    job_id,
                ),
            )
            connection.execute(
                """
                UPDATE clips
                SET status = ?, error_message = ?, updated_at = ?
                WHERE project_id = ? AND id = ?
                """,
                (
                    ClipStatus.FAILED.value,
                    message,
                    now,
                    row["project_id"],
                    row["clip_id"],
                ),
            )
            if auto_retry and int(row["attempt"]) < int(row["max_attempts"]):
                new_job_id = self._insert_job(
                    connection,
                    row["project_id"],
                    row["clip_id"],
                    attempt=int(row["attempt"]) + 1,
                    max_attempts=int(row["max_attempts"]),
                    now=now,
                )
                self._set_clip_queued(
                    connection,
                    row["project_id"],
                    row["clip_id"],
                    now,
                    clear_error=False,
                )

        self.log.warning(
            "Render job %s failed: %s",
            job_id,
            message,
            extra={"job_id": job_id},
        )
        job = (
            self.get_job(new_job_id)
            if new_job_id is not None
            else self.get_job(job_id)
        )
        if job is None:
            raise RenderJobNotFoundError(f"Render job {job_id} does not exist.")
        return job

    def release_job(self, job_id: int, message: str) -> RenderJobRecord:
        with self.database.transaction() as connection:
            row = self._require_job_row(connection, job_id)
            if RenderJobStatus(row["status"]) != RenderJobStatus.SUBMITTING:
                return self._row_to_record(row)
            now = utc_now_iso()
            connection.execute(
                """
                UPDATE render_jobs
                SET status = ?, started_at = NULL, error_message = ?,
                    progress = 0, progress_text = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    RenderJobStatus.QUEUED.value,
                    message,
                    "Waiting for ComfyUI",
                    now,
                    job_id,
                ),
            )
            connection.execute(
                """
                UPDATE clips
                SET status = ?, started_at = NULL, error_message = ?, updated_at = ?
                WHERE project_id = ? AND id = ?
                """,
                (
                    ClipStatus.QUEUED.value,
                    message,
                    now,
                    row["project_id"],
                    row["clip_id"],
                ),
            )
        job = self.get_job(job_id)
        if job is None:
            raise RenderJobNotFoundError(f"Render job {job_id} does not exist.")
        return job

    def cancel_job(
        self,
        job_id: int,
        client: ComfyUIClient | None = None,
    ) -> RenderJobRecord:
        job = self.get_job(job_id)
        if job is None:
            raise RenderJobNotFoundError(f"Render job {job_id} does not exist.")
        if job.status == RenderJobStatus.QUEUED:
            with self.database.transaction() as connection:
                row = self._require_job_row(connection, job_id)
                if RenderJobStatus(row["status"]) != RenderJobStatus.QUEUED:
                    return self._row_to_record(row)
                now = utc_now_iso()
                connection.execute(
                    """
                    UPDATE render_jobs
                    SET status = ?, error_message = ?, progress_text = ?,
                        finished_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        RenderJobStatus.CANCELLED.value,
                        "Cancelled by user.",
                        "Cancelled",
                        now,
                        now,
                        job_id,
                    ),
                )
                connection.execute(
                    """
                    UPDATE clips
                    SET status = ?, error_message = NULL, updated_at = ?
                    WHERE project_id = ? AND id = ?
                    """,
                    (
                        ClipStatus.PENDING.value,
                        now,
                        row["project_id"],
                        row["clip_id"],
                    ),
                )
            cancelled = self.get_job(job_id)
            if cancelled is None:
                raise RenderJobNotFoundError(f"Render job {job_id} does not exist.")
            return cancelled

        if job.status in ACTIVE_RENDER_STATUSES:
            if client is None:
                raise RenderQueueError(
                    "A ComfyUI client is required to interrupt an active render job."
                )
            client.interrupt()
            with self.database.transaction() as connection:
                row = self._require_job_row(connection, job_id)
                if RenderJobStatus(row["status"]) not in ACTIVE_RENDER_STATUSES:
                    return self._row_to_record(row)
                now = utc_now_iso()
                connection.execute(
                    """
                    UPDATE render_jobs
                    SET status = ?, error_message = ?, progress_text = ?,
                        finished_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        RenderJobStatus.CANCELLED.value,
                        "Cancelled by user.",
                        "Cancelled",
                        now,
                        now,
                        job_id,
                    ),
                )
                connection.execute(
                    """
                    UPDATE clips
                    SET status = ?, error_message = ?, updated_at = ?
                    WHERE project_id = ? AND id = ?
                    """,
                    (
                        ClipStatus.CANCELLED.value,
                        "Cancelled by user.",
                        now,
                        row["project_id"],
                        row["clip_id"],
                    ),
                )
            cancelled = self.get_job(job_id)
            if cancelled is None:
                raise RenderJobNotFoundError(f"Render job {job_id} does not exist.")
            return cancelled

        return job

    def recover_active_jobs(self, client: ComfyUIClient) -> list[RenderJobRecord]:
        jobs = self.list_jobs(
            statuses=[RenderJobStatus.SUBMITTING, RenderJobStatus.RUNNING],
            limit=1000,
        )
        for job in jobs:
            if not job.comfyui_prompt_id:
                self.fail_job(
                    job.id,
                    "The app restarted before ComfyUI returned a prompt id; "
                    "this job must be retried manually.",
                    auto_retry=False,
                    interrupted=True,
                )
                continue
            entry = client.get_history(job.comfyui_prompt_id)
            failure = history_failure_message(entry)
            if failure:
                self.fail_job(job.id, failure, auto_retry=True)
                continue
            if history_is_complete(entry):
                try:
                    self.finalize_from_history(job, entry, client)
                except (RenderError, ComfyUIError) as exc:
                    self.fail_job(job.id, str(exc), auto_retry=False)
                continue
            queue = client.get_queue()
            if prompt_in_queue(queue, job.comfyui_prompt_id):
                if job.status == RenderJobStatus.SUBMITTING:
                    self.mark_running(job.id, job.comfyui_prompt_id, job.seed)
                continue
            self.fail_job(
                job.id,
                f"ComfyUI no longer knows prompt {job.comfyui_prompt_id!r}.",
                auto_retry=True,
                interrupted=True,
            )
        return self.list_jobs(statuses=[RenderJobStatus.RUNNING], limit=1000)

    def finalize_from_history(
        self,
        job: RenderJobRecord,
        entry: dict[str, Any],
        client: ComfyUIClient,
    ) -> Path:
        outputs = extract_output_files(entry)
        video = select_video_output(outputs)
        if video is None:
            raise RenderOutputError(
                f"ComfyUI finished prompt {job.comfyui_prompt_id!r} but no video "
                "output was found in the history."
            )
        destination = self.output_destination(
            job.project_id, job.clip_id, video.filename
        )
        client.download_output(
            video.filename, video.subfolder, video.type, destination
        )
        self.complete_job(job.id, destination)
        return destination

    def output_destination(
        self, project_id: str, clip_id: str, filename: str
    ) -> Path:
        project = self.projects.get_project(project_id)
        if project is None:
            raise RenderError(f"Project {project_id!r} does not exist.")
        suffix = Path(filename).suffix.lower()
        if suffix not in VIDEO_OUTPUT_EXTENSIONS:
            raise RenderOutputError(
                f"Unsupported output file type {suffix or '(none)'} for {filename!r}."
            )
        clips_dir = ensure_dir(
            ensure_within(project.project_dir, project.project_dir / "clips")
        )
        candidate = ensure_within(clips_dir, clips_dir / f"{clip_id}{suffix}")
        return unique_path(candidate)

    def _load_workflow(self):
        mapping = self.workflows.load_mapping()
        if mapping is None:
            raise RenderQueueError(
                "Workflow mapping is not configured. Set it up on the Workflow page first."
            )
        template = self.workflows.load_workflow()
        return template, mapping

    def _validate_for_clip(
        self,
        template: dict[str, Any],
        mapping,
        project: ProjectRecord,
        clip: ClipRecord,
    ) -> None:
        result = self.workflows.validate(
            template,
            mapping,
            width=project.width,
            height=project.height,
            frames=clip.frames,
        )
        if not result.is_valid:
            details = "\n".join(issue.message for issue in result.errors)
            raise RenderQueueError(
                f"Clip {clip.id!r} cannot be queued:\n{details}"
            )

    @staticmethod
    def _require_enqueueable(clip: ClipRecord) -> None:
        if clip.output_path or clip.status == ClipStatus.COMPLETED:
            raise RenderQueueError(
                f"Clip {clip.id!r} is already completed; completed clips are not "
                "re-rendered."
            )
        if clip.status in ACTIVE_CLIP_STATUSES:
            raise RenderQueueError(
                f"Clip {clip.id!r} is {clip.status.value}; it is already active."
            )
        if clip.status == ClipStatus.SKIPPED:
            raise RenderQueueError(
                f"Clip {clip.id!r} is skipped. Restore it to pending before queueing."
            )
        if clip.status not in {
            ClipStatus.PENDING,
            ClipStatus.FAILED,
            ClipStatus.CANCELLED,
        }:
            raise RenderQueueError(
                f"Clip {clip.id!r} is {clip.status.value}; it cannot be queued."
            )

    def _require_enqueueable_row(
        self, connection: sqlite3.Connection, project_id: str, clip_id: str
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM clips WHERE project_id = ? AND id = ?",
            (project_id, clip_id),
        ).fetchone()
        if row is None:
            raise RenderQueueError(f"Clip {clip_id!r} does not exist in this project.")
        status = ClipStatus(row["status"])
        if row["output_path"] or status == ClipStatus.COMPLETED:
            raise RenderQueueError(
                f"Clip {clip_id!r} is already completed; completed clips are not "
                "re-rendered."
            )
        if status in ACTIVE_CLIP_STATUSES:
            raise RenderQueueError(
                f"Clip {clip_id!r} is {status.value}; it is already active."
            )
        if status == ClipStatus.SKIPPED:
            raise RenderQueueError(
                f"Clip {clip_id!r} is skipped. Restore it to pending before queueing."
            )
        if status not in {ClipStatus.PENDING, ClipStatus.FAILED, ClipStatus.CANCELLED}:
            raise RenderQueueError(
                f"Clip {clip_id!r} is {status.value}; it cannot be queued."
            )
        open_row = connection.execute(
            f"SELECT id FROM render_jobs WHERE project_id = ? AND clip_id = ? "
            f"AND status IN {_OPEN_RENDER_SQL}",
            (project_id, clip_id),
        ).fetchone()
        if open_row is not None:
            raise RenderQueueError(
                f"Clip {clip_id!r} already has render job {open_row['id']} in the queue."
            )
        return row

    def _insert_job(
        self,
        connection: sqlite3.Connection,
        project_id: str,
        clip_id: str,
        *,
        attempt: int,
        max_attempts: int,
        now: str,
    ) -> int:
        cursor = connection.execute(
            _INSERT_JOB,
            (
                project_id,
                clip_id,
                RenderJobStatus.QUEUED.value,
                attempt,
                max_attempts,
                None,
                None,
                None,
                None,
                0.0,
                "Waiting for worker",
                now,
                None,
                None,
                now,
            ),
        )
        if cursor.lastrowid is None:
            raise RenderError("SQLite did not return a render job id.")
        return int(cursor.lastrowid)

    @staticmethod
    def _set_clip_queued(
        connection: sqlite3.Connection,
        project_id: str,
        clip_id: str,
        now: str,
        *,
        clear_error: bool = True,
    ) -> None:
        connection.execute(
            """
            UPDATE clips
            SET status = ?, comfyui_prompt_id = NULL,
                error_message = CASE WHEN ? THEN NULL ELSE error_message END,
                started_at = NULL, updated_at = ?
            WHERE project_id = ? AND id = ?
            """,
            (
                ClipStatus.QUEUED.value,
                1 if clear_error else 0,
                now,
                project_id,
                clip_id,
            ),
        )

    @staticmethod
    def _require_job_row(
        connection: sqlite3.Connection, job_id: int
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM render_jobs WHERE id = ?", (job_id,)
        ).fetchone()
        if row is None:
            raise RenderJobNotFoundError(f"Render job {job_id} does not exist.")
        return row

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> RenderJobRecord:
        created_at = parse_iso(row["created_at"])
        updated_at = parse_iso(row["updated_at"])
        if created_at is None or updated_at is None:
            raise ValueError(
                f"Render job {row['id']!r} has invalid timestamps in the database."
            )
        return RenderJobRecord(
            id=int(row["id"]),
            project_id=row["project_id"],
            clip_id=row["clip_id"],
            status=RenderJobStatus(row["status"]),
            attempt=int(row["attempt"]),
            max_attempts=int(row["max_attempts"]),
            comfyui_prompt_id=row["comfyui_prompt_id"],
            seed=row["seed"],
            output_path=row["output_path"],
            error_message=row["error_message"],
            progress=float(row["progress"] or 0.0),
            progress_text=row["progress_text"],
            created_at=created_at,
            started_at=parse_iso(row["started_at"]),
            finished_at=parse_iso(row["finished_at"]),
            updated_at=updated_at,
        )


OOM_MARKERS = (
    "out of memory",
    "outofmemory",
    "cuda error: out of memory",
    "allocation on device",
    "not enough memory",
    "insufficient memory",
    "failed to allocate",
    "torch.outofmemoryerror",
)
_OOM_WORD = re.compile(r"\boom\b", re.IGNORECASE)


def is_out_of_memory_message(message: str) -> bool:
    """Detect ComfyUI/CUDA/PyTorch out-of-memory failures."""
    text = (message or "").casefold()
    if any(marker in text for marker in OOM_MARKERS):
        return True
    return _OOM_WORD.search(text) is not None


def add_oom_guidance(message: str) -> str:
    if not is_out_of_memory_message(message):
        return message
    return (
        f"{message}\n\n"
        "GPU out of memory. The project, clip, and queue were preserved. "
        "Lower the resolution (for example 832x480) or use a shorter native "
        "5-second clip, then retry manually. OOM failures are never retried "
        "automatically."
    )


def history_failure_message(entry: dict[str, Any]) -> str | None:
    status = entry.get("status")
    if not isinstance(status, dict) or status.get("status_str") != "error":
        return None
    messages = status.get("messages")
    if isinstance(messages, list):
        for item in messages:
            if (
                isinstance(item, (list, tuple))
                and len(item) == 2
                and item[0] == "execution_error"
            ):
                data = item[1] if isinstance(item[1], dict) else {}
                return format_execution_error(data)
    return "ComfyUI reported an execution error."


def history_is_complete(entry: dict[str, Any]) -> bool:
    status = entry.get("status")
    if isinstance(status, dict) and status.get("completed") is True:
        return True
    outputs = entry.get("outputs")
    return isinstance(outputs, dict) and bool(outputs)


def extract_output_files(entry: dict[str, Any]) -> list[OutputFile]:
    outputs = entry.get("outputs")
    if not isinstance(outputs, dict):
        return []
    files: list[OutputFile] = []
    for node_id in sorted(outputs, key=_node_sort_key):
        node_outputs = outputs[node_id]
        if not isinstance(node_outputs, dict):
            continue
        for key in ("videos", "gifs", "images", "video", "files", "output"):
            items = node_outputs.get(key)
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                filename = item.get("filename")
                if not isinstance(filename, str) or not filename.strip():
                    continue
                file_type = item.get("type") or "output"
                if file_type != "output":
                    continue
                subfolder = item.get("subfolder") or ""
                files.append(
                    OutputFile(
                        filename=filename,
                        subfolder=str(subfolder),
                        type=str(file_type),
                    )
                )
    return files


def select_video_output(files: list[OutputFile]) -> OutputFile | None:
    preference = {
        ".mp4": 0,
        ".webm": 1,
        ".mov": 2,
        ".mkv": 3,
        ".gif": 4,
        ".webp": 5,
    }
    videos = [
        file
        for file in files
        if Path(file.filename).suffix.lower() in VIDEO_OUTPUT_EXTENSIONS
    ]
    if not videos:
        return None
    return min(
        videos, key=lambda file: preference[Path(file.filename).suffix.lower()]
    )


def prompt_in_queue(queue: dict[str, Any], prompt_id: str) -> bool:
    for key in ("queue_running", "queue_pending"):
        items = queue.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if (
                isinstance(item, (list, tuple))
                and len(item) >= 2
                and item[1] == prompt_id
            ):
                return True
    return False


def format_execution_error(data: dict[str, Any]) -> str:
    node_id = data.get("node_id") or data.get("node")
    node_type = data.get("node_type")
    message = (
        data.get("exception_message")
        or data.get("exception_type")
        or "Unknown ComfyUI execution error."
    )
    prefix = "ComfyUI execution error"
    if node_id:
        prefix += f" in node {node_id}"
    if node_type:
        prefix += f" ({node_type})"
    return f"{prefix}: {message}".strip()


def _node_sort_key(node_id: str) -> tuple[int, Any]:
    return (0, int(node_id)) if str(node_id).isdigit() else (1, str(node_id))
