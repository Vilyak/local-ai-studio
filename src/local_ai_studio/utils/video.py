from __future__ import annotations

from decimal import Decimal, InvalidOperation

WAN_FRAME_STEP = 4
DURATION_PRESETS = (5.0, 7.5, 10.0, 15.0)
LONG_CLIP_WARNING_FRAMES = 161


class FrameCalculationError(ValueError):
    """Raised when a duration cannot be converted into a valid Wan frame count."""


def compute_frames(duration_seconds: float, fps: int) -> int:
    if fps <= 0:
        raise FrameCalculationError("FPS must be a positive integer.")
    if duration_seconds <= 0:
        raise FrameCalculationError("Duration must be greater than zero.")
    try:
        product = Decimal(str(duration_seconds)) * Decimal(fps)
    except InvalidOperation as exc:
        raise FrameCalculationError(f"Invalid duration value: {duration_seconds!r}.") from exc
    if product != product.to_integral_value():
        raise FrameCalculationError(
            f"Duration {duration_seconds:g}s at {fps} fps produces a non-integer frame count "
            f"({product}). Use a duration that is a multiple of 1/{fps}s."
        )
    frames = int(product) + 1
    if (frames - 1) % WAN_FRAME_STEP != 0:
        raise FrameCalculationError(
            f"Frame count {frames} does not satisfy the Wan 4n+1 pattern. "
            f"Duration {duration_seconds:g}s at {fps} fps is not supported."
        )
    return frames


def is_long_clip(frames: int) -> bool:
    return frames > LONG_CLIP_WARNING_FRAMES
