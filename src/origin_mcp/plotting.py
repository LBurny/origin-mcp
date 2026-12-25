"""Plot creation, plot addition, graph layout, and annotations (runs in Origin host child)."""
from __future__ import annotations

import gc
from typing import Any

from .errors import OriginMcpError
from .formatting import clamp_preview_width
from .lt_utils import (
    all_graph_names,
    apply_set_cmds,
    clean_axis_titles,
    color_int,
    color_lt_expr,
    col_display_title,
    find_new_graphs,
    resolve_cjk_font_name,
    set_legend_for_first_n,
    wrap_cjk_font,
)
from .recipes import Recipe, find_recipe, recipe_catalog
from .session import OriginSession


def _apply_default_plot_style(session: OriginSession, gp: Any, layers: list[int] | None = None) -> None:
    """Apply default inward ticks + Times New Roman / 宋体 fonts without failing the plot call."""
    try:
        from .styling import apply_default_graph_style

        apply_default_graph_style(session, gp, layers=layers)
    except Exception:
        pass


def _resolve_source_sheet(session: OriginSession, params: dict[str, Any]):
    ref = params.get("sheet_ref") or params.get("source_sheet") or params.get("worksheet")
    s = params.get("sheet")
    if ref:
        return session.resolve_sheet(str(ref))
    if s is not None and s != "":
        if isinstance(s, int):
            return session.resolve_sheet(None, int(s))
        return session.resolve_sheet(str(s))
    src = params.get("source")
    if isinstance(src, str) and src.strip():
        return session.resolve_sheet(src.strip())
    return session.resolve_sheet(None)


def _x_col_auto(session: OriginSession, wks: Any, params: dict[str, Any]) -> int | str:
    xref = params.get("x")
    if xref is not None and xref != "":
        return session.resolve_col(wks, xref, allow_row_number=True)
    for i in range(int(wks.cols)):
        if session.designation_of(wks, i) == "X":
            return i
    return "#"


def _cx1(x0: int | str) -> str:
    return "#" if x0 == "#" else str(int(x0) + 1)


def _col_range(wks: Any, c0: int) -> str:
    from .session import col_letter

    return f"{wks.lt_range(False)}!col({col_letter(int(c0))})"


def _stage_columns(session: OriginSession, wks: Any, cols0: list[int | str], desigs: list[str]) -> Any:
    """Create a clean contiguous staging worksheet in the same workbook (or new book) with copied values & Long Names."""
    wb = wks.get_book()
    st_wks = wb.add_sheet(name="PlotData", active=False)
    for j, (c0, des) in enumerate(zip(cols0, desigs)):
        if c0 == "#":
            nrows = int(wks.rows)
            vals = list(range(1, nrows + 1))
            ln, un = "Row", ""
        else:
            vals = list(wks.to_list(int(c0)))
            try:
                ln = wks.get_label(int(c0), "L") or ""
                un = wks.get_label(int(c0), "U") or ""
            except Exception:
                ln, un = "", ""
        st_wks.from_list(j, vals, lname=ln)
        if un:
            try:
                st_wks.set_label(j, un, "U")
            except Exception:
                pass
        session.set_col_designation(st_wks, j, des if des != "#" else "X")
    return st_wks


def _plotxy_iy_multi_y(session: OriginSession, wks: Any, x0: int | str, ys0: list[int]) -> tuple[str, Any]:
    """Build `iy` for X + multiple Y columns; stage Ys into contiguous columns when non-contiguous for cleanest stacking/grouping."""
    sr = wks.lt_range(False)
    cx = _cx1(x0)
    if not ys0:
        raise OriginMcpError("没有可用的 Y 数据列")
    contiguous = all(ys0[i + 1] == ys0[i] + 1 for i in range(len(ys0) - 1))
    if len(ys0) == 1:
        return f"{sr}!({cx},{ys0[0] + 1})", wks
    if contiguous:
        return f"{sr}!({cx},{ys0[0] + 1}:{ys0[-1] + 1})", wks
    # Non-contiguous Y columns: stage [X, Y1..YN] contiguously to keep stack/group IDs exact
    st_cols: list[int | str] = [x0] + list(ys0)
    st_desigs = ["X"] + ["Y"] * len(ys0)
    st_wks = _stage_columns(session, wks, st_cols, st_desigs)
    st_sr = st_wks.lt_range(False)
    x_new_1 = 1
    return f"{st_sr}!({x_new_1},2:{len(ys0) + 1})", st_wks


def _plotxy_iy_yonly(session: OriginSession, wks: Any, ys0: list[int]) -> tuple[str, Any]:
    sr = wks.lt_range(False)
    if not ys0:
        raise OriginMcpError("没有可用的 Y 数据列")
    if len(ys0) == 1:
        return f"{sr}!({ys0[0] + 1})", wks
    contiguous = all(ys0[i + 1] == ys0[i] + 1 for i in range(len(ys0) - 1))
    if contiguous:
        return f"{sr}!{ys0[0] + 1}:{ys0[-1] + 1}", wks
    st_wks = _stage_columns(session, wks, list(ys0), ["Y"] * len(ys0))
    st_sr = st_wks.lt_range(False)
    return f"{st_sr}!1:{len(ys0)}", st_wks


def _contig_block_iy_or_stage(session: OriginSession, wks: Any, cols0: list[int], role_cols: list[int]) -> tuple[str, Any]:
    """For X, role1, role2... contiguous block range `!(x, r1:rK)` when adjacent; otherwise stage [cols...] and return `!(1,2:K)`."""
    sr = wks.lt_range(False)
    contiguous = all(cols0[i + 1] == cols0[i] + 1 for i in range(len(cols0) - 1))
    if contiguous:
        return f"{sr}!({cols0[0] + 1},{cols0[1] + 1}:{cols0[-1] + 1})", wks
    st_wks = _stage_columns(session, wks, list(cols0), ["X"] + ["Y"] * (len(cols0) - 1))
    st_sr = st_wks.lt_range(False)
    return f"{st_sr}!(1,2:{len(cols0)})", st_wks


def _run_lt_new_graph(session: OriginSession, script: str) -> tuple[Any, str]:
    op = session._op()
    po = session._po()
    before = set(all_graph_names(op))
    r = po.LT_execute(script)
    gps = find_new_graphs(op, before)
    if not gps:
        raise OriginMcpError(
            f"绘图命令未产生新图窗口: {script}",
            hint="检查输入列数据类型与图类型是否匹配；某些图型需要特定数据列属性（如 X/Z/Label）。可用 origin_labtalk 调试",
        )
    return gps[0], str(r)


def _update_legend_on_layer(session: OriginSession, gp: Any, gl: Any, layer_num: int | None = None) -> None:
    """Reconstruct legend on the specific target layer safely.

    Origin's `legendupdate dest:=layer` uses `Project.ActiveLayer()` internally and raises
    XF_THROW (crashing/corrupting COM `LT_execute` with SystemError / ok.dll AV) when the
    currently active window is a workbook or another layer. Explicitly activating the
    target graph window and layer first guarantees ActiveLayer == target layer.
    """
    if layer_num is None:
        layer_num = int(gl.index()) + 1
    po = session._po()
    po.LT_execute(f"win -a {gp.name}; page.active = {int(layer_num)}; legendupdate dest:=layer update:=reconstruct;")


def _preview_and_summary(session: OriginSession, gp: Any, params: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    from .session_ops import render_graph_preview

    info = session._inspect_graph(gp, None, max_items=20)
    summary = {
        "graph_name": info["graph_name"],
        "long_name": info["long_name"],
        "n_layers": info["n_layers"],
        "layers": info["layers"],
    }
    summary.update(extra)
    if params.get("title"):
        try:
            gp.lname = str(params["title"])
            summary["long_name"] = str(params["title"])
        except Exception:
            pass
    if params.get("preview", True):
        width = clamp_preview_width(params.get("preview_width"))
        png = render_graph_preview(gp, width=width)
        if png:
            summary["preview_png"] = png
    return summary


def _resolve_xyz_cols(session: OriginSession, wks: Any, params: dict[str, Any]) -> tuple[int, int, int]:
    xref = params.get("x")
    yspec = params.get("y")
    zref = params.get("z")

    if zref is None and isinstance(yspec, (list, tuple)) and len(yspec) >= 3 and xref is not None:
        # Allow y=[y_col, z_col] or explicit xyz list convention when z omitted: y=[y, z] or [x,y,z]
        if len(yspec) == 2:
            yspec, zref = yspec[0], yspec[1]
    # Explicit convenience: xyz=[x,y,z] or cols=[x,y,z]
    triple = params.get("xyz") or params.get("cols")
    if isinstance(triple, (list, tuple)) and len(triple) == 3 and xref is None and zref is None:
        xref, yspec, zref = triple[0], triple[1], triple[2]

    x0 = session.resolve_col(wks, xref, allow_row_number=True) if xref not in (None, "") else _x_col_auto(session, wks, params)
    if isinstance(x0, str):
        raise OriginMcpError("3D/XYZ/三元图需要数值 X 列（不能使用 '#' 行号作为 X）")

    if yspec is None:
        # Pick Y-designated column distinct from x0
        cands = [i for i in range(int(wks.cols)) if session.designation_of(wks, i) == "Y" and i != x0]
        y0 = cands[0] if cands else (1 if x0 != 1 and int(wks.cols) > 1 else 0)
    elif isinstance(yspec, (list, tuple)):
        if not yspec:
            raise OriginMcpError("y 列表为空")
        y0 = int(session.resolve_col(wks, yspec[0]))
        if zref is None and len(yspec) >= 2:
            zref = yspec[1]
    else:
        y0 = int(session.resolve_col(wks, yspec))

    if zref is None:
        zcands = [i for i in range(int(wks.cols)) if session.designation_of(wks, i) == "Z"]
        if zcands:
            z0 = zcands[0]
        else:
            raise OriginMcpError("3D/XYZ/三元图缺少 z 列引用", hint="请用 z 指定 Z 列（列号/字母/长名），或 z 为第三组分数值列")
    else:
        z0 = int(session.resolve_col(wks, zref))
    return int(x0), int(y0), int(z0)


def _xy_defaults(session: OriginSession, wks: Any, params: dict[str, Any]) -> tuple[int | str, list[int]]:
    x0 = _x_col_auto(session, wks, params)
    ys0_raw = session.resolve_y_list(wks, params.get("y"))
    ys0 = []
    for v in ys0_raw:
        if isinstance(v, str):
            continue  # '#' row numbers not valid as Y
        ys0.append(int(v))
    if not ys0:
        raise OriginMcpError("未能确定要绘图的 Y 列", hint="请显式传入 y 列引用（如 y='B' 或 y=[2,3,4]）")
    return x0, ys0


def _opt_err_col(session: OriginSession, wks: Any, key: str, params: dict[str, Any], exclude: set[int]) -> int | None:
    v = params.get(key)
    if v is None or v == "":
        return None
    c0 = session.resolve_col(wks, v)
    return int(c0)


def _finalize_histogram_prob(session: OriginSession, gp: Any) -> None:
    """Populate layer 2 cumulative probability curve on official HistProb template and clean right axis."""
    import time

    po = session._po()
    try:
        n_l1 = len(session.indexed_plots(gp[0]))
    except Exception:
        n_l1 = 0
    if n_l1 < 1 or session.layer_count(gp) < 2:
        return
    try:
        gp.activate()
        gp[0].activate()
    except Exception:
        pass
    try:
        po.LT_execute(f"win -a {gp.name}; page.active = 1;")
        po.LT_execute("run -xf PlotCumulativeProb;")
        time.sleep(0.5)
    except Exception:
        return
    try:
        lb2 = gp[1].label("yr")
        if lb2 is not None:
            lb2.text = "Probability (%)"
    except Exception:
        pass
    try:
        po.LT_execute(f"win -a {gp.name};")
        po.LT_set_str("omc_prob_title", "Probability (%)")
        po.LT_execute("yr.text$ = omc_prob_title$;")
    except Exception:
        pass
    try:
        gp[0].rescale()
        gp[1].rescale()
    except Exception:
        pass


def create_plot(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    plot_type = str(params.get("plot_type") or params.get("type") or "").strip()
    template_override = params.get("template")

    if plot_type.lower() in ("list", "catalog", "help", "?"):
        return {"recipes": recipe_catalog(query=str(params.get("query") or "")), "count": len(recipe_catalog(query=str(params.get("query") or "")))}

    custom_mode = plot_type.lower() in ("custom", "template") or (not plot_type and template_override)
    if custom_mode:
        if not template_override:
            raise OriginMcpError("自定义模板模式需要 template 参数（Origin 模板名，可用 origin_search_templates 查找）")
        recipe = Recipe("custom", "自定义模板图", "custom", "xy", "plotxy", str(template_override), plot_code=230)
    else:
        if not plot_type and not template_override:
            raise OriginMcpError("origin_plot 需要 plot_type（图类型，如 'scatter'、'violin'、'heatmap'）；传 'list' 可查看全部内置图型")
        try:
            recipe = find_recipe(plot_type) if plot_type else Recipe("custom", "自定义模板图", "custom", "xy", "plotxy", str(template_override), plot_code=230)
        except OriginMcpError:
            if template_override:
                raise
            # Fall back to direct template stem if user passed an Origin template name as plot_type
            recipe = Recipe("custom", "模板直绘图", "custom", "xy", "plotxy", plot_type, plot_code=230)
            template_override = template_override or recipe.template

    session.ensure_connected()
    op = session._op()
    po = session._po()
    template = str(template_override or recipe.template)
    target_graph = params.get("graph_name") or params.get("target_graph")
    target_layer_idx = params.get("layer")
    title = params.get("title")
    st_wks_used = None

    # ----- Matrix-based recipes -----
    if recipe.source == "matrix" or (recipe.strategy in ("surface3d", "wireframe3d") and (params.get("matrix_ref") or params.get("matrix") is not None or params.get("source_kind") == "matrix")):
        ms = session.resolve_matrix(params.get("matrix_ref") or (params.get("matrix") if isinstance(params.get("matrix"), str) else None))
        im = f"{ms.lt_range(False)}!1"
        if recipe.strategy == "surface3d":
            tpl = template_override or "glCMAP"
            pid: int | None = 103
        elif recipe.strategy == "wireframe3d":
            tpl = template_override or "WIREFRM"
            pid = 242
        else:
            tpl = template
            pid = recipe.plot_code
        pid_part = f" plot:={pid}" if pid is not None else ""
        if target_graph:
            gp = session.resolve_graph(str(target_graph))
            gl = session.resolve_layer(gp, target_layer_idx or 1)
            gl.lt_exec(f"plotm im:={im}{pid_part} rescale:=1 ogl:={gl.lt_range()}")
        else:
            script = f"plotm im:={im}{pid_part} rescale:=1 ogl:=[<new template:={tpl}>]"
            gp, _ = _run_lt_new_graph(session, script)
            gl = gp[0]
            gl.rescale()
        x_fb, y_fb = "X", "Y"
        z_fb = "Z"
        for getter in (
            lambda: str(ms.lname or ""),
            lambda: str(ms.get_label(0, "L") or "") if hasattr(ms, "get_label") else "",
        ):
            try:
                v = getter().strip()
                if v:
                    z_fb = v
                    break
            except Exception:
                pass
        clean_axis_titles(session, gl, x_title=params.get("x_title"), y_title=params.get("y_title"), z_title=params.get("z_title"), x_fallback=x_fb, y_fallback=y_fb, z_fallback=z_fb, three_d=(recipe.category == "three_d"))
        out_extra = {"plot_type": recipe.key, "template": tpl, "source_kind": "matrix", "matrix_ref": ms.lt_range(False)}
        if not target_graph:
            _apply_default_plot_style(session, gp)
        # Release all Plot/DataPlot wrappers before expgraph preview (see main return note below).
        main_plots = p = pl = pls = None  # noqa: F841
        gc.collect()
        return _preview_and_summary(session, gp, params, out_extra)

    # Worksheet based from here
    wks = _resolve_source_sheet(session, params)
    sr = wks.lt_range(False)
    data_sheet_ref = sr
    st = recipe.strategy
    y_fb = ""

    # ---------------- Strategies ----------------
    if st == "add_loop":
        x0, ys0 = _xy_defaults(session, wks, params)
        x_fb = col_display_title(wks, x0)
        y_fb = col_display_title(wks, ys0[0])
        if target_graph:
            gp = session.resolve_graph(str(target_graph))
            gl = session.resolve_layer(gp, target_layer_idx or 1)
        else:
            gp = op.new_graph(template=template)
            gl = session.resolve_layer(gp, target_layer_idx or 1)

        main_plots = []
        for c0 in ys0:
            cy1 = int(c0) + 1
            rstr = f"{sr}!({_cx1(x0)},{cy1})"
            p = gl.add_plot(rstr, type=recipe.type_code)
            if p is None:
                raise OriginMcpError(f"向图层添加数据曲线失败: {rstr} (type={recipe.type_code})")
            main_plots.append(p)

        # Style commands (spline/step/drop/etc.) batched in ONE set_cmd per plot
        set_opts: list[str] = []
        if recipe.connect_code is not None:
            set_opts.append(f"-l {recipe.connect_code}")
        set_opts.extend(recipe.extra_set)
        if recipe.key in ("scatter", "drop_line") and params.get("symbol_kind") is not None:
            set_opts.append(f"-k {params['symbol_kind']}")
        for p in main_plots:
            apply_set_cmds(p, set_opts)

        # Group multi-series so colors/symbols increment nicely (layer -g), else single legend
        if len(main_plots) > 1 and params.get("group_series", True) and recipe.key not in ("drop_line",):
            gl.lt_exec("layer -g;")
            _update_legend_on_layer(session, gp, gl)
        elif len(main_plots) >= 1:
            set_legend_for_first_n(gl, len(main_plots))

        if recipe.key == "lollipop":
            for p in main_plots:
                apply_set_cmds(p, ["-lv 1"])
                try:
                    p.symbol_kind = 2
                    p.symbol_size = params.get("symbol_size") or 7
                except Exception:
                    pass
            set_legend_for_first_n(gl, len(main_plots))

        gl.rescale()
        clean_axis_titles(session, gl, x_title=params.get("x_title"), y_title=params.get("y_title"), x_fallback=x_fb, y_fallback=y_fb, three_d=(recipe.category == "three_d"))

    elif st in ("plotxy", "plotxy_yonly", "pie", "doughnut", "polar", "radar", "offset_stack"):
        pid = recipe.plot_code or 230
        if st == "plotxy_yonly":
            ys0 = [int(v) for v in session.resolve_y_list(wks, params.get("y")) if not isinstance(v, str)]
            if recipe.key == "histogram_prob" and len(ys0) > 1:
                ys0 = ys0[:1]
            iy, used_wks = _plotxy_iy_yonly(session, wks, ys0)
            x_fb, y_fb = "", (col_display_title(wks, ys0[0]) if ys0 else "")
        elif st == "pie" or st == "doughnut":
            x0 = session.resolve_col(wks, params.get("x", 1)) if params.get("x", 1) is not None else 0
            ys0 = [int(v) for v in session.resolve_y_list(wks, params.get("y")) if not isinstance(v, str)]
            y_c0 = ys0[0]
            iy = f"{sr}!({int(x0) + 1},{int(y_c0) + 1})"
            x_fb = col_display_title(wks, int(x0))
            y_fb = col_display_title(wks, int(y_c0))
            used_wks = wks
        elif st == "radar":
            x0 = session.resolve_col(wks, params.get("x", 1))
            ys0 = [int(v) for v in session.resolve_y_list(wks, params.get("y")) if not isinstance(v, str)]
            iy, used_wks = _plotxy_iy_multi_y(session, wks, int(x0), ys0)
            x_fb, y_fb = col_display_title(wks, int(x0)), col_display_title(wks, ys0[0])
        elif st == "polar":
            th_ref = params.get("theta", params.get("x"))
            r_ref = params.get("r")
            ct0 = session.resolve_col(wks, th_ref) if th_ref not in (None, "") else _x_col_auto(session, wks, params)
            if r_ref not in (None, ""):
                cr0 = int(session.resolve_col(wks, r_ref))
            else:
                ys = [v for v in session.resolve_y_list(wks, params.get("y")) if not isinstance(v, str) and int(v) != int(ct0)]
                cr0 = int(ys[0]) if ys else 1
            iy = f"{sr}!({int(ct0) + 1},{cr0 + 1})"
            x_fb, y_fb = col_display_title(wks, int(ct0)), col_display_title(wks, cr0)
            used_wks = wks
        else:
            # Standard xy (line/column/bar/stack/waterfall/ribbon/custom)
            x0, ys0 = _xy_defaults(session, wks, params)
            iy, used_wks = _plotxy_iy_multi_y(session, wks, x0, ys0)
            x_fb = col_display_title(wks, x0)
            y_fb = col_display_title(wks, ys0[0])

        if used_wks is not wks:
            data_sheet_ref = used_wks.lt_range(False)
        if target_graph:
            gp = session.resolve_graph(str(target_graph))
            gl = session.resolve_layer(gp, target_layer_idx or 1)
            gl.lt_exec(f"plotxy iy:={iy} plot:={pid} rescale:=1 ogl:={gl.lt_range()} rescale:=1")
            gl.rescale()
        else:
            script = f"plotxy iy:={iy} plot:={pid} rescale:=1 ogl:=[<new template:={template}>]"
            gp, _ = _run_lt_new_graph(session, script)
            gl = gp[0]
            gl.rescale()
        clean_axis_titles(session, gl, x_title=params.get("x_title"), y_title=params.get("y_title"), x_fallback=x_fb, y_fallback=y_fb, three_d=(recipe.category == "three_d"))
        if recipe.key == "histogram_prob":
            _finalize_histogram_prob(session, gp)

    elif st == "floating":
        x0 = session.resolve_col(wks, params.get("x", 1))
        yspec = params.get("y")
        low_ref = params.get("low")
        high_ref = params.get("high")
        if low_ref is None or high_ref is None:
            if isinstance(yspec, (list, tuple)) and len(yspec) == 2 and low_ref is None and high_ref is None:
                low_ref, high_ref = yspec[0], yspec[1]
            else:
                raise OriginMcpError("浮动区间条形图需要 low 和 high 列（或 y=[low_col, high_col]）")
        low0 = int(session.resolve_col(wks, low_ref))
        high0 = int(session.resolve_col(wks, high_ref))
        x0i = int(x0) if x0 != "#" else 0
        iy, used_wks = _contig_block_iy_or_stage(session, wks, [x0i, low0, high0], [low0, high0])
        if used_wks is not wks:
            data_sheet_ref = used_wks.lt_range(False)
        script = f"plotxy iy:={iy} plot:={recipe.plot_code or 207} rescale:=1 ogl:=[<new template:={template}>]"
        gp, _ = _run_lt_new_graph(session, script)
        gl = gp[0]
        gl.rescale()
        clean_axis_titles(session, gl, x_title=params.get("x_title"), y_title=params.get("y_title"), x_fallback=col_display_title(wks, x0i), y_fallback=col_display_title(wks, low0), three_d=(recipe.category == "three_d"))

    elif st == "box":
        group_ref = params.get("group")
        ys0 = [int(v) for v in session.resolve_y_list(wks, params.get("y")) if not isinstance(v, str)]
        if group_ref not in (None, ""):
            # Indexed box via official X-Function dest:=graph (verified)
            gc0 = int(session.resolve_col(wks, group_ref))
            if len(ys0) != 1:
                # Use first Y column (plot_gboxindexed irng can take multi cols too via irng range if contiguous)
                pass
            irng = _col_range(wks, ys0[0]) if len(ys0) == 1 else f"{sr}!({ys0[0] + 1}:{ys0[-1] + 1})"
            gcol = _col_range(wks, gc0)
            wks.activate()
            po = session._po()
            before = set(all_graph_names(op))
            script = f"plot_gboxindexed irng:={irng} group:={gcol} dest:=graph"
            r = po.LT_execute(script)
            gps = find_new_graphs(op, before)
            if not gps:
                raise OriginMcpError("索引箱线图未生成图形", hint=f"X-Function 返回 {r}；确认 y 为数值列且 group 为分组列")
            gp = gps[0]
            gl = gp[0]
        else:
            iy, used_wks = _plotxy_iy_yonly(session, wks, ys0)
            if used_wks is not wks:
                data_sheet_ref = used_wks.lt_range(False)
            script = f"plotxy iy:={iy} plot:={recipe.plot_code or 206} rescale:=1 ogl:=[<new template:={template}>]"
            gp, _ = _run_lt_new_graph(session, script)
            gl = gp[0]
            gl.rescale()
        clean_axis_titles(session, gl, x_title=params.get("x_title"), y_title=params.get("y_title"), x_fallback="", y_fallback=col_display_title(wks, ys0[0]), three_d=(recipe.category == "three_d"))

    elif st == "gin_summary":
        group_ref = params.get("group")
        if group_ref in (None, ""):
            raise OriginMcpError("分组统计柱状图需要 group 分组列")
        ys0 = [int(v) for v in session.resolve_y_list(wks, params.get("y")) if not isinstance(v, str)]
        g_refs = group_ref if isinstance(group_ref, list) else [group_ref]
        gc0s = [int(session.resolve_col(wks, g)) for g in g_refs]
        iy = _col_range(wks, ys0[0])
        grng = _col_range(wks, gc0s[0]) if len(gc0s) == 1 else f"{sr}!({gc0s[0] + 1},{gc0s[1] + 1})"
        plottype = str(params.get("bar_type") or params.get("plottype") or "column")
        errstats = str(params.get("errstats") or params.get("error") or "se_mean")
        stack = params.get("stack")
        wks.activate()
        extra = f"stack:={stack}" if stack else ""
        script = f"plot_gindexed dataf:=raw iy:={iy} group:={grng} plottype:={plottype} errstats:={errstats} {extra} dest:=graph"
        gp, r = _run_lt_new_graph(session, script)
        gl = gp[0]
        out_extra = {"plot_type": recipe.key, "template": template, "data_sheet_ref": data_sheet_ref, "errstats": errstats}
        if not target_graph:
            _apply_default_plot_style(session, gp)
        main_plots = p = pl = pls = None  # noqa: F841
        gc.collect()
        return _preview_and_summary(session, gp, params, out_extra)

    elif st == "errorbar":
        x0, _ = _xy_defaults(session, wks, params)
        if x0 == "#":
            raise OriginMcpError("误差棒图需要明确的数值 X 列，请指定 x 参数")
        x_c0 = int(x0)
        # Main Y column(s): single or list
        ys0 = [int(v) for v in session.resolve_y_list(wks, params.get("y")) if not isinstance(v, str)]
        key = recipe.key
        want_y = key in ("errorbar_y", "errorbar_xy") or bool(params.get("yerr") and key not in ("errorbar_x",))
        want_x = key in ("errorbar_x", "errorbar_xy") or bool(params.get("xerr") and key not in ("errorbar_y",))

        def err_cols_for(key_name: str, n_main: int) -> list[int]:
            v = params.get(key_name)
            if v is None or (isinstance(v, list) and not v):
                raise OriginMcpError(f"{key} 需要 {key_name} 误差列（列引用或列引用列表）")
            if isinstance(v, list):
                c0s = [int(session.resolve_col(wks, item)) for item in v]
                if len(c0s) != n_main:
                    raise OriginMcpError(f"{key_name} 列表长度({len(c0s)})必须与 y 列数({n_main})一致")
                return c0s
            single_c0 = int(session.resolve_col(wks, v))
            if n_main == 1:
                return [single_c0]
            # Duplicate shared error column into fresh columns so each main Y dataset gets its own error dataset
            vals = list(wks.to_list(single_c0))
            c0s = []
            for _ in range(n_main):
                new_c0 = int(wks.cols)
                wks.from_list(new_c0, vals)
                session.set_col_designation(wks, new_c0, "YErr" if key_name == "yerr" else "XErr")
                c0s.append(new_c0)
            return c0s

        base = str(params.get("base") or ("line" if key == "errorbar_y" and params.get("base") == "line" else "scatter")).casefold()
        base_tpl = {"scatter": "SCATTER", "line": "LINE", "linesymb": "LINESYMB", "line_symbol": "LINESYMB"}.get(base, "SCATTER")
        type_str = {"scatter": "s", "line": "l", "linesymb": "y", "line_symbol": "y"}.get(base, "s")

        if target_graph:
            gp = session.resolve_graph(str(target_graph))
            gl = session.resolve_layer(gp, target_layer_idx or 1)
        else:
            gp = op.new_graph(template=base_tpl)
            gl = gp[0]

        main_plots = []
        for yc0 in ys0:
            p = gl.add_plot(f"{sr}!({x_c0 + 1},{yc0 + 1})", type=type_str)
            main_plots.append(p)

        yerr_cols = err_cols_for("yerr", len(ys0)) if want_y else []
        xerr_cols = err_cols_for("xerr", len(ys0)) if want_x else []

        # Attach each error dataset via `set e -o m` / `set ex -ox m` (verified official LabTalk command)
        for i, yc0 in enumerate(ys0):
            block = [f"range m = {_col_range(wks, yc0)};"]
            if yerr_cols:
                ec = yerr_cols[i]
                gl.add_plot(f"{sr}!({x_c0 + 1},{ec + 1})", type="l")
                block.append(f"range ey = {_col_range(wks, ec)}; set ey -o m;")
            if xerr_cols:
                ex = xerr_cols[i]
                gl.add_plot(f"{sr}!({x_c0 + 1},{ex + 1})", type="l")
                block.append(f"range ex = {_col_range(wks, ex)}; set ex -ox m;")
            gl.lt_exec("{ " + " ".join(block) + " }")

        # Clean styling: circles on scatter, cap width / symbol size options
        extra_opts = []
        sym = params.get("symbol_kind")
        if base == "scatter":
            extra_opts.append(f"-k {sym if sym is not None else 2}")
            extra_opts.append(f"-z {params.get('symbol_size', 4.5)}")
        if params.get("error_bar_width"):
            extra_opts.append(f"-erw {params['error_bar_width']}")
        if extra_opts:
            for p in main_plots:
                apply_set_cmds(p, extra_opts)
        if len(main_plots) > 1:
            gl.lt_exec("layer -g;")
        set_legend_for_first_n(gl, len(main_plots))
        gl.rescale()
        clean_axis_titles(session, gl, x_title=params.get("x_title"), y_title=params.get("y_title"), x_fallback=col_display_title(wks, x_c0), y_fallback=col_display_title(wks, ys0[0]), three_d=(recipe.category == "three_d"))

    elif st in ("bubble", "colormap_scatter", "bubble_color"):
        x0 = int(session.resolve_col(wks, params.get("x", 1)))
        ys0 = session.resolve_y_list(wks, params.get("y"))
        y0 = int(ys0[0])
        if st == "colormap_scatter":
            cref = params.get("color")
            if cref in (None, ""):
                raise OriginMcpError("色标映射散点图需要 color 列引用")
            c_col = int(session.resolve_col(wks, cref))
            iy, used_wks = _contig_block_iy_or_stage(session, wks, [x0, y0, c_col], [c_col])
            pid = recipe.plot_code or 247
            script = f"plotxy iy:={iy} plot:={pid} rescale:=1 ogl:=[<new template:={template}>]"
            gp, _ = _run_lt_new_graph(session, script)
            gl = gp[0]
            for pl in session.indexed_plots(gl):
                if params.get("symbol_kind", 2) is not None:
                    pl.set_cmd(f"-k {params.get('symbol_kind', 2)}")
            gl.rescale()
        elif st == "bubble":
            sref = params.get("size")
            if sref in (None, ""):
                raise OriginMcpError("气泡图需要 size 列引用（控制气泡大小的列）")
            sc = int(session.resolve_col(wks, sref))
            iy, used_wks = _contig_block_iy_or_stage(session, wks, [x0, y0, sc], [sc])
            pid = recipe.plot_code or 193
            script = f"plotxy iy:={iy} plot:={pid} rescale:=1 ogl:=[<new template:={template}>]"
            gp, _ = _run_lt_new_graph(session, script)
            gl = gp[0]
            for pl in session.indexed_plots(gl):
                pl.set_cmd(f"-k {params.get('symbol_kind', 2)}")
                pl.transparency = int(params.get("transparency", 25))
            gl.rescale()
        else:
            sref = params.get("size")
            if sref in (None, ""):
                raise OriginMcpError("彩色气泡图需要 size（或 v/color）列引用")
            sc = int(session.resolve_col(wks, sref))
            iy, used_wks = _contig_block_iy_or_stage(session, wks, [x0, y0, sc], [sc])
            gp = op.new_graph(template=template)
            gl = gp[0]
            gl.add_plot(f"{used_wks.lt_range(False)}!(1,2:3)", type=recipe.plot_code or 194)
            for pl in session.indexed_plots(gl):
                pl.set_cmd(f"-k {params.get('symbol_kind', 2)}")
                pl.transparency = int(params.get("transparency", 20))
            gl.rescale()
        if used_wks is not wks:
            data_sheet_ref = used_wks.lt_range(False)
        clean_axis_titles(session, gl, x_title=params.get("x_title"), y_title=params.get("y_title"), x_fallback=col_display_title(wks, x0), y_fallback=col_display_title(wks, y0), three_d=(recipe.category == "three_d"))

    elif st in ("marginal", "heatmapxy", "windrose"):
        wks.activate()
        po.LT_execute(f"win -a {wks.get_book().name}")
        before = set(all_graph_names(op))
        lt_r = True

        if st == "windrose":
            dref = params.get("direction", params.get("x"))
            sref = params.get("speed", params.get("y"))
            if dref in (None, "") or sref in (None, "") or isinstance(sref, list):
                raise OriginMcpError("风玫瑰图需要 direction（风向角度列）和 speed（风速列）")
            dc0 = int(session.resolve_col(wks, dref))
            spc0 = int(session.resolve_col(wks, sref))
            iy = f"{sr}!({dc0 + 1},{spc0 + 1})"
            extra = ["labels:=1", "calm:=0"]
            if params.get("xintervals"):
                extra.append(f"xintervals:={int(params['xintervals'])}")
            if params.get("spoke"):
                extra.append(f"spoke:={params['spoke']}")
            script = f"plot_windrose iy:={iy} " + " ".join(extra)
            lt_r = session._po().LT_execute(script)
            gps = find_new_graphs(op, before)
            if not gps:
                raise OriginMcpError("风玫瑰图未生成", hint=f"plot_windrose 返回 {lt_r}；确认 direction 为 0-360 风向角、speed 为非负风速列")
            gp = gps[0]
            # Remove template's 'WindInfo' footer text object ('静风'/'定向风') by direct name (no COM enumerator)
            for gl_layer in session.indexed_layers(gp):
                for wl_name in ("WindInfo", "WindInfo1"):
                    try:
                        wl_obj = gl_layer.obj.GraphObjects(wl_name)
                        if wl_obj is None:
                            continue
                        t = str(wl_obj.GetStrProp("text") or "")
                        if "静风" in t or "定向风" in t:
                            wl_obj.Destroy()
                    except Exception:
                        pass

        elif st == "marginal":
            x0, ys0 = _xy_defaults(session, wks, params)
            if x0 == "#" or not ys0:
                raise OriginMcpError("边际分布图需要数值 x 与 y 列")
            yc0 = ys0[0]
            iy = f"{sr}!({int(x0) + 1},{yc0 + 1})"
            main_type = str(params.get("main_type") or params.get("plot_type_main") or "scatter")
            top = str(params.get("top") or "hist")
            right = str(params.get("right") or "hist")
            script = f"plot_marginal iy:={iy} type:={main_type} top:={top} right:={right}"
            lt_r = session._po().LT_execute(script)
            gps = find_new_graphs(op, before)
            # Note: plot_marginal returns False in some builds while successfully creating the 3-layer graph!
            if not gps:
                raise OriginMcpError("边际分布图未生成新窗口", hint=f"plot_marginal 返回 {lt_r}；可尝试用 origin_labtalk 调试")
            gp = gps[0]

        else:  # heatmapxy (hexbin / density_heatmap)
            x0, ys0 = _xy_defaults(session, wks, params)
            if x0 == "#" or not ys0:
                raise OriginMcpError("密度图需要数值 x 与 y 列")
            yc0 = ys0[0]
            shape = str(params.get("shape") or ("hex" if recipe.key == "hexbin" else "rect"))
            stats = str(params.get("stats") or "count")
            iy = f"{sr}!({int(x0) + 1},{yc0 + 1})"
            script = f"plot_heatmapxy iy:={iy} shape:={shape} stats:={stats}"
            lt_r = session._po().LT_execute(script)
            gps = find_new_graphs(op, before)
            if not gps:
                raise OriginMcpError("二维密度图未生成", hint=f"plot_heatmapxy 返回 {lt_r}")
            gp = gps[0]
            clean_axis_titles(session, gp[0], x_title=params.get("x_title"), y_title=params.get("y_title"), x_fallback=col_display_title(wks, int(x0)), y_fallback=col_display_title(wks, yc0), three_d=(recipe.category == "three_d"))

    elif st in ("plotxyz", "ternary"):
        x0, y0, z0 = _resolve_xyz_cols(session, wks, params)
        iz = f"{sr}!({x0 + 1},{y0 + 1},{z0 + 1})"
        pid = recipe.plot_code or (245 if st == "ternary" else 240)
        script = f"plotxyz iz:={iz} plot:={pid} rescale:=1 ogl:=[<new template:={template}>]"
        gp, _ = _run_lt_new_graph(session, script)
        gl = gp[0]
        gl.rescale()
        clean_axis_titles(
            session, gl,
            x_title=params.get("x_title"), y_title=params.get("y_title"), z_title=params.get("z_title"),
            x_fallback=col_display_title(wks, x0), y_fallback=col_display_title(wks, y0), z_fallback=col_display_title(wks, z0),
            three_d=(recipe.category == "three_d"),
        )

    elif st in ("surface3d", "wireframe3d"):
        # Worksheet XYZ path (matrix path handled earlier)
        x0, y0, z0 = _resolve_xyz_cols(session, wks, params)
        iz = f"{sr}!({x0 + 1},{y0 + 1},{z0 + 1})"
        tpl = template_override or recipe.template
        pid = recipe.plot_code or 103
        script = f"plotxyz iz:={iz} plot:={pid} rescale:=1 ogl:=[<new template:={tpl}>]"
        gp, _ = _run_lt_new_graph(session, script)
        gl = gp[0]
        gl.rescale()
        clean_axis_titles(
            session, gl,
            x_title=params.get("x_title"), y_title=params.get("y_title"), z_title=params.get("z_title"),
            x_fallback=col_display_title(wks, x0), y_fallback=col_display_title(wks, y0), z_fallback=col_display_title(wks, z0),
            three_d=(recipe.category == "three_d"),
        )

    else:
        raise OriginMcpError(f"绘图策略 '{st}' 尚未实现", hint="传 plot_type='list' 查看支持的图类型")

    out_extra = {
        "plot_type": recipe.key,
        "template": template,
        "data_sheet_ref": data_sheet_ref,
    }
    if not target_graph:
        _apply_default_plot_style(session, gp)
    # IMPORTANT: expgraph rebuilds plot automation objects during offscreen export. If any
    # DataPlot/Plot COM wrapper (e.g. main_plots from add_loop or loop variable p) is still
    # referenced in this stack frame during export, Origin corrupts that curve's DataPlot
    # object and later DataPlots access AVs inside Origin. Drop them and force GC first.
    main_plots = p = pl = pls = None  # noqa: F841
    gc.collect()
    return _preview_and_summary(session, gp, params, out_extra)


def add_plot_to_graph(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    session.ensure_connected()
    gp = session.resolve_graph(str(params.get("graph_name") or params.get("target_graph") or "active"))
    layer = params.get("layer", 1)
    gl = session.resolve_layer(gp, int(layer) if layer is not None else 1)
    wks = _resolve_source_sheet(session, params)
    x0, ys0 = _xy_defaults(session, wks, params)
    sr = wks.lt_range(False)
    ctype = params.get("plot_type_code") or params.get("curve_type") or params.get("line_type") or "?"
    if isinstance(ctype, str) and ctype.isdigit():
        ctype = int(ctype)
    added = 0
    for c0 in ys0:
        rstr = f"{sr}!({_cx1(x0)},{int(c0) + 1})"
        p = gl.add_plot(rstr, type=ctype)
        if p is not None:
            added += 1
            if params.get("color") is not None:
                p.color = params["color"]
            if params.get("line_width") is not None:
                p.set_cmd(f"-wp {params['line_width']}")
    gl.rescale()
    try:
        _update_legend_on_layer(session, gp, gl, int(layer or 1))
    except Exception:
        pass
    out = {
        "graph_name": gp.name,
        "layer": int(layer or 1),
        "added_plots": added,
        "data_sheet_ref": sr,
    }
    p = None
    gc.collect()
    return _preview_and_summary(session, gp, params, out)


def _layer_positions(gp: Any) -> list[dict[str, Any]]:
    pos = []
    n = OriginSession.layer_count(gp)
    for i in range(n):
        gl = gp[i]
        d = {"layer": i + 1}
        for pr in ("left", "top", "width", "height"):
            try:
                d[pr] = round(float(gl.obj.GetNumProp(pr)), 2)
            except Exception:
                d[pr] = None
        pos.append(d)
    return pos


def graph_layout(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    session.ensure_connected()
    op = session._op()
    po = session._po()
    action = str(params.get("action") or "").strip().casefold()

    if action == "merge":
        graphs_arg = params.get("graphs")
        names: list[str] = []
        if isinstance(graphs_arg, str):
            if graphs_arg.strip().casefold() == "all":
                names = all_graph_names(op)
            else:
                names = [s.strip() for s in graphs_arg.replace(",", " ").split() if s.strip()]
        elif isinstance(graphs_arg, (list, tuple)):
            names = [str(s) for s in graphs_arg if s is not None and str(s).strip()]
        if len(names) < 2:
            raise OriginMcpError("merge 合并多面板至少需要 2 个已有图名", hint="先分别画好子图（各自是独立图窗口），再传 graphs=['Graph1','Graph2',...] 合并")
        # Validate all graphs exist (supports short names)
        resolved = []
        for n in names:
            gp = session.resolve_graph(n)
            if gp.name not in resolved:
                resolved.append(gp.name)
        po.LT_set_str("omc_merge_list", "\n".join(resolved))
        keep = 1 if params.get("keep_source", True) else 0
        row = int(params.get("rows") or params.get("row") or 0)
        col = int(params.get("cols") or params.get("col") or 0)
        if row < 1 and col < 1:
            row = 1
        label_map = {"none": "none", "a": "a", "A": "capitalA", "capitalA": "capitalA"}
        ltext = label_map.get(str(params.get("panel_labels") or "none"), "none")
        script = f'merge_graph option:=specified graphs:=omc_merge_list$ keep:={keep} arrange:=1'
        if row >= 1:
            script += f" row:={row}"
        if col >= 1:
            script += f" col:={col}"
        script += f" xgap:={float(params.get('xgap', 5))} ygap:={float(params.get('ygap', 5))}"
        if params.get("left") is not None:
            script += f" leftmg:={float(params['left'])}"
        if params.get("right") is not None:
            script += f" rightmg:={float(params['right'])}"
        if params.get("top") is not None:
            script += f" topmg:={float(params['top'])}"
        if params.get("bottom") is not None:
            script += f" bottommg:={float(params['bottom'])}"
        script += f" labeltext:={ltext}"

        before = set(all_graph_names(op))
        r = po.LT_execute(script)
        newn = [n for n in all_graph_names(op) if n not in before]
        if not newn:
            raise OriginMcpError(f"合并多图失败（merge_graph 返回 {r}）", hint="确认传入的 graphs 名称都是存在的独立图窗口")
        gp = op.find_graph(newn[0])
        _apply_default_plot_style(session, gp)
        out = _preview_and_summary(session, gp, params, {
            "action": "merge", "merged_from": resolved, "keep_source": bool(keep),
            "source_graphs_still_present": [n for n in resolved if n in all_graph_names(op)] if keep else [],
        })
        out["layer_positions"] = _layer_positions(gp)
        return out

    # All remaining actions operate on an existing graph
    gp = session.resolve_graph(str(params.get("graph_name") or "active"))

    if action == "arrange":
        n_layers = session.layer_count(gp)
        if n_layers < 1:
            raise OriginMcpError("目标图没有图层，无法排列")
        row = int(params.get("rows") or params.get("row") or 1)
        col = int(params.get("cols") or params.get("col") or n_layers)
        xgap = params.get("xgap", 5)
        ygap = params.get("ygap", 5)
        s = f"layarrange igp:={gp.name} row:={row} col:={col} xgap:={xgap} ygap:={ygap}"
        for pname, key in (("left", "left"), ("right", "right"), ("top", "top"), ("bottom", "bottom")):
            if params.get(key) is not None:
                s += f" {pname}:={params[key]}"
        gp.activate()
        gp.lt_exec(s + ";")
        return _preview_and_summary(session, gp, params, {"action": "arrange", "layer_positions": _layer_positions(gp)})

    if action in ("add_layer", "double_y", "inset"):
        ltype = str(params.get("layer_type") or ("righty" if action == "double_y" else ("inset" if action == "inset" else "normal"))).casefold()
        type_map = {"right_y": "righty", "top_x": "topx", "left_y": "lefty", "inset": "inset", "righty": "righty", "topx": "topx", "lefty": "lefty"}
        ltype = type_map.get(ltype, ltype)
        gp.activate()
        gls_before = session.indexed_layers(gp)
        extra_cmd = ""
        if ltype == "inset":
            extra_cmd = " linkto:=1 xaxis:=none yaxis:=none"
        script = f"layadd igp:={gp.name} type:={ltype}{extra_cmd}"
        po.LT_execute(script)
        gls_after = session.indexed_layers(gp)
        if len(gls_after) <= len(gls_before):
            raise OriginMcpError(f"添加图层失败（layadd type:={ltype}）")
        gl_new = gls_after[-1]
        new_layer_num = len(gls_after)

        # Optional plot data into the new layer
        added_plots = 0
        if params.get("y") is not None or params.get("sheet_ref") or params.get("sheet") is not None or action == "inset":
            try:
                wks = _resolve_source_sheet(session, params)
                sr = wks.lt_range(False)
                x0 = _x_col_auto(session, wks, params)
                ys_raw = params.get("y")
                ys0 = [int(v) for v in session.resolve_y_list(wks, ys_raw) if not isinstance(v, str)]
                ctype = params.get("curve_type") or ("s" if ltype == "inset" else "l")
                for c0 in ys0:
                    p = gl_new.add_plot(f"{sr}!({_cx1(x0)},{int(c0) + 1})", type=ctype)
                    if p is not None:
                        added_plots += 1
                gl_new.rescale()
            except OriginMcpError:
                if action == "double_y":
                    raise

        if ltype == "inset":
            left = float(params.get("left", 56))
            top = float(params.get("top", 12))
            width = float(params.get("width", 36))
            height = float(params.get("height", 34))
            for pr, val in (("left", left), ("top", top), ("width", width), ("height", height)):
                gl_new.obj.SetNumProp(pr, val)
            # Frame inset cleanly (show box)
            gl_new.obj.SetNumProp("x.showAxes", 1)
            gl_new.obj.SetNumProp("y.showAxes", 1)

        if params.get("link_x", ltype == "righty") and ltype != "inset":
            try:
                gp.activate()
                po.LT_execute(f'laylink igp:={gp.name} igl:=1 destlayers:="{new_layer_num}" XAxis:=1 YAxis:=0')
                gp.lt_exec("win -u;")
            except Exception:
                pass
        _apply_default_plot_style(session, gp, layers=[new_layer_num])
        p = None  # release added-plot wrapper before preview export
        gc.collect()
        out = _preview_and_summary(session, gp, params, {"action": action, "new_layer": new_layer_num, "layer_type": ltype, "added_plots": added_plots})
        out["layer_positions"] = _layer_positions(gp)
        return out

    if action == "link_axes":
        src_layer = int(params.get("source_layer", 1) or 1)
        dest = params.get("target_layers") or params.get("destlayers")
        n_layers = session.layer_count(gp)
        if dest is None:
            dest_list = [i for i in range(1, n_layers + 1) if i != src_layer]
        elif isinstance(dest, (list, tuple)):
            dest_list = [int(d) for d in dest]
        else:
            dest_list = [int(tok) for tok in str(dest).replace(":", " ").replace(",", " ").split() if tok.strip().isdigit()]
        target_nums = sorted({n for n in dest_list if 1 <= n <= n_layers and n != src_layer})
        xaxis = 1 if params.get("x_axis", True) else 0
        yaxis = 1 if params.get("y_axis", False) else 0
        # laylink destlayers officially uses colon ranges ("1:3") or a single index ("2"), not space lists
        segments: list[list[int]] = []
        for n in target_nums:
            if segments and n == segments[-1][1] + 1:
                segments[-1][1] = n
            else:
                segments.append([n, n])
        gp.activate()
        for a, b in segments:
            seg = f"{a}:{b}" if a != b else str(a)
            po.LT_execute(f'laylink igp:={gp.name} igl:={src_layer} destlayers:="{seg}" XAxis:={xaxis} YAxis:={yaxis}')
        # Apply axis limits to target layers for immediate visual confirmation
        src_gl = gp[src_layer - 1]
        for lidx in target_nums:
            dst_gl = gp[lidx - 1]
            if xaxis:
                dst_gl.axis("x").set_limits(src_gl.axis("x").sfrom, src_gl.axis("x").sto)
            if yaxis:
                dst_gl.axis("y").set_limits(src_gl.axis("y").sfrom, src_gl.axis("y").sto)
        gp.lt_exec("win -u;")
        return _preview_and_summary(session, gp, params, {"action": "link_axes", "x_axis": bool(xaxis), "y_axis": bool(yaxis)})

    raise OriginMcpError(
        f"未知图布局 action='{params.get('action')}'",
        hint="可选 action: merge（合并多个图窗口为多面板）、arrange（层排列）、add_layer（加图层）、double_y（双Y图）、inset（插图）、link_axes（链接坐标轴）",
    )


def annotate_graph(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    session.ensure_connected()
    gp = session.resolve_graph(str(params.get("graph_name") or "active"))
    layer = params.get("layer", 1)
    gl = session.resolve_layer(gp, int(layer) if layer is not None else 1)
    po = session._po()

    items = params.get("annotations")
    if not isinstance(items, list):
        items = [params]

    results: list[dict[str, Any]] = []
    line_style_map = {"solid": 0, "dash": 1, "dashed": 1, "dot": 2, "dotted": 2, "dashdot": 3}

    for it in items:
        kind = str(it.get("type") or it.get("kind") or "").casefold()
        if kind in ("text", "label"):
            text = str(it.get("text") or "")
            if not text:
                continue
            cjk_name = resolve_cjk_font_name(po)
            if cjk_name:
                text = wrap_cjk_font(text, cjk_name)
            if it.get("bold"):
                text = f"\\b({text})"
            x = it.get("x")
            y = it.get("y")
            lbl = gl.add_label(text, x if x is not None else 0, y if y is not None else 0)
            if lbl is None:
                results.append({"type": kind, "ok": False})
                continue
            lbl.set_int("attach", int(it.get("attach", 0)))
            try:
                from .styling import apply_default_text_font

                apply_default_text_font(session, lbl)
            except Exception:
                pass
            if x is not None:
                lbl.set_float("x1", float(x))
            if y is not None:
                lbl.set_float("y1", float(y))
            if it.get("font_size") is not None:
                lbl.set_float("fsize", float(it["font_size"]))
            if it.get("rotate") is not None:
                lbl.set_float("rotate", float(it["rotate"]))
            if it.get("color") is not None:
                lbl.color = str(it["color"])
            if it.get("name"):
                try:
                    lbl.name = str(it["name"])
                except Exception:
                    pass
            results.append({"type": "text", "ok": True, "name": lbl.name})
        elif kind in ("line", "arrow", "segment"):
            coords = [it.get(k) for k in ("x1", "y1", "x2", "y2")]
            if any(v is None for v in coords):
                raise OriginMcpError("line/arrow 标注需要 x1, y1, x2, y2 四个数据坐标")
            ln = gl.add_line(float(coords[0]), float(coords[1]), float(coords[2]), float(coords[3]))
            ln.set_int("attach", int(it.get("attach", 0)))
            ln.set_float("x1", float(coords[0]))
            ln.set_float("y1", float(coords[1]))
            ln.set_float("x2", float(coords[2]))
            ln.set_float("y2", float(coords[3]))
            if it.get("width") is not None:
                ln.set_float("linewidth", float(it["width"]))
            if it.get("line_style") is not None or it.get("linestyle") is not None:
                ls = it.get("line_style") or it.get("linestyle")
                code = line_style_map.get(str(ls).casefold(), ls if isinstance(ls, int) else 0)
                ln.set_int("linetype", int(code))
            if kind == "arrow" or it.get("arrow"):
                ln.set_int("arrowendshape", int(it.get("arrow_shape", 2)))
            if it.get("color") is not None:
                ci = color_int(po, it["color"])
                if ci is not None:
                    ln.set_float("color", ci)
            results.append({"type": "line", "ok": True, "name": ln.name})
        elif kind in ("hline", "vline", "refline", "reference_line"):
            value = it.get("value", it.get("y") if kind == "hline" else it.get("x"))
            if value is None:
                raise OriginMcpError("参考线标注需要 value（位置数值），hline 也可传 y、vline 也可传 x")
            is_h = kind in ("hline",) or (kind in ("refline", "reference_line") and it.get("orientation") == "horizontal") or (kind == "reference_line" and it.get("y") is not None and it.get("value") is None)
            tcode = 1 if is_h else 0  # verified: addline type 0 = vertical X line, type 1 = horizontal Y line
            if kind in ("refline", "reference_line") and it.get("orientation"):
                tcode = 1 if str(it["orientation"]).casefold().startswith("h") else 0
            ls_str = str(it.get("line_style") or "dash").casefold()
            ls_lt = {"solid": "solid", "dash": "dash", "dashed": "dash", "dot": "dot", "dotted": "dot", "dashdot": "dash_dot"}.get(ls_str, "dash")
            col_expr = color_lt_expr(it.get("color", "red")) or "color(255,0,0)"
            script = f"addline type:={tcode} value:={float(value)} color:={col_expr} style:={ls_lt} select:=0"
            gl.lt_exec(script + ";")
            results.append({"type": "hline" if tcode == 1 else "vline", "ok": True, "value": float(value)})
        elif kind in ("remove", "delete", "remove_label"):
            name = it.get("name") or it.get("label_name")
            if not name:
                raise OriginMcpError("remove 标注需要 name（标签名）")
            try:
                gl.remove_label(str(name))
                results.append({"type": "remove_label", "ok": True, "name": name})
            except Exception as exc:
                results.append({"type": "remove_label", "ok": False, "error": str(exc)[:100]})
        else:
            raise OriginMcpError(
                f"未知标注类型 '{kind}'",
                hint="支持 type: text（文字标签）、line（线段）、arrow（箭头）、hline（水平参考线）、vline（竖直参考线）、remove_label（按名删除标签）",
            )

    lbl = ln = None
    gc.collect()
    out = _preview_and_summary(session, gp, params, {"graph_name": gp.name, "applied": results, "applied_count": sum(1 for r in results if r.get("ok"))})
    out["applied"] = results
    out["applied_count"] = sum(1 for r in results if r.get("ok"))
    return out
