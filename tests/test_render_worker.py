from __future__ import annotations

import json
from pathlib import Path

from local_ai_studio.core.errors import (
    ComfyUIRejectedError,
    ComfyUIUnavailableError,
)
from local_ai_studio.models.clip import ClipStatus
from local_ai_studio.models.render import RenderJobStatus
from local_ai_studio.models.workflow import (
    NodeInputRef,
    SamplerMapping,
    VideoLatentMapping,
    WorkflowMapping,
)
from local_ai_studio.services import Services
from local_ai_studio.services.render_worker import RenderWorker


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


def _configure(services: Services) -> None:
    services.settings.workflow_api_path.parent.mkdir(parents=True, exist_ok=True)
    services.settings.workflow_api_path.write_text(
        json.dumps(_workflow()), encoding="utf-8"
    )
    services.workflows.save_mapping(_mapping())


def _import_project(services: Services, sample_project: dict):
    return services.projects.import_from_text(json.dumps(sample_project))


def _complete_history(prompt_ids: list[str], filename: str = "render.mp4") -> dict:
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
        for prompt_id in prompt_ids
    }


class WorkerClient:
    def __init__(
        self,
        history: dict | None = None,
        queue: dict | None = None,
        prompt_ids: list[str] | None = None,
        submit_error: Exception | None = None,
        interrupt_error: Exception | None = None,
    ):
        self.history = history or {}
        self.queue = queue or {}
        self.prompt_ids = list(prompt_ids or ["prompt-1"])
        self.submit_error = submit_error
        self.interrupt_error = interrupt_error
        self.submitted: list[dict] = []
        self.interrupts = 0
        self.downloads: list[tuple[str, str, str, Path]] = []

    def submit_prompt(self, prompt: dict, client_id: str | None = None) -> str:
        if self.submit_error is not None:
            raise self.submit_error
        index = len(self.submitted)
        prompt_id = (
            self.prompt_ids[index]
            if index < len(self.prompt_ids)
            else f"prompt-{index + 1}"
        )
        self.submitted.append(
            {"prompt": prompt, "client_id": client_id, "prompt_id": prompt_id}
        )
        return prompt_id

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


class FakeStream:
    def __init__(
        self,
        events: list[dict] | None = None,
        connect_error: Exception | None = None,
    ):
        self.events = list(events or [])
        self.connect_error = connect_error
        self.connected = False
        self.closed = False

    def connect(self) -> None:
        if self.connect_error is not None:
            raise self.connect_error
        self.connected = True

    def recv(self) -> dict | None:
        return self.events.pop(0) if self.events else None

    def close(self) -> None:
        self.closed = True


def _worker(
    services: Services,
    client: WorkerClient,
    stream: FakeStream | None = None,
    *,
    job_timeout: float = 30.0,
    grace_polls: int = 1,
) -> RenderWorker:
    active_stream = stream if stream is not None else FakeStream()
    return RenderWorker(
        services.renders,
        client_factory=lambda: client,
        event_stream_factory=lambda: active_stream,
        poll_interval=0.0,
        job_timeout=job_timeout,
        grace_polls=grace_polls,
    )


def test_worker_submits_and_completes(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    client = WorkerClient(history=_complete_history(["prompt-1"]))
    worker = _worker(services, client)

    assert worker.tick() is True

    submitted = client.submitted[0]["prompt"]
    assert submitted["2"]["inputs"]["text"] == (
        "A complete standalone English text-to-video prompt."
    )
    assert submitted["3"]["inputs"]["length"] == 241
    assert submitted["3"]["inputs"]["width"] == 832
    assert submitted["3"]["inputs"]["height"] == 480
    running = services.renders.get_job(job.id)
    assert running is not None
    assert running.status is RenderJobStatus.RUNNING
    assert running.comfyui_prompt_id == "prompt-1"
    assert running.seed is not None
    assert submitted["4"]["inputs"]["seed"] == running.seed

    assert worker.tick() is True

    completed = services.renders.get_job(job.id)
    assert completed is not None
    assert completed.status is RenderJobStatus.COMPLETED
    assert completed.output_path is not None
    assert Path(completed.output_path).is_file()
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.COMPLETED
    assert client.downloads


def test_worker_processes_jobs_sequentially(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    services.renders.enqueue_pending(project.id)
    client = WorkerClient(
        history=_complete_history(["p1", "p2", "p3"]),
        prompt_ids=["p1", "p2", "p3"],
    )
    worker = _worker(services, client)

    for _ in range(8):
        worker.tick()

    jobs = services.renders.list_jobs()
    assert len(jobs) == 3
    assert all(job.status is RenderJobStatus.COMPLETED for job in jobs)
    clips = services.clips.list_clips(project.id)
    assert all(clip.status is ClipStatus.COMPLETED for clip in clips)
    prompts = [item["prompt"]["2"]["inputs"]["text"] for item in client.submitted]
    assert prompts == [
        "A complete standalone English text-to-video prompt.",
        "The stickman looks up at the night sky.",
        "A neon city street at night.",
    ]


def test_worker_rejected_submission_fails_job(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    client = WorkerClient(submit_error=ComfyUIRejectedError("bad workflow"))
    worker = _worker(services, client)

    worker.tick()

    failed = services.renders.get_job(job.id)
    assert failed is not None
    assert failed.status is RenderJobStatus.FAILED
    assert "bad workflow" in (failed.error_message or "")
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.FAILED


def test_worker_unavailable_releases_job(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    client = WorkerClient(submit_error=ComfyUIUnavailableError("down"))
    worker = _worker(services, client)

    try:
        worker.tick()
    except ComfyUIUnavailableError:
        pass
    else:
        raise AssertionError("Expected ComfyUIUnavailableError")

    released = services.renders.get_job(job.id)
    assert released is not None
    assert released.status is RenderJobStatus.QUEUED
    assert "down" in (released.error_message or "")
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.QUEUED


def test_worker_execution_error_fails_job(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    client = WorkerClient(
        history={
            "prompt-1": {
                "status": {
                    "status_str": "error",
                    "messages": [
                        [
                            "execution_error",
                            {
                                "node_id": "4",
                                "node_type": "KSampler",
                                "exception_message": "out of memory",
                            },
                        ]
                    ],
                }
            }
        }
    )
    worker = _worker(services, client)

    worker.tick()
    worker.tick()

    failed = services.renders.get_job(job.id)
    assert failed is not None
    assert failed.status is RenderJobStatus.FAILED
    assert "out of memory" in (failed.error_message or "")
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.FAILED


def test_worker_ws_progress_and_error(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    client = WorkerClient(
        queue={"queue_running": [[1, "prompt-1", {}, {}, {}]]}
    )
    stream = FakeStream(
        events=[
            {
                "type": "progress",
                "data": {
                    "prompt_id": "prompt-1",
                    "value": 5,
                    "max": 10,
                    "node": "4",
                },
            },
            {
                "type": "execution_error",
                "data": {
                    "prompt_id": "prompt-1",
                    "node_id": "4",
                    "exception_message": "boom",
                },
            },
        ]
    )
    worker = _worker(services, client, stream)

    worker.tick()
    worker.tick()

    failed = services.renders.get_job(job.id)
    assert failed is not None
    assert failed.status is RenderJobStatus.FAILED
    assert failed.progress == 0.5
    assert stream.closed is True
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.FAILED


def test_worker_timeout_interrupts(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    client = WorkerClient(
        queue={"queue_running": [[1, "prompt-1", {}, {}, {}]]}
    )
    worker = _worker(services, client, job_timeout=0.0)

    worker.tick()
    worker.tick()

    failed = services.renders.get_job(job.id)
    assert failed is not None
    assert failed.status is RenderJobStatus.FAILED
    assert "timed out" in (failed.error_message or "")
    assert client.interrupts == 1


def test_worker_grace_missing_prompt(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    client = WorkerClient()
    worker = _worker(services, client, grace_polls=2)

    worker.tick()
    worker.tick()

    interrupted = services.renders.get_job(job.id)
    assert interrupted is not None
    assert interrupted.status is RenderJobStatus.INTERRUPTED
    assert "no longer knows" in (interrupted.error_message or "")
    clip = services.clips.get_clip(project.id, "clip_001")
    assert clip is not None
    assert clip.status is ClipStatus.FAILED


def test_worker_connect_failure_falls_back_to_polling(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    client = WorkerClient(history=_complete_history(["prompt-1"]))
    stream = FakeStream(connect_error=ComfyUIUnavailableError("no ws"))
    worker = _worker(services, client, stream)

    worker.tick()
    worker.tick()

    completed = services.renders.get_job(job.id)
    assert completed is not None
    assert completed.status is RenderJobStatus.COMPLETED
    assert stream.connected is False


def test_worker_recovers_active_job(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.renders.claim_next_job()
    services.renders.mark_running(job.id, "prompt-1", 1)
    client = WorkerClient(history=_complete_history(["prompt-1"]))
    worker = _worker(services, client)

    assert worker.tick() is False

    completed = services.renders.get_job(job.id)
    assert completed is not None
    assert completed.status is RenderJobStatus.COMPLETED
    assert client.submitted == []
    assert client.downloads


def test_worker_missing_mapping_fails_job(
    services: Services, sample_project: dict
) -> None:
    _configure(services)
    project = _import_project(services, sample_project)
    job = services.renders.enqueue_clip(project.id, "clip_001")
    services.settings.workflow_mapping_path.unlink()
    worker = _worker(services, WorkerClient())

    worker.tick()

    failed = services.renders.get_job(job.id)
    assert failed is not None
    assert failed.status is RenderJobStatus.FAILED
    assert "mapping" in (failed.error_message or "")


def test_worker_start_and_stop(
    services: Services, sample_project: dict
) -> None:
    client = WorkerClient()
    worker = _worker(services, client)
    worker.poll_interval = 0.01

    assert worker.start() is True
    assert worker.start() is False
    assert worker.is_running is True
    assert worker.stop() is True
    assert worker.is_running is False
