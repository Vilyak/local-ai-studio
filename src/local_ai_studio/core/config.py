from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from local_ai_studio.utils.paths import atomic_write_text

REPO_ROOT = Path(__file__).resolve().parents[3]


class AppSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = "Local AI Studio"


class PathsSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data_dir: Path = Path("data")
    logs_dir: Path = Path("logs")
    database_file: Path = Path("data/database/studio.db")
    projects_dir: Path = Path("data/projects")


class ComfyUISection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: str = "http://127.0.0.1:8188"
    workflow_api_path: Path = Path("config/workflow_api.json")
    workflow_mapping_path: Path = Path("config/workflow_mapping.json")

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        cleaned = value.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("must be an http:// or https:// URL")
        return cleaned


class DefaultsSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # Generation settings. Wan 2.2 is trained at 24 fps.
    fps: int = Field(default=24, ge=1, le=120)
    # Delivery setting. When it differs from fps, assembly interpolates real
    # frames instead of only rewriting the frame-rate metadata.
    export_fps: int = Field(default=30, ge=1, le=120)
    width: int = Field(default=832, ge=64, le=4096)
    height: int = Field(default=480, ge=64, le=4096)
    duration_seconds: float = Field(default=10.0, gt=0, allow_inf_nan=False)

    @field_validator("width", "height")
    @classmethod
    def _multiple_of_16(cls, value: int) -> int:
        if value % 16 != 0:
            raise ValueError("must be a multiple of 16")
        return value


class FFmpegSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    executable: str = "ffmpeg"
    probe_executable: str = "ffprobe"
    # Motion interpolation is slower than stream copy. Two hours is enough
    # for the short projects this app targets while still bounding a hang.
    timeout_seconds: float = Field(default=7200.0, gt=0)


class RetrySection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    max_attempts: int = Field(default=1, ge=1, le=10)


class RenderSection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    poll_interval_seconds: float = Field(default=2.0, gt=0)
    ws_timeout_seconds: float = Field(default=1.0, gt=0)
    # A 241-frame render on an 8 GB RTX 2060 SUPER can take hours. Six hours
    # avoids killing a healthy job; the worker still supports manual cancel.
    job_timeout_seconds: float = Field(default=21600.0, gt=0)
    history_grace_polls: int = Field(default=3, ge=1)


class AppSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    root_dir: Path = Field(default=REPO_ROOT, exclude=True)
    app: AppSection = Field(default_factory=AppSection)
    paths: PathsSection = Field(default_factory=PathsSection)
    comfyui: ComfyUISection = Field(default_factory=ComfyUISection)
    defaults: DefaultsSection = Field(default_factory=DefaultsSection)
    ffmpeg: FFmpegSection = Field(default_factory=FFmpegSection)
    retry: RetrySection = Field(default_factory=RetrySection)
    render: RenderSection = Field(default_factory=RenderSection)

    def resolve(self, path: Path) -> Path:
        return path if path.is_absolute() else (self.root_dir / path)

    @property
    def data_path(self) -> Path:
        return self.resolve(self.paths.data_dir)

    @property
    def logs_path(self) -> Path:
        return self.resolve(self.paths.logs_dir)

    @property
    def database_path(self) -> Path:
        return self.resolve(self.paths.database_file)

    @property
    def projects_path(self) -> Path:
        return self.resolve(self.paths.projects_dir)

    @property
    def workflow_api_path(self) -> Path:
        return self.resolve(self.comfyui.workflow_api_path)

    @property
    def workflow_mapping_path(self) -> Path:
        return self.resolve(self.comfyui.workflow_mapping_path)

    def ensure_directories(self) -> None:
        for path in (self.data_path, self.database_path.parent, self.projects_path, self.logs_path):
            path.mkdir(parents=True, exist_ok=True)


def settings_config_path() -> Path:
    environment_path = os.environ.get("LOCAL_AI_STUDIO_CONFIG")
    if environment_path:
        return Path(environment_path)
    return REPO_ROOT / "config" / "settings.yaml"


def load_settings(config_path: Path | None = None, root_dir: Path | None = None) -> AppSettings:
    path = Path(config_path) if config_path is not None else settings_config_path()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    settings = AppSettings.model_validate(raw or {})
    return settings.model_copy(update={"root_dir": Path(root_dir or REPO_ROOT).resolve()})


def save_settings(settings: AppSettings, config_path: Path | None = None) -> Path:
    path = Path(config_path) if config_path is not None else settings_config_path()
    raw: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise ValueError(f"Could not read {path}: {exc}") from exc
        if isinstance(loaded, dict):
            raw = loaded
    raw.pop("root_dir", None)
    updated = settings.model_dump(mode="json", exclude={"root_dir"})
    merged = _merge_dicts(raw, updated)
    atomic_write_text(
        path,
        yaml.safe_dump(merged, sort_keys=False, allow_unicode=True),
    )
    return path


def _merge_dicts(base: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in update.items():
        existing = result.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            result[key] = _merge_dicts(existing, value)
        else:
            result[key] = value
    return result
