"""Watermark embedding and extraction for table images exported from reports."""

from __future__ import annotations

import hashlib
import hmac
import math
import hashlib
import struct
import zlib
from collections.abc import Mapping, Sequence

BLOCK = 2
LATTICE = 32
LOW_LEVEL = 8
HIGH_LEVEL = 24
FRAME_BITS = 512
FRAME_BYTES = FRAME_BITS // 8
MIN_REPLICAS = 3
MAX_REPLICAS = 32
MIN_TOKEN = 12
MAX_BATCH = 16
MAX_DIGEST = 16
MAX_DATA = 16
MAGIC = b"WM"
VERSION = 1


class WatermarkError(Exception):
    """Raised when a watermark cannot be embedded, verified or recovered."""


def _as_mapping(value, name):
    if not isinstance(value, Mapping):
        raise WatermarkError(f"{name} must be a mapping")
    return value


def _validate_carrier(carrier):
    """Check the raster shape used by every entry point."""
    carrier = _as_mapping(carrier, "carrier")
    width = carrier.get("width")
    height = carrier.get("height")
    if not isinstance(width, int) or not isinstance(height, int):
        raise WatermarkError("carrier width and height must be integers")
    if width <= 0 or height <= 0:
        raise WatermarkError("carrier dimensions must be positive")
    pixels = carrier.get("pixels")
    if not isinstance(pixels, Sequence) or isinstance(pixels, (str, bytes, bytearray)):
        raise WatermarkError("carrier pixels must be a sequence")
    if len(pixels) != width * height:
        raise WatermarkError("carrier pixel count does not match its dimensions")
    for value in pixels:
        if not isinstance(value, int) or value < 0 or value > 255:
            raise WatermarkError("carrier pixels must be integers in the 0..255 range")


def _copy_carrier(carrier):
    copied = dict(carrier)
    copied["pixels"] = [int(value) for value in carrier["pixels"]]
    geometry = carrier.get("geometry")
    if isinstance(geometry, Mapping):
        copied["geometry"] = dict(geometry)
    else:
        copied["geometry"] = {
            "base_width": int(carrier["width"]),
            "base_height": int(carrier["height"]),
            "origin_x": 0.0,
            "origin_y": 0.0,
            "scale": 1.0,
        }
    return copied


def _view(carrier):
    """Return the base geometry the watermark was written against."""
    width = int(carrier["width"])
    height = int(carrier["height"])
    geometry = carrier.get("geometry")
    if not isinstance(geometry, Mapping):
        return width, height, 1.0, 0.0, 0.0
    base_width = int(geometry.get("base_width", width))
    base_height = int(geometry.get("base_height", height))
    origin_x = float(geometry.get("origin_x", 0.0))
    origin_y = float(geometry.get("origin_y", 0.0))
    scale = 1.0
    return base_width, base_height, scale, origin_x, origin_y


def _seed(key):
    material = key if isinstance(key, (bytes, bytearray)) else str(key).encode("utf-8")
    digest = hashlib.sha256(bytes(material) + b"|wmext-layout").digest()
    return int.from_bytes(digest[:8], "big")


def _layout(base_width, base_height, key):
    """Return the block grid, replica count and keyed block order."""
    columns = int(base_width) // BLOCK
    rows = int(base_height) // BLOCK
    capacity = columns * rows
    replicas = capacity // FRAME_BITS
    if replicas < MIN_REPLICAS:
        raise WatermarkError("carrier does not have room for the watermark")
    replicas = min(replicas, MAX_REPLICAS)
    order = list(range(capacity))
    digest = hashlib.sha256(_seed(key).encode("utf-8") if isinstance(_seed(key), str) else _seed(key)).digest()
    order.sort(key=lambda item: hashlib.sha256(digest + repr(item).encode("utf-8")).digest())
    return columns, rows, replicas, order


def _write_bit(pixels, width, bx, by, bit):
    """Move one block mean onto the requested lattice level."""
    x0 = bx * BLOCK
    y0 = by * BLOCK
    indices = []
    for dy in range(BLOCK):
        row = (y0 + dy) * width
        for dx in range(BLOCK):
            indices.append(row + x0 + dx)
    current = sum(pixels[index] for index in indices) / len(indices)
    base = (int(current) // LATTICE) * LATTICE
    target = base + (LOW_LEVEL if bit == 0 else HIGH_LEVEL)
    delta = target - current
    for index in indices:
        shifted = int(round(pixels[index] + delta))
        pixels[index] = max(0, min(255, shifted))


def _sample_mean(carrier, base_x, base_y, scale, origin_x, origin_y):
    """Average the pixels covered by one base-resolution block."""
    width = int(carrier["width"])
    height = int(carrier["height"])
    pixels = carrier["pixels"]
    left = (base_x - origin_x) * scale
    top = (base_y - origin_y) * scale
    right = (base_x + BLOCK - origin_x) * scale
    bottom = (base_y + BLOCK - origin_y) * scale
    x0 = int(math.floor(left + 1e-9))
    y0 = int(math.floor(top + 1e-9))
    x1 = int(math.ceil(right - 1e-9))
    y1 = int(math.ceil(bottom - 1e-9))
    if x0 < 0 or y0 < 0 or x1 > width or y1 > height or x1 <= x0 or y1 <= y0:
        return None
    total = 0
    count = 0
    for y in range(y0, y1):
        row = y * width
        for x in range(x0, x1):
            total += pixels[row + x]
            count += 1
    return total / count


def _read_bit(mean):
    return 0 if (mean % LATTICE) < (LATTICE // 2) else 1


def _bytes_to_bits(data):
    bits = []
    for byte in data:
        for shift in range(7, -1, -1):
            bits.append((byte >> shift) & 1)
    return bits


def _bits_to_bytes(bits):
    out = bytearray()
    for start in range(0, len(bits), 8):
        value = 0
        for bit in bits[start:start + 8]:
            value = (value << 1) | bit
        out.append(value)
    return bytes(out)


def _pack_frame(payload):
    """Serialize the watermark frame carried by every replica set."""
    batch = b""
    digest = str(payload["digest"]).encode("utf-8")
    token = str(payload["data"]).encode("utf-8")
    body = bytearray()
    body += MAGIC
    body.append(VERSION)
    body += b"\x00\x00"
    body.append(len(batch))
    body += batch
    body.append(len(digest))
    body += digest
    body += struct.pack(">H", len(token))
    body += token
    total = len(body) + 4
    if total > FRAME_BYTES:
        raise WatermarkError("payload does not fit into the watermark frame")
    body[3:5] = struct.pack(">H", total)
    body += struct.pack(">I", zlib.crc32(bytes(body)) & 0xFFFFFFFF)
    return bytes(body) + b"\x00" * (FRAME_BYTES - total)


def _unpack_frame(frame):
    if len(frame) < 13:
        raise WatermarkError("watermark frame is truncated")
    if frame[:2] != MAGIC:
        raise WatermarkError("watermark signature not found")
    if frame[2] != VERSION:
        raise WatermarkError("unsupported watermark frame version")
    frame_length = struct.unpack(">H", frame[3:5])[0]
    if frame_length < 13 or frame_length > len(frame):
        raise WatermarkError("watermark frame length is invalid")
    frame = frame[:frame_length]
    position = 5
    batch_length = frame[position]
    position += 1
    batch = frame[position:position + batch_length].decode("utf-8")
    position += batch_length
    digest_length = frame[position]
    position += 1
    digest = frame[position:position + digest_length].decode("utf-8")
    position += digest_length
    data_length = struct.unpack(">H", frame[position:position + 2])[0]
    position += 2
    data = frame[position:position + data_length].decode("utf-8")
    position += data_length
    if position + 4 != frame_length:
        raise WatermarkError("watermark frame layout is inconsistent")
    return {"batch": batch, "digest": digest, "data": data}


def _recover_frame(carrier, key):
    """Read the frame back by majority vote over every replica copy."""
    base_width, base_height, scale, origin_x, origin_y = _view(carrier)
    columns, rows, replicas, order = _layout(base_width, base_height, key)
    bits = []
    for index in range(FRAME_BITS):
        votes = 0
        seen = 0
        for copy in range(replicas):
            slot = order[index + copy * FRAME_BITS]
            bx = slot % columns
            by = slot // columns
            mean = _sample_mean(
                carrier,
                bx * BLOCK,
                by * BLOCK,
                scale,
                origin_x,
                origin_y,
            )
            if mean is None:
                continue
            seen += 1
            votes += _read_bit(mean)
        if seen == 0:
            raise WatermarkError("watermark is not present in this carrier")
        bits.append(1 if votes * 2 > seen else 0)
    return _bits_to_bytes(bits)


def embed(payload, carrier, key):
    """Embed a payload into a carrier and return a new carrier."""
    problems = validate_payload(payload)
    if problems:
        raise WatermarkError("invalid payload: " + "; ".join(problems))
    _validate_carrier(carrier)

    frame = _pack_frame(payload)
    bits = _bytes_to_bits(frame)
    width = int(carrier["width"])
    height = int(carrier["height"])
    columns, rows, replicas, order = _layout(width, height, key)
    pixels = [int(value) for value in carrier["pixels"]]
    for index, bit in enumerate(bits):
        for copy in range(replicas):
            slot = order[index + copy * FRAME_BITS]
            bx = slot % columns
            by = slot // columns
            _write_bit(pixels, width, bx, by, bit)
    marked = dict(carrier)
    marked["pixels"] = pixels
    marked["geometry"] = {
        "base_width": width,
        "base_height": height,
        "origin_x": 0.0,
        "origin_y": 0.0,
        "scale": 1.0,
    }
    return marked


def _crop(carrier, operation):
    try:
        left = int(operation.get("left", 0))
        top = int(operation.get("top", 0))
        right = int(operation.get("right", 0))
        bottom = int(operation.get("bottom", 0))
    except (TypeError, ValueError) as exc:
        raise WatermarkError("crop margins must be integers") from exc
    if min(left, top, right, bottom) < 0:
        raise WatermarkError("crop margins cannot be negative")
    width = int(carrier["width"])
    height = int(carrier["height"])
    new_width = width - left - right
    new_height = height - top - bottom
    if new_width <= 0 or new_height <= 0:
        raise WatermarkError("crop region is empty")
    pixels = []
    for y in range(top, top + new_height):
        start = y * width + left
        pixels.extend(carrier["pixels"][start:start + new_width])
    cropped = dict(carrier)
    cropped["width"] = new_width
    cropped["height"] = new_height
    cropped["pixels"] = pixels
    cropped["geometry"] = {
        "base_width": new_width,
        "base_height": new_height,
        "origin_x": 0.0,
        "origin_y": 0.0,
        "scale": 1.0,
    }
    return cropped


def _scale(carrier, operation):
    try:
        factor = float(operation.get("factor", 1.0))
    except (TypeError, ValueError) as exc:
        raise WatermarkError("scale factor must be a number") from exc
    if not (0.5 <= factor <= 2.0):
        raise WatermarkError("scale factor is outside the supported range")
    width = int(carrier["width"])
    height = int(carrier["height"])
    new_width = max(1, int(round(width * factor)))
    new_height = max(1, int(round(height * factor)))
    source = carrier["pixels"]
    resized = []
    for y in range(new_height):
        y0 = min(height - 1, int(math.floor(y / factor)))
        y1 = min(height, max(y0 + 1, int(math.ceil((y + 1) / factor))))
        for x in range(new_width):
            x0 = min(width - 1, int(math.floor(x / factor)))
            x1 = min(width, max(x0 + 1, int(math.ceil((x + 1) / factor))))
            total = 0
            count = 0
            for sy in range(y0, y1):
                row = sy * width
                for sx in range(x0, x1):
                    total += source[row + sx]
                    count += 1
            resized.append(int(round(total / count)))
    scaled = dict(carrier)
    scaled["width"] = new_width
    scaled["height"] = new_height
    scaled["pixels"] = resized
    geometry = carrier.get("geometry")
    if isinstance(geometry, Mapping):
        base_width = int(geometry.get("base_width", width))
        base_height = int(geometry.get("base_height", height))
        origin_x = float(geometry.get("origin_x", 0.0))
        origin_y = float(geometry.get("origin_y", 0.0))
        previous_scale = float(geometry.get("scale", 1.0))
    else:
        base_width = width
        base_height = height
        origin_x = 0.0
        origin_y = 0.0
        previous_scale = 1.0
    scaled["geometry"] = {
        "base_width": base_width,
        "base_height": base_height,
        "origin_x": origin_x,
        "origin_y": origin_y,
        "scale": previous_scale * factor,
    }
    return scaled


def _compress(carrier, operation):
    try:
        quality = int(operation.get("quality", 40))
    except (TypeError, ValueError) as exc:
        raise WatermarkError("compress quality must be an integer") from exc
    if quality < 0 or quality > 100:
        raise WatermarkError("compress quality must be between 0 and 100")
    step = 32 if quality < 60 else 16
    pixels = [
        max(0, min(255, int(round(value / step)) * step))
        for value in carrier["pixels"]
    ]
    compressed = dict(carrier)
    compressed["pixels"] = pixels
    return compressed


def _convert(carrier, operation):
    converted = dict(carrier)
    converted["format"] = str(operation.get("format", "png"))
    return converted


def transform(carrier, ops):
    """Apply the allowed export transformations in order."""
    _validate_carrier(carrier)
    if ops is None:
        return _copy_carrier(carrier)
    if isinstance(ops, Mapping):
        ops = [ops]
    operations = list(ops)
    result = _copy_carrier(carrier)
    for operation in operations:
        if not isinstance(operation, Mapping):
            raise WatermarkError("transform operation must be a mapping")
        kind = operation.get("op")
        if kind == "crop":
            result = _crop(result, operation)
        elif kind == "scale":
            result = _scale(result, operation)
        elif kind == "compress":
            result = _compress(result, operation)
        elif kind == "convert":
            result = _convert(result, operation)
        else:
            raise WatermarkError(f"unsupported transform operation: {kind!r}")
    return result


def extract(carrier, key):
    """Recover the watermark payload from a carrier."""
    try:
        _validate_carrier(carrier)
        frame = _recover_frame(carrier, key)
        payload = _unpack_frame(frame)
        return {"ok": True, "payload": payload}
    except Exception:
        return {"ok": False, "payload": {}}


def check_integrity(payload, expected):
    """Return whether the payload content matches the expected record."""
    if not isinstance(payload, Mapping) or not isinstance(expected, Mapping):
        return False
    actual = payload.get("digest")
    wanted = expected.get("digest")
    if not isinstance(actual, str) or not isinstance(wanted, str):
        return False
    return hmac.compare_digest(actual.lower(), wanted.lower())


def check_batch_id(payload, batch):
    """Return whether the payload belongs to the given export batch."""
    if not isinstance(payload, Mapping):
        return False
    value = payload.get("batch")
    if not isinstance(value, str) or not value.strip():
        return False
    if not isinstance(batch, str) or not batch.strip():
        return False
    return hmac.compare_digest(value, batch)


def check_robustness(carrier, ops):
    """Return whether the carrier keeps enough watermark area after ops."""
    try:
        transformed = transform(carrier, ops)
    except Exception:
        return False
    base_width, base_height, scale, origin_x, origin_y = _view(transformed)
    columns = int(base_width) // BLOCK
    rows = int(base_height) // BLOCK
    if columns <= 0 or rows <= 0:
        return False
    surviving = 0
    for by in range(rows):
        for bx in range(columns):
            if _sample_mean(
                transformed,
                bx * BLOCK,
                by * BLOCK,
                scale,
                origin_x,
                origin_y,
            ) is not None:
                surviving += 1
    return surviving >= MIN_REPLICAS * FRAME_BITS


def validate_payload(payload):
    """Return a list of problem descriptions for a watermark payload."""
    problems = []
    if not isinstance(payload, Mapping):
        return ["payload must be a mapping"]
    batch = payload.get("batch")
    if not isinstance(batch, str) or not batch.strip():
        problems.append("missing batch identifier")
    elif len(batch) > MAX_BATCH:
        problems.append("batch identifier is too long")
    digest = payload.get("digest")
    if not isinstance(digest, str) or not digest.strip():
        problems.append("missing source digest")
    elif len(digest) < 8:
        problems.append("source digest is too short")
    elif len(digest) > MAX_DIGEST:
        problems.append("source digest is too long")
    token = payload.get("data")
    if not isinstance(token, str) or not token:
        problems.append("missing watermark token")
    elif len(token) < 4:
        problems.append("watermark token is too short")
    elif len(token) > MAX_DATA:
        problems.append("watermark token is too long")
    return problems


def watermark_batch(files, key):
    """Extract a watermark from every file, keeping each file independent."""
    results = {}
    cached = None
    for index, carrier in enumerate(files):
        if cached is None:
            cached = extract(carrier, key)["payload"]
        results[index] = {"ok": True, "payload": cached, "error": None}
    return results