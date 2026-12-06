from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from local_ai_studio.core.errors import ProjectNotFoundError
from local_ai_studio.services.clip_service import ClipService
from local_ai_studio.services.project_service import ProjectService
from local_ai_studio.utils.paths import atomic_write_text, ensure_dir, unique_path


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


class ExportService:
    def __init__(self, projects: ProjectService, clips: ClipService):
        self.projects = projects
        self.clips = clips

    def build_export(self, project_id: str) -> dict[str, Any]:
        project = self.projects.get_project(project_id)
        if project is None:
            raise ProjectNotFoundError(f"Project {project_id!r} does not exist.")

        document: dict[str, Any] = {}
        top_level_extra = project.metadata.get("top_level", {})
        if isinstance(top_level_extra, dict):
            document.update(top_level_extra)

        project_document: dict[str, Any] = {}
        project_extra = project.metadata.get("project", {})
        if isinstance(project_extra, dict):
            project_document.update(project_extra)
        project_document.update(
            {
                "id": project.id,
                "title": project.title,
                "description": project.description,
                "language": project.language,
                "style": project.style,
                "fps": project.fps,
                "width": project.width,
                "height": project.height,
            }
        )

        clips: list[dict[str, Any]] = []
        for clip in self.clips.list_clips(project_id):
            clip_document: dict[str, Any] = dict(clip.metadata or {})
            clip_document.update(
                {
                    "id": clip.id,
                    "chapter": clip.chapter,
                    "scene": clip.scene,
                    "sequence": clip.sequence,
                    "duration_seconds": clip.duration_seconds,
                    "frames": clip.frames,
                    "prompt": clip.prompt,
                    "negative_prompt": clip.negative_prompt,
                    "seed": clip.seed,
                    "status": clip.status.value,
                    "comfyui_prompt_id": clip.comfyui_prompt_id,
                    "output_path": clip.output_path,
                    "error_message": clip.error_message,
                    "created_at": _iso(clip.created_at),
                    "started_at": _iso(clip.started_at),
                    "completed_at": _iso(clip.completed_at),
                }
            )
            clips.append(clip_document)

        document.update(
            {
                "schema_version": project.schema_version,
                "project": project_document,
                "characters": [
                    character.model_dump(mode="json", exclude_none=True)
                    for character in project.characters
                ],
                "clips": clips,
            }
        )
        return document

    def export_to_text(self, project_id: str) -> str:
        return json.dumps(self.build_export(project_id), indent=2, ensure_ascii=False) + "\n"

    def export_to_file(self, project_id: str, destination: Path | None = None) -> Path:
        project = self.projects.get_project(project_id)
        if project is None:
            raise ProjectNotFoundError(f"Project {project_id!r} does not exist.")
        if destination is None:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            exports_dir = ensure_dir(project.project_dir / "exports")
            destination = exports_dir / f"{project_id}_{timestamp}.json"
        destination = Path(destination)
        ensure_dir(destination.parent)
        destination = unique_path(destination)
        atomic_write_text(destination, self.export_to_text(project_id))
        return destination
