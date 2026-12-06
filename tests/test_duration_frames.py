from __future__ import annotations

import pytest

from local_ai_studio.utils.video import (
    DURATION_PRESETS,
    EXPERIMENTAL_MAX_FRAMES,
    NATIVE_MAX_FRAMES,
    FrameCalculationError,
    compute_frames,
    is_long_clip,
)


@pytest.mark.parametrize(
    ("duration", "expected_frames"),
    [(5, 121), (7.5, 181), (10, 241)],
)
def test_presets_at_24_fps(duration: float, expected_frames: int) -> None:
    assert compute_frames(duration, 24) == expected_frames


def test_native_preset_matches_wan_training_window() -> None:
    assert compute_frames(5, 24) == NATIVE_MAX_FRAMES


def test_duration_presets_are_native_and_experimental_ten_seconds() -> None:
    assert DURATION_PRESETS == (5.0, 10.0)


def test_non_integer_frame_count_is_rejected() -> None:
    with pytest.raises(FrameCalculationError, match="non-integer"):
        compute_frames(5.1, 24)


def test_wan_pattern_is_enforced() -> None:
    with pytest.raises(FrameCalculationError, match=r"4n\+1"):
        compute_frames(5, 30)


def test_frames_above_experimental_max_are_rejected() -> None:
    with pytest.raises(FrameCalculationError, match="exceeds the supported maximum"):
        compute_frames(15, 24)


def test_export_fps_is_not_a_generation_fps() -> None:
    # 10s at 30 fps needs 301 frames, outside the supported generation window.
    with pytest.raises(FrameCalculationError, match="exceeds the supported maximum"):
        compute_frames(10, 30)


def test_zero_or_negative_inputs_are_rejected() -> None:
    with pytest.raises(FrameCalculationError):
        compute_frames(0, 24)
    with pytest.raises(FrameCalculationError):
        compute_frames(5, 0)


def test_long_clip_threshold_is_the_native_121_frames() -> None:
    assert not is_long_clip(NATIVE_MAX_FRAMES)
    assert is_long_clip(181)
    assert is_long_clip(EXPERIMENTAL_MAX_FRAMES)
