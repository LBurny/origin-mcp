from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from mcp_types import ImageContent

from origin_mcp.bridge import OriginBridge, build_remote_error
from origin_mcp.data_ops import _select_native_sheet, import_file
from origin_mcp.errors import OriginMcpError
from origin_mcp.io_ops import default_export_dir, export_graphs
from origin_mcp.server import create_server


class _FakeOpLT:
    def __init__(self, ok: bool) -> None:
        self._ok = ok
        self.scripts: list[str] = []

    def lt_exec(self, script: str) -> bool:
        self.scripts.append(script)
        return self._ok

    def get_lt_str(self, name: str) -> str:
        return "Graph1" if name.endswith("$") else "str"


class _FakePOLt:
    def LT_evaluate(self, name: str) -> float:
        if name == "bad":
            raise ValueError("undefined variable")
        return 1.5


class _FakeSessionLT:
    def __init__(self, ok: bool) -> None:
        self._lt = _FakeOpLT(ok)
        self._po_lt = _FakePOLt()

    def ensure_connected(self) -> None:
        return None

    def _op(self) -> _FakeOpLT:
        return self._lt

    def _po(self) -> _FakePOLt:
        return self._po_lt


def test_run_labtalk_failure_raises_origin_mcp_error() -> None:
    from origin_mcp.host_handlers import run_labtalk

    s = _FakeSessionLT(ok=False)
    with pytest.raises(OriginMcpError) as ei:
        run_labtalk(s, {"script": "plotxy iy:=[Book1]1!(1,2)", "return_vars": []})
    assert "LabTalk" in ei.value.message
    assert ei.value.hint  # actionable Chinese hint present


def test_run_labtalk_partial_return_vars_gives_warnings() -> None:
    from origin_mcp.host_handlers import run_labtalk

    s = _FakeSessionLT(ok=True)
    out = run_labtalk(s, {"script": "a=1.5;", "return_vars": ["a", "bad", "page.name$"]})
    assert out["executed"] is True
    assert out["return_vars"]["a"] == 1.5
    assert out["return_vars"]["page.name$"] == "Graph1"
    assert isinstance(out["return_vars"]["bad"], dict) and "error" in out["return_vars"]["bad"]
    assert out.get("warnings") and any("bad" in w for w in out["warnings"])


class _FakeExportGP:
    def __init__(self, name: str, behavior: str, out_dir: Path) -> None:
        self.name = name
        self.behavior = behavior
        self.out_dir = out_dir

    def lt_exec(self, script: str) -> bool:
        return False

    def save_fig(self, target: str, type: str = "png", **kwargs: Any) -> None:
        if self.behavior == "fail":
            raise RuntimeError("simulated save_fig failure")
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        if self.behavior == "huge":
            Path(target).write_bytes(b"P" * 2_000_000)
        else:
            Path(target).write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)


class _FakeExportSession:
    def __init__(self, gps: dict[str, _FakeExportGP], project_dir: str = "") -> None:
        self.gps = gps
        self._project_dir = project_dir

    def ensure_connected(self) -> None:
        return None

    def _op(self) -> Any:
        return object()

    def status(self) -> dict[str, Any]:
        return {"project_dir": self._project_dir}

    def resolve_graph(self, name: str) -> _FakeExportGP:
        if name == "active":
            return next(iter(self.gps.values()))
        return self.gps[name]


def test_default_export_dir_precedence_and_unsaved_fallback(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    s_proj = _FakeExportSession({}, project_dir=str(proj))
    s_unsaved = _FakeExportSession({}, project_dir="")

    monkeypatch.delenv("ORIGIN_MCP_EXPORT_DIR", raising=False)
    assert default_export_dir(s_proj) == proj / "origin_exports"

    # Unsaved project never falls back to Path.cwd()/origin_exports
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    unsaved_dir = default_export_dir(s_unsaved)
    assert unsaved_dir != Path.cwd() / "origin_exports"
    assert unsaved_dir == fake_home / "Documents" / "origin_exports"

    # Env override beats project_dir
    env_dir = tmp_path / "custom_exports"
    monkeypatch.setenv("ORIGIN_MCP_EXPORT_DIR", str(env_dir))
    assert default_export_dir(s_proj) == env_dir


def test_export_graphs_all_failed_raises_and_partial_reports(tmp_path: Path) -> None:
    gps = {
        "G_OK": _FakeExportGP("G_OK", "ok", tmp_path),
        "G_BAD": _FakeExportGP("G_BAD", "fail", tmp_path),
        "G_BAD2": _FakeExportGP("G_BAD2", "fail", tmp_path),
    }
    s = _FakeExportSession(gps, project_dir=str(tmp_path))

    with pytest.raises(OriginMcpError):
        export_graphs(s, {"graph_names": ["G_BAD", "G_BAD2"], "format": "png", "preview": False})

    part = export_graphs(s, {"graph_names": ["G_OK", "G_BAD"], "format": "png", "preview": False})
    assert part["exported_count"] == 1 and part["failed_count"] == 1 and part["partial"] is True

    # overwrite='skip' on existing file is intentional skip, not failure
    existing = tmp_path / "origin_exports" / "G_OK.png"
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_bytes(b"exists")
    skip_res = export_graphs(s, {"graph_name": "G_OK", "format": "png", "overwrite": "skip", "preview": False})
    assert skip_res["skipped_count"] == 1 and skip_res["failed_count"] == 0 and skip_res["partial"] is False


def test_export_graphs_huge_png_uses_thumbnail_preview(tmp_path: Path, monkeypatch) -> None:
    gp = _FakeExportGP("BigG", "huge", tmp_path)
    s = _FakeExportSession({"BigG": gp}, project_dir=str(tmp_path))
    thumb = tmp_path / "thumb_small.png"
    thumb.write_bytes(b"\x89PNG\r\n\x1a\nsmall")

    monkeypatch.setattr("origin_mcp.session_ops.render_graph_preview", lambda g, width=800: str(thumb))
    res = export_graphs(s, {"graph_name": "BigG", "format": "png", "preview": True, "width": 20000})
    entry = res["exported"][0]
    assert entry["ok"] is True
    assert entry.get("preview_png") == str(thumb)


class _BridgeForExport:
    def __init__(self, tmp_path: Path, data: dict[str, Any]) -> None:
        self.data = data
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, cmd: str, params: dict[str, Any] | None = None, *, timeout: float = 180.0) -> Any:
        self.calls.append((cmd, dict(params or {})))
        return self.data


def test_origin_export_wrapper_preview_flag_and_resolved_format(tmp_path: Path) -> None:
    p_png = tmp_path / "out.png"
    p_png.write_bytes(b"\x89PNG\r\n\x1a\nabc")
    p_thumb = tmp_path / "thumb.png"
    p_thumb.write_bytes(b"\x89PNG\r\n\x1a\nthumb")
    data = {
        "format": "png",
        "exported_count": 1,
        "exported": [{"graph_name": "G1", "path": str(p_png), "ok": True, "format": "png", "preview_png": str(p_thumb)}],
    }

    async def go():
        b = _BridgeForExport(tmp_path, data)
        s = create_server(bridge=b)
        r1 = await s.call_tool("origin_export", {"graph_name": "G1", "format": "png", "preview": False})
        assert [c for c in r1.content if getattr(c, "type", None) == "image"] == []

        r2 = await s.call_tool("origin_export", {"graph_name": "G1", "format": "pdf", "file": "out.png"})
        # Resolved format is png and preview defaults True -> inline preview image attached
        assert len([c for c in r2.content if getattr(c, "type", None) == "image"]) == 1

        r3 = await s.call_tool("origin_export", {"graph_name": "G1", "format": "png", "preview": True})
        imgs = [c for c in r3.content if getattr(c, "type", None) == "image"]
        assert len(imgs) == 1 and imgs[0].type == "image"
        assert isinstance(imgs[0], ImageContent)

    asyncio.run(go())


def test_annotations_match_actual_destructiveness() -> None:
    async def go():
        s = create_server(bridge=object())
        by = {t.name: t for t in await s.list_tools()}
        assert by["origin_smooth"].annotations.destructive_hint is False
        assert by["origin_export"].annotations.destructive_hint is True
        assert by["origin_export"].annotations.idempotent_hint is False
        assert by["origin_labtalk"].annotations.destructive_hint is True
        assert by["origin_sheet_ops"].annotations.destructive_hint is True
        for ro in ("origin_list_windows", "origin_inspect", "origin_search_templates"):
            assert by[ro].annotations.read_only_hint is True
            assert by[ro].annotations.destructive_hint is False

    asyncio.run(go())


def test_native_import_sheet_name_and_zero_based_index() -> None:
    sheets = [type("WS", (), {"name": n})() for n in ("Sheet1", "Data2", "Data3")]

    class FakeBook:
        def __init__(self, name: str) -> None:
            self.name = name
            self.obj = type("Obj", (), {"Layers": type("L", (), {"GetCount": lambda self: 3})()})()

        def __getitem__(self, idx: int) -> Any:
            return sheets[idx]

    fb = FakeBook("W1")
    calls: list[int] = []

    class FakeWks:
        name = "Sheet1"

    class FakeS:
        def resolve_sheet(self, ref: str) -> Any:
            raise AssertionError("string sheet lookup should use workbook indexing first")

    # Direct 0-based int selects wb[idx0]
    sel = _select_native_sheet(FakeS(), fb, FakeWks(), 2)
    assert sel is sheets[2]

    # Named sheet selects by worksheet short name
    sel_name = _select_native_sheet(FakeS(), fb, FakeWks(), "Data2")
    assert sel_name is sheets[1]

    # 0 selects first sheet, None/"" leaves current wks untouched
    first = _select_native_sheet(FakeS(), fb, FakeWks(), 0)
    assert first is sheets[0]
    cur = FakeWks()
    assert _select_native_sheet(FakeS(), fb, cur, None) is cur


def test_origin_import_file_wrapper_passes_string_sheet_to_native() -> None:
    class B:
        def __init__(self) -> None:
            self.params: dict[str, Any] = {}

        async def call(self, cmd: str, params: dict[str, Any] | None = None, *, timeout: float = 180.0) -> Any:
            self.params = dict(params or {})
            return {"sheet_ref": "[W]1"}

    async def go():
        b = B()
        s = create_server(bridge=b)
        await s.call_tool("origin_import_file", {"file_path": "D:/book.xlsx", "native": True, "sheet": "RawData"})
        assert b.params["sheet"] == "RawData"

    asyncio.run(go())


def test_template_install_dirs_discovery(tmp_path: Path, monkeypatch) -> None:
    from origin_mcp.templates import _discover_originlab_install_dirs

    root = tmp_path / "OriginLab"
    (root / "Origin2025").mkdir(parents=True)
    (root / "Origin2027").mkdir(parents=True)
    (root / "Origin2026").mkdir(parents=True)
    (root / "OriginNotes").write_text("not a dir", encoding="utf-8")
    (root / "OtherTool").mkdir(parents=True)

    dirs = _discover_originlab_install_dirs(root)
    names = [d.name for d in dirs]
    assert names == ["Origin2025", "Origin2026", "Origin2027"]


def test_build_remote_error_fallback_hint_for_com_errors() -> None:
    e = build_remote_error({"name": "COMError", "message": "COMException(hr=0x80020009): Exception occurred", "hint": ""}, [])
    assert e.hint  # non-empty actionable hint added
    assert "origin_list_windows" in e.hint or "origin_inspect" in e.hint

    e2 = build_remote_error({"name": "OriginMcpError", "message": "找不到列", "hint": "检查列名"}, ["dialog text"])
    assert e2.hint == "检查列名"
    assert "dialog text" in e2.message


def test_origin_state_event_helper_shape() -> None:
    from origin_mcp.host_handlers import _origin_state_event

    fake_s = type("S", (), {"origin_pid": 123, "owned": True, "_last_visible": False, "_dde_shield_pid": 456})()
    ev = _origin_state_event(fake_s)
    assert ev == {"type": "event", "name": "origin_state", "pid": 123, "owned": True, "visible": False, "dde_shield_pid": 456}
