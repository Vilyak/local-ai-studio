from __future__ import annotations

from pathlib import Path

import pytest

from local_ai_studio.core.config import AppSettings, PathsSection
from local_ai_studio.services import Services, build_services


@pytest.fixture
def make_settings(tmp_path: Path):
    def _make(base: Path | None = None) -> AppSettings:
        root = Path(base) if base is not None else tmp_path
        return AppSettings(
            root_dir=root,
            paths=PathsSection(
                data_dir=root / "data",
                logs_dir=root / "logs",
                database_file=root / "data" / "database" / "studio.db",
                projects_dir=root / "data" / "projects",
            ),
        )

    return _make


@pytest.fixture
def settings(make_settings) -> AppSettings:
    return make_settings()


@pytest.fixture
def services(settings: AppSettings) -> Services:
    return build_services(settings)


@pytest.fixture
def sample_project() -> dict:
    return {
        "schema_version": "1.0",
        "generated_by": "chatgpt",
        "project": {
            "id": "asteroid_what_if",
            "title": "What If Everyone Found Out an Asteroid Would Hit Tomorrow?",
            "description": "A long-form stickman documentary.",
            "language": "en",
            "style": "colorful 2D neon stickman animation",
            "fps": 16,
            "width": 832,
            "height": 480,
            "notes": "project-level extra",
        },
        "characters": [
            {
                "id": "main_character",
                "name": "Main Stickman",
                "description": (
                    "Black spherical head, vivid magenta neon outline, large expressive "
                    "white eyes, slim simplified body, bright yellow-orange hoodie."
                ),
            }
        ],
        "clips": [
            {
                "id": "clip_001",
                "chapter": 1,
                "scene": 1,
                "sequence": 1,
                "duration_seconds": 5,
                "prompt": "A complete standalone English text-to-video prompt.",
                "negative_prompt": "blurry, distorted anatomy, inconsistent limbs",
                "seed": -1,
                "status": "pending",
                "camera": "wide",
            },
            {
                "id": "clip_002",
                "chapter": 1,
                "scene": 2,
                "sequence": 1,
                "duration_seconds": 7.5,
                "prompt": "The stickman looks up at the night sky.",
                "negative_prompt": "blurry",
                "seed": 42,
                "status": "pending",
            },
            {
                "id": "clip_003",
                "chapter": 2,
                "scene": 1,
                "sequence": 1,
                "duration_seconds": 10,
                "prompt": "A neon city street at night.",
                "negative_prompt": "",
                "seed": -1,
                "status": "pending",
            },
        ],
    }
