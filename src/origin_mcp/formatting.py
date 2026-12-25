from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Image
from mcp_types import CallToolResult, TextContent


def ok_result(data: dict[str, Any], image_path: Any = None) -> CallToolResult:
    """Build an MCP CallToolResult with JSON text, structured content, and optional PNG preview image(s)."""
    content: list[Any] = [
        TextContent(type="text", text=json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str))
    ]
    paths: list[Any] = []
    if image_path is not None:
        paths = list(image_path) if isinstance(image_path, (list, tuple)) else [image_path]
    for p in paths[:6]:
        try:
            path_obj = Path(p)
            if path_obj.exists() and path_obj.stat().st_size > 0:
                content.append(Image(path=path_obj).to_image_content())
        except Exception:
            continue
    return CallToolResult(content=content, structured_content=data)


def page_slice(items: list[Any], offset: int = 0, limit: int = 50, key: str = "items") -> dict[str, Any]:
    if offset < 0:
        raise ValueError("offset must be >= 0")
    if limit < 1:
        raise ValueError("limit must be >= 1")
    total = len(items)
    chunk = items[offset : offset + limit]
    next_off = offset + len(chunk)
    has_more = next_off < total
    return {
        "total": total,
        key: chunk,
        "count": len(chunk),
        "offset": offset,
        "has_more": has_more,
        "next_offset": next_off if has_more else None,
    }


def clamp_preview_width(value: Any, default: int = 1000) -> int:
    """Clamp preview export pixel width to a sane range (200..4000)."""
    try:
        v = int(value) if value is not None else int(default)
    except (TypeError, ValueError):
        v = int(default)
    return max(200, min(v, 4000))


def preview_dir() -> Path:
    custom = os.environ.get("ORIGIN_MCP_PREVIEW_DIR")
    base = Path(custom) if custom else Path(tempfile.gettempdir()) / "origin_mcp_previews"
    base.mkdir(parents=True, exist_ok=True)
    return base


def preview_path(graph_name: str) -> Path:
    directory = preview_dir()
    # Opportunistic cleanup of previews older than 24 hours
    now = time.time()
    try:
        for old in directory.glob("*.png"):
            try:
                if now - old.stat().st_mtime > 24 * 3600:
                    old.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass
    safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in (graph_name or "graph"))[:40]
    return directory / f"{safe}_{uuid.uuid4().hex[:8]}.png"
