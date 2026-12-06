from __future__ import annotations

import json

import pytest

from local_ai_studio.core.errors import ClipEditError
from local_ai_studio.models.clip import ClipDraft, ClipStatus, ClipUpdate
from local_ai_studio.services import Services


def _import_sample(services: Services, sample_project: dict) -> str:
    project = services.projects.import_from_text(json.dumps(sample_project))
    return project.id


def test_update_clip_recalculates_frames(services: Services, sample_project: dict) -> None:
    project_id = _import_sample(services, sample_project)
    clip = services.clips.update_clip(
        project_id, "clip_001", ClipUpdate(duration_seconds=7.5, seed=7)
    )
    assert clip.duration_seconds == 7.5
    assert clip.frames == 181
    assert clip.seed == 7


def test_update_rejects_invalid_duration(services: Services, sample_project: dict) -> None:
    project_id = _import_sample(services, sample_project)
    with pytest.raises(ClipEditError, match="non-integer"):
        services.clips.update_clip(project_id, "clip_001", ClipUpdate(duration_seconds=5.1))


def test_update_rejects_clips_above_experimental_max(
    services: Services, sample_project: dict
) -> None:
    project_id = _import_sample(services, sample_project)
    with pytest.raises(ClipEditError, match="exceeds the supported maximum"):
        services.clips.update_clip(
            project_id, "clip_001", ClipUpdate(duration_seconds=15)
        )


def test_cannot_edit_active_clip(services: Services, sample_project: dict) -> None:
    project_id = _import_sample(services, sample_project)
    with services.database.transaction() as connection:
        connection.execute(
            "UPDATE clips SET status = 'generating' WHERE project_id = ? AND id = ?",
            (project_id, "clip_001"),
        )
    with pytest.raises(ClipEditError, match="cannot be edited while active"):
        services.clips.update_clip(project_id, "clip_001", ClipUpdate(prompt="New prompt"))


def test_skip_and_restore(services: Services, sample_project: dict) -> None:
    project_id = _import_sample(services, sample_project)
    skipped = services.clips.skip_clip(project_id, "clip_001")
    assert skipped.status == ClipStatus.SKIPPED
    restored = services.clips.restore_clip(project_id, "clip_001")
    assert restored.status == ClipStatus.PENDING


def test_skip_completed_clip_is_rejected(services: Services, sample_project: dict) -> None:
    project_id = _import_sample(services, sample_project)
    with services.database.transaction() as connection:
        connection.execute(
            "UPDATE clips SET status = 'completed' WHERE project_id = ? AND id = ?",
            (project_id, "clip_001"),
        )
    with pytest.raises(ClipEditError, match="cannot be skipped"):
        services.clips.skip_clip(project_id, "clip_001")


def test_delete_pending_clip(services: Services, sample_project: dict) -> None:
    project_id = _import_sample(services, sample_project)
    services.clips.delete_clip(project_id, "clip_001")
    assert services.clips.get_clip(project_id, "clip_001") is None


def test_delete_clip_with_output_is_rejected(
    services: Services, sample_project: dict
) -> None:
    project_id = _import_sample(services, sample_project)
    with services.database.transaction() as connection:
        connection.execute(
            "UPDATE clips SET output_path = ? WHERE project_id = ? AND id = ?",
            ("C:/outputs/clip_001.mp4", project_id, "clip_001"),
        )
    with pytest.raises(ClipEditError, match="output file"):
        services.clips.delete_clip(project_id, "clip_001")


def test_add_duplicate_clip_is_rejected(services: Services, sample_project: dict) -> None:
    project_id = _import_sample(services, sample_project)
    with pytest.raises(ClipEditError, match="already exists"):
        services.clips.add_clip(
            project_id,
            ClipDraft(
                id="clip_001",
                chapter=1,
                scene=1,
                sequence=1,
                duration_seconds=5,
                prompt="Duplicate id.",
            ),
        )


def test_filters_and_ordering(services: Services, sample_project: dict) -> None:
    project_id = _import_sample(services, sample_project)
    chapter_one = services.clips.list_clips(project_id, chapter=1)
    assert [clip.id for clip in chapter_one] == ["clip_001", "clip_002"]

    services.clips.skip_clip(project_id, "clip_001")
    skipped = services.clips.list_clips(project_id, statuses=[ClipStatus.SKIPPED])
    assert [clip.id for clip in skipped] == ["clip_001"]

    counts = services.clips.status_counts(project_id)
    assert counts["pending"] == 2
    assert counts["skipped"] == 1
    assert counts["completed"] == 0
