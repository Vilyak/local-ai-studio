from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field


class MediaProbe(BaseModel):
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    frames: int | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    size_bytes: int = 0


class ClipVerification(BaseModel):
    clip_id: str
    status: str
    output_path: str | None = None
    ok: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    media: MediaProbe | None = None


class VerificationReport(BaseModel):
    project_id: str
    clips: list[ClipVerification] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @property
    def ready(self) -> bool:
        completed = any(
            item.status == "completed" and item.ok for item in self.clips
        )
        return completed and not self.errors and all(item.ok for item in self.clips)


class ManifestClip(BaseModel):
    id: str
    chapter: int
    scene: int
    sequence: int
    duration_seconds: float
    frames: int
    seed: int
    prompt: str
    negative_prompt: str = ""
    output_path: str
    size_bytes: int
    sha256: str
    media: MediaProbe | None = None


class AssemblyManifest(BaseModel):
    schema_version: str = "1.0"
    project_id: str
    title: str
    # Source/generation frame rate. export_fps is the delivered frame rate.
    fps: int
    export_fps: int = 30
    width: int
    height: int
    created_at: datetime
    clips: list[ManifestClip] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    final_output: str | None = None
    final_output_size_bytes: int | None = None
    final_media: MediaProbe | None = None


class AssemblyResult(BaseModel):
    manifest: AssemblyManifest
    output_path: Path
    output_size_bytes: int
    output_media: MediaProbe | None = None
    command: list[str] = Field(default_factory=list)
    used_reencode: bool = False
    used_interpolation: bool = False
