from __future__ import annotations

from typing import Any

from origin_mcp.analysis_ops import list_fit_models, run_fit
from origin_mcp.data_ops import sheet_ops
from origin_mcp.session import OriginSession, col_letter


class _FakeLayerItem:
    def __init__(self, name: str) -> None:
        self._name = name

    def GetName(self) -> str:
        return self._name


class _FakeLayers:
    def __init__(self, names: list[str]) -> None:
        self._names = names

    def GetCount(self) -> int:
        return len(self._names)

    def __getitem__(self, idx: int) -> _FakeLayerItem:
        return _FakeLayerItem(self._names[idx])


class _FakeWksObj:
    def __init__(self, sheet_names: list[str]) -> None:
        self.Layers = _FakeLayers(sheet_names)

    def __getitem__(self, idx: int) -> Any:
        raise KeyError(idx)


class _FakeWks:
    def __init__(self, ncols: int, nrows: int, name: str = "Jan_Data", book_sheet_names: list[str] | None = None) -> None:
        self.cols = ncols
        self.rows = nrows
        self.name = name
        self._sheet_names = book_sheet_names or [name]
        self.obj = _FakeWksObj(self._sheet_names)
        self._labels: dict[tuple[int, str], str] = {}
        for i in range(ncols):
            self._labels[(i, "L")] = f"Col{i}"
            self._labels[(i, "U")] = "u"

    def get_label(self, i: int, kind: str) -> str:
        return self._labels.get((i, kind), "")

    def to_list(self, i: int) -> list[float]:
        return [float(r) + i for r in range(self.rows)]

    def lt_range(self, use_name: bool = True) -> str:
        return f"[FakeBook]{self._sheet_names.index(self.name) + 1}" if use_name is False else f"[FakeBook]{self.name}"

    def get_book(self) -> "_FakeWks":
        return self


class _StubSession:
    def __init__(self, wks: _FakeWks) -> None:
        self.wks = wks
        self._op_obj = object()
        self.resolve_col_calls: list[Any] = []

    def ensure_connected(self) -> None:
        return None

    def _op(self) -> Any:
        return self._op_obj

    def resolve_sheet(self, ref: Any = None) -> _FakeWks:
        return self.wks

    def resolve_col(self, wks: Any, ref: Any) -> int:
        self.resolve_col_calls.append(ref)
        if isinstance(ref, int):
            return ref - 1
        s = str(ref)
        n = 0
        for ch in s.upper():
            if "A" <= ch <= "Z":
                n = n * 26 + (ord(ch) - ord("A") + 1)
        return n - 1 if n else 0

    def designation_of(self, wks: Any, i: int) -> str:
        return "X" if i == 0 else "Y"

    def col_summary(self, wks: Any, max_cols: int = 60, cols0: list[int] | None = None) -> list[dict[str, Any]]:
        return OriginSession.col_summary(self, wks, max_cols=max_cols, cols0=cols0)

    def _sheet_names_for_book_obj(self, wb: Any) -> list[str]:
        return OriginSession._sheet_names_for_book_obj(self, wb)

    def _safe_sheet_ref(self, wks: Any) -> str:
        return wks.lt_range(False)


def test_inspect_worksheet_exposes_sheet_names_and_truncation_flags() -> None:
    wks = _FakeWks(25, 12, name="Jan_Data", book_sheet_names=["1", "Jan_Data", "Feb_Data"])
    s = _StubSession(wks)
    out = OriginSession._inspect_worksheet(s, wks, 5, 25)

    assert out["n_cols"] == 25 and out["n_rows"] == 12
    assert out["sheet_names"] == ["1", "Jan_Data", "Feb_Data"]
    assert out["columns_shown"] == 25 and out["has_more_columns"] is False
    assert out["preview_cols_shown"] == 20 and out["has_more_cols"] is True
    assert len(out["preview"]) == 5 and len(out["preview"][0]) == 20
    assert "origin_sheet_ops" in out["note"]

    # max_items smaller than n_cols truncates column metadata honestly
    out2 = OriginSession._inspect_worksheet(s, wks, 2, 10)
    assert out2["columns_shown"] == 10 and out2["has_more_columns"] is True


def test_sheet_ops_read_reports_column_and_row_pagination() -> None:
    wks = _FakeWks(35, 100)
    s = _StubSession(wks)
    out = sheet_ops(s, {"action": "read", "start_row": 0, "max_rows": 10})
    assert out["total_cols"] == 35 and out["returned_cols"] == 30
    assert out["cols_truncated"] is True
    assert out["next_cols"] == [col_letter(i) for i in range(30, 35)] == ["AE", "AF", "AG", "AH", "AI"]
    assert len(out["rows"][0]) == 30
    assert out["count"] == 10 and out["has_more"] is True and out["next_start_row"] == 10

    # Selecting specific column reads summary only for selected columns (no O(N) all-column scan)
    s.resolve_col_calls.clear()
    out2 = sheet_ops(s, {"action": "read", "start_row": 95, "max_rows": 10, "cols": ["AE"]})
    assert out2["returned_cols"] == 1 and out2["cols_truncated"] is False
    assert out2["next_cols"] is None
    assert out2["columns"][0]["col"] == "AE" and out2["columns"][0]["col_index"] == 30
    assert out2["count"] == 5 and out2["has_more"] is False and out2["next_start_row"] is None
    assert list(out2["rows"][0].keys()) == ["AE"]


def test_sheet_names_for_book_obj_via_indexed_layers() -> None:
    wb_obj = _FakeWksObj(["SheetA", "SheetB", "SheetC"])
    wb = type("WB", (), {"obj": wb_obj})()
    s = _StubSession(_FakeWks(2, 2))
    names = OriginSession._sheet_names_for_book_obj(s, wb)
    assert names == ["SheetA", "SheetB", "SheetC"]


class _FakePlotObj:
    def __init__(self, dr: str, raise_on_get: bool = False) -> None:
        self._dr = dr
        self._raise = raise_on_get

    def GetRange(self) -> str:
        if self._raise:
            raise RuntimeError("COM unavailable")
        return self._dr


class _FakePlot:
    def __init__(self, rng: str, dr: str, raise_dr: bool = False) -> None:
        self._rng = rng
        self.color = (10, 20, 30)
        self.obj = _FakePlotObj(dr, raise_dr)

    def lt_range(self) -> str:
        return self._rng


class _FakeAxis:
    scale = 0
    limits = (0.0, 10.0)


class _FakeLabel:
    text = "Title"


class _FakeGL:
    name = "Layer1"

    def __getitem__(self, idx: int) -> "_FakeGL":
        return self

    def axis(self, ax: str) -> _FakeAxis:
        return _FakeAxis()

    def label(self, lbl: str) -> _FakeLabel:
        return _FakeLabel()


class _FakeGP:
    name = "G1"
    lname = "Graph One"

    def __getitem__(self, idx: int) -> _FakeGL:
        return _FakeGL()


def test_inspect_graph_data_range_color_list_and_plot_truncation() -> None:
    class GStub:
        def layer_count(self, gp: Any) -> int:
            return 1

        def indexed_plots(self, gl: Any) -> list[Any]:
            return [
                _FakePlot("[G1]1!1", "[Book1]1!(A,B)"),
                _FakePlot("[G1]1!2", ""),
            ]

    s = GStub()
    out = OriginSession._inspect_graph(s, _FakeGP(), None, 1)
    l1 = out["layers"][0]
    assert l1["n_plots"] == 2 and l1["plots_shown"] == 1 and l1["has_more_plots"] is True
    p0 = l1["plots"][0]
    assert p0["range"] == "[G1]1!1"
    assert p0["data_range"] == "[Book1]1!(A,B)"
    assert p0["color_rgb"] == [10, 20, 30] and isinstance(p0["color_rgb"], list)

    # GetRange failure degrades to empty string rather than failing inspect
    class GStub2(GStub):
        def indexed_plots(self, gl: Any) -> list[Any]:
            return [_FakePlot("[G1]1!1", "", raise_dr=True)]

    out2 = OriginSession._inspect_graph(GStub2(), _FakeGP(), None, 10)
    assert out2["layers"][0]["plots"][0]["data_range"] == ""
    assert out2["layers"][0]["has_more_plots"] is False


def test_fit_model_list_reports_total_and_has_more(monkeypatch) -> None:
    cat = {
        f"F{i:03d}": {"name": f"Model{i:03d}", "file_stem": f"Model{i:03d}", "params": ["y0", "A"], "category": "Exp"}
        for i in range(95)
    }
    monkeypatch.setattr("origin_mcp.analysis_ops._get_fdf_catalog", lambda session: cat)
    s = type("FS", (), {"ensure_connected": lambda self: None})()

    full = list_fit_models(s, query="", limit=None)
    assert len(full) == 95
    capped = list_fit_models(s, query="", limit=80)
    assert len(capped) == 80

    out = run_fit(s, {"model": "list", "query": ""})
    assert out["count"] == 80 and out["total_matched"] == 95 and out["has_more"] is True
    assert len(out["models"]) == 80

    out_q = run_fit(s, {"model": "list", "query": "Model001"})
    assert out_q["count"] == 1 and out_q["total_matched"] == 1 and out_q["has_more"] is False


def test_source_data_range_resolves_via_dataset_name() -> None:
    class _Col:
        def __init__(self, ds: str, ctype: int) -> None:
            self._ds = ds
            self._t = ctype

        def GetDatasetName(self) -> str:
            return self._ds

        def GetType(self) -> int:
            return self._t

    class _WksObj:
        def __init__(self) -> None:
            self._cols = [_Col("SpecBook_A", 3), _Col("SpecBook_B", 0), _Col("SpecBook_C", 2)]
            self.Layers = None

        def __getitem__(self, i: int) -> _Col:
            return self._cols[i]

    class _Wks:
        def __init__(self) -> None:
            self.cols = 3
            self.obj = _WksObj()
            self.name = "1"

        def lt_range(self, use_name: bool = False) -> str:
            return "[SpecBook]1"

    class _Page:
        def GetName(self) -> str:
            return "SpecBook"

    class _Pages:
        def GetCount(self) -> int:
            return 1

        def __getitem__(self, i: int) -> _Page:
            return _Page()

    class _Layers:
        def GetCount(self) -> int:
            return 1

    class _Book:
        def __init__(self) -> None:
            self.obj = type("BO", (), {"Layers": _Layers()})()

        def __getitem__(self, i: int) -> _Wks:
            return _Wks()

    class _Op:
        def find_book(self, kind: str, name: str) -> _Book:
            return _Book()

    class _Po:
        def GetWorksheetPages(self) -> _Pages:
            return _Pages()

    class Stub:
        def _op(self) -> _Op:
            return _Op()

        def _po(self) -> _Po:
            return _Po()

    class PObj:
        def GetDatasetName(self) -> str:
            return "SpecBook_B"

        def GetRange(self) -> str:
            return "[G1]1!Plot(1)"

    p = type("P", (), {"obj": PObj()})()
    assert OriginSession._plot_source_data_range(Stub(), p) == "[SpecBook]1!(A,B)"
