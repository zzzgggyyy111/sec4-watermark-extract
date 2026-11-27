"""Public tests for the watermark helpers."""

from __future__ import annotations

import random

from wmext import (
    check_batch_id,
    check_integrity,
    embed,
    extract,
    transform,
    watermark_batch,
)

KEY = b"public-key-2026"
BATCH = "BATCH-0007"
DIGEST = "9f2c41ab77e0d315"
TOKEN = "audit-token-01"


def _carrier(width=240, height=240, seed=11):
    rng = random.Random(seed)
    pixels = [max(0, min(255, 120 + rng.randint(-10, 10))) for _ in range(width * height)]
    return {"width": width, "height": height, "pixels": pixels}


def _payload(batch=BATCH, digest=DIGEST, data=TOKEN):
    return {"batch": batch, "digest": digest, "data": data}


def test_public_embed_roundtrip():
    marked = embed(_payload(), _carrier(), KEY)
    result = extract(marked, KEY)
    assert result["ok"] is True
    assert result["payload"]["batch"] == BATCH
    assert result["payload"]["digest"] == DIGEST


def test_public_extract_after_crop():
    marked = embed(_payload(), _carrier(), KEY)
    cropped = transform(
        marked,
        [{"op": "crop", "left": 8, "top": 8, "right": 8, "bottom": 8}],
    )
    result = extract(cropped, KEY)
    assert result["ok"] is True
    assert result["payload"]["data"] == TOKEN


def test_public_integrity_requires_batch():
    expected = {"batch": BATCH, "digest": DIGEST}
    assert check_integrity({"batch": BATCH, "digest": DIGEST}, expected) is True
    assert check_integrity({"digest": DIGEST}, expected) is False


def test_public_batch_binding():
    marked = embed(_payload(), _carrier(), KEY)
    payload = extract(marked, KEY)["payload"]
    assert check_batch_id(payload, BATCH) is True
    assert check_batch_id(payload, "BATCH-9999") is False


def test_public_batch_two_files_independent():
    first = embed(
        _payload(digest="aaaaaaaaaaaaaaaa", data="token-alpha-01"),
        _carrier(seed=3),
        KEY,
    )
    second = embed(
        _payload(digest="bbbbbbbbbbbbbbbb", data="token-beta-002"),
        _carrier(seed=4),
        KEY,
    )
    results = watermark_batch([first, second], KEY)
    assert results[0]["payload"]["digest"] == "aaaaaaaaaaaaaaaa"
    assert results[1]["payload"]["digest"] == "bbbbbbbbbbbbbbbb"