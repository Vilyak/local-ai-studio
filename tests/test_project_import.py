from __future__ import annotations

import json
from pathlib import Path

import pytest

from local_ai_studio.core.errors import ProjectAlreadyExistsError, ProjectImportError
from local_ai_studio.models.clip import ClipStatus, ClipUpdate
from local_ai_studio.services import Services


def test_import_valid_project(services: Services, sample_project: dict) -> None:
    raw_text = json.dumps(sample_project, indent=2)
    project = services.projects.import_from_text(raw_text, source_name="sample.json")

    assert project.id == "asteroid_what_if"
    assert project.characters[0].id == "main_character"

    clips = services.clips.list_clips(project.id)
    assert [clip.id for clip in clips] == ["clip_001", "clip_002", "clip_003"]
    assert [clip.frames for clip in clips] == [241, 241, 241]
    assert all(clip.status == ClipStatus.PENDING for clip in clips)

    project_json = Path(project.project_dir) / "project.json"
    assert project_json.read_text(encoding="utf-8") == raw_text
    for subdir in ("clips", "exports", "audio", "subtitles", "thumbnails", "logs"):
        assert (Path(project.project_dir) / subdir).is_dir()


def test_checked_in_sample_project_imports(services: Services) -> None:
    path = Path(__file__).resolve().parents[1] / "examples" / "sample_project.json"
    project = services.projects.import_from_text(
        path.read_text(encoding="utf-8"), source_name="sample_project.json"
    )

    assert project.fps == 24
    clips = services.clips.list_clips(project.id)
    assert [clip.duration_seconds for clip in clips] == [10.0, 10.0, 10.0]
    assert [clip.frames for clip in clips] == [241, 241, 241]


def test_import_invalid_json(services: Services) -> None:
    with pytest.raises(ProjectImportError) as excinfo:
        services.projects.import_from_text("{not json")
    assert "Invalid JSON" in str(excinfo.value)


def test_import_missing_required_field(services: Services, sample_project: dict) -> None:
    del sample_project["project"]["title"]
    with pytest.raises(ProjectImportError) as excinfo:
        services.projects.import_from_text(json.dumps(sample_project))
    assert any("project.title" in message for message in excinfo.value.messages)


def test_import_duplicate_clip_ids(services: Services, sample_project: dict) -> None:
    sample_project["clips"][1]["id"] = sample_project["clips"][0]["id"]
    with pytest.raises(ProjectImportError) as excinfo:
        services.projects.import_from_text(json.dumps(sample_project))
    assert any("duplicate clip id" in message for message in excinfo.value.messages)


def test_import_invalid_duration(services: Services, sample_project: dict) -> None:
    sample_project["clips"][0]["duration_seconds"] = 5.1
    with pytest.raises(ProjectImportError) as excinfo:
        services.projects.import_from_text(json.dumps(sample_project))
    assert any("non-integer" in message for message in excinfo.value.messages)


def test_import_rejects_single_clips_above_241_frames(
    services: Services, sample_project: dict
) -> None:
    sample_project["clips"][0]["duration_seconds"] = 15
    with pytest.raises(ProjectImportError) as excinfo:
        services.projects.import_from_text(json.dumps(sample_project))
    assert any("exceeds the supported maximum" in message for message in excinfo.value.messages)


def test_import_rejects_non_lowercase_ids(
    services: Services, sample_project: dict
) -> None:
    sample_project["project"]["id"] = "Asteroid"
    with pytest.raises(ProjectImportError) as excinfo:
        services.projects.import_from_text(json.dumps(sample_project))
    assert any("lowercase identifier" in message for message in excinfo.value.messages)


def test_import_unsupported_schema_version(
    services: Services, sample_project: dict
) -> None:
    sample_project["schema_version"] = "2.0"
    with pytest.raises(ProjectImportError) as excinfo:
        services.projects.import_from_text(json.dumps(sample_project))
    assert any("Unsupported schema_version" in message for message in excinfo.value.messages)


def test_import_duplicate_project(services: Services, sample_project: dict) -> None:
    raw_text = json.dumps(sample_project)
    services.projects.import_from_text(raw_text)
    with pytest.raises(ProjectAlreadyExistsError):
        services.projects.import_from_text(raw_text)


def test_imported_runtime_status_is_reset(
    services: Services, sample_project: dict
) -> None:
    sample_project["clips"][0]["status"] = "completed"
    project = services.projects.import_from_text(json.dumps(sample_project))
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status == ClipStatus.PENDING


def test_original_json_is_preserved_after_edit(
    services: Services, sample_project: dict
) -> None:
    raw_text = json.dumps(sample_project)
    project = services.projects.import_from_text(raw_text)
    services.clips.update_clip(
        project.id, "clip_001", ClipUpdate(prompt="Edited prompt for rendering.")
    )
    project_json = Path(project.project_dir) / "project.json"
    assert project_json.read_text(encoding="utf-8") == raw_text


def test_reimport_after_record_delete_is_allowed_when_json_is_identical(
    services: Services, sample_project: dict
) -> None:
    raw_text = json.dumps(sample_project)
    project = services.projects.import_from_text(raw_text)
    services.projects.delete_project(project.id)
    reimported = services.projects.import_from_text(raw_text)
    assert reimported.id == project.id


def test_import_refuses_to_overwrite_different_project_json(
    services: Services, sample_project: dict
) -> None:
    project = services.projects.import_from_text(json.dumps(sample_project))
    services.projects.delete_project(project.id)
    sample_project["project"]["title"] = "A different project"
    with pytest.raises(ProjectImportError, match="different project.json"):
        services.projects.import_from_text(json.dumps(sample_project))


def test_delete_project_keeps_files(services: Services, sample_project: dict) -> None:
    project = services.projects.import_from_text(json.dumps(sample_project))
    project_dir = Path(project.project_dir)
    services.projects.delete_project(project.id)
    assert project_dir.is_dir()
    assert (project_dir / "project.json").is_file()
