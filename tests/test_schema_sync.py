from __future__ import annotations

import json
from pathlib import Path

from local_ai_studio.models.project import ProjectImport


def test_checked_in_schema_matches_models() -> None:
    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "project.schema.json"
    checked_in = json.loads(schema_path.read_text(encoding="utf-8"))
    assert checked_in == ProjectImport.model_json_schema()
