"""Public interface for the wmext watermark toolkit."""

from .extract import (
    WatermarkError,
    check_batch_id,
    check_integrity,
    check_robustness,
    embed,
    extract,
    transform,
    validate_payload,
    watermark_batch,
)

__all__ = [
    "WatermarkError",
    "embed",
    "transform",
    "extract",
    "check_integrity",
    "check_batch_id",
    "check_robustness",
    "validate_payload",
    "watermark_batch",
]