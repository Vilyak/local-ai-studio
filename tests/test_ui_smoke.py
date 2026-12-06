from __future__ import annotations

import json
from pathlib import Path

import yaml
from streamlit.testing.v1 import AppTest

from local_ai_studio.services import build_services


def test_app_renders_all_pages(
    make_settings, sample_project: dict, tmp_path, monkeypatch
) -> None:
    settings = make_settings(tmp_path)
    services = build_services(settings)
    services.projects.import_from_text(json.dumps(sample_project))

    config_path = tmp_path / "settings.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "paths": {
                    "data_dir": str(settings.data_path),
                    "logs_dir": str(settings.logs_path),
                    "database_file": str(settings.database_path),
                    "projects_dir": str(settings.projects_path),
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCAL_AI_STUDIO_CONFIG", str(config_path))

    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path), default_timeout=30)
    app.run()
    assert not app.exception
    assert any(title.value == "Dashboard" for title in app.title)

    app.sidebar.radio[0].set_value("Projects").run()
    assert not app.exception
    assert any(title.value == "Projects" for title in app.title)

    app.sidebar.radio[0].set_value("Clips").run()
    assert not app.exception
    assert any(title.value == "Clips" for title in app.title)

    app.sidebar.radio[0].set_value("Queue").run()
    assert not app.exception
    assert any(title.value == "Render Queue" for title in app.title)

    app.sidebar.radio[0].set_value("Assembly").run()
    assert not app.exception
    assert any(title.value == "Assembly" for title in app.title)

    app.sidebar.radio[0].set_value("Workflow").run()
    assert not app.exception
    assert any(title.value == "Workflow" for title in app.title)

    app.sidebar.radio[0].set_value("Settings").run()
    assert not app.exception
    assert any(title.value == "Settings" for title in app.title)


def test_workflow_page_renders_mapping_form(
    make_settings, tmp_path, monkeypatch
) -> None:
    settings = make_settings(tmp_path)
    workflow = {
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
    }
    workflow_path = tmp_path / "workflow_api.json"
    workflow_path.write_text(json.dumps(workflow), encoding="utf-8")

    config_path = tmp_path / "settings.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "paths": {
                    "data_dir": str(settings.data_path),
                    "logs_dir": str(settings.logs_path),
                    "database_file": str(settings.database_path),
                    "projects_dir": str(settings.projects_path),
                },
                "comfyui": {
                    "workflow_api_path": str(workflow_path),
                    "workflow_mapping_path": str(tmp_path / "workflow_mapping.json"),
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCAL_AI_STUDIO_CONFIG", str(config_path))

    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path), default_timeout=30)
    app.run()
    app.sidebar.radio[0].set_value("Workflow").run()

    assert not app.exception
    assert any(title.value == "Workflow" for title in app.title)
    assert any(header.value == "Node mapping" for header in app.subheader)
