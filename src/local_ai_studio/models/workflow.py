from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class NodeRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: str = Field(min_length=1)


class NodeInputRef(NodeRef):
    input_name: str = Field(min_length=1)


class VideoLatentMapping(NodeRef):
    frame_input_name: str = Field(min_length=1)
    width_input_name: str | None = None
    height_input_name: str | None = None


class SamplerMapping(NodeRef):
    seed_input_name: str = Field(min_length=1)


class WorkflowMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow_name: str = ""
    positive_prompt: NodeInputRef
    negative_prompt: NodeInputRef | None = None
    video_latent: VideoLatentMapping
    sampler: SamplerMapping


class WorkflowInputInfo(BaseModel):
    name: str
    value_preview: str
    value_type: str
    is_linked: bool = False
    link_source: str | None = None


class WorkflowNodeInfo(BaseModel):
    id: str
    class_type: str
    inputs: list[WorkflowInputInfo]


class WorkflowInspection(BaseModel):
    nodes: list[WorkflowNodeInfo]


class WorkflowValidationIssue(BaseModel):
    severity: Literal["error", "warning"]
    message: str
    node_id: str | None = None
    input_name: str | None = None


class WorkflowValidationResult(BaseModel):
    issues: list[WorkflowValidationIssue] = Field(default_factory=list)

    @property
    def errors(self) -> list[WorkflowValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self) -> list[WorkflowValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "warning"]

    @property
    def is_valid(self) -> bool:
        return not self.errors


class RenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1)
    negative_prompt: str = ""
    frames: int = Field(gt=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    seed: int = Field(default=-1, ge=-1)
