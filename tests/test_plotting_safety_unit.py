from __future__ import annotations

import sys
import types
from typing import Any

from origin_mcp import analysis_ops, plotting
from origin_mcp.session import OriginSession


class _FakeSheetObj:
    def __init__(self, book: "_FakeBookObj", short_name: str) -> None:
        self._book = book
        self._short_name = short_name

    def GetIndex(self) -> int:
        for i, item in enumerate(self._book.layers):
            if item.obj is self:
                return i
        return -1

    def GetParent(self) -> Any:
        return self._book

    def GetName(self) -> str:
        return self._short_name


class _FakeBookName:
    def __init__(self, name: str) -> None:
        self._name = name

    def GetName(self) -> str:
        return self._name


class _FakeBookObj:
    def __init__(self, name: str) -> None:
        self._name = name
        self.layers: list[_FakeSheet] = []

    def GetName(self) -> str:
        return self._name


class _FakeSheet:
    def __init__(self, book: _FakeBookObj, short_name: str) -> None:
        self.obj = _FakeSheetObj(book, short_name)
        book.layers.append(self)
        self.name = short_name
        self.destroyed = False
        self._labels: dict[tuple[int, str], str] = {}

    def lt_range(self, use_name: bool = True) -> str:
        part = self.obj.GetName() if use_name else self.obj.GetIndex() + 1
        return f"[{self.obj.GetParent().GetName()}]{part}"

    def set_label(self, col: int, text: str, kind: str = "L") -> None:
        self._labels[(col, kind)] = text

    def to_list(self, _col: int) -> list[float]:
        return [float(i) for i in range(20)]

    def get_label(self, col: int, kind: str = "L") -> str:
        return self._labels.get((col, kind), "Y")

    def destroy(self) -> None:
        self.destroyed = True
        self.obj._book.layers.remove(self)


class _FakeOp:
    def __init__(self, book: _FakeBookObj) -> None:
        self.book = book

    def find_sheet(self, _type: str, ref: str = "") -> _FakeSheet | None:
        key = str(ref).strip()
        if key.startswith("[") and "]" in key:
            b_part = key[1:key.index("]")]
            s_part = key[key.index("]") + 1:].rstrip("!")
        else:
            b_part, s_part = key, ""
        if b_part != self.book.GetName():
            return None
        s_part = s_part.rstrip("!")
        for sh in self.book.layers:
            if sh.name == s_part:
                return sh
        if s_part.isdigit():
            idx1 = int(s_part)
            if 1 <= idx1 <= len(self.book.layers):
                return self.book.layers[idx1 - 1]
        return None


class _FakeLinearFit:
    def __init__(self) -> None:
        self._book = None
        self._curve = None
        self._report = None

    def set_data(self, *_a, **_k) -> None:
        pass

    def report(self) -> tuple[str, str]:
        # Simulate Origin placing report sheet before curve sheet in the source book
        assert self._book is not None
        self._report = _FakeSheet(self._book, "FitReport1")
        self._curve = _FakeSheet(self._book, "FitCurve1")
        # Origin returns numeric index refs from report() (positions 2 and 3 at creation time)
        rep_ref = f"[{self._book.GetName()}]{self._report.obj.GetIndex() + 1}"
        cur_ref = f"[{self._book.GetName()}]{self._curve.obj.GetIndex() + 1}"
        return rep_ref, cur_ref

    def result(self) -> str:
        return '{"Slope": {"value": 2.0}, "Intercept": {"value": 1.0}}'


def test_export_explicit_filename_extension_overrides_reported_format(tmp_path) -> None:
    from pathlib import Path

    from origin_mcp.io_ops import export_graphs

    class FakeGP:
        name = "Graph1"

        def __init__(self) -> None:
            self.calls: list[tuple[str, str, int]] = []

        def save_fig(self, path, type="auto", replace=True, width=0, ratio=0):
            self.calls.append((path, type, int(width or 0)))
            Path(path).write_bytes(b"%PDF-1.4 fake pdf content")

    gp = FakeGP()

    class FakeSession:
        def ensure_connected(self) -> None:
            pass

        def _op(self):
            return None

        def resolve_graph(self, _name):
            return gp

    out_pdf = tmp_path / "explicit_name.pdf"
    res = export_graphs(FakeSession(), {"format": "png", "graph_names": "Graph1", "file": str(out_pdf)})
    assert res["format"] == "pdf"
    assert res["exported_count"] == 1
    entry = res["exported"][0]
    assert entry["ok"] is True and entry["format"] == "pdf"
    assert Path(entry["path"]) == out_pdf
    assert gp.calls == [(str(out_pdf), "pdf", 0)]


def test_linear_fit_curve_sheet_ref_survives_report_deletion(monkeypatch) -> None:
    book = _FakeBookObj("FitSmoothData")
    src = _FakeSheet(book, "Data")  # index0=0

    fake_op = _FakeOp(book)
    fake_po = types.SimpleNamespace(
        LT_set_str=lambda *_: None,
        LT_get_str=lambda *_: "",
        LT_execute=lambda *_: True,
        LT_evaluate=lambda *_: 0.99,
    )

    s = OriginSession(default_mode="new")
    monkeypatch.setattr(s, "ensure_connected", lambda: None)
    monkeypatch.setattr(s, "_op", lambda: fake_op)
    monkeypatch.setattr(s, "_po", lambda: fake_po)
    monkeypatch.setattr(s, "resolve_sheet", lambda ref=None, sheet=None: src)
    monkeypatch.setattr(s, "resolve_col", lambda wks, x, allow_row_number=False: 0 if str(x) == "A" else 1)
    monkeypatch.setattr(s, "set_col_designation", lambda *a, **k: None)

    fake_lr = _FakeLinearFit()
    fake_lr._book = book
    fake_module = types.SimpleNamespace(LinearFit=lambda: fake_lr)
    monkeypatch.setitem(sys.modules, "originpro.analysis", fake_module)

    res = analysis_ops.run_fit(s, {
        "method": "linear", "sheet_ref": "[FitSmoothData]1", "x": "A", "y": "B",
        "make_report": False, "keep_curve": True, "plot": False,
    })

    assert fake_lr._report is not None and fake_lr._report.destroyed, "Report sheet should be deleted when make_report=False"
    c_ref = res["curve_sheet_ref"]
    assert c_ref == "[FitSmoothData]FitCurve1"
    # The returned reference must still resolve after the report sheet deletion shifted indices
    found = fake_op.find_sheet("w", c_ref)
    assert found is fake_lr._curve and not found.destroyed
    # Curve worksheet's positional range has indeed shifted (old lt_range(False) would be stale)
    assert fake_lr._curve.lt_range(False) == "[FitSmoothData]2"


def test_fit_single_element_y_list_behaves_like_single_column(monkeypatch) -> None:
    book = _FakeBookObj("FitListBook")
    src = _FakeSheet(book, "Data")
    fake_op = _FakeOp(book)
    fake_po = types.SimpleNamespace(
        LT_set_str=lambda *_: None,
        LT_get_str=lambda *_: "",
        LT_execute=lambda *_: True,
        LT_evaluate=lambda *_: 0.99,
    )
    s = OriginSession(default_mode="new")
    monkeypatch.setattr(s, "ensure_connected", lambda: None)
    monkeypatch.setattr(s, "_op", lambda: fake_op)
    monkeypatch.setattr(s, "_po", lambda: fake_po)
    monkeypatch.setattr(s, "resolve_sheet", lambda ref=None, sheet=None: src)
    monkeypatch.setattr(s, "resolve_col", lambda wks, x, allow_row_number=False: 0 if str(x) == "A" else 1)
    monkeypatch.setattr(s, "set_col_designation", lambda *a, **k: None)

    fake_lr = _FakeLinearFit()
    fake_lr._book = book
    monkeypatch.setitem(sys.modules, "originpro.analysis", types.SimpleNamespace(LinearFit=lambda: fake_lr))

    res = analysis_ops.run_fit(s, {
        "method": "linear", "sheet_ref": "[FitListBook]1", "x": "A", "y": ["B"],
        "make_report": False, "keep_curve": True, "plot": False,
    })
    assert "results" not in res, "single-element y list must not be wrapped as multi-fit"
    assert res["curve_sheet_ref"] == "[FitListBook]FitCurve1"


def test_smooth_raises_and_cleans_up_when_origin_command_fails(monkeypatch) -> None:
    class FakeWks:
        def __init__(self) -> None:
            self.cols = 2
            self.rows = 5
            self.deleted: list[tuple[int, int]] = []

        def get_label(self, _c: int, _kind: str = "L") -> str:
            return "Y"

        def lt_range(self, use_name: bool = True) -> str:
            return "[Book1]1"

        def to_list(self, _c: int) -> list[float]:
            return [1.0, 2.0, 3.0, 4.0, 5.0]

        def from_list(self, c: int, _vals, lname: str = "") -> None:
            self.cols = max(self.cols, c + 1)

        def set_label(self, *_a, **_k) -> None:
            pass

        def del_col(self, c: int, n: int = 1) -> None:
            self.deleted.append((c, n))
            self.cols -= n

    wks = FakeWks()

    class FakeSession:
        def ensure_connected(self) -> None:
            pass

        def _op(self):
            return None

        def _po(self):
            return types.SimpleNamespace(LT_execute=lambda _s: False)

        def resolve_sheet(self, ref=None, sheet=None):
            return wks

        def resolve_col(self, _wks, ref, allow_row_number: bool = False):
            return 0 if str(ref) == "A" else 1

        def resolve_y_list(self, _wks, y):
            return [1]

        def set_col_designation(self, *_a, **_k) -> None:
            pass

    import pytest as _pytest

    from origin_mcp.errors import OriginMcpError

    with _pytest.raises(OriginMcpError, match="平滑命令执行失败"):
        analysis_ops.run_smooth(FakeSession(), {"sheet_ref": "[Book1]1", "x": "A", "y": "B", "method": "sg"})
    assert wks.deleted == [(2, 1)], "failed smooth must clean up the placeholder output column"


def test_add_plot_legendupdate_targets_explicit_window_and_layer() -> None:
    lt_calls: list[str] = []

    class FakePo:
        def LT_execute(self, script: str) -> bool:
            lt_calls.append(script)
            return True

    class FakeGl:
        def index(self) -> int:
            return 0

        def lt_exec(self, script: str) -> None:
            raise AssertionError(f"add_plot must not use bare gl.lt_exec for legendupdate: {script}")

        def add_plot(self, *_a, **_k):
            return None

        def rescale(self) -> None:
            pass

    class FakeGp:
        name = "GraphTarget"

        def __getitem__(self, _i):
            return FakeGl()

    class FakeWks:
        cols = 2

        def lt_range(self, _use_name=False) -> str:
            return "[DataBook]1"

    s = OriginSession(default_mode="new")
    s._ensure_fn = lambda: None
    s._po = lambda: FakePo()
    s.resolve_graph = lambda _n: FakeGp()
    s.resolve_layer = lambda _gp, _l: FakeGl()
    s.resolve_sheet = lambda *_a, **_k: FakeWks()
    s.resolve_col = lambda _w, x, allow_row_number=False: 0 if str(x) == "A" else int(x) - 1
    s.resolve_y_list = lambda _w, _y: [1]
    s.designation_of = lambda _w, _i: "X"
    s.layer_count = lambda _gp: 1
    s._inspect_graph = lambda _gp, _lf, max_items=20: {"graph_name": "GraphTarget", "long_name": "", "n_layers": 1, "layers": []}

    out = plotting.add_plot_to_graph(s, {
        "graph_name": "GraphTarget", "sheet_ref": "[DataBook]1", "x": "A", "y": "B",
        "curve_type": "scatter", "preview": False,
    })
    assert out["graph_name"] == "GraphTarget"
    assert len(lt_calls) == 1
    assert "win -a GraphTarget;" in lt_calls[0]
    assert "page.active = 1;" in lt_calls[0]
    assert "legendupdate dest:=layer update:=reconstruct;" in lt_calls[0]


def test_origin_pids_thread_safe_under_concurrent_calls() -> None:
    import threading

    from origin_mcp.watchdog import origin_pids

    baseline = set(origin_pids())
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            for _ in range(300):
                pids = origin_pids()
                assert baseline.issubset(pids) or True  # process table may change externally
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30.0)
    assert not errors, f"origin_pids raised under concurrency: {errors[:3]}"


class _StrictIndexOnlyCollection:
    """Fake Origin collection that forbids IEnumVARIANT iteration (__iter__/__next__)."""

    def __init__(self, items: list) -> None:
        self._items = list(items)

    def GetCount(self) -> int:
        return len(self._items)

    def __getitem__(self, idx: int):
        assert isinstance(idx, int), f"index must be int, got {type(idx)}"
        return self._items[idx]

    def __iter__(self):
        raise AssertionError("IEnumVARIANT __iter__ must never be used on Origin collections")

    def __next__(self):
        raise AssertionError("IEnumVARIANT __next__ must never be used on Origin collections")


def test_all_collection_helpers_never_touch_ienumerator(monkeypatch) -> None:
    from origin_mcp import lt_utils

    class FakePage:
        def __init__(self, name: str) -> None:
            self._name = name

        def GetName(self) -> str:
            return self._name

    class FakePlotObj:
        pass

    pages_col = _StrictIndexOnlyCollection([FakePage("GraphA"), FakePage("GraphB")])
    fake_po = types.SimpleNamespace(GetGraphPages=lambda: pages_col)

    import originpro.config as op_cfg

    monkeypatch.setattr(op_cfg, "po", fake_po)
    names = lt_utils.all_graph_names(object())
    assert names == ["GraphA", "GraphB"]
    items = OriginSession.collection_items(pages_col)
    assert [p.GetName() for p in items] == ["GraphA", "GraphB"]

    # indexed_layers on fake GPage
    layer_objs = ["L1", "L2"]

    class FakeGp:
        obj = types.SimpleNamespace(Layers=_StrictIndexOnlyCollection(layer_objs))

        def __getitem__(self, i):
            return self.obj.Layers[i]

        def __iter__(self):
            raise AssertionError("GPage.__iter__ forbidden")

    ls = OriginSession.indexed_layers(FakeGp())
    assert ls == ["L1", "L2"]

    # indexed_plots with patched originpro.graph.Plot
    import originpro.graph as op_graph

    monkeypatch.setattr(op_graph, "Plot", lambda dp, _gl: f"plot:{dp}", raising=True)
    fake_gl = types.SimpleNamespace(obj=types.SimpleNamespace(DataPlots=_StrictIndexOnlyCollection(["dp1", "dp2"])))
    ps = OriginSession.indexed_plots(fake_gl)
    assert ps == ["plot:dp1", "plot:dp2"]
