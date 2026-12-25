"""Length-prefixed JSON framing for parent <-> Origin host subprocess pipes."""

from __future__ import annotations

import json
import os
import struct
from typing import Any

_MAX_FRAME = 128 * 1024 * 1024  # 128 MB safety cap


def pack_frame(obj: Any) -> bytes:
    body = json.dumps(obj, ensure_ascii=False, allow_nan=False, default=_json_fallback).encode("utf-8")
    if len(body) > _MAX_FRAME:
        raise ValueError(f"frame too large: {len(body)} bytes")
    return struct.pack(">I", len(body)) + body


def _json_fallback(v: Any) -> Any:
    try:
        import numpy as np

        if isinstance(v, np.integer):
            return int(v)
        if isinstance(v, np.floating):
            return float(v)
        if isinstance(v, np.ndarray):
            return v.tolist()
    except Exception:
        pass
    return str(v)


def write_frame(target: Any, obj: Any) -> None:
    """Write one frame to either an int file descriptor or a file-like binary object."""
    raw = pack_frame(obj)
    if isinstance(target, int):
        view = memoryview(raw)
        written = 0
        while written < len(view):
            n = os.write(target, view[written:])
            if n <= 0:
                raise BrokenPipeError("failed to write frame to pipe")
            written += n
    else:
        target.write(raw)
        target.flush()


def _read_exact(stream: Any, n: int) -> bytes | None:
    chunks = bytearray()
    while len(chunks) < n:
        chunk = stream.read(n - len(chunks))
        if not chunk:
            if not chunks:
                return None
            raise ValueError(f"truncated frame: expected {n} bytes, got {len(chunks)}")
        chunks.extend(chunk)
    return bytes(chunks)


def read_frame(stream: Any) -> dict[str, Any] | None:
    header = _read_exact(stream, 4)
    if header is None:
        return None
    (size,) = struct.unpack(">I", header)
    if size > _MAX_FRAME:
        raise ValueError(f"frame size {size} exceeds limit {_MAX_FRAME}")
    body = _read_exact(stream, size)
    if body is None:
        raise ValueError("truncated frame body")
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("protocol frame payload must be a JSON object")
    return data
