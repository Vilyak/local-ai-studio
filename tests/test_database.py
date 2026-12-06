from __future__ import annotations

import json

import pytest

from local_ai_studio.core.config import AppSettings
from local_ai_studio.core.database import Database
from local_ai_studio.services import Services


def test_initialize_is_idempotent_and_sets_version(settings: AppSettings) -> None:
    database = Database(settings.database_path)
    database.initialize()
    database.initialize()

    with database.connect() as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert version == 2
    assert {"projects", "clips", "render_jobs"} <= tables


def test_deleting_project_cascades_to_clips(
    services: Services, sample_project: dict
) -> None:
    project = services.projects.import_from_text(json.dumps(sample_project))
    with services.database.transaction() as connection:
        connection.execute(
            """
            INSERT INTO render_jobs (
                project_id, clip_id, status, attempt, max_attempts,
                created_at, updated_at
            ) VALUES (?, ?, 'queued', 1, 1, ?, ?)
            """,
            (
                project.id,
                "clip_001",
                "2026-01-01T00:00:00Z",
                "2026-01-01T00:00:00Z",
            ),
        )
        assert connection.execute("SELECT COUNT(*) FROM clips").fetchone()[0] == 3

    services.projects.delete_project(project.id)

    with services.database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM clips").fetchone()[0] == 0
        assert (
            connection.execute("SELECT COUNT(*) FROM render_jobs").fetchone()[0] == 0
        )


def test_transaction_rollback(settings: AppSettings) -> None:
    database = Database(settings.database_path)
    database.initialize()

    with pytest.raises(RuntimeError), database.transaction() as connection:
        connection.execute(
            """
            INSERT INTO projects (
                id, title, description, language, style, fps, width, height,
                schema_version, characters_json, metadata_json, source_json,
                project_dir, created_at, updated_at
            ) VALUES ('rollback', 'Rollback', '', 'en', '', 16, 832, 480,
                      '1.0', '[]', '{}', '{}', 'C:/tmp', '2026-01-01', '2026-01-01')
            """
        )
        raise RuntimeError("boom")

    with database.connect() as connection:
        count = connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
    assert count == 0
