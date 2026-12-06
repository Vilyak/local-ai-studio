from __future__ import annotations


class LocalAIStudioError(Exception):
    """Base class for application errors with readable messages."""


class ProjectImportError(LocalAIStudioError):
    def __init__(self, messages: list[str]):
        self.messages = messages
        super().__init__("\n".join(messages))


class ProjectAlreadyExistsError(LocalAIStudioError):
    pass


class ProjectNotFoundError(LocalAIStudioError):
    pass


class ClipNotFoundError(LocalAIStudioError):
    pass


class ClipEditError(LocalAIStudioError):
    pass


class ExportError(LocalAIStudioError):
    pass


class ComfyUIError(LocalAIStudioError):
    pass


class ComfyUIUnavailableError(ComfyUIError):
    pass


class ComfyUIRequestError(ComfyUIError):
    pass


class ComfyUIRejectedError(ComfyUIError):
    def __init__(
        self,
        message: str,
        *,
        node_errors: object = None,
        technical_details: object = None,
    ):
        self.node_errors = node_errors
        self.technical_details = technical_details
        super().__init__(message)


class WorkflowError(LocalAIStudioError):
    pass


class WorkflowFileNotFoundError(WorkflowError):
    pass


class WorkflowFormatError(WorkflowError):
    pass


class WorkflowMappingError(WorkflowError):
    pass


class WorkflowValidationError(WorkflowError):
    def __init__(self, messages: list[str]):
        self.messages = messages
        super().__init__("\n".join(messages))


class RenderError(LocalAIStudioError):
    pass


class RenderQueueError(RenderError):
    pass


class RenderJobNotFoundError(RenderError):
    pass


class RenderOutputError(RenderError):
    pass


class AssemblyError(LocalAIStudioError):
    pass
