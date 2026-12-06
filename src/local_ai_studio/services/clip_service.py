from __future__ import annotations

import json
import logging
import sqlite3

from local_ai_studio.core.database import Database
from local_ai_studio.core.errors import (
    ClipEditError,
    ClipNotFoundError,
    ProjectNotFoundError,
)
from local_ai_studio.models.clip import (
    ACTIVE_CLIP_STATUSES,
    ClipDraft,
    ClipRecord,
    ClipStatus,
    ClipUpdate,
)
from local_ai_studio.utils.time import parse_iso, utc_now_iso
from local_ai_studio.utils.video import FrameCalculationError, compute_frames

_INSERT_CLIP = """
    INSERT INTO clips (
        project_id, id, chapter, scene, sequence, duration_seconds, frames,
        prompt, negative_prompt, seed, status, comfyui_prompt_id, output_path,
        error_message, created_at, started_at, completed_at, updated_at,
        metadata_json
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


class ClipService:
    def __init__(self, database: Database):
        self.database = database
        self.log = logging.getLogger(__name__)

    def list_clips(
        self,
        project_id: str,
        chapter: int | None = None,
        statuses: list[ClipStatus] | None = None,
    ) -> list[ClipRecord]:
        sql = "SELECT * FROM clips WHERE project_id = ?"
        parameters: list[object] = [project_id]
        if chapter is not None:
            sql += " AND chapter = ?"
            parameters.append(chapter)
        if statuses:
            placeholders = ", ".join("?" for _ in statuses)
            sql += f" AND status IN ({placeholders})"
            parameters.extend(status.value for status in statuses)
        sql += " ORDER BY chapter ASC, scene ASC, sequence ASC, id ASC"
        with self.database.connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [self._row_to_record(row) for row in rows]

    def get_clip(self, project_id: str, clip_id: str) -> ClipRecord | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM clips WHERE project_id = ? AND id = ?",
                (project_id, clip_id),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def status_counts(self, project_id: str) -> dict[str, int]:
        counts = {status.value: 0 for status in ClipStatus}
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS count FROM clips WHERE project_id = ? GROUP BY status",
                (project_id,),
            ).fetchall()
        for row in rows:
            counts[row["status"]] = int(row["count"])
        return counts

    def chapter_numbers(self, project_id: str) -> list[int]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT DISTINCT chapter FROM clips WHERE project_id = ? ORDER BY chapter ASC",
                (project_id,),
            ).fetchall()
        return [int(row["chapter"]) for row in rows]

    def add_clip(self, project_id: str, draft: ClipDraft) -> ClipRecord:
        with self.database.transaction() as connection:
            fps = self._require_project_fps(connection, project_id)
            try:
                frames = compute_frames(draft.duration_seconds, fps)
            except FrameCalculationError as exc:
                raise ClipEditError(str(exc)) from exc
            existing = connection.execute(
                "SELECT 1 FROM clips WHERE project_id = ? AND id = ?",
                (project_id, draft.id),
            ).fetchone()
            if existing is not None:
                raise ClipEditError(f"Clip id {draft.id!r} already exists in this project.")
            now = utc_now_iso()
            connection.execute(
                _INSERT_CLIP,
                (
                    project_id,
                    draft.id,
                    draft.chapter,
                    draft.scene,
                    draft.sequence,
                    float(draft.duration_seconds),
                    frames,
                    draft.prompt,
                    draft.negative_prompt,
                    int(draft.seed),
                    ClipStatus.PENDING.value,
                    None,
                    None,
                    None,
                    now,
                    None,
                    None,
                    now,
                    "{}",
                ),
            )
        self.log.info(
            "Added clip %s to project %s",
            draft.id,
            project_id,
            extra={"project_id": project_id, "clip_id": draft.id},
        )
        clip = self.get_clip(project_id, draft.id)
        if clip is None:
            raise ClipNotFoundError(f"Clip {draft.id!r} was not found after creation.")
        return clip

    def update_clip(self, project_id: str, clip_id: str, update: ClipUpdate) -> ClipRecord:
        updates = update.model_dump(exclude_unset=True, exclude_none=True)
        if not updates:
            raise ClipEditError("No changes were provided.")
        with self.database.transaction() as connection:
            fps = self._require_project_fps(connection, project_id)
            row = connection.execute(
                "SELECT * FROM clips WHERE project_id = ? AND id = ?",
                (project_id, clip_id),
            ).fetchone()
            if row is None:
                raise ClipNotFoundError(f"Clip {clip_id!r} does not exist in this project.")
            status = ClipStatus(row["status"])
            if status in ACTIVE_CLIP_STATUSES:
                raise ClipEditError(
                    f"Clip {clip_id!r} is {status.value}; it cannot be edited while active."
                )

            values: dict[str, object] = {}
            if "duration_seconds" in updates:
                duration = float(updates["duration_seconds"])
                try:
                    values["frames"] = compute_frames(duration, fps)
                except FrameCalculationError as exc:
                    raise ClipEditError(str(exc)) from exc
                values["duration_seconds"] = duration
            if "prompt" in updates:
                values["prompt"] = updates["prompt"]
            if "negative_prompt" in updates:
                values["negative_prompt"] = updates["negative_prompt"]
            if "seed" in updates:
                values["seed"] = int(updates["seed"])
            values["updated_at"] = utc_now_iso()

            assignments = ", ".join(f"{column} = ?" for column in values)
            connection.execute(
                f"UPDATE clips SET {assignments} WHERE project_id = ? AND id = ?",
                (*values.values(), project_id, clip_id),
            )
        if status == ClipStatus.COMPLETED:
            self.log.warning(
                "Clip %s was edited after completion; its output no longer matches the prompt",
                clip_id,
                extra={"project_id": project_id, "clip_id": clip_id},
            )
        clip = self.get_clip(project_id, clip_id)
        if clip is None:
            raise ClipNotFoundError(f"Clip {clip_id!r} was not found after update.")
        return clip

    def skip_clip(self, project_id: str, clip_id: str) -> ClipRecord:
        with self.database.transaction() as connection:
            row = self._require_clip_row(connection, project_id, clip_id)
            status = ClipStatus(row["status"])
            if status in {ClipStatus.COMPLETED, *ACTIVE_CLIP_STATUSES}:
                raise ClipEditError(f"Clip {clip_id!r} cannot be skipped while {status.value}.")
            connection.execute(
                "UPDATE clips SET status = ?, updated_at = ? WHERE project_id = ? AND id = ?",
                (ClipStatus.SKIPPED.value, utc_now_iso(), project_id, clip_id),
            )
        clip = self.get_clip(project_id, clip_id)
        if clip is None:
            raise ClipNotFoundError(f"Clip {clip_id!r} was not found after update.")
        return clip

    def restore_clip(self, project_id: str, clip_id: str) -> ClipRecord:
        with self.database.transaction() as connection:
            row = self._require_clip_row(connection, project_id, clip_id)
            status = ClipStatus(row["status"])
            if status != ClipStatus.SKIPPED:
                raise ClipEditError(
                    f"Only skipped clips can be restored; clip {clip_id!r} is {status.value}."
                )
            connection.execute(
                "UPDATE clips SET status = ?, updated_at = ? WHERE project_id = ? AND id = ?",
                (ClipStatus.PENDING.value, utc_now_iso(), project_id, clip_id),
            )
        clip = self.get_clip(project_id, clip_id)
        if clip is None:
            raise ClipNotFoundError(f"Clip {clip_id!r} was not found after update.")
        return clip

    def delete_clip(self, project_id: str, clip_id: str) -> None:
        with self.database.transaction() as connection:
            row = self._require_clip_row(connection, project_id, clip_id)
            status = ClipStatus(row["status"])
            if row["output_path"]:
                raise ClipEditError(
                    f"Clip {clip_id!r} has an output file; deleting its record is not allowed."
                )
            if status in {ClipStatus.COMPLETED, *ACTIVE_CLIP_STATUSES}:
                raise ClipEditError(f"Clip {clip_id!r} cannot be deleted while {status.value}.")
            connection.execute(
                "DELETE FROM clips WHERE project_id = ? AND id = ?", (project_id, clip_id)
            )
        self.log.info(
            "Deleted clip record %s from project %s",
            clip_id,
            project_id,
            extra={"project_id": project_id, "clip_id": clip_id},
        )

    def _require_project_fps(self, connection: sqlite3.Connection, project_id: str) -> int:
        row = connection.execute(
            "SELECT fps FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if row is None:
            raise ProjectNotFoundError(f"Project {project_id!r} does not exist.")
        return int(row["fps"])

    def _require_clip_row(
        self, connection: sqlite3.Connection, project_id: str, clip_id: str
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM clips WHERE project_id = ? AND id = ?",
            (project_id, clip_id),
        ).fetchone()
        if row is None:
            raise ClipNotFoundError(f"Clip {clip_id!r} does not exist in this project.")
        return row

    def _row_to_record(self, row: sqlite3.Row) -> ClipRecord:
        created_at = parse_iso(row["created_at"])
        updated_at = parse_iso(row["updated_at"])
        if created_at is None or updated_at is None:
            raise ValueError(f"Clip {row['id']!r} has invalid timestamps in the database.")
        return ClipRecord(
            project_id=row["project_id"],
            id=row["id"],
            chapter=row["chapter"],
            scene=row["scene"],
            sequence=row["sequence"],
            duration_seconds=row["duration_seconds"],
            frames=row["frames"],
            prompt=row["prompt"],
            negative_prompt=row["negative_prompt"],
            seed=row["seed"],
            status=ClipStatus(row["status"]),
            comfyui_prompt_id=row["comfyui_prompt_id"],
            output_path=row["output_path"],
            error_message=row["error_message"],
            created_at=created_at,
            started_at=parse_iso(row["started_at"]),
            completed_at=parse_iso(row["completed_at"]),
            updated_at=updated_at,
            metadata=json.loads(row["metadata_json"] or "{}"),
        )
