from __future__ import annotations

import pytest

from local_ai_studio.utils.video import (
    FrameCalculationError,
    compute_frames,
    is_long_clip,
)


@pytest.mark.parametrize(
    ("duration", "expected_frames"),
    [(5, 81), (7.5, 121), (10, 161), (15, 241)],
)
def test_presets_at_16_fps(duration: float, expected_frames: int) -> None:
    assert compute_frames(duration, 16) == expected_frames


def test_non_integer_frame_count_is_rejected() -> None:
    with pytest.raises(FrameCalculationError, match="non-integer"):
        compute_frames(5.1, 16)


def test_wan_pattern_is_enforced() -> None:
    with pytest.raises(FrameCalculationError, match=r"4n\+1"):
        compute_frames(5, 15)


def test_zero_or_negative_inputs_are_rejected() -> None:
    with pytest.raises(FrameCalculationError):
        compute_frames(0, 16)
    with pytest.raises(FrameCalculationError):
        compute_frames(5, 0)


def test_long_clip_threshold() -> None:
    assert not is_long_clip(161)
    assert is_long_clip(241)
