from __future__ import annotations

import json

from local_ai_studio.models.clip import ClipDraft, ClipUpdate
from local_ai_studio.models.project import ProjectMeta
from local_ai_studio.services import Services, build_services


def test_create_empty_project_and_add_clip(services: Services) -> None:
    project = services.projects.create(
        ProjectMeta(
            id="manual_project",
            title="Manual Project",
            fps=24,
            width=832,
            height=480,
        )
    )
    assert services.clips.list_clips(project.id) == []

    clip = services.clips.add_clip(
        project.id,
        ClipDraft(
            id="clip_001",
            chapter=1,
            scene=1,
            sequence=1,
            duration_seconds=10,
            prompt="A standalone test prompt.",
        ),
    )
    assert clip.frames == 241
    assert clip.status.value == "pending"


def test_export_preserves_metadata_and_runtime_state(
    services: Services, sample_project: dict
) -> None:
    project = services.projects.import_from_text(json.dumps(sample_project))
    services.clips.skip_clip(project.id, "clip_002")
    services.clips.update_clip(
        project.id, "clip_001", ClipUpdate(prompt="Edited standalone prompt.")
    )

    document = services.exports.build_export(project.id)

    assert document["generated_by"] == "chatgpt"
    assert document["project"]["notes"] == "project-level extra"
    first_clip = next(clip for clip in document["clips"] if clip["id"] == "clip_001")
    assert first_clip["camera"] == "wide"
    assert first_clip["prompt"] == "Edited standalone prompt."
    assert first_clip["frames"] == 241
    second_clip = next(clip for clip in document["clips"] if clip["id"] == "clip_002")
    assert second_clip["status"] == "skipped"


def test_export_to_file_never_overwrites(services: Services, sample_project: dict) -> None:
    project = services.projects.import_from_text(json.dumps(sample_project))
    first = services.exports.export_to_file(project.id)
    second = services.exports.export_to_file(project.id)
    assert first.exists()
    assert second.exists()
    assert first != second


def test_exported_project_can_be_imported_again(
    make_settings, sample_project: dict, tmp_path
) -> None:
    first = build_services(make_settings(tmp_path / "first"))
    project = first.projects.import_from_text(json.dumps(sample_project))
    first.clips.update_clip(
        project.id, "clip_001", ClipUpdate(prompt="Edited prompt that must survive.")
    )
    exported = first.exports.export_to_text(project.id)

    second = build_services(make_settings(tmp_path / "second"))
    reimported = second.projects.import_from_text(exported)
    clip = second.clips.get_clip(reimported.id, "clip_001")
    assert clip is not None
    assert clip.prompt == "Edited prompt that must survive."
    assert clip.status.value == "pending"
