from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from local_ai_studio.core.config import (
    AppSettings,
    ComfyUISection,
    DefaultsSection,
    FFmpegSection,
    load_settings,
    save_settings,
    settings_config_path,
)


def test_save_settings_round_trip(tmp_path: Path) -> None:
    config_path = tmp_path / "settings.yaml"
    settings = AppSettings(
        root_dir=tmp_path,
        comfyui=ComfyUISection(url="http://127.0.0.1:9000"),
    )

    saved = save_settings(settings, config_path)
    loaded = load_settings(config_path, root_dir=tmp_path)

    assert saved == config_path
    assert loaded.comfyui.url == "http://127.0.0.1:9000"
    assert loaded.defaults.width == 832
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert "root_dir" not in raw


def test_save_settings_preserves_unknown_keys(tmp_path: Path) -> None:
    config_path = tmp_path / "settings.yaml"
    config_path.write_text(
        "app:\n  extra: keep\nunknown_top: 5\n",
        encoding="utf-8",
    )

    save_settings(AppSettings(root_dir=tmp_path), config_path)

    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert raw["unknown_top"] == 5
    assert raw["app"]["extra"] == "keep"
    assert raw["app"]["name"] == "Local AI Studio"


def test_settings_config_path_uses_environment(
    tmp_path: Path, monkeypatch
) -> None:
    target = tmp_path / "custom.yaml"
    monkeypatch.setenv("LOCAL_AI_STUDIO_CONFIG", str(target))

    assert settings_config_path() == target


def test_comfyui_url_is_validated() -> None:
    with pytest.raises(ValidationError, match="http"):
        ComfyUISection(url="localhost:8188")
    assert (
        ComfyUISection(url=" https://127.0.0.1:8188 ").url
        == "https://127.0.0.1:8188"
    )


def test_generation_and_export_defaults() -> None:
    defaults = DefaultsSection()

    assert defaults.fps == 24
    assert defaults.export_fps == 30
    assert defaults.duration_seconds == 10.0
    assert defaults.width == 832
    assert defaults.height == 480


def test_default_dimensions_must_be_multiple_of_16() -> None:
    with pytest.raises(ValidationError, match="multiple of 16"):
        DefaultsSection(width=830)
    with pytest.raises(ValidationError, match="multiple of 16"):
        DefaultsSection(height=481)


def test_ffmpeg_settings_round_trip(tmp_path: Path) -> None:
    config_path = tmp_path / "settings.yaml"
    settings = AppSettings(
        root_dir=tmp_path,
        ffmpeg=FFmpegSection(
            executable="C:/tools/ffmpeg.exe",
            probe_executable="C:/tools/ffprobe.exe",
            timeout_seconds=120,
        ),
    )

    save_settings(settings, config_path)
    loaded = load_settings(config_path, root_dir=tmp_path)

    assert loaded.ffmpeg.executable == "C:/tools/ffmpeg.exe"
    assert loaded.ffmpeg.probe_executable == "C:/tools/ffprobe.exe"
    assert loaded.ffmpeg.timeout_seconds == 120
