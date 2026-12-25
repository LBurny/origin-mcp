from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult

from origin_mcp.errors import OriginMcpError, as_tool_error
from origin_mcp.formatting import clamp_preview_width, ok_result, page_slice, preview_path


def _write_tiny_png(path: Path) -> None:
    # Minimal valid 1x1 RGBA PNG
    raw = b"\x00\x00\x00\x00\x00"
    idat = zlib.compress(raw)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    path.write_bytes(png)


def test_ok_result_without_image_has_text_and_structured_content() -> None:
    res = ok_result({"ok": True, "count": 3, "label": "散点"})
    assert isinstance(res, CallToolResult)
    assert res.structured_content == {"ok": True, "count": 3, "label": "散点"}
    assert len(res.content) == 1
    assert res.content[0].type == "text"
    assert json.loads(res.content[0].text) == res.structured_content


def test_ok_result_with_image_appends_png_image_block(tmp_path: Path) -> None:
    png = tmp_path / "preview.png"
    _write_tiny_png(png)
    res = ok_result({"graph": "Graph1"}, image_path=png)
    assert res.structured_content == {"graph": "Graph1"}
    assert [c.type for c in res.content] == ["text", "image"]
    assert res.content[1].mime_type == "image/png"
    assert len(res.content[1].data) > 20


def test_page_slice_metadata() -> None:
    items = list(range(10))
    page = page_slice(items, offset=4, limit=3, key="items")
    assert page == {
        "total": 10,
        "count": 3,
        "offset": 4,
        "items": [4, 5, 6],
        "has_more": True,
        "next_offset": 7,
    }
    last = page_slice(items, offset=9, limit=5, key="items")
    assert last["has_more"] is False
    assert last["next_offset"] is None
    with pytest.raises(Exception):
        page_slice(items, offset=-1, limit=5)


def test_clamp_preview_width_bounds() -> None:
    assert clamp_preview_width(None) == 1000
    assert clamp_preview_width("bad") == 1000
    assert clamp_preview_width(50) == 200
    assert clamp_preview_width(5000) == 4000
    assert clamp_preview_width(1200) == 1200


def test_preview_path_is_unique_png(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORIGIN_MCP_PREVIEW_DIR", str(tmp_path))
    p1 = preview_path("Graph1")
    p2 = preview_path("Graph1")
    assert p1 != p2
    assert p1.parent == tmp_path
    assert p1.suffix == ".png"
    assert p1.parent.exists()


def test_as_tool_error_preserves_message_and_hint() -> None:
    err = as_tool_error(OriginMcpError("找不到工作表 Book9", hint="先调用 origin_list_windows 查看可用工作表"))
    assert isinstance(err, ToolError)
    assert "找不到工作表 Book9" in str(err)
    assert "origin_list_windows" in str(err)


def test_as_tool_error_wraps_unexpected_exception_cleanly() -> None:
    err = as_tool_error(RuntimeError("COM exploded (0x8000)"))
    assert isinstance(err, ToolError)
    text = str(err)
    assert "RuntimeError" in text
    assert "COM exploded" in text
