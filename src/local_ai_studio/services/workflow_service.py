from __future__ import annotations

import copy
import json
import logging
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from local_ai_studio.core.config import AppSettings, save_settings
from local_ai_studio.core.errors import (
    WorkflowFileNotFoundError,
    WorkflowFormatError,
    WorkflowMappingError,
    WorkflowValidationError,
)
from local_ai_studio.models.clip import ClipRecord
from local_ai_studio.models.project import ProjectRecord
from local_ai_studio.models.workflow import (
    RenderRequest,
    WorkflowInputInfo,
    WorkflowInspection,
    WorkflowMapping,
    WorkflowNodeInfo,
    WorkflowValidationIssue,
    WorkflowValidationResult,
)
from local_ai_studio.services.comfyui_client import ComfyUIClient
from local_ai_studio.utils.paths import atomic_write_text
from local_ai_studio.utils.video import EXPERIMENTAL_MAX_FRAMES


@dataclass(frozen=True)
class PreparedWorkflow:
    workflow: dict[str, Any]
    request: RenderRequest
    effective_seed: int


class WorkflowService:
    def __init__(self, settings: AppSettings):
        self.settings = settings
        self.log = logging.getLogger(__name__)

    def client(self) -> ComfyUIClient:
        return ComfyUIClient(self.settings.comfyui.url)

    def load_workflow(self, path: Path | str | None = None) -> dict[str, Any]:
        if path is None:
            target = self.settings.workflow_api_path
        else:
            target = self.settings.resolve(Path(path))
        if not target.is_file():
            raise WorkflowFileNotFoundError(
                f"Workflow file not found: {target}. Export the ComfyUI workflow in API "
                "format and place it at this path."
            )
        try:
            raw = json.loads(target.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            raise WorkflowFileNotFoundError(f"Could not read {target}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise WorkflowFormatError(f"{target} is not valid JSON: {exc}") from exc
        return self._require_api_format(raw)

    def inspect_workflow(
        self,
        template: dict[str, Any] | None = None,
        path: Path | str | None = None,
    ) -> WorkflowInspection:
        workflow = template if template is not None else self.load_workflow(path)
        workflow = self._require_api_format(workflow)
        nodes: list[WorkflowNodeInfo] = []
        for node_id in sorted(workflow, key=_node_sort_key):
            node = workflow[node_id]
            inputs: list[WorkflowInputInfo] = []
            raw_inputs = node.get("inputs", {})
            for input_name in sorted(raw_inputs):
                value = raw_inputs[input_name]
                source = _link_source(value, set(workflow))
                inputs.append(
                    WorkflowInputInfo(
                        name=input_name,
                        value_preview=_preview(value),
                        value_type=_value_type(value),
                        is_linked=source is not None,
                        link_source=source,
                    )
                )
            nodes.append(
                WorkflowNodeInfo(
                    id=node_id,
                    class_type=node["class_type"],
                    inputs=inputs,
                )
            )
        return WorkflowInspection(nodes=nodes)

    def load_mapping(self, path: Path | str | None = None) -> WorkflowMapping | None:
        target = self._mapping_target(path)
        if not target.exists():
            return None
        try:
            raw = json.loads(target.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            raise WorkflowMappingError(f"Could not read {target}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise WorkflowMappingError(f"{target} is not valid JSON: {exc}") from exc
        try:
            return WorkflowMapping.model_validate(raw)
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
                for error in exc.errors()
            )
            raise WorkflowMappingError(f"Invalid workflow mapping in {target}: {details}") from exc

    def save_mapping(
        self,
        mapping: WorkflowMapping,
        path: Path | str | None = None,
    ) -> Path:
        target = self._mapping_target(path)
        atomic_write_text(target, mapping.model_dump_json(indent=2) + "\n")
        self.log.info("Saved workflow mapping to %s", target)
        return target

    def remember_workflow_path(self, path: Path | str) -> Path:
        self.settings.comfyui.workflow_api_path = Path(path)
        saved = save_settings(self.settings)
        self.log.info("Saved workflow path %s to %s", path, saved)
        return saved

    def validate(
        self,
        template: dict[str, Any],
        mapping: WorkflowMapping,
        *,
        width: int | None = None,
        height: int | None = None,
        frames: int | None = None,
    ) -> WorkflowValidationResult:
        try:
            workflow = self._require_api_format(template)
        except WorkflowFormatError as exc:
            return WorkflowValidationResult(
                issues=[_issue("error", str(exc))]
            )

        issues: list[WorkflowValidationIssue] = []
        node_ids = set(workflow)

        positive_node = self._check_node(
            workflow, mapping.positive_prompt.node_id, "Positive prompt", issues
        )
        if positive_node is not None:
            self._check_input(
                positive_node,
                mapping.positive_prompt.node_id,
                mapping.positive_prompt.input_name,
                "Positive prompt",
                "string",
                node_ids,
                issues,
            )

        negative_node = None
        if mapping.negative_prompt is not None:
            negative_node = self._check_node(
                workflow, mapping.negative_prompt.node_id, "Negative prompt", issues
            )
            if negative_node is not None:
                self._check_input(
                    negative_node,
                    mapping.negative_prompt.node_id,
                    mapping.negative_prompt.input_name,
                    "Negative prompt",
                    "string",
                    node_ids,
                    issues,
                )

        latent_node = self._check_node(
            workflow, mapping.video_latent.node_id, "Video latent", issues
        )
        if latent_node is not None:
            self._check_input(
                latent_node,
                mapping.video_latent.node_id,
                mapping.video_latent.frame_input_name,
                "Video latent frame count",
                "number",
                node_ids,
                issues,
            )
            if mapping.video_latent.width_input_name:
                self._check_input(
                    latent_node,
                    mapping.video_latent.node_id,
                    mapping.video_latent.width_input_name,
                    "Video latent width",
                    "number",
                    node_ids,
                    issues,
                )
            if mapping.video_latent.height_input_name:
                self._check_input(
                    latent_node,
                    mapping.video_latent.node_id,
                    mapping.video_latent.height_input_name,
                    "Video latent height",
                    "number",
                    node_ids,
                    issues,
                )

        sampler_node = self._check_node(
            workflow, mapping.sampler.node_id, "Sampler", issues
        )
        if sampler_node is not None:
            self._check_input(
                sampler_node,
                mapping.sampler.node_id,
                mapping.sampler.seed_input_name,
                "Sampler seed",
                "number",
                node_ids,
                issues,
            )

        if width is not None and (width <= 0 or width % 16 != 0):
            issues.append(
                _issue("error", f"Width {width} must be a positive multiple of 16.")
            )
        if height is not None and (height <= 0 or height % 16 != 0):
            issues.append(
                _issue("error", f"Height {height} must be a positive multiple of 16.")
            )
        if frames is not None and (frames <= 0 or (frames - 1) % 4 != 0):
            issues.append(
                _issue(
                    "error",
                    f"Frame count {frames} must be positive and follow the Wan pattern "
                    "4n+1 (61, 121, 181, 241).",
                )
            )
        elif frames is not None and frames > EXPERIMENTAL_MAX_FRAMES:
            issues.append(
                _issue(
                    "error",
                    f"Frame count {frames} exceeds the supported maximum of "
                    f"{EXPERIMENTAL_MAX_FRAMES} frames (10s at 24 fps). Split "
                    "longer scenes into shorter clips.",
                )
            )

        active: set[str] = set()
        if sampler_node is not None:
            active |= self._ancestors(workflow, mapping.sampler.node_id, node_ids)
            if (
                latent_node is not None
                and mapping.video_latent.node_id not in active
            ):
                issues.append(
                    _issue(
                        "error",
                        f"Video latent node {mapping.video_latent.node_id!r} is not "
                        f"connected to sampler node {mapping.sampler.node_id!r}.",
                        node_id=mapping.video_latent.node_id,
                    )
                )
        if latent_node is not None:
            active |= self._ancestors(workflow, mapping.video_latent.node_id, node_ids)

        if (
            positive_node is not None
            and mapping.positive_prompt.node_id not in active
        ):
            issues.append(
                _issue(
                    "error",
                    f"Positive prompt node {mapping.positive_prompt.node_id!r} is not "
                    "connected to the sampler or video latent path.",
                    node_id=mapping.positive_prompt.node_id,
                )
            )
        if (
            negative_node is not None
            and mapping.negative_prompt is not None
            and mapping.negative_prompt.node_id not in active
        ):
            issues.append(
                _issue(
                    "error",
                    f"Negative prompt node {mapping.negative_prompt.node_id!r} is not "
                    "connected to the sampler or video latent path.",
                    node_id=mapping.negative_prompt.node_id,
                )
            )

        for node_id in sorted(active, key=_node_sort_key):
            node = workflow.get(node_id)
            if node is None:
                continue
            class_type = str(node.get("class_type", ""))
            normalized_class = _normalize(class_type)
            if "loadimage" in normalized_class or "imageload" in normalized_class:
                issues.append(
                    _issue(
                        "error",
                        f"Node {node_id} ({class_type}) loads an image and is on the "
                        "active generation path. Pure text-to-video requires a workflow "
                        "with no image dependency.",
                        node_id=node_id,
                    )
                )
                continue
            for input_name, value in node.get("inputs", {}).items():
                normalized_input = _normalize(str(input_name))
                if "image" not in normalized_input or "latent" in normalized_input:
                    continue
                source = _link_source(value, node_ids)
                if source is not None or (
                    isinstance(value, str) and value.strip()
                ):
                    issues.append(
                        _issue(
                            "error",
                            f"Node {node_id} ({class_type}) has image input "
                            f"{input_name!r} on the active generation path. Pure "
                            "text-to-video requires no image input.",
                            node_id=node_id,
                            input_name=input_name,
                        )
                    )
                    break

        try:
            json.dumps(workflow, allow_nan=False)
        except (TypeError, ValueError) as exc:
            issues.append(
                _issue("error", f"The workflow cannot be serialized to strict JSON: {exc}")
            )

        return WorkflowValidationResult(issues=issues)

    def prepare_workflow(
        self,
        template: dict[str, Any],
        mapping: WorkflowMapping,
        request: RenderRequest,
    ) -> PreparedWorkflow:
        result = self.validate(
            template,
            mapping,
            width=request.width,
            height=request.height,
            frames=request.frames,
        )
        if not result.is_valid:
            raise WorkflowValidationError([issue.message for issue in result.errors])

        workflow = copy.deepcopy(template)
        _set_input(
            workflow,
            mapping.positive_prompt.node_id,
            mapping.positive_prompt.input_name,
            request.prompt,
        )
        if mapping.negative_prompt is not None:
            _set_input(
                workflow,
                mapping.negative_prompt.node_id,
                mapping.negative_prompt.input_name,
                request.negative_prompt,
            )
        elif request.negative_prompt:
            self.log.warning(
                "Negative prompt mapping is not configured; the clip negative prompt "
                "will not be applied."
            )

        _set_input(
            workflow,
            mapping.video_latent.node_id,
            mapping.video_latent.frame_input_name,
            request.frames,
        )
        if mapping.video_latent.width_input_name:
            _set_input(
                workflow,
                mapping.video_latent.node_id,
                mapping.video_latent.width_input_name,
                request.width,
            )
        if mapping.video_latent.height_input_name:
            _set_input(
                workflow,
                mapping.video_latent.node_id,
                mapping.video_latent.height_input_name,
                request.height,
            )

        effective_seed = (
            secrets.randbelow(2**32) if request.seed == -1 else request.seed
        )
        _set_input(
            workflow,
            mapping.sampler.node_id,
            mapping.sampler.seed_input_name,
            effective_seed,
        )
        return PreparedWorkflow(
            workflow=workflow,
            request=request,
            effective_seed=effective_seed,
        )

    def prepare_for_clip(
        self,
        template: dict[str, Any],
        mapping: WorkflowMapping,
        project: ProjectRecord,
        clip: ClipRecord,
        *,
        seed: int | None = None,
    ) -> PreparedWorkflow:
        request = RenderRequest(
            prompt=clip.prompt,
            negative_prompt=clip.negative_prompt,
            frames=clip.frames,
            width=project.width,
            height=project.height,
            seed=clip.seed if seed is None else seed,
        )
        return self.prepare_workflow(template, mapping, request)

    def _mapping_target(self, path: Path | str | None) -> Path:
        if path is None:
            return self.settings.workflow_mapping_path
        return self.settings.resolve(Path(path))

    @staticmethod
    def _require_api_format(raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict) or not raw:
            raise WorkflowFormatError(
                "The workflow must be a non-empty JSON object in ComfyUI API format "
                "(node id -> node). Use 'Save (API Format)' in ComfyUI."
            )
        for node_id, node in raw.items():
            if not isinstance(node_id, str) or not node_id.strip():
                raise WorkflowFormatError("Workflow node ids must be non-empty strings.")
            if not isinstance(node, dict):
                raise WorkflowFormatError(f"Workflow node {node_id!r} must be an object.")
            class_type = node.get("class_type")
            if not isinstance(class_type, str) or not class_type.strip():
                raise WorkflowFormatError(
                    f"Workflow node {node_id!r} has no class_type. Export the workflow "
                    "in API format."
                )
            if not isinstance(node.get("inputs", {}), dict):
                raise WorkflowFormatError(
                    f"Workflow node {node_id!r} inputs must be an object."
                )
        return raw

    @staticmethod
    def _check_node(
        workflow: dict[str, Any],
        node_id: str,
        label: str,
        issues: list[WorkflowValidationIssue],
    ) -> dict[str, Any] | None:
        node = workflow.get(node_id)
        if node is None:
            issues.append(
                _issue(
                    "error",
                    f"{label} node {node_id!r} does not exist in the workflow.",
                    node_id=node_id,
                )
            )
        return node

    def _check_input(
        self,
        node: dict[str, Any],
        node_id: str,
        input_name: str,
        label: str,
        expected: str,
        node_ids: set[str],
        issues: list[WorkflowValidationIssue],
    ) -> None:
        inputs = node.get("inputs", {})
        if input_name not in inputs:
            available = ", ".join(sorted(inputs)) or "(none)"
            issues.append(
                _issue(
                    "error",
                    f"{label} input {input_name!r} does not exist on node "
                    f"{node_id!r}. Available inputs: {available}.",
                    node_id=node_id,
                    input_name=input_name,
                )
            )
            return
        value = inputs[input_name]
        source = _link_source(value, node_ids)
        if source is not None:
            issues.append(
                _issue(
                    "error",
                    f"{label} input {node_id}.{input_name} is connected to node "
                    f"{source}; the app can only set literal inputs. Choose the node "
                    "that owns the literal value.",
                    node_id=node_id,
                    input_name=input_name,
                )
            )
            return
        if expected == "string" and not isinstance(value, str):
            issues.append(
                _issue(
                    "error",
                    f"{label} input {node_id}.{input_name} must be a string, found "
                    f"{_value_type(value)}.",
                    node_id=node_id,
                    input_name=input_name,
                )
            )
        elif expected == "number" and (
            isinstance(value, bool) or not isinstance(value, (int, float))
        ):
            issues.append(
                _issue(
                    "error",
                    f"{label} input {node_id}.{input_name} must be numeric, found "
                    f"{_value_type(value)}.",
                    node_id=node_id,
                    input_name=input_name,
                )
            )

    @staticmethod
    def _ancestors(
        workflow: dict[str, Any],
        start_node_id: str,
        node_ids: set[str],
    ) -> set[str]:
        ancestors: set[str] = set()
        pending = [start_node_id]
        while pending:
            node_id = pending.pop()
            if node_id in ancestors:
                continue
            ancestors.add(node_id)
            node = workflow.get(node_id)
            if node is None:
                continue
            inputs = node.get("inputs", {})
            for value in inputs.values():
                source = _link_source(value, node_ids)
                if source is not None and source not in ancestors:
                    pending.append(source)
        return ancestors


def _set_input(
    workflow: dict[str, Any],
    node_id: str,
    input_name: str,
    value: Any,
) -> None:
    inputs = workflow[node_id].setdefault("inputs", {})
    if not isinstance(inputs, dict):
        raise WorkflowValidationError(
            [f"Node {node_id!r} inputs are not an object."]
        )
    inputs[input_name] = value


def _link_source(value: Any, node_ids: set[str]) -> str | None:
    if (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], (str, int))
        and not isinstance(value[0], bool)
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    ):
        source = str(value[0])
        if source in node_ids:
            return source
    return None


def _normalize(text: str) -> str:
    return "".join(character for character in text.lower() if character.isalnum())


def _node_sort_key(node_id: str) -> tuple[int, Any]:
    return (0, int(node_id)) if node_id.isdigit() else (1, node_id)


def _preview(value: Any) -> str:
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            text = repr(value)
    text = text.replace("\n", " ")
    return text if len(text) <= 120 else f"{text[:117]}..."


def _value_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _issue(
    severity: Literal["error", "warning"],
    message: str,
    *,
    node_id: str | None = None,
    input_name: str | None = None,
) -> WorkflowValidationIssue:
    return WorkflowValidationIssue(
        severity=severity,
        message=message,
        node_id=node_id,
        input_name=input_name,
    )
