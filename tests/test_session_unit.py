from __future__ import annotations

import pytest

from origin_mcp.errors import OriginMcpError
from origin_mcp.session import OriginSession, col_letter


class FakeColObj:
    def __init__(self, type_code: int = 0, long_name: str = "", units: str = "") -> None:
        self._type = type_code
        self._lname = long_name
        self._units = units

    def GetType(self) -> int:
        return self._type

    def PutType(self, v: int) -> None:
        self._type = v


class FakeWks:
    name = "1"

    def __init__(self) -> None:
        self.cols = 4
        self.rows = 5
        self.cols_meta = [
            ("A", "Time", "s", 3, [0, 1, 2, 3, 4]),
            ("B", "Intensity", "a.u.", 0, [10.0, 20.0, float("nan"), 40.0, 50.0]),
            ("C", "Other", "", 0, [1.0, 2.0, 3.0, 4.0, 5.0]),
            ("D", "Err", "", 2, [0.1, 0.2, 0.1, 0.2, 0.3]),
        ]
        self.obj = [FakeColObj(m[3]) for m in self.cols_meta]
        for i, o in enumerate(self.obj):
            o._lname = self.cols_meta[i][1]

    def _col_index(self, name: str) -> int:
        for i, m in enumerate(self.cols_meta):
            if m[0].casefold() == name.casefold() or m[1].casefold() == name.casefold():
                return i
        return -1

    def lt_col_index(self, name) -> int:
        return self._col_index(name) + 1 if isinstance(name, str) else int(name) + 1

    def lt_range(self, *_args) -> str:
        return "[Book1]1"

    def get_label(self, i: int, kind: str = "L") -> str:
        if kind == "L":
            return self.cols_meta[i][1]
        if kind == "U":
            return self.cols_meta[i][2]
        return ""

    def to_list(self, i: int) -> list:
        return list(self.cols_meta[i][4])

    def get_book(self):
        class B:
            name = "Book1"
        return B()


def make_session() -> OriginSession:
    s = OriginSession.__new__(OriginSession)
    s._ensure_fn = lambda: None
    return s


def test_col_letter() -> None:
    assert col_letter(0) == "A"
    assert col_letter(26) == "AA"


def test_resolve_col_rules() -> None:
    s = make_session()
    wks = FakeWks()
    assert s.resolve_col(wks, 1) == 0
    assert s.resolve_col(wks, 4) == 3
    assert s.resolve_col(wks, "B") == 1
    assert s.resolve_col(wks, "Intensity") == 1
    assert s.resolve_col(wks, "3") == 2
    assert s.resolve_col(wks, "#", allow_row_number=True) == "#"
    with pytest.raises(OriginMcpError):
        s.resolve_col(wks, True)
    with pytest.raises(OriginMcpError) as ei:
        s.resolve_col(wks, 0)
    assert "1" in ei.value.hint or "1" in str(ei.value)
    with pytest.raises(OriginMcpError) as ei2:
        s.resolve_col(wks, "ZZ")
    assert "Intensity" in str(ei2.value) or "B(" in str(ei2.value)


def test_col_summary_and_designations_and_preview() -> None:
    s = make_session()
    wks = FakeWks()
    summary = s.col_summary(wks)
    assert summary[0] == {
        "col_index": 0, "col_num": 1, "col": "A", "long_name": "Time",
        "units": "s", "comments": "", "designation": "X", "type_code": 3,
    }
    assert summary[3]["designation"] == "YErr"
    s.set_col_designation(wks, 1, "Z")
    assert s.designation_of(wks, 1) == "Z"
    s.set_col_designation(wks, 1, "Y")


def test_inspect_worksheet_preview_hides_nan() -> None:
    s = make_session()
    wks = FakeWks()

    class FakeOp:
        def find_sheet(self, kind, ref=""):
            return wks

    s._op = lambda: FakeOp()
    s.ensure_connected = lambda: None
    out = s.inspect_target("worksheet", name="Book1", sample_rows=5)
    assert out["n_cols"] == 4
    assert out["preview"][2]["B"] is None  # NaN becomes None
    assert out["preview"][0]["A"] == 0


def test_resolve_sheet_handles_positional_lt_range_and_bang_refs() -> None:
    # Mimic originpro WBook / WSheet: sheets have non-numeric short names while lt_range(False) uses 1-based index
    class _Sheet:
        def __init__(self, name: str) -> None:
            self.name = name

    class _Book:
        name = "FitSmoothData"

        def __init__(self) -> None:
            self._sheets = [_Sheet("1"), _Sheet("FitCurve1"), _Sheet("NLFit1"), _Sheet("NLFit2"), _Sheet("GaussFitCurve")]
            book_ref = self

            class _Layers:
                def GetCount(self_inner):
                    return len(book_ref._sheets)

            self.obj = type("_Obj", (), {"Layers": _Layers()})()

        def __iter__(self):
            raise AssertionError("WBook must not be iterated via IEnumVARIANT")

        def __getitem__(self, i):
            return self._sheets[i]

    book = _Book()

    class FakeOp:
        def find_sheet(self, kind, ref=""):
            ref = str(ref)
            # Simulate po.FindWorksheet: matches only sheet SHORT NAME after ']' (or book active sheet)
            if ref == "[FitSmoothData]1":
                return book._sheets[0]
            for s in book._sheets:
                if ref == f"[FitSmoothData]{s.name}":
                    return s
            if ref in ("FitSmoothData", "[FitSmoothData]"):
                return book._sheets[0]
            return None

        def find_book(self, kind, name):
            if name in ("FitSmoothData", "[FitSmoothData]"):
                return book
            return None

    s = OriginSession.__new__(OriginSession)
    s.ensure_connected = lambda: None
    s._op = lambda: FakeOp()

    # Positional ref '[FitSmoothData]5' -> 5th sheet (index 4, short name 'GaussFitCurve')
    w5 = s.resolve_sheet("[FitSmoothData]5")
    assert w5.name == "GaussFitCurve"
    # Book!Sheet-name ref
    wj = s.resolve_sheet("FitSmoothData!NLFit2")
    assert wj.name == "NLFit2"
    # Book + sheet kwarg
    ws_kw = s.resolve_sheet("FitSmoothData", 2)
    assert ws_kw.name == "FitCurve1"


def _make_conn_session(monkeypatch: pytest.MonkeyPatch, alive_pids: set[int], eval_side_effect) -> OriginSession:
    from origin_mcp import session as sess_mod

    monkeypatch.setattr(sess_mod, "origin_pids", lambda: set(alive_pids))
    monkeypatch.setattr(sess_mod.time, "sleep", lambda _s: None)

    class FakeApp:
        def __init__(self) -> None:
            self.calls = 0

        def LT_evaluate(self, expr: str):
            self.calls += 1
            if isinstance(eval_side_effect, Exception):
                raise eval_side_effect
            if isinstance(eval_side_effect, list):
                v = eval_side_effect[min(self.calls - 1, len(eval_side_effect) - 1)]
                if isinstance(v, Exception):
                    raise v
                return v
            return eval_side_effect

    s = OriginSession.__new__(OriginSession)
    s._app = FakeApp()
    s.origin_pid = 1234
    s.mode = "new"
    s.owned = True
    s._last_visible = True
    return s


def test_is_connected_retries_transient_com_busy_and_keeps_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _make_conn_session(monkeypatch, {1234}, [RuntimeError("RPC_E_CALL_REJECTED"), RuntimeError("busy"), 10.4])
    assert s._is_connected() is True
    assert s._app.calls == 3


def test_is_connected_false_when_origin_process_exited(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _make_conn_session(monkeypatch, set(), 10.4)
    assert s._is_connected() is False


def test_ensure_connected_never_spawns_new_origin_while_process_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _make_conn_session(monkeypatch, {1234}, RuntimeError("Origin is busy"))
    called = []

    def fake_connect(*args, **kwargs):
        called.append(1)
        raise AssertionError("must never reconnect/spawn while origin_pid is still alive")

    s.connect = fake_connect
    with pytest.raises(OriginMcpError) as ei:
        s.ensure_connected()
    assert called == []
    assert "1234" in str(ei.value) or "无响应" in str(ei.value) or "正忙" in str(ei.value)


def test_ensure_connected_reconnects_when_origin_process_dead(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _make_conn_session(monkeypatch, set(), RuntimeError("server died"))
    called = []

    def fake_connect(mode=None, visible=None):
        called.append(mode)
        return {"connected": True}

    s.connect = fake_connect
    s.ensure_connected()
    assert called == ["new"]


def test_ensure_connected_reconnect_preserves_hidden_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _make_conn_session(monkeypatch, set(), RuntimeError("server died"))
    s._last_visible = False
    called = []

    def fake_connect(mode=None, visible=None):
        called.append((mode, visible))
        return {"connected": True}

    s.connect = fake_connect
    s.ensure_connected()
    assert called == [("new", False)]


def test_env_flag_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    from origin_mcp.session import env_flag

    monkeypatch.delenv("ORIGIN_MCP_TEST_FLAG", raising=False)
    assert env_flag("ORIGIN_MCP_TEST_FLAG", True) is True
    assert env_flag("ORIGIN_MCP_TEST_FLAG", False) is False
    for raw in ("0", "false", "NO", "off"):
        monkeypatch.setenv("ORIGIN_MCP_TEST_FLAG", raw)
        assert env_flag("ORIGIN_MCP_TEST_FLAG", True) is False
    for raw in ("1", "true", "YES", "on"):
        monkeypatch.setenv("ORIGIN_MCP_TEST_FLAG", raw)
        assert env_flag("ORIGIN_MCP_TEST_FLAG", False) is True
    monkeypatch.setenv("ORIGIN_MCP_TEST_FLAG", "unexpected")
    assert env_flag("ORIGIN_MCP_TEST_FLAG", True) is True


def test_session_default_visible_and_connect_visible_false_hides(monkeypatch: pytest.MonkeyPatch) -> None:
    assert OriginSession()._last_visible is False  # hidden/silent is the default
    assert OriginSession(default_visible=True)._last_visible is True

    s = OriginSession(default_mode="new", default_visible=False)
    monkeypatch.setattr(s, "_is_connected", lambda: True)
    applied: list[bool] = []
    monkeypatch.setattr(s, "_apply_visible", lambda v: applied.append(bool(v)))
    s.status = lambda: {"connected": True, "visible": s._last_visible}
    st = s.connect(mode="new", visible=False)
    assert applied == [False]
    assert st["visible"] is False
    assert s._last_visible is False
    # Explicit visible=True still works as an override
    st2 = s.connect(mode="new", visible=True)
    assert applied == [False, True]
    assert st2["visible"] is True
    assert s._last_visible is True


def test_host_dispatcher_hidden_env_creates_hidden_new_session(monkeypatch: pytest.MonkeyPatch) -> None:
    from origin_mcp import host_handlers

    captured: dict[str, object] = {}

    class FakeSession:
        def __init__(self, default_mode="attach", on_pid_change=None, default_visible=True):
            captured.update(mode=default_mode, visible=default_visible)

    monkeypatch.setattr(host_handlers, "OriginSession", FakeSession)
    monkeypatch.delenv("ORIGIN_MCP_MODE", raising=False)

    # Default (env unset): hidden dedicated Origin
    monkeypatch.delenv("ORIGIN_MCP_VISIBLE", raising=False)
    host_handlers.build_dispatcher()
    assert captured == {"mode": "new", "visible": False}

    monkeypatch.setenv("ORIGIN_MCP_VISIBLE", "0")
    host_handlers.build_dispatcher()
    assert captured == {"mode": "new", "visible": False}

    monkeypatch.setenv("ORIGIN_MCP_VISIBLE", "1")
    host_handlers.build_dispatcher()
    assert captured == {"mode": "attach", "visible": True}

    monkeypatch.setenv("ORIGIN_MCP_VISIBLE", "0")
    monkeypatch.setenv("ORIGIN_MCP_MODE", "attach")
    host_handlers.build_dispatcher()
    assert captured == {"mode": "new", "visible": False}


def test_shutdown_cleanup_closes_owned_hidden_origin_but_detaches_otherwise(monkeypatch: pytest.MonkeyPatch) -> None:
    # Owned hidden instance: close cleanly so no invisible Origin process leaks after server exit
    s = OriginSession(default_mode="new", default_visible=False)
    s.owned = True
    s._app = object()
    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(s, "close_owned", lambda confirm=False: calls.append(("close", confirm)) or {"closed_owned_origin": True})
    monkeypatch.setattr(s, "detach", lambda: calls.append(("detach", None)) or {"connected": False})
    s.shutdown_cleanup()
    assert calls == [("close", True)]

    # Attached hidden Origin (not owned) must never be closed
    s2 = OriginSession(default_mode="attach", default_visible=False)
    s2.owned = False
    s2._app = object()
    calls2: list[tuple[str, object]] = []
    monkeypatch.setattr(s2, "close_owned", lambda confirm=False: calls2.append(("close", confirm)) or {"closed_owned_origin": True})
    monkeypatch.setattr(s2, "detach", lambda: calls2.append(("detach", None)) or {"connected": False})
    s2.shutdown_cleanup()
    assert calls2 == [("detach", None)]

    # Owned visible Origin keeps existing behavior: detach and leave window open for the user
    s3 = OriginSession(default_mode="new", default_visible=True)
    s3.owned = True
    s3._app = object()
    calls3: list[tuple[str, object]] = []
    monkeypatch.setattr(s3, "close_owned", lambda confirm=False: calls3.append(("close", confirm)) or {"closed_owned_origin": True})
    monkeypatch.setattr(s3, "detach", lambda: calls3.append(("detach", None)) or {"connected": False})
    s3.shutdown_cleanup()
    assert calls3 == [("detach", None)]


def test_detach_closes_owned_hidden_instance_only(monkeypatch: pytest.MonkeyPatch) -> None:
    s = OriginSession(default_mode="new", default_visible=False)
    s.owned = True
    s._app = object()
    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(s, "close_owned", lambda confirm=False: calls.append(("close", confirm)) or {"closed_owned_origin": True})
    res = s.detach()
    assert calls == [("close", True)]
    assert res["connected"] is False and res["origin_closed"] is True and res["closed_owned_origin"] is True

    # Visible owned Origin keeps detach semantics: release COM only, leave window open
    s2 = OriginSession(default_mode="new", default_visible=True)
    s2.owned = True
    s2._app = object()

    class FakePO:
        _app = None

    monkeypatch.setattr(s2, "_po", lambda: FakePO())
    monkeypatch.setattr(s2, "_emit_pid", lambda pid: None)
    close_calls: list[object] = []
    monkeypatch.setattr(s2, "close_owned", lambda confirm=False: close_calls.append(confirm))
    res2 = s2.detach()
    assert close_calls == []
    assert res2["connected"] is False and res2["origin_closed"] is False


def test_list_windows_normalizes_singular_kind_values() -> None:
    from origin_mcp.session_ops import list_windows

    seen: list[str] = []

    class FakeSession:
        def list_windows(self, kind="all", limit=50, offset=0):
            seen.append(kind)
            return {"items": [], "total": 0}

    for raw, expected in [("matrix", "matrix"), ("matrices", "matrix"), ("workbook", "workbook"), ("workbooks", "workbook"), ("graph", "graph"), ("unknown", "all")]:
        list_windows(FakeSession(), {"kind": raw})
        assert seen[-1] == expected, f"kind={raw!r} mapped to {seen[-1]!r}, expected {expected!r}"


def test_detach_keeps_owned_hidden_origin_if_window_is_actually_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    # An external .opju DDE open can reveal a hidden Origin before session state updates;
    # detach/shutdown must then release COM instead of closing the now-visible Origin.
    from origin_mcp import session as sess_mod

    s = OriginSession(default_mode="new", default_visible=False)
    s.owned = True
    s._app = object()
    s.origin_pid = 4321
    closes: list[bool] = []
    monkeypatch.setattr(sess_mod, "origin_pids", lambda: {4321})
    monkeypatch.setattr(sess_mod, "origin_window_visible", lambda _pid: True)
    monkeypatch.setattr(s, "close_owned", lambda confirm=False: closes.append(confirm) or {"closed_owned_origin": True})

    class FakePO:
        _app = None

    monkeypatch.setattr(s, "_po", lambda: FakePO())
    monkeypatch.setattr(s, "_emit_pid", lambda pid: None)
    res = s.detach()
    assert closes == []
    assert res["origin_closed"] is False

    # Still hidden -> detach auto-closes as before.
    s._app = object()
    s.owned = True
    monkeypatch.setattr(sess_mod, "origin_window_visible", lambda _pid: False)
    res2 = s.detach()
    assert closes == [True]
    assert res2["origin_closed"] is True
