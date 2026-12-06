from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from local_ai_studio.models.clip import ClipSpec
from local_ai_studio.utils.validation import IDENTIFIER_PATTERN, is_valid_identifier

SUPPORTED_SCHEMA_MAJOR = 1


class ProjectMeta(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)

    id: str = Field(pattern=IDENTIFIER_PATTERN)
    title: str = Field(min_length=1)
    description: str = ""
    language: str = Field(default="en", min_length=1, max_length=32)
    style: str = ""
    fps: int = Field(default=24, ge=1, le=120)
    width: int = Field(default=832, ge=64, le=4096)
    height: int = Field(default=480, ge=64, le=4096)

    @field_validator("id", mode="before")
    @classmethod
    def _validate_identifier(cls, value: object) -> object:
        if isinstance(value, str) and not is_valid_identifier(value):
            raise ValueError(
                "must be a lowercase identifier: letters, digits, underscores or hyphens, "
                "start with a letter or digit, at most 64 characters"
            )
        return value


class Character(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)

    id: str = Field(pattern=IDENTIFIER_PATTERN)
    name: str = Field(min_length=1)
    description: str = ""

    @field_validator("id", mode="before")
    @classmethod
    def _validate_identifier(cls, value: object) -> object:
        if isinstance(value, str) and not is_valid_identifier(value):
            raise ValueError(
                "must be a lowercase identifier: letters, digits, underscores or hyphens, "
                "start with a letter or digit, at most 64 characters"
            )
        return value


class ProjectImport(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: str = "1.0"
    project: ProjectMeta
    characters: list[Character] = Field(default_factory=list)
    clips: list[ClipSpec] = Field(default_factory=list)

    @field_validator("schema_version")
    @classmethod
    def _validate_schema_version(cls, value: str) -> str:
        if not re.fullmatch(r"\d+\.\d+", value):
            raise ValueError(f"schema_version must look like '1.0', got {value!r}.")
        major = int(value.split(".", 1)[0])
        if major != SUPPORTED_SCHEMA_MAJOR:
            raise ValueError(
                f"Unsupported schema_version {value!r}; "
                f"this app supports {SUPPORTED_SCHEMA_MAJOR}.x."
            )
        return value


class ProjectRecord(BaseModel):
    id: str
    title: str
    description: str
    language: str
    style: str
    fps: int
    width: int
    height: int
    schema_version: str
    characters: list[Character]
    metadata: dict[str, Any]
    project_dir: Path
    created_at: datetime
    updated_at: datetime
