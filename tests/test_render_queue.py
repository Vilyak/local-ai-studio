from __future__ import annotations

import json
from pathlib import Path

import pytest

from local_ai_studio.core.config import RetrySection
from local_ai_studio.core.errors import (
    ComfyUIRequestError,
    RenderJobNotFoundError,
    RenderOutputError,
    RenderQueueError,
)
from local_ai_studio.models.clip import ClipStatus
from local_ai_studio.models.render import RenderJobStatus
from local_ai_studio.models.workflow import (
    NodeInputRef,
    SamplerMapping,
    VideoLatentMapping,
    WorkflowMapping,
)
from local_ai_studio.services import Services, build_services
from local_ai_studio.services.render_service import (
    add_oom_guidance,
    extract_output_files,
    history_failure_message,
    history_is_complete,
    is_out_of_memory_message,
    prompt_in_queue,
    select_video_output,
)


def _workflow() -> dict:
    return {
        "1": {"class_type": "SyntheticLoader", "inputs": {"name": "synthetic"}},
        "2": {
            "class_type": "SyntheticTextEncode",
            "inputs": {"text": "prompt", "clip": ["1", 0]},
        },
        "3": {
            "class_type": "SyntheticVideoLatent",
            "inputs": {"length": 81, "width": 832, "height": 480, "vae": ["1", 1]},
        },
        "4": {
            "class_type": "SyntheticSampler",
            "inputs": {
                "seed": 1,
                "positive": ["2", 0],
                "latent_image": ["3", 0],
            },
        },
        "5": {"class_type": "SyntheticSaver", "inputs": {"video": ["4", 0]}},
    }


def _mapping() -> WorkflowMapping:
    return WorkflowMapping(
        workflow_name="synthetic",
        positive_prompt=NodeInputRef(node_id="2", input_name="text"),
        video_latent=VideoLatentMapping(
            node_id="3",
            frame_input_name="length",
            width_input_name="width",
            height_input_name="height",
        ),
        sampler=SamplerMapping(node_id="4", seed_input_name="seed"),
    )


def _configure(services: Services, workflow: dict | None = None) -> None:
    services.settings.workflow_api_path.parent.mkdir(parents=True, exist_ok=True)
    services.settings.workflow_api_path.write_text(
        json.dumps(workflow or _workflow()), encoding="utf-8"
    )
    services.workflows.save_mapping(_mapping())


def _import_project(services: Services, sample_project: dict):
    return services.projects.import_from_text(json.dumps(sample_project))


def _history(prompt_id: str, filename: str = "clip_001.mp4") -> dict:
    return {
        prompt_id: {
            "status": {"completed": True},
            "outputs": {
                "5": {
                    "videos": [
                        {
                            "filename": filename,
                            "subfolder": "",
                            "type": "output",
                        }
                    ]
                }
            },
        }
    }


class FakeClient:
    def __init__(
        self,
        history: dict | None = None,
        queue: dict | None = None,
        interrupt_error: Exception | None = None,
    ):
        self.history = history or {}
        self.queue = queue or {}
        self.interrupt_error = interrupt_error
        self.interrupts = 0
        self.downloads: list[tuple[str, str, str, Path]] = []

    def get_history(self, prompt_id: str) -> dict:
        return self.history.get(prompt_id, {})

    def get_queue(self) -> dict:
        return self.queue

    def interrupt(self) -> None:
        self.interrupts += 1
        if self.interrupt_error is not None:
            raise self.interrupt_error

    def download_output(
        self, filename: str, subfolder: str, file_type: str, destination: Path
    ) -> Path:
        self.downloads.append((filename, subfolder, file_type, destination))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"video")
        return destination


def _retry_services(make_settings, tmp_path) -> Services:
    settings = make_settings(tmp_path).model_copy(
        update={"retry": RetrySection(max_attempts=2)}
    )
    return build_services(settings)


def _set_clip(
    services: Services, project_id: str, clip_id: str, **values: object
) -> None:
    assignments = ", ".join(f"{name} = ?" for name in values)
    with services.database.transaction() as connection:
        connection.execute(
            f"UPDATE clips SET {assignments} WHERE project_id = ? AND id = ?",
            (*values.values(), project_id, clip_id),
        )


def test_enqueue_marks_clip_queued(services: Services, sample_project: dict) -> None:
    _configure(services)
    project = _import_project(services, sample_project)

    job = services.renders.enqueue_clip(project.id, "clip_001")

    assert job.status is RenderJobStatus.QUEUED
    assert job.attempt == 1
    assert job.max_attempts == 1
    assert job.output_path is None
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.QUEUED
    assert clip.comfyui_prompt_id is None
    assert services.renders.get_active_job() is None


def test_enqueue_rejects_duplicate_open_job(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    services.renders.enqueue_clip(project.id, "clip_001")

    with pytest.raises(RenderQueueError, match="already active"):
        services.renders.enqueue_clip(project.id, "clip_001")


def test_enqueue_rejects_completed_clip(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    _set_clip(
        services,
        project.id,
        "clip_001",
        status=ClipStatus.COMPLETED.value,
        output_path="C:/outputs/clip_001.mp4",
    )

    with pytest.raises(RenderQueueError, match="already completed"):
        services.renders.enqueue_clip(project.id, "clip_001")


def test_enqueue_rejects_active_clip(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    _set_clip(services, project.id, "clip_001", status=ClipStatus.GENERATING.value)

    with pytest.raises(RenderQueueError, match="already active"):
        services.renders.enqueue_clip(project.id, "clip_001")


def test_enqueue_rejects_skipped_clip(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    _set_clip(services, project.id, "clip_001", status=ClipStatus.SKIPPED.value)

    with pytest.raises(RenderQueueError, match="skipped"):
        services.renders.enqueue_clip(project.id, "clip_001")


def test_enqueue_without_mapping_fails(
    services: Services, sample_project: dict
) -> None:
    project = _import_project(services, sample_project)

    with pytest.raises(RenderQueueError, match="mapping"):
        services.renders.enqueue_clip(project.id, "clip_001")


def test_enqueue_invalid_workflow_fails(
    services: Services, sample_project: dict
) -> None:
    workflow = _workflow()
    workflow["1"] = {"class_type": "LoadImage", "inputs": {"image": "input.png"}}
    _configure(services, workflow)
    project = _import_project(services, sample_project)

    with pytest.raises(RenderQueueError, match="cannot be queued"):
        services.renders.enqueue_clip(project.id, "clip_001")


def test_enqueue_pending_queues_all_pending(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)

    jobs = services.renders.enqueue_pending(project.id)

    assert [job.clip_id for job in jobs] == ["clip_001", "clip_002", "clip_003"]
    assert all(job.status is RenderJobStatus.QUEUED for job in jobs)
    clips = services.clips.list_clips(project.id)
    assert all(clip.status is ClipStatus.QUEUED for clip in clips)
    assert services.renders.enqueue_pending(project.id) == []


def test_claim_next_job_marks_submitting(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    services.renders.enqueue_clip(project.id, "clip_001")

    claimed = services.renders.claim_next_job()

    assert claimed is not None
    assert claimed.status is RenderJobStatus.SUBMITTING
    assert claimed.started_at is not None
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.GENERATING
    assert services.renders.claim_next_job() is None


def test_mark_running_sets_prompt_and_seed(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()

    running = services.renders.mark_running(job.id, "prompt-1", 12345)

    assert running.status is RenderJobStatus.RUNNING
    assert running.comfyui_prompt_id == "prompt-1"
    assert running.seed == 12345
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.comfyui_prompt_id == "prompt-1"


def test_update_progress_clamps_values(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()

    services.renders.update_progress(job.id, 0.4, "Sampling")
    updated = services.renders.get_job(job.id)
    assert updated is not None
    assert updated.progress == pytest.approx(0.4)
    assert updated.progress_text == "Sampling"

    services.renders.update_progress(job.id, 5.0, "Too much")
    clamped = services.renders.get_job(job.id)
    assert clamped is not None
    assert clamped.progress == pytest.approx(1.0)


def test_complete_job_verifies_output(
    services: Services, sample_project: dict, tmp_path: Path
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    output = tmp_path / "render.mp4"
    output.write_bytes(b"video")

    completed = services.renders.complete_job(job.id, output)

    assert completed.status is RenderJobStatus.COMPLETED
    assert completed.output_path == str(output.resolve())
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.COMPLETED
    assert clip.output_path == str(output.resolve())
    again = services.renders.complete_job(job.id, output)
    assert again.status is RenderJobStatus.COMPLETED


def test_complete_job_rejects_missing_output(
    services: Services, sample_project: dict, tmp_path: Path
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)

    with pytest.raises(RenderOutputError, match="does not exist"):
        services.renders.complete_job(job.id, tmp_path / "missing.mp4")

    current = services.renders.get_job(job.id)
    assert current is not None
    assert current.status is RenderJobStatus.RUNNING


def test_complete_job_rejects_empty_output(
    services: Services, sample_project: dict, tmp_path: Path
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    output = tmp_path / "empty.mp4"
    output.write_bytes(b"")

    with pytest.raises(RenderOutputError, match="empty"):
        services.renders.complete_job(job.id, output)


def test_complete_job_refuses_different_existing_output(
    services: Services, sample_project: dict, tmp_path: Path
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    existing = tmp_path / "existing.mp4"
    existing.write_bytes(b"old")
    new = tmp_path / "new.mp4"
    new.write_bytes(b"new")
    _set_clip(
        services,
        project.id,
        "clip_001",
        output_path=str(existing),
        status=ClipStatus.COMPLETED.value,
    )

    with pytest.raises(RenderOutputError, match="different output"):
        services.renders.complete_job(job.id, new)


def test_fail_job_auto_retries(make_settings, tmp_path: Path, sample_project: dict) -> None:
    services = _retry_services(make_settings, tmp_path)
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)

    retry = services.renders.fail_job(job.id, "execution error")

    assert retry.id != job.id
    assert retry.status is RenderJobStatus.QUEUED
    assert retry.attempt == 2
    failed = services.renders.get_job(job.id)
    assert failed is not None
    assert failed.status is RenderJobStatus.FAILED
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.QUEUED
    assert clip.error_message == "execution error"


def test_fail_job_never_auto_retries_oom(
    make_settings, tmp_path: Path, sample_project: dict
) -> None:
    services = _retry_services(make_settings, tmp_path)
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)

    failed = services.renders.fail_job(
        job.id, "CUDA error: out of memory", auto_retry=True
    )

    assert failed.id == job.id
    assert failed.status is RenderJobStatus.FAILED
    assert failed.error_message is not None
    assert "Lower the resolution" in failed.error_message
    assert services.renders.list_jobs(statuses=[RenderJobStatus.QUEUED]) == []
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.FAILED
    assert clip.error_message is not None
    assert "out of memory" in clip.error_message.casefold()


def test_oom_detection_helpers() -> None:
    assert is_out_of_memory_message("CUDA error: out of memory")
    assert is_out_of_memory_message("torch.OutOfMemoryError: CUDA OOM")
    assert is_out_of_memory_message("Allocation on device 0 failed")
    assert is_out_of_memory_message("OOM when allocating tensor")
    assert not is_out_of_memory_message("a room without a view")
    assert not is_out_of_memory_message("execution error")
    guided = add_oom_guidance("CUDA error: out of memory")
    assert "preserved" in guided
    assert add_oom_guidance("boom") == "boom"


def test_fail_job_without_retry_marks_clip_failed(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)

    failed = services.renders.fail_job(job.id, "boom", auto_retry=False)

    assert failed.status is RenderJobStatus.FAILED
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.FAILED
    assert clip.error_message == "boom"


def test_release_job_returns_to_queue(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()

    released = services.renders.release_job(job.id, "ComfyUI is down")

    assert released.status is RenderJobStatus.QUEUED
    assert released.attempt == 1
    assert released.error_message == "ComfyUI is down"
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.QUEUED


def test_cancel_queued_job(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")

    cancelled = services.renders.cancel_job(job.id)

    assert cancelled.status is RenderJobStatus.CANCELLED
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.PENDING
    assert clip.error_message is None


def test_cancel_active_job_requires_client(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)

    with pytest.raises(RenderQueueError, match="client"):
        services.renders.cancel_job(job.id)


def test_cancel_active_job_interrupts(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    client = FakeClient()

    cancelled = services.renders.cancel_job(job.id, client)

    assert cancelled.status is RenderJobStatus.CANCELLED
    assert client.interrupts == 1
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.CANCELLED


def test_cancel_active_job_interrupt_failure_keeps_job(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    client = FakeClient(interrupt_error=ComfyUIRequestError("interrupt failed"))

    with pytest.raises(ComfyUIRequestError):
        services.renders.cancel_job(job.id, client)

    current = services.renders.get_job(job.id)
    assert current is not None
    assert current.status is RenderJobStatus.RUNNING


def test_recover_completed_history_downloads_output(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    client = FakeClient(history=_history("prompt-1"))

    running = services.renders.recover_active_jobs(client)

    assert running == []
    recovered = services.renders.get_job(job.id)
    assert recovered is not None
    assert recovered.status is RenderJobStatus.COMPLETED
    assert recovered.output_path is not None
    assert Path(recovered.output_path).is_file()
    assert client.downloads[0][0] == "clip_001.mp4"
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.COMPLETED


def test_recover_running_job_still_in_queue(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    client = FakeClient(
        queue={"queue_running": [[1, "prompt-1", {}, {}, {}]]}
    )

    running = services.renders.recover_active_jobs(client)

    assert [item.id for item in running] == [job.id]
    current = services.renders.get_job(job.id)
    assert current is not None
    assert current.status is RenderJobStatus.RUNNING


def test_recover_unknown_prompt_interrupts_job(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    client = FakeClient()

    assert services.renders.recover_active_jobs(client) == []

    recovered = services.renders.get_job(job.id)
    assert recovered is not None
    assert recovered.status is RenderJobStatus.INTERRUPTED
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.FAILED


def test_recover_submitting_job_without_prompt(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()

    services.renders.recover_active_jobs(FakeClient())

    recovered = services.renders.get_job(job.id)
    assert recovered is not None
    assert recovered.status is RenderJobStatus.INTERRUPTED


def test_recover_unknown_prompt_auto_retries(
    make_settings, tmp_path: Path, sample_project: dict
) -> None:
    services = _retry_services(make_settings, tmp_path)
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)

    services.renders.recover_active_jobs(FakeClient())

    recovered = services.renders.get_job(job.id)
    assert recovered is not None
    assert recovered.status is RenderJobStatus.INTERRUPTED
    retries = services.renders.list_jobs(statuses=[RenderJobStatus.QUEUED])
    assert len(retries) == 1
    assert retries[0].attempt == 2
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.QUEUED


def test_retry_failed_job(services: Services, sample_project: dict) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    services.renders.fail_job(job.id, "boom", auto_retry=False)

    retry = services.renders.retry_job(job.id)

    assert retry.id != job.id
    assert retry.status is RenderJobStatus.QUEUED
    assert retry.attempt == 1
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.QUEUED


def test_retry_completed_job_is_rejected(
    services: Services, sample_project: dict, tmp_path: Path
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    output = tmp_path / "render.mp4"
    output.write_bytes(b"video")
    services.renders.complete_job(job.id, output)

    with pytest.raises(RenderQueueError, match="can be retried"):
        services.renders.retry_job(job.id)


def test_missing_job_errors(services: Services) -> None:
    assert services.renders.get_job(999) is None
    with pytest.raises(RenderJobNotFoundError):
        services.renders.retry_job(999)
    with pytest.raises(RenderJobNotFoundError):
        services.renders.cancel_job(999)


def test_output_destination_is_unique(
    services: Services, sample_project: dict
) -> None:
    project = _import_project(services, sample_project)

    first = services.renders.output_destination(
        project.id, "clip_001", "clip_001.mp4"
    )
    first.parent.mkdir(parents=True, exist_ok=True)
    first.write_bytes(b"video")
    second = services.renders.output_destination(
        project.id, "clip_001", "clip_001.mp4"
    )

    assert second.name == "clip_001_1.mp4"
    with pytest.raises(RenderOutputError, match="Unsupported"):
        services.renders.output_destination(
            project.id, "clip_001", "clip_001.png"
        )


def test_deleting_project_cascades_render_jobs(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    services.renders.enqueue_clip(project.id, "clip_001")

    services.projects.delete_project(project.id)

    with services.database.connect() as connection:
        count = connection.execute("SELECT COUNT(*) FROM render_jobs").fetchone()[0]
    assert count == 0


def test_output_helpers() -> None:
    entry = {
        "outputs": {
            "5": {
                "videos": [
                    {"filename": "b.webp", "subfolder": "", "type": "output"},
                    {"filename": "a.mp4", "subfolder": "", "type": "output"},
                ],
                "images": [
                    {"filename": "preview.png", "subfolder": "", "type": "temp"}
                ],
            }
        }
    }

    files = extract_output_files(entry)
    assert {file.filename for file in files} == {"a.mp4", "b.webp"}
    selected = select_video_output(files)
    assert selected is not None
    assert selected.filename == "a.mp4"
    assert select_video_output([]) is None
    assert prompt_in_queue({"queue_pending": [[1, "pid"]]}, "pid") is True
    assert prompt_in_queue({"queue_pending": [[1, "other"]]}, "pid") is False
    assert history_is_complete({"status": {"completed": True}}) is True
    assert history_is_complete({"outputs": {"5": {}}}) is True
    assert history_is_complete({}) is False


def test_history_failure_message() -> None:
    entry = {
        "status": {
            "status_str": "error",
            "messages": [
                [
                    "execution_error",
                    {
                        "node_id": "5",
                        "node_type": "KSampler",
                        "exception_message": "out of memory",
                    },
                ]
            ],
        }
    }

    message = history_failure_message(entry)

    assert message is not None
    assert "node 5" in message
    assert "KSampler" in message
    assert "out of memory" in message
    assert history_failure_message({}) is None
