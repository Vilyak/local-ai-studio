from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

from pydantic import ValidationError

from local_ai_studio.core.config import AppSettings
from local_ai_studio.core.database import Database
from local_ai_studio.core.errors import (
    ProjectAlreadyExistsError,
    ProjectImportError,
    ProjectNotFoundError,
)
from local_ai_studio.models.clip import ClipStatus
from local_ai_studio.models.project import (
    Character,
    ProjectImport,
    ProjectMeta,
    ProjectRecord,
)
from local_ai_studio.utils.paths import atomic_write_text, ensure_within
from local_ai_studio.utils.time import parse_iso, utc_now_iso
from local_ai_studio.utils.validation import format_validation_errors
from local_ai_studio.utils.video import FrameCalculationError, compute_frames

PROJECT_SUBDIRS = ("clips", "exports", "audio", "subtitles", "thumbnails", "logs")
KNOWN_TOP_LEVEL_KEYS = {"schema_version", "project", "characters", "clips"}

_INSERT_PROJECT = """
    INSERT INTO projects (
        id, title, description, language, style, fps, width, height,
        schema_version, characters_json, metadata_json, source_json,
        project_dir, created_at, updated_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_INSERT_CLIP = """
    INSERT INTO clips (
        project_id, id, chapter, scene, sequence, duration_seconds, frames,
        prompt, negative_prompt, seed, status, comfyui_prompt_id, output_path,
        error_message, created_at, started_at, completed_at, updated_at,
        metadata_json
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


class ProjectService:
    def __init__(self, database: Database, settings: AppSettings):
        self.database = database
        self.settings = settings
        self.log = logging.getLogger(__name__)

    def import_from_text(self, raw_text: str, source_name: str | None = None) -> ProjectRecord:
        spec = self._parse_and_validate(raw_text)
        project_id = spec.project.id
        if self.get_project(project_id) is not None:
            raise ProjectAlreadyExistsError(
                f"Project {project_id!r} already exists. Delete the existing project record "
                "or use a different project id."
            )
        project_dir = self._prepare_project_dir(project_id, raw_text)
        project_metadata = {
            "project": dict(spec.project.model_extra or {}),
            "top_level": {
                key: value
                for key, value in (spec.model_extra or {}).items()
                if key not in KNOWN_TOP_LEVEL_KEYS
            },
        }
        characters_json = json.dumps(
            [character.model_dump(mode="json", exclude_none=True) for character in spec.characters],
            ensure_ascii=False,
        )
        now = utc_now_iso()
        try:
            with self.database.transaction() as connection:
                connection.execute(
                    _INSERT_PROJECT,
                    (
                        project_id,
                        spec.project.title,
                        spec.project.description,
                        spec.project.language,
                        spec.project.style,
                        spec.project.fps,
                        spec.project.width,
                        spec.project.height,
                        spec.schema_version,
                        characters_json,
                        json.dumps(project_metadata, ensure_ascii=False),
                        raw_text,
                        str(project_dir),
                        now,
                        now,
                    ),
                )
                for clip in spec.clips:
                    frames = compute_frames(clip.duration_seconds, spec.project.fps)
                    connection.execute(
                        _INSERT_CLIP,
                        (
                            project_id,
                            clip.id,
                            clip.chapter,
                            clip.scene,
                            clip.sequence,
                            float(clip.duration_seconds),
                            frames,
                            clip.prompt,
                            clip.negative_prompt,
                            int(clip.seed),
                            ClipStatus.PENDING.value,
                            None,
                            None,
                            None,
                            now,
                            None,
                            None,
                            now,
                            json.dumps(dict(clip.model_extra or {}), ensure_ascii=False),
                        ),
                    )
        except sqlite3.IntegrityError as exc:
            raise ProjectAlreadyExistsError(
                f"Project {project_id!r} already exists in the database."
            ) from exc
        self.log.info(
            "Imported project %s with %d clips from %s",
            project_id,
            len(spec.clips),
            source_name or "uploaded JSON",
            extra={"project_id": project_id},
        )
        project = self.get_project(project_id)
        if project is None:
            raise ProjectNotFoundError(f"Project {project_id!r} was not found after import.")
        return project

    def create(self, meta: ProjectMeta) -> ProjectRecord:
        if self.get_project(meta.id) is not None:
            raise ProjectAlreadyExistsError(
                f"Project {meta.id!r} already exists. Delete the existing project record "
                "or use a different project id."
            )
        document = {
            "schema_version": "1.0",
            "project": meta.model_dump(mode="json", exclude_none=True),
            "characters": [],
            "clips": [],
        }
        raw_text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
        project_dir = self._prepare_project_dir(meta.id, raw_text)
        now = utc_now_iso()
        with self.database.transaction() as connection:
            connection.execute(
                _INSERT_PROJECT,
                (
                    meta.id,
                    meta.title,
                    meta.description,
                    meta.language,
                    meta.style,
                    meta.fps,
                    meta.width,
                    meta.height,
                    "1.0",
                    "[]",
                    json.dumps({"project": {}, "top_level": {}}),
                    raw_text,
                    str(project_dir),
                    now,
                    now,
                ),
            )
        self.log.info("Created empty project %s", meta.id, extra={"project_id": meta.id})
        project = self.get_project(meta.id)
        if project is None:
            raise ProjectNotFoundError(f"Project {meta.id!r} was not found after creation.")
        return project

    def list_projects(self) -> list[ProjectRecord]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM projects ORDER BY created_at DESC, id ASC"
            ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def get_project(self, project_id: str) -> ProjectRecord | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def delete_project(self, project_id: str) -> None:
        """Remove the project and its clip records. Files on disk are kept."""
        with self.database.transaction() as connection:
            cursor = connection.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            if cursor.rowcount == 0:
                raise ProjectNotFoundError(f"Project {project_id!r} does not exist.")
        self.log.info(
            "Deleted project record %s (files kept on disk)",
            project_id,
            extra={"project_id": project_id},
        )

    def project_dir(self, project_id: str) -> Path:
        return self._project_dir(project_id)

    def _parse_and_validate(self, raw_text: str) -> ProjectImport:
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ProjectImportError(["The project file is empty."])
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise ProjectImportError(
                [f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}."]
            ) from exc
        if not isinstance(payload, dict):
            raise ProjectImportError(["The project JSON root must be an object."])
        try:
            spec = ProjectImport.model_validate(payload)
        except ValidationError as exc:
            raise ProjectImportError(format_validation_errors(exc)) from exc

        errors: list[str] = []
        seen_clips: set[str] = set()
        for index, clip in enumerate(spec.clips):
            if clip.id in seen_clips:
                errors.append(f"clips[{index}].id: duplicate clip id {clip.id!r}.")
            seen_clips.add(clip.id)
            try:
                compute_frames(clip.duration_seconds, spec.project.fps)
            except FrameCalculationError as exc:
                errors.append(f"clips[{index}].duration_seconds: {exc}")

        seen_characters: set[str] = set()
        for index, character in enumerate(spec.characters):
            if character.id in seen_characters:
                errors.append(f"characters[{index}].id: duplicate character id {character.id!r}.")
            seen_characters.add(character.id)

        if errors:
            raise ProjectImportError(errors)
        return spec

    def _project_dir(self, project_id: str) -> Path:
        return ensure_within(self.settings.projects_path, self.settings.projects_path / project_id)

    def _prepare_project_dir(self, project_id: str, raw_text: str) -> Path:
        project_dir = self._project_dir(project_id)
        for subdir in PROJECT_SUBDIRS:
            (project_dir / subdir).mkdir(parents=True, exist_ok=True)
        project_json = project_dir / "project.json"
        if project_json.exists():
            if project_json.read_bytes() != raw_text.encode("utf-8"):
                raise ProjectImportError(
                    [
                        f"The project directory {project_dir} already contains a different "
                        "project.json. Move that directory aside before importing this project."
                    ]
                )
        else:
            atomic_write_text(project_json, raw_text)
        return project_dir

    def _row_to_record(self, row: sqlite3.Row) -> ProjectRecord:
        characters = [
            Character.model_validate(item) for item in json.loads(row["characters_json"] or "[]")
        ]
        created_at = parse_iso(row["created_at"])
        updated_at = parse_iso(row["updated_at"])
        if created_at is None or updated_at is None:
            raise ValueError(f"Project {row['id']!r} has invalid timestamps in the database.")
        return ProjectRecord(
            id=row["id"],
            title=row["title"],
            description=row["description"],
            language=row["language"],
            style=row["style"],
            fps=row["fps"],
            width=row["width"],
            height=row["height"],
            schema_version=row["schema_version"],
            characters=characters,
            metadata=json.loads(row["metadata_json"] or "{}"),
            project_dir=Path(row["project_dir"]),
            created_at=created_at,
            updated_at=updated_at,
        )
