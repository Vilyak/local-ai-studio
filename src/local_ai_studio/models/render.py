from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

VIDEO_OUTPUT_EXTENSIONS = frozenset({".mp4", ".webm", ".mov", ".mkv", ".gif", ".webp"})


class RenderJobStatus(StrEnum):
    QUEUED = "queued"
    SUBMITTING = "submitting"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


ACTIVE_RENDER_STATUSES = frozenset(
    {RenderJobStatus.SUBMITTING, RenderJobStatus.RUNNING}
)
OPEN_RENDER_STATUSES = frozenset(
    {
        RenderJobStatus.QUEUED,
        RenderJobStatus.SUBMITTING,
        RenderJobStatus.RUNNING,
    }
)
RETRYABLE_RENDER_STATUSES = frozenset(
    {
        RenderJobStatus.FAILED,
        RenderJobStatus.CANCELLED,
        RenderJobStatus.INTERRUPTED,
    }
)


class RenderJobRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: str
    clip_id: str
    status: RenderJobStatus
    attempt: int
    max_attempts: int
    comfyui_prompt_id: str | None = None
    seed: int | None = None
    output_path: str | None = None
    error_message: str | None = None
    progress: float = 0.0
    progress_text: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    updated_at: datetime


class OutputFile(BaseModel):
    filename: str
    subfolder: str = ""
    type: str = "output"
