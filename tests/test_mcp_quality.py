from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ImageContent

from origin_mcp.formatting import ok_result
from origin_mcp.server import create_server


class _RecordingBridge:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._pngs: list[str] = []
        for i in range(4):
            p = tmp_path / f"fit_{i}.png"
            p.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes([65 + i]) * 64)
            self._pngs.append(str(p))

    async def call(self, cmd: str, params: dict[str, Any] | None = None, *, timeout: float = 180.0) -> Any:
        params = dict(params or {})
        self.calls.append((cmd, params))
        if cmd == "analysis.fit":
            return {
                "method": "linear",
                "multi_fit_count": 2,
                "results": [
                    {"graph_name": "Fit1", "preview_png": self._pngs[0]},
                    {"graph_name": "Fit2", "preview_png": self._pngs[1]},
                ],
            }
        if cmd == "plot.create":
            return {"graph_name": "GraphX", "n_layers": 1, "layers": []}
        return {"ok": True}


def _run(coro):
    return asyncio.run(coro)


def test_strip_null_defaults_removes_only_null_defaults() -> None:
    from origin_mcp.tools_common import strip_null_defaults

    schema = {
        "type": "object",
        "properties": {
            "a": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "description": "A"},
            "b": {"type": "boolean", "default": True, "description": "B"},
            "c": {"type": "object", "default": None, "description": "C"},
        },
    }
    out = strip_null_defaults(schema)
    assert "default" not in out["properties"]["a"]
    assert "default" not in out["properties"]["c"]
    assert out["properties"]["b"]["default"] is True
    assert out["properties"]["a"]["description"] == "A"
    # input not mutated
    assert schema["properties"]["a"]["default"] is None


def test_ok_result_uses_compact_json_text_and_keeps_structured_content() -> None:
    res = ok_result({"ok": True, "label": "散点", "items": [1, 2, 3]})
    assert res.structured_content == {"ok": True, "label": "散点", "items": [1, 2, 3]}
    text = res.content[0].text
    assert "\n" not in text
    assert ": " not in text
    assert json.loads(text) == res.structured_content


def test_column_ref_params_have_type_info() -> None:
    async def go():
        s = create_server(bridge=object())
        tools = {t.name: t for t in await s.list_tools()}
        for tname in ("origin_plot", "origin_fit", "origin_smooth"):
            props = tools[tname].input_schema["properties"]
            for pname in ("x", "y"):
                p = props[pname]
                assert "anyOf" in p or "type" in p, f"{tname}.{pname} has no type info: {p}"

    _run(go())


def test_plot_list_brief_default_and_verbose_full() -> None:
    async def go():
        s = create_server(bridge=object())
        r_brief = await s.call_tool("origin_plot", {"plot_type": "list"})
        d_b = r_brief.structured_content
        assert d_b["count"] == 57 and len(d_b["recipes"]) == 57
        assert any(r["key"] == "violin" for r in d_b["recipes"])
        assert all("aliases" not in r and "source" not in r for r in d_b["recipes"])
        assert all({"key", "label_zh", "category", "requires", "supports_multi_y"} <= set(r) for r in d_b["recipes"])

        r_full = await s.call_tool("origin_plot", {"plot_type": "list", "verbose": True})
        d_f = r_full.structured_content
        assert d_f["count"] == 57
        assert all("aliases" in r and "source" in r and "notes" in r for r in d_f["recipes"])
        assert len(json.dumps(d_b, ensure_ascii=False)) < len(json.dumps(d_f, ensure_ascii=False)) * 0.75

        r_q = await s.call_tool("origin_plot", {"plot_type": "list", "query": "heatmap"})
        d_q = r_q.structured_content
        assert 0 < d_q["count"] < 57
        assert all("aliases" not in r for r in d_q["recipes"])

    _run(go())


def test_tools_list_schema_budget_and_strict_unknown_param_rejection(tmp_path: Path) -> None:
    fb = _RecordingBridge(tmp_path)
    s = create_server(bridge=fb)

    async def go():
        tools = await s.list_tools()
        assert len(tools) == 18
        dumped = [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]
        compact_wire = json.dumps(dumped, ensure_ascii=False, separators=(",", ":"))
        # Baseline before optimization: 48,722 compact chars / 64,425 UTF-8 bytes
        # (and that was WITHOUT type info on 31 ColumnRef params, extra='forbid', or preview_width on 4 tools).
        assert len(compact_wire) < 43_800, f"tools/list compact wire too large: {len(compact_wire)} chars"
        assert len(compact_wire.encode("utf-8")) < 56_500, "tools/list UTF-8 byte budget exceeded"

        by_name = {t.name: t for t in tools}
        assert len(by_name["origin_plot"].description or "") < 700
        for t in tools:
            assert t.input_schema.get("additionalProperties") is False, f"{t.name} missing additionalProperties=false"
            for pname, pschema in t.input_schema["properties"].items():
                assert pschema.get("description"), f"{t.name}.{pname} missing description"
                assert pschema.get("default", "NOT_NULL_SENTINEL") is not None or "default" not in pschema

        # Typo parameter must be rejected BEFORE touching bridge (never fall back to active graph)
        with pytest.raises(ToolError):
            await s.call_tool("origin_format", {"grap_name": "Graph42", "line_width": 2})
        assert fb.calls == []

        # Legitimate custom extra_options pass-through still works
        r = await s.call_tool("origin_plot", {
            "plot_type": "scatter", "sheet_ref": "[Book1]1", "x": "A", "y": "B",
            "extra_options": {"custom_xintervals": 12},
        })
        assert r.structured_content["graph_name"] == "GraphX"
        assert fb.calls[-1][0] == "plot.create"
        assert fb.calls[-1][1]["custom_xintervals"] == 12

    _run(go())


def test_cli_streamable_http_kwargs_enable_dns_rebinding_on_all_loopbacks() -> None:
    from origin_mcp.cli import build_http_run_kwargs

    for host in ("127.0.0.1", "127.0.0.2", "localhost", "::1"):
        kw = build_http_run_kwargs(host=host, port=8765, path="/mcp", allow_remote=False)
        ts = kw["transport_security"]
        assert ts.enable_dns_rebinding_protection is True
        assert any(host in h or "127.0.0.1" in h or "localhost" in h for h in ts.allowed_hosts)
        assert kw["max_request_body_size"] >= 32 * 1024 * 1024

    # Non-loopback with --allow-remote explicitly opted in: no false Host allowlist lockout
    remote = build_http_run_kwargs(host="0.0.0.0", port=8765, path="/mcp", allow_remote=True)
    assert remote["transport_security"].enable_dns_rebinding_protection is False

    # cli.main must pass these kwargs to mcp.run for streamable-http
    from origin_mcp import cli

    captured: dict[str, Any] = {}

    class FakeServer:
        def run(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    orig = cli.create_server
    cli.create_server = lambda: FakeServer()
    try:
        cli.main(["--transport", "streamable-http", "--host", "127.0.0.2", "--port", "8765"])
    finally:
        cli.create_server = orig
    assert captured["transport"] == "streamable-http"
    assert captured.get("transport_security") is not None
    assert captured["transport_security"].enable_dns_rebinding_protection is True


def test_multi_y_fit_preview_images_are_attached(tmp_path: Path) -> None:
    fb = _RecordingBridge(tmp_path)
    s = create_server(bridge=fb)

    async def go():
        res = await s.call_tool("origin_fit", {"sheet_ref": "[Book1]1", "y": ["B", "C"], "method": "linear"})
        imgs = [c for c in res.content if isinstance(c, ImageContent) or getattr(c, "type", None) == "image"]
        assert len(imgs) == 2, f"expected 2 preview images for multi-y fit, got {len(imgs)}"
        assert res.structured_content["multi_fit_count"] == 2

    _run(go())
