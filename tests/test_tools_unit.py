from __future__ import annotations

import asyncio
import json
import struct
import zlib
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ImageContent, TextContent

from origin_mcp.errors import OriginMcpError
from origin_mcp.server import create_server
from origin_mcp.tools_common import normalize_curve_type
from origin_mcp.tools_data import compose_sheet_ref
from origin_mcp.tools_session import _TEMPLATE_INDEX_CACHE

EXPECTED_18_TOOLS = {
    "origin_session",
    "origin_project",
    "origin_list_windows",
    "origin_inspect",
    "origin_search_templates",
    "origin_import_file",
    "origin_write_data",
    "origin_write_matrix",
    "origin_sheet_ops",
    "origin_plot",
    "origin_add_plot",
    "origin_graph_layout",
    "origin_annotate",
    "origin_format",
    "origin_fit",
    "origin_smooth",
    "origin_export",
    "origin_labtalk",
}


def _make_png(path: Path, size: int = 16) -> str:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\xff\x00\x00\xff" * size for _ in range(size))
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)
    return str(path)


class FakeBridge:
    """In-memory stand-in for OriginBridge (never launches Origin)."""

    def __init__(self, tmp_path: Path) -> None:
        self.calls: list[tuple[str, dict[str, Any], float]] = []
        self.tmp_path = tmp_path
        self.restart_calls = 0
        self.png_path = _make_png(tmp_path / "preview.png")

    async def restart_host(self, graceful_timeout: float = 3.0) -> dict[str, Any]:
        self.restart_calls += 1
        return {"restarted": True, "old_host_killed": False}

    async def call(self, cmd: str, params: dict[str, Any] | None = None, *, timeout: float = 180.0) -> Any:
        params = params or {}
        self.calls.append((cmd, params, timeout))
        if cmd == "session.action":
            if params.get("action") == "status":
                return {"connected": False, "mode": "attach", "owned": False, "origin_pid": None}
            if params.get("action") == "detach":
                return {"connected": False, "origin_closed": False}
            return {"connected": True, "origin_pid": 4242}
        if cmd == "project.op":
            return {"action": params.get("action"), "file": params.get("file"), "project_name": "Untitled"}
        if cmd == "windows.list":
            return {
                "total": 1, "count": 1, "offset": 0, "has_more": False, "next_offset": None,
                "items": [{"type": "graph", "name": "Graph1", "long_name": "", "layers": 1}],
            }
        if cmd == "inspect.target":
            out = {"target": params.get("target"), "name": params.get("name"), "graph_name": "Graph1"}
            if params.get("preview"):
                out["preview_png"] = self.png_path
            return out
        if cmd == "data.import_file" or cmd == "data.write_columns":
            return {"book_name": "Book1", "sheet_name": "1", "sheet_ref": "[Book1]1", "n_cols": 2, "n_rows": 3}
        if cmd == "data.write_matrix":
            return {"matrix_ref": "[MBook1]1", "shape": [2, 3], "xymap": [1, 3, 1, 2]}
        if cmd == "data.sheet_ops":
            return {"action": params.get("action"), "sheet_ref": params.get("sheet_ref"), "count": 1}
        if cmd == "plot.create":
            return {"graph_name": "Graph1", "n_layers": 1, "preview_png": self.png_path}
        if cmd == "style.apply":
            return {"graph_name": params.get("graph_name"), "n_layers_styled": 1, "preset": params.get("preset"), "preview_png": self.png_path}
        if cmd == "plot.add":
            return {"graph_name": params.get("graph_name"), "added_plots": 1, "preview_png": self.png_path}
        if cmd == "plot.layout":
            return {"graph_name": params.get("graph_name") or "GraphNew", "action": params.get("action"), "new_layer": 2, "preview_png": self.png_path}
        if cmd == "plot.annotate":
            return {"graph_name": params.get("graph_name"), "applied_count": len(params.get("annotations") or []), "preview_png": self.png_path}
        if cmd == "analysis.fit":
            if params.get("action") == "list_models" or str(params.get("model")).casefold() == "list":
                return {"models": [{"name": "Gauss", "params": ["y0", "xc", "w", "A"]}], "count": 1}
            return {"method": params.get("method"), "graph_name": "GraphFit", "parameters": {}, "preview_png": self.png_path}
        if cmd == "analysis.smooth":
            return {"method": params.get("method"), "in_place": params.get("in_place"), "graph_name": "GraphSmooth", "preview_png": self.png_path}
        if cmd == "io.export":
            p = _make_png(self.tmp_path / "out.png")
            return {"format": params.get("format"), "exported_count": 1, "exported": [{"graph_name": "Graph1", "path": p, "ok": True, "format": "png"}]}
        if cmd == "labtalk.exec":
            return {"executed": True, "return_vars": {"a": 1.0, "s$": "hello"}}
        return {"cmd": cmd}


def run(coro):
    return asyncio.run(coro)


def make_env(tmp_path: Path):
    fb = FakeBridge(tmp_path)
    server = create_server(bridge=fb)
    return fb, server


def structured(res) -> dict[str, Any]:
    assert res.structured_content is not None
    return res.structured_content


def count_images(res) -> int:
    return sum(1 for c in res.content if isinstance(c, ImageContent))


def first_text(res) -> dict[str, Any]:
    for c in res.content:
        if isinstance(c, TextContent):
            return json.loads(c.text)
    raise AssertionError("No TextContent in result")


def test_exact_18_tools_and_annotations(tmp_path: Path) -> None:
    _, server = make_env(tmp_path)

    async def go():
        tools = await server.list_tools()
        assert len(tools) == 18
        by_name = {t.name: t for t in tools}
        assert set(by_name) == EXPECTED_18_TOOLS
        # All tools carry annotations
        for t in tools:
            assert t.annotations is not None, t.name
            assert t.annotations.read_only_hint is not None
        for ro in ("origin_list_windows", "origin_inspect", "origin_search_templates"):
            assert by_name[ro].annotations.read_only_hint is True
            assert by_name[ro].annotations.destructive_hint is False
        for de in ("origin_labtalk", "origin_sheet_ops"):
            assert by_name[de].annotations.destructive_hint is True
        assert by_name["origin_smooth"].annotations.destructive_hint is False
        assert by_name["origin_export"].annotations.destructive_hint is True
        # Dump with aliases matches MCP wire field names
        dumped = by_name["origin_inspect"].annotations.model_dump(by_alias=True, exclude_none=True)
        assert dumped.get("readOnlyHint") is True

    run(go())


def test_session_and_project_tools_mapping(tmp_path: Path) -> None:
    fb, server = make_env(tmp_path)

    async def go():
        r = await server.call_tool("origin_session", {"action": "status"})
        assert structured(r)["connected"] is False
        assert fb.calls[-1][0] == "session.action"
        assert fb.calls[-1][1] == {"action": "status"}

        await server.call_tool("origin_session", {"action": "connect", "mode": "new", "visible": True})
        assert fb.calls[-1][1] == {"action": "connect", "mode": "new", "visible": True}

        # Omitted mode/visible must fall through to the server's configured defaults
        await server.call_tool("origin_session", {"action": "connect"})
        assert fb.calls[-1][1] == {"action": "connect"}

        r_det = await server.call_tool("origin_session", {"action": "detach"})
        assert structured(r_det)["origin_closed"] is False

        await server.call_tool("origin_project", {"action": "open", "path": "D:/proj/test.opju", "discard_unsaved": True})
        assert fb.calls[-1][0] == "project.op"
        assert fb.calls[-1][1]["file"] == "D:/proj/test.opju"
        assert fb.calls[-1][1]["discard_unsaved"] is True

        await server.call_tool("origin_list_windows", {"kind": "graph", "limit": 10, "offset": 5})
        assert fb.calls[-1][0] == "windows.list"

        calls_before_restart = list(fb.calls)
        r_rst = await server.call_tool("origin_session", {"action": "restart_host"})
        assert structured(r_rst)["restarted"] is True
        assert fb.restart_calls == 1
        assert fb.calls == calls_before_restart  # handled in parent, never sent to a possibly stuck child

    run(go())


def test_inspect_with_preview_returns_image_block_and_json_text(tmp_path: Path) -> None:
    fb, server = make_env(tmp_path)

    async def go():
        res = await server.call_tool("origin_inspect", {"target": "graph", "name": "Graph1", "preview": True})
        assert count_images(res) == 1
        assert isinstance(res.content[0], TextContent)
        parsed = first_text(res)
        assert parsed == structured(res)
        assert "preview_png" in structured(res)

    run(go())


def test_search_templates_is_local_and_never_touches_bridge(tmp_path: Path, monkeypatch) -> None:
    fb, server = make_env(tmp_path)
    fake_items = [
        {"name": "scatter", "file": "C:/otp/scatter.otp", "extension": ".otp", "category": "basic", "roles_hint": "XY", "description": "散点图"},
        {"name": "contour", "file": "C:/otp/contour.otp", "extension": ".otp", "category": "contour", "roles_hint": "Z", "description": "等高线图"},
        {"name": "reportfit", "file": "C:/otp/reportfit.otp", "extension": ".otp", "category": "other", "roles_hint": "", "description": ""},
    ]
    monkeypatch.setitem(_TEMPLATE_INDEX_CACHE, "items", fake_items)
    monkeypatch.setitem(_TEMPLATE_INDEX_CACHE, "dirs", ["C:/otp"])

    async def go():
        r = await server.call_tool("origin_search_templates", {"query": "scatter"})
        d = structured(r)
        assert d["total"] == 1
        assert d["items"][0]["name"] == "scatter"
        r_all = await server.call_tool("origin_search_templates", {"query": ""})
        assert structured(r_all)["total"] == 2  # internal filtered by default
        assert fb.calls == []

        # Plot catalog list also runs locally
        r_list = await server.call_tool("origin_plot", {"plot_type": "list"})
        assert structured(r_list)["count"] == 57
        assert count_images(r_list) == 0
        assert fb.calls == []

    run(go())


def test_import_file_parses_csv_in_parent_and_avoids_sheet_index_collision(tmp_path: Path) -> None:
    fb, server = make_env(tmp_path)
    csv_file = tmp_path / "exp.csv"
    csv_file.write_text("Time,Signal\n0,1.5\n1,2.5\n2,3.5\n", encoding="utf-8")

    async def go():
        r = await server.call_tool("origin_import_file", {"file_path": str(csv_file), "sheet": 0, "book_name": "ExpData"})
        d = structured(r)
        assert d["sheet_ref"] == "[Book1]1"
        assert fb.calls[-1][0] == "data.import_file"
        p = fb.calls[-1][1]
        assert p["mode"] == "replace"
        assert p["columns_data"][0] == [0, 1, 2]
        assert p["names"] == ["Time", "Signal"]
        assert p["designations"] == ["X", "Y"]
        # Critical: Excel sheet selector 0 must NOT leak into Origin target sheet index 0
        assert "sheet" not in p
        assert "sheet_ref" not in p
        assert "target_sheet" not in p

        # native=True routes to Origin Data Connector
        await server.call_tool("origin_import_file", {"file_path": "D:/legacy.xls", "native": True, "sheet": 2})
        p2 = fb.calls[-1][1]
        assert p2["mode"] == "native"
        assert p2["sheet"] == 2

    run(go())


def test_write_data_modes_and_inputs(tmp_path: Path) -> None:
    fb, server = make_env(tmp_path)

    async def go():
        await server.call_tool("origin_write_data", {
            "columns": [{"name": "X1", "values": [1, 2], "designation": "X"}, {"name": "Y1", "values": [3, 4], "units": "V"}]
        })
        _, p, _ = fb.calls[-1]
        assert fb.calls[-1][0] == "data.write_columns"
        assert p["mode"] == "replace"
        assert p["names"] == ["X1", "Y1"]
        assert p["units"] == ["", "V"]
        assert "book" not in p

        await server.call_tool("origin_write_data", {
            "table_text": "a,b\n1,2\n3,4", "has_header": True, "mode": "append_columns", "sheet_ref": "[Book1]1"
        })
        _, p2, _ = fb.calls[-1]
        assert p2["mode"] == "append_cols"
        assert p2["target_sheet"] == "[Book1]1"

        await server.call_tool("origin_write_data", {"columns": {"x": [1, 2], "y": [3, 4]}, "mode": "append_rows", "book": "Book2", "sheet": 2})
        _, p3, _ = fb.calls[-1]
        assert p3["mode"] == "append_rows"
        assert p3["target_sheet"] == "Book2!2"

        # Failure when neither columns nor table_text given -> ToolError in-process
        with pytest.raises(ToolError) as ei:
            await server.call_tool("origin_write_data", {})
        assert "columns" in str(ei.value)

    run(go())


def test_write_matrix_and_sheet_ops(tmp_path: Path) -> None:
    fb, server = make_env(tmp_path)

    async def go():
        await server.call_tool("origin_write_matrix", {"data": [[1, 2], [3, 4]], "name": "Peaks", "x_range": [0, 1], "y_range": [10, 20]})
        _, pm, _ = fb.calls[-1]
        assert fb.calls[-1][0] == "data.write_matrix"
        assert pm["x_range"] == [0, 1]
        assert pm["y_range"] == [10, 20]
        assert pm["book_long_name"] == "Peaks"

        await server.call_tool("origin_sheet_ops", {"action": "read", "book": "Book1", "sheet": 2, "start_row": 5, "max_rows": 10})
        _, pr, _ = fb.calls[-1]
        assert pr["sheet_ref"] == "Book1!2"
        assert pr["start_row"] == 5
        assert "sheet" not in pr  # sheet_ref is canonical

        await server.call_tool("origin_sheet_ops", {
            "action": "configure_columns", "sheet_ref": "[Book1]1",
            "columns": [{"col": "B", "designation": "YErr", "long_name": "SD"}],
        })
        assert fb.calls[-1][1]["columns"][0]["designation"] == "YErr"

        with pytest.raises(ToolError):
            await server.call_tool("origin_sheet_ops", {"action": "read"})

    run(go())


def test_plot_create_style_chain_and_add_plot(tmp_path: Path) -> None:
    fb, server = make_env(tmp_path)

    async def go():
        res = await server.call_tool("origin_plot", {
            "plot_type": "color_mapped_scatter", "sheet": "Book1",
            "x": "A", "y": "B", "color_col": "C", "x_title": "X (s)", "y_label": "Y",
            "style_preset": "nature", "line_width": 2.0,
        })
        assert fb.calls[0][0] == "plot.create"
        pc = fb.calls[0][1]
        assert pc["color"] == "C"  # color_col maps to child color role
        assert pc["x_title"] == "X (s)"
        assert pc["y_title"] == "Y"
        assert pc["sheet_ref"] == "Book1"
        assert fb.calls[1][0] == "style.apply"
        assert fb.calls[1][1]["preset"] == "nature"
        assert "color" not in fb.calls[1][1]  # style preset does not touch plot.create color role
        assert fb.calls[1][1]["line_width"] == 2.0
        assert count_images(res) == 1  # single final preview, not two

        # Without style_preset, only plot.create is called
        fb.calls.clear()
        await server.call_tool("origin_plot", {"plot_type": "scatter", "x": "A", "y": "B"})
        assert [c[0] for c in fb.calls] == ["plot.create"]

        # Add plot to existing layer
        await server.call_tool("origin_add_plot", {"sheet": "Book1", "graph_name": "Graph1", "y": "C", "curve_type": "scatter"})
        assert fb.calls[-1][0] == "plot.add"
        assert fb.calls[-1][1]["curve_type"] == "s"

        # Add plot into new right-Y layer routes to graph_layout and preserves summary
        res_dy = await server.call_tool("origin_add_plot", {
            "sheet": "Book1", "graph_name": "Graph1", "y": "D", "new_layer_type": "right_y", "color": "#ff0000"
        })
        cmds = [c[0] for c in fb.calls[-2:]]
        assert cmds == ["plot.layout", "style.apply"]
        assert fb.calls[-2][1]["action"] == "double_y"
        assert structured(res_dy)["new_layer"] == 2

    run(go())


def test_layout_annotate_format_fit_smooth_export_labtalk(tmp_path: Path) -> None:
    fb, server = make_env(tmp_path)

    async def go():
        await server.call_tool("origin_graph_layout", {"action": "merge", "graphs": ["G1", "G2"], "rows": 2, "cols": 1, "panel_labels": "A"})
        assert fb.calls[-1][0] == "plot.layout"
        assert fb.calls[-1][1]["keep_source"] is True
        assert fb.calls[-1][1]["panel_labels"] == "A"

        with pytest.raises(ToolError):
            await server.call_tool("origin_graph_layout", {"action": "bogus"})

        await server.call_tool("origin_annotate", {
            "graph_name": "Graph1", "annotations": [
                {"type": "text", "text": "\\g(a)=1", "x": 1, "y": 2, "bold": True},
                {"type": "hline", "value": 1.0},
            ]
        })
        assert fb.calls[-1][0] == "plot.annotate"
        assert len(fb.calls[-1][1]["annotations"]) == 2

        await server.call_tool("origin_annotate", {"graph_name": "Graph1", "type": "arrow", "x1": 0, "y1": 0, "x2": 1, "y2": 1})
        assert fb.calls[-1][1]["annotations"][0]["type"] == "arrow"

        await server.call_tool("origin_format", {"graph_name": "Graph1", "preset": "acs", "y_scale": "log10", "x_limits": [0, 10]})
        assert fb.calls[-1][0] == "style.apply"
        assert fb.calls[-1][1]["y_scale"] == "log10"
        assert fb.calls[-1][1]["x_limits"] == [0, 10]

        await server.call_tool("origin_fit", {
            "model": "Gauss", "sheet": "Book1", "x": "A", "y": "B",
            "initial_params": {"xc": 5}, "lower_bounds": {"w": 0.1}, "upper_bounds": {"w": 3.0},
        })
        pf = fb.calls[-1][1]
        assert pf["method"] == "nonlinear"
        assert pf["bounds"] == {"w": [0.1, 3.0]}
        assert pf["keep_curve"] is True

        await server.call_tool("origin_fit", {"model": "list", "query": "exp"})
        assert fb.calls[-1][1]["action"] == "list_models"

        await server.call_tool("origin_fit", {"method": "polynomial", "polyorder": 3, "sheet": "Book1", "y": "B"})
        assert fb.calls[-1][1]["method"] == "polynomial"
        assert fb.calls[-1][1]["order"] == 3

        await server.call_tool("origin_smooth", {"sheet": "Book1", "y": "B", "method": "savitzky_golay", "npts": 21})
        ps = fb.calls[-1][1]
        assert fb.calls[-1][0] == "analysis.smooth"
        assert ps["in_place"] is False
        assert ps["method"] == "savitzky_golay"

        r_exp = await server.call_tool("origin_export", {"graph_name": "Graph1", "format": "png", "width": 1800, "output_dir": "D:/out"})
        assert fb.calls[-1][0] == "io.export"
        assert fb.calls[-1][1]["width"] == 1800
        assert fb.calls[-1][1]["graph_names"] == "Graph1"
        assert count_images(r_exp) == 1  # exported PNG attached

        r_lt = await server.call_tool("origin_labtalk", {"script": "double a=2+2;", "return_vars": ["a", "s$"]})
        assert fb.calls[-1][0] == "labtalk.exec"
        assert structured(r_lt)["return_vars"]["a"] == 1.0  # FakeBridge canned
        with pytest.raises(ToolError):
            await server.call_tool("origin_labtalk", {"script": "   "})
        with pytest.raises(ToolError):
            await server.call_tool("origin_labtalk", {"script": "x" * 50001})

    run(go())


def test_every_tool_parameter_has_description_and_pagination_constraints(tmp_path: Path) -> None:
    _, server = make_env(tmp_path)

    async def go():
        tools = await server.list_tools()
        assert len(tools) == 18
        for t in tools:
            props = (t.input_schema or {}).get("properties", {})
            assert props, f"{t.name} has no parameters"
            for name, schema in props.items():
                assert isinstance(schema, dict) and schema.get("description"), f"{t.name}.{name} missing description"

        by_name = {t.name: t for t in tools}
        lw = by_name["origin_list_windows"].input_schema["properties"]
        assert lw["limit"]["minimum"] == 1 and lw["limit"]["maximum"] == 200
        assert lw["offset"]["minimum"] == 0
        st = by_name["origin_search_templates"].input_schema["properties"]
        assert st["limit"]["minimum"] == 1 and st["limit"]["maximum"] == 100
        insp = by_name["origin_inspect"].input_schema["properties"]
        assert insp["sample_rows"]["maximum"] == 200
        assert insp["max_items"]["maximum"] == 1000
        assert insp["preview_width"]["maximum"] == 4000
        so = by_name["origin_sheet_ops"].input_schema["properties"]
        assert so["max_rows"]["maximum"] == 1000 and so["max_rows"]["minimum"] == 1
        exp = by_name["origin_export"].input_schema["properties"]
        width_schema = next(a for a in exp["width"]["anyOf"] if a.get("type") == "integer")
        dpi_schema = next(a for a in exp["dpi"]["anyOf"] if a.get("type") == "number")
        assert width_schema["minimum"] == 16 and width_schema["maximum"] == 20000
        assert dpi_schema["exclusiveMinimum"] == 0

    run(go())


def test_compose_sheet_ref_and_curve_type_helpers() -> None:
    assert compose_sheet_ref("[Book1]1") == "[Book1]1"
    assert compose_sheet_ref(None, "Book2", 3) == "Book2!3"
    assert compose_sheet_ref("1", "Book2") == "Book2!1"
    assert compose_sheet_ref(None, None, "Book1!Sheet2") == "Book1!Sheet2"
    assert compose_sheet_ref(None, "Book3", None) == "Book3"
    assert normalize_curve_type("scatter") == "s"
    assert normalize_curve_type("line_symbol") == "y"
    assert normalize_curve_type("column") == "c"
    assert normalize_curve_type(203) == 203
    assert normalize_curve_type("203") == 203


def test_cli_rejects_non_loopback_without_allow_remote() -> None:
    from origin_mcp.cli import main

    with pytest.raises(SystemExit) as ei:
        main(["--transport", "streamable-http", "--host", "0.0.0.0"])
    assert ei.value.code == 2

    with pytest.raises(SystemExit) as ei2:
        main(["--transport", "streamable-http", "--port", "99999"])
    assert ei2.value.code == 2


def test_cli_hidden_and_env_connection_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    from origin_mcp.cli import build_arg_parser, resolve_connection_defaults

    parser = build_arg_parser()
    monkeypatch.delenv("ORIGIN_MCP_VISIBLE", raising=False)
    monkeypatch.delenv("ORIGIN_MCP_MODE", raising=False)

    # Default is silent hidden mode with a dedicated new Origin (never hides an existing Origin)
    assert resolve_connection_defaults(parser.parse_args([])) == ("new", False)
    assert resolve_connection_defaults(parser.parse_args(["--mode", "attach"])) == ("new", False)
    assert resolve_connection_defaults(parser.parse_args(["--hidden"])) == ("new", False)
    # Hidden mode always uses a dedicated new hidden Origin, never attaches to/hides an existing one
    assert resolve_connection_defaults(parser.parse_args(["--hidden", "--mode", "attach"])) == ("new", False)
    # Explicit --visible opts in to a visible Origin
    assert resolve_connection_defaults(parser.parse_args(["--visible"])) == ("attach", True)
    assert resolve_connection_defaults(parser.parse_args(["--visible", "--mode", "new"])) == ("new", True)

    monkeypatch.setenv("ORIGIN_MCP_VISIBLE", "0")
    assert resolve_connection_defaults(parser.parse_args([])) == ("new", False)
    assert resolve_connection_defaults(parser.parse_args(["--mode", "attach"])) == ("new", False)
    # CLI --visible overrides env ORIGIN_MCP_VISIBLE=0
    assert resolve_connection_defaults(parser.parse_args(["--visible"])) == ("attach", True)
    monkeypatch.setenv("ORIGIN_MCP_MODE", "attach")
    assert resolve_connection_defaults(parser.parse_args([])) == ("new", False)

    monkeypatch.setenv("ORIGIN_MCP_VISIBLE", "1")
    monkeypatch.setenv("ORIGIN_MCP_MODE", "new")
    assert resolve_connection_defaults(parser.parse_args([])) == ("new", True)
    assert resolve_connection_defaults(parser.parse_args(["--mode", "attach"])) == ("attach", True)
    # --hidden still wins over env visible=1
    assert resolve_connection_defaults(parser.parse_args(["--hidden"])) == ("new", False)


def test_resources_read_in_process(tmp_path: Path) -> None:
    _, server = make_env(tmp_path)

    async def go():
        r1 = await server.read_resource("origin://cheatsheet")
        items1 = r1 if isinstance(r1, list) else r1.contents
        text1 = getattr(items1[0], "content", None) or getattr(items1[0], "text", "")
        assert "origin_plot" in text1
        r2 = await server.read_resource("origin://recipes")
        items2 = r2 if isinstance(r2, list) else r2.contents
        body = getattr(items2[0], "content", None) or getattr(items2[0], "text", "")
        payload = json.loads(body)
        assert payload["count"] == 57

    run(go())
