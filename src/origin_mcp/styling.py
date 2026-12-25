"""Graph / axis / plot / legend styling operations and publication presets (host child process)."""
from __future__ import annotations

from typing import Any

from .errors import OriginMcpError
from .formatting import clamp_preview_width
from .lt_utils import (
    DEFAULT_LATIN_FONT,
    color_int,
    color_lt_expr,
    font_index,
    resolve_cjk_font_name,
    wrap_cjk_font,
)
from .session import SCALE_NAME_TO_CODE, OriginSession


LINE_STYLE_MAP = {"solid": 0, "dash": 1, "dashed": 1, "dot": 2, "dotted": 2, "dashdot": 3, "dash_dot": 3, "dash-dot": 3}
CONNECTION_MAP = {
    "scatter": 0, "none": 0, "line": 1, "segment": 2, "bspline": 8, "b_spline": 8,
    "spline": 9, "step": 11, "step_horz": 11, "step_horizontal": 11,
    "step_vert": 12, "step_vertical": 12, "step_center": 13, "bezier": 15,
}
SYMBOL_KIND_MAP = {
    "none": 0, "square": 1, "circle": 2, "triangle": 3, "up_triangle": 3, "downtriangle": 4, "down_triangle": 4,
    "diamond": 5, "plus": 6, "cross": 6, "x": 7, "star": 8, "hexagon": 17, "pentagon": 19, "sphere": 20,
}
SYMBOL_INTERIOR_MAP = {"solid": 0, "open": 1, "dot": 2, "hollow": 3}
TICK_STYLE_MAP = {"none": 0, "out": 1, "outward": 1, "in": 2, "inward": 2, "inout": 3, "both": 3, "in_out": 3}
GRID_MODE_MAP = {"none": 0, "off": 0, "major": 1, "minor": 2, "both": 3, "all": 3}
SCALE_ALIAS_MAP = {
    "linear": 1, "log10": 2, "log": 2, "probability": 3, "probit": 4, "reciprocal": 5,
    "offset_reciprocal": 6, "logit": 7, "ln": 8, "log2": 9,
}


# All presets use only properties verified on Origin 2027.
STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "origin_default": {
        "axes": {
            "frame": "left_bottom", "tick_direction": "in", "axis_line_width": 1.0,
            "tick_label_size": 11, "font_family": "Times New Roman", "title_font_size": 13,
            "grid": "none", "margins": {"left": 11, "right": 6, "top": 8, "bottom": 13},
            "rescale": True,
        },
        "legend": {"show": True, "frame": True, "font_size": 10, "position": "top_right"},
        "plots": {},
    },
    "clean": {
        "axes": {
            "frame": "full", "tick_direction": "in", "axis_line_width": 1.3, "minor_ticks": 3,
            "tick_label_size": 11, "font_family": "Arial", "title_font_size": 13,
            "grid": "none", "margins": {"left": 12, "right": 6, "top": 7, "bottom": 14},
            "rescale": True,
        },
        "legend": {"show": True, "frame": False, "font_size": 10, "position": "top_right"},
        "plots": {"line_width": 1.5},
    },
    "nature": {
        "axes": {
            "frame": "left_bottom", "tick_direction": "out", "axis_line_width": 1.2, "minor_ticks": 1,
            "tick_label_size": 10, "font_family": "Arial", "title_font_size": 12,
            "grid": "none", "margins": {"left": 13, "right": 7, "top": 8, "bottom": 14},
            "rescale": True,
        },
        "legend": {"show": True, "frame": False, "font_size": 10, "position": "top_right"},
        "plots": {"line_width": 1.5},
    },
    "acs": {
        "axes": {
            "frame": "full", "tick_direction": "in", "axis_line_width": 1.2, "minor_ticks": 3,
            "tick_label_size": 11, "font_family": "Arial", "title_font_size": 12,
            "grid": "none", "margins": {"left": 12, "right": 7, "top": 8, "bottom": 14},
            "rescale": True,
        },
        "legend": {"show": True, "frame": False, "font_size": 10, "position": "top_right"},
        "plots": {"line_width": 1.5, "symbol_size": 5},
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


DEFAULT_TICK_STYLE_CODE = 2  # TICK_STYLE_MAP["in"]: axis ticks point inward by default
DEFAULT_TITLE_LABEL_KEYS = ("xb", "yl", "zb", "xf", "yf", "xt", "yt", "yr")


def apply_default_text_font(session: OriginSession, label_obj: Any) -> bool:
    """Set the Latin default font (Times New Roman) on a graph text label."""
    try:
        po = session._po()
    except Exception:
        return False
    latin_idx = font_index(po, DEFAULT_LATIN_FONT)
    if latin_idx is None:
        return False
    try:
        label_obj.set_float("font", float(latin_idx))
        return True
    except Exception:
        return False


def apply_default_graph_style(
    session: OriginSession,
    gp: Any,
    *,
    layers: list[int] | None = None,
    apply_ticks: bool = True,
    apply_fonts: bool = True,
) -> dict[str, Any]:
    """Apply origin-mcp's default plot style to a graph or selected layers.

    Defaults: inward axis ticks, Times New Roman for Latin text, and 宋体 (SimSun) for
    Chinese runs via Origin rich-text font escapes. Existing explicit styles can be
    overridden later with origin_format. Every step is best-effort so unusual graph
    types or test fakes without full COM objects never break plotting.
    """
    try:
        po = session._po()
    except Exception:
        po = None
    latin_idx = font_index(po, DEFAULT_LATIN_FONT) if po is not None else None
    cjk_name = resolve_cjk_font_name(po) if po is not None else None

    try:
        n_layers = int(session.layer_count(gp))
    except Exception:
        n_layers = 0
    target_layers = list(layers) if layers is not None else list(range(1, max(1, n_layers) + 1))
    applied: set[str] = set()

    for layer_num in target_layers:
        try:
            gl = session.resolve_layer(gp, layer_num)
        except Exception:
            continue
        # Activate the target window/layer so layer.x/layer.y LabTalk tokens resolve correctly.
        try:
            gp.activate()
        except Exception:
            pass
        try:
            gl.activate()
        except Exception:
            pass

        if apply_ticks:
            try:
                gl.obj.SetNumProp("tickstyle", DEFAULT_TICK_STYLE_CODE)
                applied.add("tick_direction")
            except Exception:
                pass

        if apply_fonts and latin_idx is not None:
            safe_latin = DEFAULT_LATIN_FONT.replace('"', "")
            try:
                gl.lt_exec(
                    f'layer.x.label.font = font("{safe_latin}"); '
                    f'layer.y.label.font = font("{safe_latin}");'
                )
                applied.add("tick_label_font")
            except Exception:
                pass

            for lbl_key in DEFAULT_TITLE_LABEL_KEYS:
                try:
                    lb = gl.label(lbl_key)
                except Exception:
                    lb = None
                if lb is None:
                    continue
                try:
                    lb.set_float("font", float(latin_idx))
                except Exception:
                    pass
                if cjk_name:
                    try:
                        cur = str(lb.text or "")
                        wrapped = wrap_cjk_font(cur, cjk_name)
                        if wrapped != cur:
                            lb.text = wrapped
                            applied.add("cjk_font_escape")
                    except Exception:
                        pass
                applied.add("axis_title_font")

            try:
                leg = gl.label("legend")
                if leg is not None:
                    leg.set_float("font", float(latin_idx))
                    applied.add("legend_font")
            except Exception:
                pass

    return {"applied": sorted(applied)}


def _scale_code(val: Any) -> int:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return int(val)
    key = str(val).strip().casefold()
    if key in SCALE_ALIAS_MAP:
        return SCALE_ALIAS_MAP[key]
    if key in SCALE_NAME_TO_CODE:
        return SCALE_NAME_TO_CODE[key]
    raise OriginMcpError(f"未知坐标轴刻度类型 '{val}'", hint="支持 linear, log10, ln, log2, probability, probit, reciprocal, logit")


def _apply_axes_style(session: OriginSession, gl: Any, spec: dict[str, Any], *, allow_margins: bool = True) -> dict[str, Any]:
    applied: list[str] = []
    po = session._po()
    sobj = gl.obj

    frame = spec.get("frame", spec.get("box"))
    if frame is not None:
        if isinstance(frame, bool):
            code = 3 if frame else 1
        else:
            fmap = {"full": 3, "box": 3, "all": 3, "left_bottom": 1, "open": 1, "classic": 1, "none": 0, "off": 0}
            code = fmap.get(str(frame).casefold(), None)
            if code is None:
                raise OriginMcpError(f"frame/box 取值无效: {frame}", hint="可选 'full'（四边框）或 'left_bottom'（仅左下坐标轴）或 False/'none'")
        sobj.SetNumProp("x.showAxes", code)
        sobj.SetNumProp("y.showAxes", code)
        applied.append("frame")

    td = spec.get("tick_direction") or spec.get("ticks")
    if td is not None:
        code = TICK_STYLE_MAP.get(str(td).casefold())
        if code is None:
            raise OriginMcpError(f"tick_direction 取值无效: {td}", hint="可选 'in'（向内）, 'out'（向外）, 'inout'（内外）, 'none'（无刻度）")
        sobj.SetNumProp("tickstyle", code)
        applied.append("tick_direction")

    lw = spec.get("axis_line_width", spec.get("line_width"))
    if lw is not None:
        sobj.SetNumProp("x.thickness", float(lw))
        sobj.SetNumProp("y.thickness", float(lw))
        applied.append("axis_line_width")

    if spec.get("minor_ticks") is not None:
        mt = float(spec["minor_ticks"])
        sobj.SetNumProp("x.minorTicks", mt)
        sobj.SetNumProp("y.minorTicks", mt)
        applied.append("minor_ticks")

    tls = spec.get("tick_label_size") or spec.get("label_size")
    if tls is not None:
        sobj.SetNumProp("x.label.pt", float(tls))
        sobj.SetNumProp("y.label.pt", float(tls))
        applied.append("tick_label_size")

    font_name = spec.get("font_family") or spec.get("font")
    if font_name:
        safe_font = str(font_name).replace('"', "")
        gl.lt_exec(f'layer.x.label.font = font("{safe_font}"); layer.y.label.font = font("{safe_font}");')
        applied.append("font_family")

    # Axis titles and title fonts
    for ax, lbl_key in (("x", "xb"), ("y", "yl"), ("z", "zb")):
        tval = spec.get(f"{ax}_title")
        if tval is not None:
            title_text = str(tval)
            cjk_name = resolve_cjk_font_name(po)
            if cjk_name:
                title_text = wrap_cjk_font(title_text, cjk_name)
            gl.axis(ax).title = title_text
            applied.append(f"{ax}_title")
        lb = None
        try:
            lb = gl.label(lbl_key)
        except Exception:
            lb = None
        if lb is not None:
            if spec.get("title_font_size") is not None:
                lb.set_float("fsize", float(spec["title_font_size"]))
            if spec.get("title_bold"):
                cur = str(lb.text or "")
                if not cur.startswith("\\b("):
                    lb.text = f"\\b({cur})"
            if spec.get("title_color") is not None:
                try:
                    lb.color = spec["title_color"]
                except Exception:
                    ci = color_int(po, spec["title_color"])
                    if ci is not None:
                        lb.set_float("color", ci)
            if font_name:
                try:
                    fidx = float(po.LT_evaluate(f'font("{str(font_name).replace(chr(34), "")}")'))
                    lb.set_float("font", fidx)
                except Exception:
                    pass
    if spec.get("title_font_size") is not None:
        applied.append("title_font_size")

    # Axis scales (log10 etc.)
    for ax in ("x", "y"):
        sc = spec.get(f"{ax}_scale")
        if sc is not None:
            code = _scale_code(sc)
            try:
                gl.axis(ax).scale = code
            except Exception:
                sobj.SetNumProp(f"{ax}.type", code)
            applied.append(f"{ax}_scale")

    # Axis limits
    for ax in ("x", "y"):
        aobj = gl.axis(ax)
        beg = spec.get(f"{ax}_from")
        end = spec.get(f"{ax}_to")
        step = spec.get(f"{ax}_step")
        lims = spec.get(f"{ax}_limits")
        if isinstance(lims, (list, tuple)) and len(lims) >= 2:
            beg, end = lims[0], lims[1]
            if len(lims) >= 3:
                step = lims[2]
        if beg is not None or end is not None or step is not None:
            aobj.set_limits(beg, end, step)
            applied.append(f"{ax}_limits")

        rev = spec.get(f"{ax}_reverse")
        if rev is not None:
            sobj.SetNumProp(f"{ax}.reverse", 1 if rev else 0)
            applied.append(f"{ax}_reverse")

    # Grids
    grid = spec.get("grid", spec.get("grids"))
    if grid is not None:
        gspec: dict[str, Any]
        if isinstance(grid, str):
            gm = GRID_MODE_MAP.get(grid.casefold())
            if gm is None:
                raise OriginMcpError(f"grid 模式无效: {grid}", hint="可选 'none', 'major', 'minor', 'both'")
            gspec = {"mode": gm}
        elif isinstance(grid, dict):
            gspec = dict(grid)
            if "mode" not in gspec and "show" in gspec and isinstance(gspec["show"], bool):
                gspec["mode"] = 1 if gspec["show"] else 0
        else:
            gspec = {"mode": 1 if grid else 0}
        mode = int(gspec.get("mode", 1))
        for ax in ("x", "y"):
            # Allow axes subset for grid, e.g. only y grid lines
            axes_sel = str(gspec.get("axes", "xy")).casefold()
            if ax not in axes_sel:
                continue
            sobj.SetNumProp(f"{ax}.showGrids", mode)
            if gspec.get("style") is not None:
                ltype = LINE_STYLE_MAP.get(str(gspec["style"]).casefold(), gspec["style"] if isinstance(gspec["style"], int) else 1)
                sobj.SetNumProp(f"{ax}.grid.majorType", float(ltype))
            if gspec.get("color") is not None:
                ci = color_int(po, gspec["color"])
                if ci is not None:
                    sobj.SetNumProp(f"{ax}.grid.majorColor", float(ci))
            if gspec.get("width") is not None:
                sobj.SetNumProp(f"{ax}.grid.majorWidth", float(gspec["width"]))
        applied.append("grid")

    # Margins in % of page (verified: left/top offsets in %, width/height span %)
    # Multi-layer graphs (merged panels, double-Y, inset) keep their arranged layer geometry:
    # resetting every layer to the page margin box collapses all layers on top of each other.
    margins = spec.get("margins")
    if isinstance(margins, dict) and allow_margins:
        try:
            cur_left = float(sobj.GetNumProp("left"))
            cur_top = float(sobj.GetNumProp("top"))
            cur_width = float(sobj.GetNumProp("width"))
            cur_height = float(sobj.GetNumProp("height"))
            ml = float(margins.get("left", cur_left))
            mt = float(margins.get("top", cur_top))
            mr = float(margins.get("right", 100.0 - (cur_left + cur_width)))
            mb = float(margins.get("bottom", 100.0 - (cur_top + cur_height)))
            w = max(15.0, 100.0 - ml - mr)
            h = max(15.0, 100.0 - mt - mb)
            sobj.SetNumProp("left", ml)
            sobj.SetNumProp("top", mt)
            sobj.SetNumProp("width", w)
            sobj.SetNumProp("height", h)
            applied.append("margins")
        except Exception:
            pass

    if spec.get("rescale") is True:
        try:
            gl.rescale()
        except Exception:
            pass

    return {"applied": applied}


def _split_color_spec(color_spec: Any) -> tuple[Any, list[Any] | None]:
    """Interpret a `color` spec as either one color or a per-plot color list.

    - [r, g, b] (3 numbers) is a single RGB color (matches parse_rgb convention).
    - A list of color strings / nested RGB triples is applied one color per plot (cycled).
    """
    if isinstance(color_spec, (list, tuple)):
        if len(color_spec) == 3 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in color_spec):
            return list(color_spec), None
        if color_spec:
            return None, list(color_spec)
    return color_spec, None


def _apply_plot_style(session: OriginSession, gl: Any, spec: dict[str, Any]) -> dict[str, Any]:
    applied: list[str] = []
    po = session._po()
    pls = session.indexed_plots(gl)
    only_index = spec.get("plot_index")  # 1-based index into plot_list if given
    base_idx = 0
    if only_index is not None:
        idx = int(only_index) - 1
        if idx < 0 or idx >= len(pls):
            raise OriginMcpError(f"plot_index={only_index} 超出范围（当前图层有 {len(pls)} 个绘图对象）")
        pls = [pls[idx]]
        base_idx = idx

    color_single, color_list = _split_color_spec(spec.get("color"))

    for offset, p in enumerate(pls):
        cmds: list[str] = []
        p_color = color_list[(base_idx + offset) % len(color_list)] if color_list else color_single
        if p_color is not None:
            ce = color_lt_expr(p_color)
            if ce:
                cmds.append(f"-c {ce}")
        if spec.get("line_width") is not None or spec.get("line_width_pt") is not None:
            w = spec.get("line_width", spec.get("line_width_pt"))
            cmds.append(f"-wp {float(w)}")
        if spec.get("line_style") is not None:
            ls = spec["line_style"]
            code = LINE_STYLE_MAP.get(str(ls).casefold(), ls if isinstance(ls, int) else 0)
            cmds.append(f"-d {code}")
        if spec.get("connection") is not None:
            conn = spec["connection"]
            code = CONNECTION_MAP.get(str(conn).casefold(), conn if isinstance(conn, int) else None)
            if code is None:
                raise OriginMcpError(f"connection 连接方式无效: {conn}", hint=f"可选: {', '.join(sorted(CONNECTION_MAP))}")
            cmds.append(f"-l {code}")
        if spec.get("symbol_kind") is not None or spec.get("symbol_shape") is not None:
            sk = spec.get("symbol_kind", spec.get("symbol_shape"))
            code = SYMBOL_KIND_MAP.get(str(sk).casefold(), sk if isinstance(sk, int) else None)
            if code is None:
                raise OriginMcpError(f"symbol_kind 符号形状无效: {sk}", hint=f"可选: {', '.join(sorted(SYMBOL_KIND_MAP))}")
            cmds.append(f"-k {code}")
        if spec.get("symbol_size") is not None:
            cmds.append(f"-z {float(spec['symbol_size'])}")
        if spec.get("symbol_interior") is not None:
            si = spec["symbol_interior"]
            code = SYMBOL_INTERIOR_MAP.get(str(si).casefold(), si if isinstance(si, int) else 0)
            cmds.append(f"-kf {code}")
        if spec.get("symbol_edge_width") is not None:
            cmds.append(f"-kh {float(spec['symbol_edge_width'])}")
        if spec.get("symbol_color") is not None:
            ce = color_lt_expr(spec["symbol_color"])
            if ce:
                cmds.append(f"-cse {ce}")
                cmds.append("-cset 1")
        if spec.get("fill_color") is not None:
            ce = color_lt_expr(spec["fill_color"])
            if ce:
                cmds.append(f"-pfb {ce}")
        if spec.get("border_color") is not None:
            ce = color_lt_expr(spec["border_color"])
            if ce:
                cmds.append(f"-pbc {ce}")
        if spec.get("bar_gap") is not None or spec.get("gap") is not None:
            g = spec.get("bar_gap", spec.get("gap"))
            cmds.append(f"-vg {float(g)}")
        if spec.get("bar_border_width") is not None:
            cmds.append(f"-vw {float(spec['bar_border_width'])}")
        if spec.get("fill_area") or spec.get("fill_under_curve"):
            cmds.append("-pf 1")
            fce = color_lt_expr(spec.get("fill_color")) or color_lt_expr(p_color) or "color(150,180,230)"
            cmds.append(f"-pfb {fce}")
        if spec.get("data_labels") is not None:
            dl = spec["data_labels"]
            if isinstance(dl, bool):
                dl = {"show": dl}
            if dl.get("show") is not None:
                cmds.append(f"-q {1 if dl['show'] else 0}")
            if dl.get("font_size") is not None:
                cmds.append(f"-qs {float(dl['font_size'])}")
            if dl.get("color") is not None:
                ce = color_lt_expr(dl["color"])
                if ce:
                    cmds.append(f"-qc {ce}")
            if dl.get("format") is not None:
                fmt = str(dl["format"]).replace('"', "")
                cmds.append(f"-qm 5")
                cmds.append(f'-qms "{fmt}"')

        if cmds:
            p.set_cmd(*cmds)
        if spec.get("transparency") is not None:
            p.transparency = int(spec["transparency"])
        if spec.get("colormap") is not None:
            p.colormap = str(spec["colormap"])

    applied_keys = [k for k in spec.keys() if spec.get(k) is not None]
    return {"applied_plot_props": applied_keys, "styled_plots": len(pls)}


def _apply_legend_style(session: OriginSession, gl: Any, spec: dict[str, Any]) -> dict[str, Any]:
    leg0 = gl.label("legend")
    if leg0 is None:
        return {"legend_present": False}
    applied: list[str] = []
    warnings: list[str] = []
    po = session._po()

    def _fresh():
        try:
            return gl.label("legend")
        except Exception:
            return None

    def _step(label: str, fn) -> None:
        try:
            obj = _fresh()
            if obj is None:
                warnings.append(f"{label}: legend not available")
                return
            fn(obj)
            applied.append(label)
        except Exception as exc:  # noqa: BLE001 - never let a cosmetic legend tweak crash host
            warnings.append(f"{label}: {str(exc)[:120]}")

    if spec.get("show") is not None:
        want_show = bool(spec["show"])
        _step("show", lambda o: setattr(o, "show", want_show))
    if spec.get("frame") is not None:
        # background property: 1 = boxed background (default), 0 = no frame/background
        bg = 1 if spec["frame"] else 0
        _step("frame", lambda o: o.set_int("background", bg))
    if spec.get("font_size") is not None:
        fs = float(spec["font_size"])
        _step("font_size", lambda o: o.set_float("fsize", fs))
    if spec.get("color") is not None:
        col = spec["color"]
        _step("color", lambda o: setattr(o, "color", col))
    if spec.get("font_family") or spec.get("font"):
        fn = str(spec.get("font_family") or spec.get("font")).replace('"', "")
        try:
            fidx = float(po.LT_evaluate(f'font("{fn}")'))
            _step("font_family", lambda o: o.set_float("font", fidx))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"font_family: {str(exc)[:120]}")

    pos = spec.get("position")
    xy = spec.get("xy") or spec.get("coords")
    if pos is not None or xy is not None:
        p = str(pos).casefold().replace("-", "_").replace(" ", "_") if isinstance(pos, str) else ""
        valid_positions = {"top_left", "top_right", "best", "default", "bottom_left", "bottom_right", "top_center", "center_top", "outside_right", "right_outside"}
        if not isinstance(xy, (list, tuple)) and pos is not None and p not in valid_positions:
            raise OriginMcpError(f"未知图例位置 '{pos}'", hint="可选 top_right, top_left, bottom_right, bottom_left, top_center, outside_right，或传 xy=[x,y] 数据坐标")

        def _do_pos(leg_obj) -> None:
            try:
                leg_obj.set_int("attach", 0)  # scale coordinates (verified legend default attach=0)
            except Exception:
                pass
            xmin = float(gl.axis("x").sfrom)
            xmax = float(gl.axis("x").sto)
            ymin = float(gl.axis("y").sfrom)
            ymax = float(gl.axis("y").sto)
            dx = max(1e-12, xmax - xmin)
            dy = max(1e-12, ymax - ymin)
            lw = float(leg_obj.get_float("dx") or 0)
            lh = float(leg_obj.get_float("dy") or 0)
            if isinstance(xy, (list, tuple)) and len(xy) == 2:
                x1, y1 = float(xy[0]), float(xy[1])
            elif p == "top_left":
                x1, y1 = xmin + 0.04 * dx, ymax - 0.04 * dy - 0.3 * lh
            elif p in ("top_right", "best", "default"):
                x1, y1 = xmax - 0.04 * dx - lw, ymax - 0.04 * dy - 0.3 * lh
            elif p == "bottom_left":
                x1, y1 = xmin + 0.04 * dx, ymin + 0.05 * dy + 0.5 * lh
            elif p == "bottom_right":
                x1, y1 = xmax - 0.04 * dx - lw, ymin + 0.05 * dy + 0.5 * lh
            elif p in ("top_center", "center_top"):
                x1, y1 = (xmin + xmax) / 2 - lw / 2, ymax - 0.04 * dy - 0.3 * lh
            else:  # outside_right
                x1, y1 = xmax + 0.03 * dx, ymax - 0.1 * dy
            leg_obj.set_float("x1", float(x1))
            # Re-fetch after x1 move in case Origin rebuilt the graphic label wrapper
            leg2 = _fresh()
            if leg2 is not None:
                leg2.set_float("y1", float(y1))

        _step("position", _do_pos)

    out = {"legend_applied": applied}
    if warnings:
        out["warnings"] = warnings
    return out


def apply_format(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    session.ensure_connected()
    from .session_ops import render_graph_preview

    graph_name = str(params.get("graph_name") or params.get("name") or "active")
    gp = session.resolve_graph(graph_name)
    layer_arg = params.get("layer", "all")
    n_layers = session.layer_count(gp)
    if isinstance(layer_arg, str) and layer_arg.casefold() == "all":
        target_layers = list(range(1, n_layers + 1))
    elif isinstance(layer_arg, list):
        target_layers = [int(x) for x in layer_arg]
    else:
        target_layers = [int(layer_arg)]

    # Merge preset with explicit specs
    preset_name = params.get("preset")
    base_spec: dict[str, Any] = {"axes": {}, "plots": {}, "legend": {}}
    if preset_name:
        pkey = str(preset_name).strip().casefold()
        if pkey not in STYLE_PRESETS:
            raise OriginMcpError(f"未知样式预设 '{preset_name}'", hint=f"可选预设: {', '.join(STYLE_PRESETS.keys())}（也可传预设名列表对比）")
        base_spec = _deep_merge(base_spec, STYLE_PRESETS[pkey])

    axes_spec = _deep_merge(base_spec.get("axes") or {}, params.get("axes") or {})
    plots_spec = _deep_merge(base_spec.get("plots") or {}, params.get("plots") or params.get("curves") or {})
    legend_spec = _deep_merge(base_spec.get("legend") or {}, params.get("legend") or {})

    # Also accept top-level convenience keys (axis titles, x_scale, x_from etc.)
    convenience_axes = ["x_title", "y_title", "z_title", "x_scale", "y_scale", "x_from", "x_to", "y_from", "y_to", "x_limits", "y_limits", "tick_direction", "tick_label_size", "axis_line_width", "font_family", "title_font_size"]
    for k in convenience_axes:
        if params.get(k) is not None and k not in (params.get("axes") or {}):
            axes_spec[k] = params[k]
    # Top-level plot styling convenience keys (color, line_width, symbol_kind...)
    for k in ("color", "line_width", "line_style", "connection", "symbol_kind", "symbol_size", "symbol_interior", "transparency", "colormap", "fill_color", "fill_area", "bar_gap"):
        if params.get(k) is not None and k not in (params.get("plots") or {}):
            plots_spec[k] = params[k]

    explicit_margins = isinstance((params.get("axes") or {}).get("margins"), dict)
    allow_layer_margins = n_layers == 1 or explicit_margins
    results = []
    for li in target_layers:
        gl = session.resolve_layer(gp, li)
        item: dict[str, Any] = {"layer": li}
        if axes_spec:
            item["axes"] = _apply_axes_style(session, gl, axes_spec, allow_margins=allow_layer_margins)
        if plots_spec:
            try:
                item["plots"] = _apply_plot_style(session, gl, plots_spec)
            except OriginMcpError as exc:
                # Non-data layers (e.g. empty layout layers) may have 0 plots
                if "超出范围" in exc.message:
                    item["plots"] = {"styled_plots": 0, "note": exc.message}
                else:
                    raise
        if legend_spec:
            item["legend"] = _apply_legend_style(session, gl, legend_spec)
        results.append(item)

    out: dict[str, Any] = {
        "graph_name": gp.name,
        "n_layers_styled": len(results),
        "preset": preset_name or None,
        "layer_results": results,
        "layers": session._inspect_graph(gp, None, max_items=10)["layers"],
    }
    if params.get("preview", True):
        png = render_graph_preview(gp, width=clamp_preview_width(params.get("preview_width")))
        if png:
            out["preview_png"] = png
    return out
