from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from local_ai_studio.utils.validation import IDENTIFIER_PATTERN, is_valid_identifier


class ClipStatus(StrEnum):
    PENDING = "pending"
    QUEUED = "queued"
    GENERATING = "generating"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


ACTIVE_CLIP_STATUSES = frozenset({ClipStatus.QUEUED, ClipStatus.GENERATING})


class ClipDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(pattern=IDENTIFIER_PATTERN)
    chapter: int = Field(ge=1)
    scene: int = Field(ge=1)
    sequence: int = Field(ge=1)
    duration_seconds: float = Field(gt=0, allow_inf_nan=False)
    prompt: str = Field(min_length=1)
    negative_prompt: str = ""
    seed: int = Field(default=-1, ge=-1)

    @field_validator("id", mode="before")
    @classmethod
    def _validate_identifier(cls, value: object) -> object:
        if isinstance(value, str) and not is_valid_identifier(value):
            raise ValueError(
                "must be a lowercase identifier: letters, digits, underscores or hyphens, "
                "start with a letter or digit, at most 64 characters"
            )
        return value


class ClipSpec(ClipDraft):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)

    status: ClipStatus = ClipStatus.PENDING


class ClipUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    prompt: str | None = Field(default=None, min_length=1)
    negative_prompt: str | None = None
    seed: int | None = Field(default=None, ge=-1)
    duration_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class ClipRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    project_id: str
    id: str
    chapter: int
    scene: int
    sequence: int
    duration_seconds: float
    frames: int
    prompt: str
    negative_prompt: str
    seed: int
    status: ClipStatus
    comfyui_prompt_id: str | None = None
    output_path: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)
