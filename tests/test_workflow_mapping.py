from __future__ import annotations

import json

import pytest

from local_ai_studio.core.config import AppSettings, load_settings
from local_ai_studio.core.errors import (
    WorkflowFileNotFoundError,
    WorkflowFormatError,
    WorkflowValidationError,
)
from local_ai_studio.models.workflow import (
    NodeInputRef,
    RenderRequest,
    SamplerMapping,
    VideoLatentMapping,
    WorkflowMapping,
)
from local_ai_studio.services import Services
from local_ai_studio.services.workflow_service import WorkflowService


def make_workflow() -> dict:
    return {
        "1": {
            "class_type": "SyntheticCheckpointLoader",
            "inputs": {"ckpt_name": "synthetic.safetensors"},
        },
        "2": {
            "class_type": "SyntheticTextEncode",
            "inputs": {"text": "a prompt", "clip": ["1", 1]},
        },
        "3": {
            "class_type": "SyntheticTextEncode",
            "inputs": {"text": "low quality", "clip": ["1", 1]},
        },
        "4": {
            "class_type": "SyntheticVideoLatent",
            "inputs": {
                "width": 832,
                "height": 480,
                "length": 81,
                "batch_size": 1,
                "vae": ["1", 2],
            },
        },
        "5": {
            "class_type": "SyntheticSampler",
            "inputs": {
                "seed": 42,
                "steps": 20,
                "cfg": 5.0,
                "model": ["1", 0],
                "positive": ["2", 0],
                "negative": ["3", 0],
                "latent_image": ["4", 0],
            },
        },
        "6": {
            "class_type": "SyntheticVideoDecoder",
            "inputs": {"samples": ["5", 0], "vae": ["1", 2]},
        },
        "7": {
            "class_type": "SyntheticVideoSaver",
            "inputs": {"video": ["6", 0], "filename_prefix": "clip"},
        },
    }


def make_mapping() -> WorkflowMapping:
    return WorkflowMapping(
        workflow_name="synthetic_t2v",
        positive_prompt=NodeInputRef(node_id="2", input_name="text"),
        negative_prompt=NodeInputRef(node_id="3", input_name="text"),
        video_latent=VideoLatentMapping(
            node_id="4",
            frame_input_name="length",
            width_input_name="width",
            height_input_name="height",
        ),
        sampler=SamplerMapping(node_id="5", seed_input_name="seed"),
    )


def _service(settings: AppSettings) -> WorkflowService:
    return WorkflowService(settings)


def _messages(result) -> str:
    return " ".join(issue.message for issue in result.issues)


def test_remember_workflow_path_persists(
    settings: AppSettings, tmp_path, monkeypatch
) -> None:
    config_path = tmp_path / "settings.yaml"
    monkeypatch.setenv("LOCAL_AI_STUDIO_CONFIG", str(config_path))
    service = _service(settings)
    target = tmp_path / "custom_workflow.json"

    saved = service.remember_workflow_path(target)

    assert saved == config_path
    loaded = load_settings(config_path, root_dir=tmp_path)
    assert loaded.comfyui.workflow_api_path == target


def test_inspect_workflow_reports_links_and_values(settings: AppSettings) -> None:
    inspection = _service(settings).inspect_workflow(make_workflow())

    assert [node.id for node in inspection.nodes] == ["1", "2", "3", "4", "5", "6", "7"]
    sampler = next(node for node in inspection.nodes if node.id == "5")
    positive = next(item for item in sampler.inputs if item.name == "positive")
    seed = next(item for item in sampler.inputs if item.name == "seed")
    assert positive.is_linked is True
    assert positive.link_source == "2"
    assert positive.value_type == "list"
    assert seed.is_linked is False
    assert seed.value_type == "number"
    assert seed.value_preview == "42"


def test_valid_mapping_passes(settings: AppSettings) -> None:
    result = _service(settings).validate(
        make_workflow(), make_mapping(), width=832, height=480, frames=81
    )

    assert result.is_valid
    assert result.errors == []


def test_missing_node_is_reported(settings: AppSettings) -> None:
    mapping = make_mapping().model_copy(
        update={"sampler": SamplerMapping(node_id="99", seed_input_name="seed")}
    )

    result = _service(settings).validate(make_workflow(), mapping)

    assert not result.is_valid
    assert "Sampler node '99' does not exist" in _messages(result)


def test_missing_input_lists_available_inputs(settings: AppSettings) -> None:
    mapping = make_mapping().model_copy(
        update={
            "positive_prompt": NodeInputRef(node_id="2", input_name="missing_input")
        }
    )

    result = _service(settings).validate(make_workflow(), mapping)

    assert not result.is_valid
    assert "Available inputs: clip, text" in _messages(result)


def test_linked_input_is_rejected(settings: AppSettings) -> None:
    mapping = make_mapping().model_copy(
        update={"positive_prompt": NodeInputRef(node_id="5", input_name="positive")}
    )

    result = _service(settings).validate(make_workflow(), mapping)

    assert not result.is_valid
    assert "connected to node 2" in _messages(result)


def test_wrong_literal_type_is_rejected(settings: AppSettings) -> None:
    mapping = make_mapping().model_copy(
        update={"positive_prompt": NodeInputRef(node_id="5", input_name="steps")}
    )

    result = _service(settings).validate(make_workflow(), mapping)

    assert not result.is_valid
    assert "must be a string, found number" in _messages(result)


def test_latent_must_be_connected_to_sampler(settings: AppSettings) -> None:
    template = make_workflow()
    del template["5"]["inputs"]["latent_image"]

    result = _service(settings).validate(template, make_mapping())

    assert not result.is_valid
    assert "not connected to sampler" in _messages(result)


def test_prompt_node_must_be_on_active_path(settings: AppSettings) -> None:
    template = make_workflow()
    del template["5"]["inputs"]["positive"]

    result = _service(settings).validate(template, make_mapping())

    assert not result.is_valid
    assert "not connected to the sampler or video latent path" in _messages(result)


def test_image_loader_on_active_path_is_rejected(settings: AppSettings) -> None:
    template = make_workflow()
    template["8"] = {"class_type": "LoadImage", "inputs": {"image": "frame.png"}}
    template["4"]["inputs"]["image"] = ["8", 0]

    result = _service(settings).validate(template, make_mapping())

    assert not result.is_valid
    assert "loads an image and is on the active generation path" in _messages(result)


def test_disconnected_image_loader_is_ignored(settings: AppSettings) -> None:
    template = make_workflow()
    template["8"] = {"class_type": "LoadImage", "inputs": {"image": "frame.png"}}

    result = _service(settings).validate(template, make_mapping())

    assert result.is_valid


def test_image_literal_on_active_path_is_rejected(settings: AppSettings) -> None:
    template = make_workflow()
    template["4"]["inputs"]["image"] = "frame.png"

    result = _service(settings).validate(template, make_mapping())

    assert not result.is_valid
    assert "has image input 'image' on the active generation path" in _messages(result)


def test_empty_optional_image_input_is_ignored(settings: AppSettings) -> None:
    template = make_workflow()
    template["4"]["inputs"]["image"] = ""

    result = _service(settings).validate(template, make_mapping())

    assert result.is_valid


def test_dimensions_and_frames_are_validated(settings: AppSettings) -> None:
    result = _service(settings).validate(
        make_workflow(), make_mapping(), width=830, height=481, frames=80
    )

    messages = _messages(result)
    assert "multiple of 16" in messages
    assert "4n+1" in messages


def test_frames_above_experimental_max_are_rejected(
    settings: AppSettings,
) -> None:
    result = _service(settings).validate(
        make_workflow(), make_mapping(), frames=361
    )

    messages = _messages(result)
    assert not result.is_valid
    assert "exceeds the supported maximum" in messages


def test_prepare_workflow_substitutes_values(settings: AppSettings) -> None:
    template = make_workflow()
    request = RenderRequest(
        prompt="new prompt",
        negative_prompt="new negative",
        frames=121,
        width=512,
        height=288,
        seed=7,
    )

    prepared = _service(settings).prepare_workflow(template, make_mapping(), request)

    assert prepared.workflow["2"]["inputs"]["text"] == "new prompt"
    assert prepared.workflow["3"]["inputs"]["text"] == "new negative"
    assert prepared.workflow["4"]["inputs"]["length"] == 121
    assert prepared.workflow["4"]["inputs"]["width"] == 512
    assert prepared.workflow["4"]["inputs"]["height"] == 288
    assert prepared.workflow["5"]["inputs"]["seed"] == 7
    assert prepared.effective_seed == 7
    assert template["2"]["inputs"]["text"] == "a prompt"


def test_prepare_workflow_randomizes_seed(settings: AppSettings) -> None:
    request = RenderRequest(
        prompt="prompt",
        frames=81,
        width=832,
        height=480,
        seed=-1,
    )

    prepared = _service(settings).prepare_workflow(make_workflow(), make_mapping(), request)

    assert 0 <= prepared.effective_seed < 2**32
    assert prepared.workflow["5"]["inputs"]["seed"] == prepared.effective_seed


def test_prepare_workflow_rejects_invalid_request(settings: AppSettings) -> None:
    request = RenderRequest(
        prompt="prompt",
        frames=80,
        width=832,
        height=480,
        seed=1,
    )

    with pytest.raises(WorkflowValidationError, match="4n\\+1"):
        _service(settings).prepare_workflow(make_workflow(), make_mapping(), request)


def test_mapping_roundtrip(settings: AppSettings) -> None:
    service = _service(settings)
    mapping = make_mapping()

    path = service.save_mapping(mapping)

    assert path == settings.workflow_mapping_path
    assert service.load_mapping() == mapping


def test_load_workflow_errors(settings: AppSettings) -> None:
    service = _service(settings)
    with pytest.raises(WorkflowFileNotFoundError):
        service.load_workflow("missing.json")

    invalid = settings.root_dir / "invalid.json"
    invalid.write_text("{not json", encoding="utf-8")
    with pytest.raises(WorkflowFormatError, match="not valid JSON"):
        service.load_workflow(invalid)

    wrong_format = settings.root_dir / "ui_format.json"
    wrong_format.write_text(json.dumps({"nodes": [], "links": []}), encoding="utf-8")
    with pytest.raises(WorkflowFormatError, match="must be an object"):
        service.load_workflow(wrong_format)

    empty = settings.root_dir / "empty.json"
    empty.write_text("{}", encoding="utf-8")
    with pytest.raises(WorkflowFormatError, match="API format"):
        service.load_workflow(empty)


def test_prepare_for_clip_uses_project_and_clip(
    services: Services, sample_project: dict
) -> None:
    project = services.projects.import_from_text(json.dumps(sample_project))
    clip = services.clips.get_clip(project.id, "clip_002")
    assert clip is not None

    prepared = services.workflows.prepare_for_clip(
        make_workflow(), make_mapping(), project, clip
    )

    assert prepared.request.frames == 241
    assert prepared.request.width == 832
    assert prepared.request.height == 480
    assert prepared.workflow["2"]["inputs"]["text"] == clip.prompt
    assert prepared.workflow["5"]["inputs"]["seed"] == 42
    assert prepared.effective_seed == 42


def test_inspect_invalid_workflow_raises(settings: AppSettings) -> None:
    with pytest.raises(WorkflowFormatError):
        _service(settings).inspect_workflow({})
