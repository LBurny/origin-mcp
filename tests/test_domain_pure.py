from __future__ import annotations

import json
from pathlib import Path

import pytest

from origin_mcp.analysis_ops import (
    SMOOTH_METHOD_ALIASES,
    _clean_num,
    parse_linearfit_result,
    parse_nlfit_result,
)
from origin_mcp.errors import OriginMcpError
from origin_mcp.lt_utils import color_lt_expr, parse_rgb
from origin_mcp.styling import STYLE_PRESETS, _deep_merge, _scale_code

FIX = Path(__file__).resolve().parent / "fixtures"


def test_parse_nlfit_real_origin_fixture() -> None:
    raw = json.loads((FIX / "nlfit_result_sample.json").read_text(encoding="utf-8"))
    parsed = parse_nlfit_result(raw)
    assert parsed["model"] == "Gauss"
    ps = parsed["parameters"]
    assert set(ps) == {"y0", "xc", "w", "A"}
    assert ps["xc"]["value"] == pytest.approx(5.19474, abs=1e-4)
    assert ps["xc"]["error"] > 0
    assert ps["xc"]["lcl"] is None  # -1.234e-300 sentinel becomes None
    assert "FWHM" in parsed["derived_parameters"] and "Height" in parsed["derived_parameters"]
    assert parsed["derived_parameters"]["FWHM"]["value"] == pytest.approx(2.1304, abs=1e-3)
    assert parsed["stats"]["r2"] > 0.99
    assert parsed["stats"]["function"] == "Gauss"


def test_parse_linearfit_real_origin_fixture() -> None:
    raw = json.loads((FIX / "linearfit_result_sample.json").read_text(encoding="utf-8"))
    parsed = parse_linearfit_result(raw)
    assert parsed["model"] == "Linear"
    assert parsed["parameters"]["Slope"]["value"] == pytest.approx(2.29797, abs=1e-4)
    assert parsed["parameters"]["Slope"]["error"] == pytest.approx(0.00652, abs=1e-4)
    assert parsed["stats"]["r2"] > 0.999
    assert parsed["stats"]["n"] == 41


def test_clean_num_sentinels_and_inf() -> None:
    assert _clean_num(-1.23456789e-300) is None
    assert _clean_num(float("nan")) is None
    assert _clean_num(float("inf")) is None
    assert _clean_num(0.0) == 0.0
    assert _clean_num(2.5) == 2.5


def test_smooth_aliases_and_scale_codes_and_merge() -> None:
    assert SMOOTH_METHOD_ALIASES["savitzky_golay"] == "sg"
    assert SMOOTH_METHOD_ALIASES["lowess"] == "lw"
    assert _scale_code("log10") == 2
    assert _scale_code("ln") == 8
    assert _scale_code(5) == 5
    with pytest.raises(OriginMcpError):
        _scale_code("warp_speed")
    merged = _deep_merge(STYLE_PRESETS["nature"], {"axes": {"x_title": "Time"}})
    assert merged["axes"]["x_title"] == "Time"
    assert merged["axes"]["tick_label_size"] == 10  # inherited from nature preset
    assert STYLE_PRESETS["clean"]["legend"]["frame"] is False


def test_axes_margins_skipped_for_multilayer_graphs() -> None:
    from origin_mcp.styling import _apply_axes_style

    class FakeLayerObj:
        def __init__(self) -> None:
            self.props = {"left": 20.0, "top": 20.0, "width": 60.0, "height": 60.0}
            self.set_props: dict[str, float] = {}

        def GetNumProp(self, key: str) -> float:
            return self.props[key]

        def SetNumProp(self, key: str, value: float) -> None:
            self.set_props[key] = value
            self.props[key] = value

    class FakeGL:
        def __init__(self) -> None:
            self.obj = FakeLayerObj()

        def axis(self, _name: str):
            return object()

    class FakeSession:
        def _po(self):
            return object()

    spec = {"margins": {"left": 12, "right": 6, "top": 7, "bottom": 14}}
    gl_multi = FakeGL()
    _apply_axes_style(FakeSession(), gl_multi, spec, allow_margins=False)
    assert gl_multi.obj.set_props == {}, "multi-layer preset must not overwrite arranged layer geometry"
    gl_single = FakeGL()
    _apply_axes_style(FakeSession(), gl_single, spec, allow_margins=True)
    assert gl_single.obj.set_props == {"left": 12.0, "top": 7.0, "width": 82.0, "height": 79.0}


def test_color_parsing_helpers() -> None:
    assert parse_rgb("#ff0000") == (255, 0, 0)
    assert parse_rgb("#0f0") == (0, 255, 0)
    assert parse_rgb("blue") == (0, 0, 255)
    assert parse_rgb((12, 34, 56)) == (12, 34, 56)
    assert color_lt_expr("#D62728") == "color(214,39,40)"
    assert color_lt_expr(None) is None


def test_plot_style_accepts_rgb_triple_and_per_plot_color_list() -> None:
    from origin_mcp.styling import _apply_plot_style, _split_color_spec

    assert _split_color_spec([255, 0, 0]) == ([255, 0, 0], None)
    assert _split_color_spec(["red", "blue"]) == (None, ["red", "blue"])
    assert _split_color_spec("#ff0000") == ("#ff0000", None)

    class FakePlot:
        def __init__(self) -> None:
            self.cmds: list[str] = []

        def set_cmd(self, *cmds: str) -> None:
            self.cmds.extend(cmds)

    class FakeSession:
        def __init__(self, n: int) -> None:
            self.plots = [FakePlot() for _ in range(n)]

        def _po(self):
            return object()

        def indexed_plots(self, _gl):
            return list(self.plots)

    s = FakeSession(3)
    out = _apply_plot_style(s, object(), {"color": ["red", "#0000ff"]})
    assert out["styled_plots"] == 3
    assert s.plots[0].cmds == ["-c color(255,0,0)"]
    assert s.plots[1].cmds == ["-c color(0,0,255)"]
    assert s.plots[2].cmds == ["-c color(255,0,0)"]  # list cycles across plots

    s_rgb = FakeSession(2)
    _apply_plot_style(s_rgb, object(), {"color": [10, 20, 30]})
    assert s_rgb.plots[0].cmds == ["-c color(10,20,30)"]
    assert s_rgb.plots[1].cmds == ["-c color(10,20,30)"]

    # plot_index selects the right entry from a per-plot color list
    s_idx = FakeSession(2)
    _apply_plot_style(s_idx, object(), {"color": ["red", "blue"], "plot_index": 2})
    assert s_idx.plots[0].cmds == []
    assert s_idx.plots[1].cmds == ["-c color(0,0,255)"]


def test_all_child_domain_modules_import_cleanly() -> None:
    import origin_mcp.analysis_ops  # noqa: F401
    import origin_mcp.data_ops  # noqa: F401
    import origin_mcp.io_ops  # noqa: F401
    import origin_mcp.plotting  # noqa: F401
    import origin_mcp.recipes  # noqa: F401
    import origin_mcp.session_ops  # noqa: F401
    import origin_mcp.styling  # noqa: F401


def test_designation_codes_match_official_originext_constants_and_roundtrip() -> None:
    from origin_mcp.session import (
        DESIGNATION_TO_TYPE_CODE,
        TYPE_CODE_TO_DESIGNATION,
        OriginSession,
    )

    assert DESIGNATION_TO_TYPE_CODE == {
        "Y": 0, "None": 1, "YErr": 2, "X": 3, "Label": 4, "Z": 5, "XErr": 6, "Group": 7,
    }
    assert TYPE_CODE_TO_DESIGNATION[DESIGNATION_TO_TYPE_CODE["X"]] == "X"
    assert TYPE_CODE_TO_DESIGNATION[DESIGNATION_TO_TYPE_CODE["YErr"]] == "YErr"

    try:
        from OriginExt import _OriginExt

        assert DESIGNATION_TO_TYPE_CODE["Y"] == _OriginExt.COLTYPE_DESIGN_Y
        assert DESIGNATION_TO_TYPE_CODE["X"] == _OriginExt.COLTYPE_DESIGN_X
        assert DESIGNATION_TO_TYPE_CODE["YErr"] == _OriginExt.COLTYPE_DESIGN_YERR
        assert DESIGNATION_TO_TYPE_CODE["XErr"] == _OriginExt.COLTYPE_DESIGN_XERR
        assert DESIGNATION_TO_TYPE_CODE["Z"] == _OriginExt.COLTYPE_DESIGN_Z
        assert DESIGNATION_TO_TYPE_CODE["Label"] == _OriginExt.COLTYPE_DESIGN_L
        assert DESIGNATION_TO_TYPE_CODE["Group"] == _OriginExt.COLTYPE_DESIGN_GROUP
        assert DESIGNATION_TO_TYPE_CODE["None"] == _OriginExt.COLTYPE_DESIGN_NONE
    except ImportError:
        pass

    class FakeCol:
        def __init__(self) -> None:
            self._t = 1

        def PutType(self, v) -> None:
            self._t = int(v)

        def GetType(self) -> int:
            return self._t

        def GetNumProp(self, name: str) -> float:
            # Must NEVER be used to read designation (generic object prop, always 2)
            return 2.0

    class FakeWks:
        def __init__(self) -> None:
            self.obj = [FakeCol() for _ in range(8)]

    s = OriginSession()
    wks = FakeWks()
    for i, d in enumerate(("Y", "None", "YErr", "X", "Label", "Z", "XErr", "Group")):
        s.set_col_designation(wks, i, d)
        assert s.designation_of(wks, i) == d


def test_layer_count_uses_layers_getcount_not_int_on_com_collection() -> None:
    from origin_mcp.session import OriginSession

    class BadIntLayers:
        def __int__(self):
            return 0  # Regression: int(COM collection) returned 0 intermittently

        def GetCount(self) -> int:
            return 3

    class FakePageObj:
        Layers = BadIntLayers()

    class FakeGPage:
        obj = FakePageObj()

    s = OriginSession()
    assert s.layer_count(FakeGPage()) == 3


def test_set_formula_auto_creates_missing_column_letter() -> None:
    from origin_mcp.data_ops import sheet_ops

    class _Col:
        def __init__(self) -> None:
            self.formula = ""
            self._t = 1

        def PutType(self, t: int) -> None:
            self._t = t

        def GetType(self) -> int:
            return self._t

    class _Book:
        name = "CsvImport"

    class FakeWks:
        def __init__(self) -> None:
            self._cols = 3
            self.rows = 4
            self.obj = [_Col() for _ in range(3)]
            self.data = {0: [0.0, 1.0, 2.0, 3.0], 1: [1.2, 2.3, 3.4, 4.1], 2: [0.1, 0.15, 0.12, 0.2]}

        @property
        def cols(self) -> int:
            return self._cols

        @cols.setter
        def cols(self, n: int) -> None:
            while len(self.obj) < int(n):
                self.obj.append(_Col())
            self._cols = int(n)

        def get_book(self):
            return _Book()

        def lt_range(self, use_name=True):
            return "[CsvImport]1"

        def set_formula(self, letter: str, formula: str) -> None:
            # Mirror Origin: new letter D -> index 3
            idx = ord(letter) - ord("A")
            assert idx < len(self.obj), f"column {letter} (index {idx}) was not created before set_formula"
            self.obj[idx].formula = formula
            base = self.data[1]
            self.data[idx] = [round(v * 2.0, 6) for v in base]

        def to_list(self, c0: int) -> list:
            return list(self.data.get(c0, [None] * self.rows))

    wks = FakeWks()

    class FakeSession:
        def ensure_connected(self) -> None:
            pass

        def _op(self):
            return None

        def resolve_sheet(self, ref):
            return wks

        def resolve_col(self, w, ref):
            if isinstance(ref, int) and 1 <= ref <= w.cols:
                return ref - 1
            if isinstance(ref, str) and len(ref) == 1 and ref.isalpha():
                idx = ord(ref.upper()) - ord("A")
                if 0 <= idx < w.cols:
                    return idx
            raise OriginMcpError(f"列 '{ref}' 在工作表中不存在")

        def set_col_designation(self, w, c0, des) -> None:
            pass

    out = sheet_ops(FakeSession(), {"action": "set_formula", "sheet_ref": "[CsvImport]1", "col": "D", "formula": "col(B)*2"})
    assert out["col"] == "D" and out["n_cols"] == 4
    assert out["preview"][:4] == [2.4, 4.6, 6.8, 8.2]


def test_wrap_cjk_font_and_font_resolution() -> None:
    from origin_mcp.lt_utils import font_index, resolve_cjk_font_name, wrap_cjk_font

    class FakePo:
        def LT_evaluate(self, expr: str) -> float:
            if 'Times New Roman' in expr:
                return 295.0
            if '宋体' in expr:
                return 323.0
            return 0.0

    po = FakePo()
    assert font_index(po, ("Arial", "Times New Roman")) == 295.0
    assert font_index(po, ("SimSun",)) is None
    assert resolve_cjk_font_name(po) == "宋体"
    assert wrap_cjk_font("时间 Time (s)", "宋体") == "\\f:宋体(时间) Time (s)"
    assert wrap_cjk_font("Signal", "宋体") == "Signal"
    existing = "已有 " + "\\f:宋体(时间)"
    assert wrap_cjk_font(existing, "宋体") == existing
    assert wrap_cjk_font("\\b(中文)", "宋体") == "\\b(\\f:宋体(中文))"
    assert wrap_cjk_font("中文", None) == "中文"


def test_apply_default_graph_style_sets_inward_ticks_and_fonts() -> None:
    from origin_mcp.styling import apply_default_graph_style

    class FakePo:
        def LT_evaluate(self, expr: str) -> float:
            if "Times New Roman" in expr:
                return 295.0
            if "宋体" in expr:
                return 323.0
            return 0.0

    class FakeLabel:
        def __init__(self, text: str) -> None:
            self.text = text
            self.floats: dict[str, float] = {}

        def set_float(self, key: str, value: float) -> None:
            self.floats[key] = value

    class FakeLayerObj:
        def __init__(self) -> None:
            self.props: dict[str, float] = {}

        def SetNumProp(self, key: str, value: float) -> None:
            self.props[key] = value

    class FakeGl:
        def __init__(self) -> None:
            self.obj = FakeLayerObj()
            self.lt: list[str] = []
            self.labels = {
                "xb": FakeLabel("时间 Time (s)"),
                "yl": FakeLabel("信号 Signal"),
                "legend": FakeLabel("\\l(1) %(1)"),
            }

        def activate(self) -> None:
            pass

        def lt_exec(self, script: str) -> None:
            self.lt.append(script)

        def label(self, name: str):
            return self.labels.get(name)

    class FakeGp:
        def activate(self) -> None:
            pass

    gl = FakeGl()

    class FakeSession:
        def _po(self):
            return FakePo()

        def layer_count(self, _gp) -> int:
            return 1

        def resolve_layer(self, _gp, _n: int):
            return gl

    res = apply_default_graph_style(FakeSession(), FakeGp())
    assert gl.obj.props["tickstyle"] == 2
    assert gl.lt and 'layer.x.label.font = font("Times New Roman")' in gl.lt[0]
    assert gl.labels["xb"].floats["font"] == 295.0
    assert gl.labels["xb"].text == "\\f:宋体(时间) Time (s)"
    assert gl.labels["yl"].text == "\\f:宋体(信号) Signal"
    assert gl.labels["legend"].floats["font"] == 295.0
    assert "tick_direction" in res["applied"] and "axis_title_font" in res["applied"]
