from __future__ import annotations

from pathlib import Path

import streamlit as st
from pydantic import ValidationError

from local_ai_studio.core.errors import (
    ComfyUIError,
    WorkflowError,
    WorkflowFileNotFoundError,
    WorkflowMappingError,
)
from local_ai_studio.models.workflow import (
    NodeInputRef,
    SamplerMapping,
    VideoLatentMapping,
    WorkflowInspection,
    WorkflowMapping,
)
from local_ai_studio.services import Services
from local_ai_studio.utils.validation import format_validation_errors
from local_ai_studio.utils.video import compute_frames

NODE_PLACEHOLDER = "(select node)"
INPUT_PLACEHOLDER = "(select input)"
OPTIONAL_PLACEHOLDER = "(not mapped)"


def render(services: Services) -> None:
    st.title("Workflow")
    _render_connection(services)
    st.divider()

    settings = services.settings
    st.subheader("Workflow file")
    path_text = st.text_input(
        "API-format workflow path",
        value=str(settings.comfyui.workflow_api_path),
        help=(
            "Absolute path or a path relative to the app folder. Export the workflow "
            "from ComfyUI with 'Save (API Format)'."
        ),
    )
    st.caption(
        "Saving the mapping also stores this path in settings.yaml so the render "
        "queue uses the same workflow."
    )
    if not path_text.strip():
        st.info("Enter the path to a ComfyUI API-format workflow JSON file.")
        return
    try:
        template = services.workflows.load_workflow(path_text)
    except WorkflowFileNotFoundError as exc:
        st.info(str(exc))
        return
    except WorkflowError as exc:
        st.error(str(exc))
        return
    try:
        inspection = services.workflows.inspect_workflow(template)
    except WorkflowError as exc:
        st.error(str(exc))
        return

    st.success(
        f"Loaded {len(template)} nodes from "
        f"{services.settings.resolve(Path(path_text))}."
    )
    _render_nodes(inspection)
    st.divider()
    _render_mapping(services, template, inspection, path_text)


def _render_connection(services: Services) -> None:
    st.subheader("ComfyUI")
    st.caption(f"Configured URL: {services.settings.comfyui.url}")
    if st.button("Test connection", key="wf_test_connection"):
        try:
            stats = services.workflows.client().test_connection()
        except (ComfyUIError, ValueError) as exc:
            st.session_state.pop("wf_connection_stats", None)
            st.session_state["wf_connection_error"] = str(exc)
        else:
            st.session_state["wf_connection_stats"] = stats
            st.session_state.pop("wf_connection_error", None)

    error = st.session_state.get("wf_connection_error")
    if error:
        st.error(error)
    stats = st.session_state.get("wf_connection_stats")
    if isinstance(stats, dict):
        st.success("Connected to ComfyUI.")
        system = stats.get("system")
        if isinstance(system, dict):
            st.write(
                f"ComfyUI version: {system.get('comfyui_version', 'unknown')} | "
                f"Python: {system.get('python_version', 'unknown')}"
            )
        devices = stats.get("devices")
        if isinstance(devices, list):
            for device in devices:
                if isinstance(device, dict):
                    st.write(
                        f"Device: {device.get('name', 'unknown')} "
                        f"({device.get('type', 'unknown')})"
                    )


def _render_nodes(inspection: WorkflowInspection) -> None:
    with st.expander(f"Inspect workflow nodes ({len(inspection.nodes)})"):
        rows = []
        for node in inspection.nodes:
            for item in node.inputs:
                rows.append(
                    {
                        "Node": node.id,
                        "Class": node.class_type,
                        "Input": item.name,
                        "Type": item.value_type,
                        "Value": item.value_preview,
                        "Linked from": item.link_source or "",
                    }
                )
        if rows:
            st.dataframe(rows, use_container_width=True, hide_index=True)
        else:
            st.caption("No node inputs found.")


def _render_mapping(
    services: Services,
    template: dict,
    inspection: WorkflowInspection,
    path_text: str,
) -> None:
    st.subheader("Node mapping")
    st.caption(
        "Map only literal inputs. Inputs connected to other nodes cannot be overwritten "
        "by the app; validation reports them."
    )
    try:
        existing = services.workflows.load_mapping()
    except WorkflowMappingError as exc:
        st.warning(f"The saved mapping could not be loaded: {exc}")
        existing = None
    st.caption(f"Mapping file: {services.settings.workflow_mapping_path}")

    node_ids = [node.id for node in inspection.nodes]
    if not node_ids:
        st.info("The workflow has no nodes.")
        return
    if existing is not None:
        _warn_missing_nodes(existing, node_ids)

    workflow_name = st.text_input(
        "Mapping name",
        value=existing.workflow_name if existing is not None else "",
        key="wf_name",
    )

    st.markdown("**Positive prompt**")
    pos_node = _select_node(
        "Positive prompt node",
        inspection,
        existing.positive_prompt.node_id if existing is not None else None,
        "wf_pos_node",
    )
    pos_input = _select_input(
        "Positive prompt input",
        inspection,
        pos_node,
        existing.positive_prompt.input_name if existing is not None else None,
        f"wf_pos_input_{pos_node}",
    )

    st.markdown("**Negative prompt**")
    neg_enabled = st.checkbox(
        "Map negative prompt input",
        value=existing is not None and existing.negative_prompt is not None,
        key="wf_neg_enabled",
    )
    neg_node = None
    neg_input = None
    if neg_enabled:
        neg_node = _select_node(
            "Negative prompt node",
            inspection,
            existing.negative_prompt.node_id
            if existing is not None and existing.negative_prompt is not None
            else None,
            "wf_neg_node",
        )
        neg_input = _select_input(
            "Negative prompt input",
            inspection,
            neg_node,
            existing.negative_prompt.input_name
            if existing is not None and existing.negative_prompt is not None
            else None,
            f"wf_neg_input_{neg_node}",
        )

    st.markdown("**Video latent**")
    latent_node = _select_node(
        "Video latent node",
        inspection,
        existing.video_latent.node_id if existing is not None else None,
        "wf_latent_node",
    )
    frame_input = _select_input(
        "Frame count input",
        inspection,
        latent_node,
        existing.video_latent.frame_input_name if existing is not None else None,
        f"wf_frame_input_{latent_node}",
    )
    width_input = _select_optional_input(
        "Width input",
        inspection,
        latent_node,
        existing.video_latent.width_input_name if existing is not None else None,
        f"wf_width_input_{latent_node}",
    )
    height_input = _select_optional_input(
        "Height input",
        inspection,
        latent_node,
        existing.video_latent.height_input_name if existing is not None else None,
        f"wf_height_input_{latent_node}",
    )

    st.markdown("**Sampler**")
    sampler_node = _select_node(
        "Sampler node",
        inspection,
        existing.sampler.node_id if existing is not None else None,
        "wf_sampler_node",
    )
    seed_input = _select_input(
        "Seed input",
        inspection,
        sampler_node,
        existing.sampler.seed_input_name if existing is not None else None,
        f"wf_seed_input_{sampler_node}",
    )

    required_ready = all(
        [
            pos_node is not None,
            pos_input is not None,
            latent_node is not None,
            frame_input is not None,
            sampler_node is not None,
            seed_input is not None,
        ]
    )
    if neg_enabled:
        required_ready = required_ready and neg_node is not None and neg_input is not None

    validate_clicked = st.button(
        "Validate mapping",
        type="primary",
        disabled=not required_ready,
        key="wf_validate",
    )
    save_clicked = st.button(
        "Save mapping",
        disabled=not required_ready,
        key="wf_save",
    )

    if validate_clicked or save_clicked:
        try:
            mapping = WorkflowMapping(
                workflow_name=workflow_name,
                positive_prompt=NodeInputRef(node_id=pos_node, input_name=pos_input),
                negative_prompt=(
                    NodeInputRef(node_id=neg_node, input_name=neg_input)
                    if neg_enabled
                    else None
                ),
                video_latent=VideoLatentMapping(
                    node_id=latent_node,
                    frame_input_name=frame_input,
                    width_input_name=width_input,
                    height_input_name=height_input,
                ),
                sampler=SamplerMapping(node_id=sampler_node, seed_input_name=seed_input),
            )
        except ValidationError as exc:
            for message in format_validation_errors(exc):
                st.error(message)
        else:
            frames = compute_frames(
                services.settings.defaults.duration_seconds,
                services.settings.defaults.fps,
            )
            result = services.workflows.validate(
                template,
                mapping,
                width=services.settings.defaults.width,
                height=services.settings.defaults.height,
                frames=frames,
            )
            st.session_state["wf_validation"] = (str(path_text), result)
            if save_clicked:
                if result.is_valid:
                    path = services.workflows.save_mapping(mapping)
                    _remember_workflow_path(services, path_text)
                    st.success(f"Saved mapping to {path}.")
                else:
                    st.error("The mapping has errors and was not saved.")
            elif result.is_valid:
                st.success("Mapping is valid.")
            else:
                st.error("The mapping has errors.")

    _render_validation(str(path_text))


def _render_validation(path_text: str) -> None:
    stored = st.session_state.get("wf_validation")
    if not stored:
        return
    stored_path, result = stored
    if stored_path != path_text:
        return
    for issue in result.issues:
        prefix = "Error" if issue.severity == "error" else "Warning"
        location = ""
        if issue.node_id:
            location = f" (node {issue.node_id}"
            if issue.input_name:
                location += f", input {issue.input_name}"
            location += ")"
        st.write(f"- **{prefix}:** {issue.message}{location}")


def _remember_workflow_path(services: Services, path_text: str) -> None:
    try:
        saved = services.workflows.remember_workflow_path(Path(path_text.strip()))
    except (OSError, ValueError) as exc:
        st.warning(
            "The mapping was saved, but the workflow path could not be written to "
            f"settings: {exc}"
        )
    else:
        st.caption(f"Saved workflow path in {saved}.")


def _warn_missing_nodes(mapping: WorkflowMapping, node_ids: list[str]) -> None:
    node_set = set(node_ids)
    refs = [
        ("positive prompt", mapping.positive_prompt.node_id),
        (
            "negative prompt",
            mapping.negative_prompt.node_id if mapping.negative_prompt else None,
        ),
        ("video latent", mapping.video_latent.node_id),
        ("sampler", mapping.sampler.node_id),
    ]
    missing = [f"{label} ({node_id})" for label, node_id in refs if node_id not in node_set]
    if missing:
        st.warning("The saved mapping references nodes that are not in this workflow: "
                   + ", ".join(missing))


def _select_node(
    label: str,
    inspection: WorkflowInspection,
    current: str | None,
    key: str,
) -> str | None:
    node_ids = [node.id for node in inspection.nodes]
    options = [NODE_PLACEHOLDER, *node_ids]
    index = options.index(current) if current in node_ids else 0
    selected = st.selectbox(
        label,
        options,
        index=index,
        key=key,
        format_func=lambda value: value
        if value == NODE_PLACEHOLDER
        else f"{value} · {_class_type(inspection, value)}",
    )
    return None if selected == NODE_PLACEHOLDER else selected


def _select_input(
    label: str,
    inspection: WorkflowInspection,
    node_id: str | None,
    current: str | None,
    key: str,
) -> str | None:
    if node_id is None:
        st.selectbox(label, [INPUT_PLACEHOLDER], disabled=True, key=key)
        return None
    names = _input_names(inspection, node_id)
    options = [INPUT_PLACEHOLDER, *names]
    if current is not None and current not in options:
        options.append(current)
    index = options.index(current) if current in options else 0
    selected = st.selectbox(
        label,
        options,
        index=index,
        key=key,
        format_func=lambda value: _format_input(inspection, node_id, value),
    )
    return None if selected == INPUT_PLACEHOLDER else selected


def _select_optional_input(
    label: str,
    inspection: WorkflowInspection,
    node_id: str | None,
    current: str | None,
    key: str,
) -> str | None:
    if node_id is None:
        st.selectbox(label, [OPTIONAL_PLACEHOLDER], disabled=True, key=key)
        return None
    names = _input_names(inspection, node_id)
    options = [OPTIONAL_PLACEHOLDER, *names]
    if current is not None and current not in options:
        options.append(current)
    index = options.index(current) if current in options else 0
    selected = st.selectbox(
        label,
        options,
        index=index,
        key=key,
        format_func=lambda value: value
        if value == OPTIONAL_PLACEHOLDER
        else _format_input(inspection, node_id, value),
    )
    return None if selected == OPTIONAL_PLACEHOLDER else selected


def _class_type(inspection: WorkflowInspection, node_id: str) -> str:
    for node in inspection.nodes:
        if node.id == node_id:
            return node.class_type
    return "unknown"


def _input_names(inspection: WorkflowInspection, node_id: str) -> list[str]:
    for node in inspection.nodes:
        if node.id == node_id:
            return [item.name for item in node.inputs]
    return []


def _format_input(inspection: WorkflowInspection, node_id: str, name: str) -> str:
    if name in {INPUT_PLACEHOLDER, OPTIONAL_PLACEHOLDER}:
        return name
    for node in inspection.nodes:
        if node.id != node_id:
            continue
        for item in node.inputs:
            if item.name == name:
                if item.link_source is not None:
                    return f"{name} (linked: {item.link_source})"
                return f"{name} ({item.value_type})"
    return name
