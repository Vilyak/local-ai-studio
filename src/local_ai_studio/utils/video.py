from __future__ import annotations

from decimal import Decimal, InvalidOperation

WAN_FRAME_STEP = 4

# Wan 2.2 TI2V-5B was trained on 121 frames at 24 fps (~5 seconds).
NATIVE_MAX_FRAMES = 121
# 241 frames at 24 fps (~10 seconds) is the outer supported experiment.
# Beyond this the model is far outside its training window and 8 GB cards
# are very likely to run out of memory.
EXPERIMENTAL_MAX_FRAMES = 241
LONG_CLIP_WARNING_FRAMES = NATIVE_MAX_FRAMES

# 5 seconds stays available as the native fallback (and for 15 s = 10 + 5).
DURATION_PRESETS = (5.0, 10.0)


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
    if frames > EXPERIMENTAL_MAX_FRAMES:
        raise FrameCalculationError(
            f"Frame count {frames} exceeds the supported maximum of "
            f"{EXPERIMENTAL_MAX_FRAMES} frames ({EXPERIMENTAL_MAX_FRAMES // 24}s at "
            "24 fps). Split longer scenes into shorter clips, for example "
            "15s = 10s + 5s."
        )
    return frames


def is_long_clip(frames: int) -> bool:
    """True when a clip is outside Wan's native 121-frame training window."""
    return frames > LONG_CLIP_WARNING_FRAMES
