from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 2

_MIGRATION_1_STATEMENTS = [
    """
    CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        language TEXT NOT NULL DEFAULT 'en',
        style TEXT NOT NULL DEFAULT '',
        fps INTEGER NOT NULL,
        width INTEGER NOT NULL,
        height INTEGER NOT NULL,
        schema_version TEXT NOT NULL,
        characters_json TEXT NOT NULL DEFAULT '[]',
        metadata_json TEXT NOT NULL DEFAULT '{}',
        source_json TEXT NOT NULL,
        project_dir TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE clips (
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        id TEXT NOT NULL,
        chapter INTEGER NOT NULL,
        scene INTEGER NOT NULL,
        sequence INTEGER NOT NULL,
        duration_seconds REAL NOT NULL,
        frames INTEGER NOT NULL,
        prompt TEXT NOT NULL,
        negative_prompt TEXT NOT NULL DEFAULT '',
        seed INTEGER NOT NULL DEFAULT -1,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN (
                'pending', 'queued', 'generating', 'completed',
                'failed', 'skipped', 'cancelled'
            )),
        comfyui_prompt_id TEXT,
        output_path TEXT,
        error_message TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        completed_at TEXT,
        updated_at TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (project_id, id)
    )
    """,
    "CREATE INDEX idx_clips_project_status ON clips(project_id, status)",
    "CREATE INDEX idx_clips_project_order ON clips(project_id, chapter, scene, sequence, id)",
]


def _migration_1(connection: sqlite3.Connection) -> None:
    for statement in _MIGRATION_1_STATEMENTS:
        connection.execute(statement)


_MIGRATION_2_STATEMENTS = [
    """
    CREATE TABLE render_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        clip_id TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued'
            CHECK (status IN (
                'queued', 'submitting', 'running', 'completed',
                'failed', 'cancelled', 'interrupted'
            )),
        attempt INTEGER NOT NULL DEFAULT 1,
        max_attempts INTEGER NOT NULL DEFAULT 1,
        comfyui_prompt_id TEXT,
        seed INTEGER,
        output_path TEXT,
        error_message TEXT,
        progress REAL NOT NULL DEFAULT 0,
        progress_text TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (project_id, clip_id)
            REFERENCES clips(project_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX idx_render_jobs_status ON render_jobs(status, id)",
    "CREATE INDEX idx_render_jobs_clip ON render_jobs(project_id, clip_id, id)",
    """
    CREATE UNIQUE INDEX idx_render_jobs_active_clip
    ON render_jobs(project_id, clip_id)
    WHERE status IN ('queued', 'submitting', 'running')
    """,
]


def _migration_2(connection: sqlite3.Connection) -> None:
    for statement in _MIGRATION_2_STATEMENTS:
        connection.execute(statement)


MIGRATIONS: list[tuple[int, object]] = [(1, _migration_1), (2, _migration_2)]


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=30.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout = 30000")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA journal_mode = WAL")
            yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            for version, migration in MIGRATIONS:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    current_version = connection.execute("PRAGMA user_version").fetchone()[0]
                    if version <= current_version:
                        connection.execute("COMMIT")
                        continue
                    migration(connection)  # type: ignore[operator]
                    connection.execute(f"PRAGMA user_version = {version}")
                    connection.execute("COMMIT")
                except BaseException:
                    connection.execute("ROLLBACK")
                    raise

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
