"""Curve fitting and data smoothing operations (runs inside Origin host child process).

Never calls NLFit.param_box() (it opens a modal dialog). Sequence is always:
set_data -> (params/bounds/fix) -> fit() -> report() -> result() -> optional cleanup.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .errors import OriginMcpError
from .session import OriginSession, clean_value, col_letter


_MISSING_SENTINEL = -1.23456789e-300

SMOOTH_METHOD_ALIASES = {
    "sg": "sg", "savitzky_golay": "sg", "savitzky-golay": "sg", "savgol": "sg", "sgolay": "sg",
    "aav": "aav", "adjacent": "aav", "adjacent_averaging": "aav", "adjacent-averaging": "aav",
    "pf": "pf", "percentile": "pf", "percentile_filter": "pf",
    "fft": "fft", "fft_filter": "fft",
    "lw": "lw", "lowess": "lw",
    "le": "le", "loess": "le",
    "bm": "bm", "binomial": "bm",
}


def _clean_num(v: Any) -> Any:
    if v is None or isinstance(v, (str, bool)):
        return v
    try:
        f = float(v)
    except Exception:
        return v
    if math.isnan(f) or math.isinf(f) or abs(f) > 1e290 or f == _MISSING_SENTINEL:
        return None
    return f


def parse_nlfit_result(nr: dict[str, Any]) -> dict[str, Any]:
    """Parse flat dict returned by originpro.analysis.NLFit.result() into structured JSON."""
    if not isinstance(nr, dict):
        return {"raw": str(nr)}

    param_names = [str(k)[2:] for k in nr if isinstance(k, str) and k.startswith("n_") and not str(k).startswith("ndp_")]
    params: dict[str, Any] = {}
    for p in param_names:
        fixed = bool(nr.get(f"f_{p}") in (1, 1.0, True))
        params[p] = {
            "value": _clean_num(nr.get(p)),
            "error": _clean_num(nr.get(f"e_{p}")),
            "fixed": fixed,
            "lcl": _clean_num(nr.get(f"l_{p}")),
            "ucl": _clean_num(nr.get(f"u_{p}")),
        }

    derived: dict[str, Any] = {}
    for k in nr:
        if isinstance(k, str) and k.startswith("ndp_"):
            dp = k[4:]
            derived[dp] = {"value": _clean_num(nr.get(dp)), "error": _clean_num(nr.get(f"edp_{dp}"))}

    stats = {
        "r2": _clean_num(nr.get("cod")),
        "adj_r2": _clean_num(nr.get("adjr")),
        "rmse": _clean_num(nr.get("rmse")),
        "reduced_chi2": _clean_num(nr.get("chisqr")),
        "ssr": _clean_num(nr.get("ssr")),
        "dof": _clean_num(nr.get("dof")),
        "n_iter": _clean_num(nr.get("niter")),
        "n_points": _clean_num(nr.get("pts")),
        "fit_status": _clean_num(nr.get("fitstatus")),
        "function": nr.get("func"),
    }
    fs = stats["fit_status"]
    note = None
    if isinstance(fs, (int, float)) and fs != 100:
        note = f"拟合未完全收敛或达到最大迭代（fit_status={fs}），建议调整 initial_params 初值或 bounds 参数范围后重试"
    out = {"model": nr.get("func"), "parameters": params, "derived_parameters": derived, "stats": stats}
    if note:
        out["note"] = note
    return out


def parse_linearfit_result(rr: dict[str, Any]) -> dict[str, Any]:
    """Parse dict returned by originpro.analysis.LinearFit.result()."""
    if not isinstance(rr, dict):
        return {"raw": str(rr)}
    params_out: dict[str, Any] = {}
    pblock = rr.get("Parameters")
    if isinstance(pblock, dict):
        for name, node in pblock.items():
            if isinstance(node, dict) and "Value" in node:
                params_out[str(name)] = {
                    "value": _clean_num(node.get("Value")),
                    "error": _clean_num(node.get("Error")),
                    "t_value": _clean_num(node.get("tValue")),
                    "p_value": _clean_num(node.get("Prob")),
                    "lcl": _clean_num(node.get("LCL")),
                    "ucl": _clean_num(node.get("UCL")),
                }
    stats = {}
    rblock = rr.get("RegStats")
    if isinstance(rblock, dict):
        c1 = rblock.get("C1") or next((v for v in rblock.values() if isinstance(v, dict)), None)
        if isinstance(c1, dict):
            stats = {
                "r2": _clean_num(c1.get("RSqCOD")),
                "adj_r2": _clean_num(c1.get("AdjRSq")),
                "rmse": _clean_num(c1.get("RMSESD")),
                "ssr": _clean_num(c1.get("SSR")),
                "dof": _clean_num(c1.get("DOF")),
                "n": _clean_num(c1.get("N")),
                "correlation": _clean_num(c1.get("Rvalue", c1.get("Correlation"))),
            }
    return {"model": "Linear", "parameters": params_out, "stats": stats}


def _scan_fdf_catalog(exe_dir: str) -> dict[str, dict[str, Any]]:
    """Scan Origin FitFunc .fdf files for internal Function Name and parameter Names."""
    import re

    catalog: dict[str, dict[str, Any]] = {}
    base = Path(exe_dir) / "FitFunc"
    if not base.exists():
        return catalog
    for p in sorted(base.rglob("*.fdf")):
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        m = re.search(r"^\s*Function\s*Name\s*=\s*([^;\r\n]+)", txt, re.I | re.M)
        if not m:
            continue
        fname = m.group(1).strip()
        nm = re.search(r"^\s*Names\s*=\s*([^\r\n]+)", txt, re.I | re.M)
        params: list[str] = []
        if nm:
            raw = nm.group(1).split(";")[0]
            params = [re.sub(r"\s*;.*$", "", x).strip() for x in raw.split(",")]
            params = [x for x in params if x]
        key = fname.casefold()
        if key not in catalog:
            catalog[key] = {
                "name": fname, "file_stem": p.stem, "params": params, "category": p.parent.name,
            }
        # Also index by file stem for convenience lookup
        stem_key = p.stem.casefold()
        if stem_key not in catalog:
            catalog[stem_key] = catalog[key]
    return catalog


def _get_fdf_catalog(session: OriginSession) -> dict[str, dict[str, Any]]:
    cache = getattr(session, "_fdf_catalog_cache", None)
    if cache is not None:
        return cache
    try:
        exe_dir = session._op().path("e")
    except Exception:
        exe_dir = None
        try:
            from pathlib import Path

            from .templates import _discover_originlab_install_dirs

            cands = _discover_originlab_install_dirs(Path(r"C:\Program Files\OriginLab"))
            if cands:
                exe_dir = str(cands[-1])
        except Exception:
            exe_dir = None
        if not exe_dir:
            exe_dir = r"C:\Program Files\OriginLab\Origin2027"
    catalog = _scan_fdf_catalog(exe_dir)
    try:
        session._fdf_catalog_cache = catalog
    except Exception:
        pass
    return catalog


def resolve_fit_model_name(session: OriginSession, requested: str) -> str:
    cat = _get_fdf_catalog(session)
    key = str(requested).strip().casefold()
    if key in cat:
        return cat[key]["name"]
    # Also try replacing spaces/hyphens with nothing
    compact = key.replace(" ", "").replace("_", "").replace("-", "")
    for k, entry in cat.items():
        if k.replace(" ", "").replace("_", "").replace("-", "") == compact:
            return entry["name"]
    # Return original so NLFit can try direct internal name
    return str(requested).strip()


def list_fit_models(session: OriginSession, query: str = "", limit: int | None = 80) -> list[dict[str, Any]]:
    session.ensure_connected()
    cat = _get_fdf_catalog(session)
    q = (query or "").strip().casefold()
    seen: set[str] = set()
    out = []
    for entry in cat.values():
        k = entry["name"].casefold()
        if k in seen:
            continue
        if q and q not in entry["name"].casefold() and q not in entry.get("file_stem", "").casefold() and q not in " ".join(entry.get("params", [])).casefold():
            continue
        seen.add(k)
        out.append({"name": entry["name"], "params": entry["params"], "category": entry["category"]})
    out.sort(key=lambda d: d["name"].casefold())
    return out if limit is None else out[:limit]


def _safe_destroy_sheet(op: Any, range_str: Any, keep_names: set[str]) -> str | None:
    if not range_str:
        return None
    try:
        ref = str(range_str).rstrip("!")
        sh = op.find_sheet("w", ref)
        if sh is None:
            return None
        if sh.name in keep_names:
            return None
        sname = sh.name
        sh.destroy()
        return sname
    except Exception:
        return None


def _curve_sheet_from_range(op: Any, range_str: Any):
    if not range_str:
        return None
    try:
        return op.find_sheet("w", str(range_str).rstrip("!"))
    except Exception:
        return None


def _make_fit_graph(session: OriginSession, wks: Any, x_c0: int, y_c0: int, curve_cws: Any, title_main: str, title_fit: str, params: dict[str, Any]) -> dict[str, Any]:

    op = session._op()
    target_graph = params.get("graph_name") or params.get("target_graph")
    curve_sr = curve_cws.lt_range(True)
    data_sr = wks.lt_range(True)
    data_range = f"{data_sr}!({x_c0 + 1},{y_c0 + 1})"
    fit_range = f"{curve_sr}!(1,2)"

    if target_graph:
        gp = session.resolve_graph(str(target_graph))
        gl = session.resolve_layer(gp, params.get("layer") or 1)
    else:
        gp = op.new_graph(template="SCATTER")
        gl = gp[0]

    # For target graph without points yet, check if already has plots
    existing = len(session.indexed_plots(gl))
    if existing == 0:
        gl.add_plot(data_range, type="s")
    p_fit = gl.add_plot(fit_range, type="l")
    if p_fit is not None:
        try:
            p_fit.color = str(params.get("fit_color") or "#D62728")
        except Exception:
            pass
        p_fit.set_cmd("-wp 1.6")
    # Ensure first plot (data) is scatter symbols
    pls = session.indexed_plots(gl)
    if pls and not target_graph:
        pls[0].set_cmd("-k 2", "-z 4.5")
    # Legend: label first two relevant plots cleanly using Long Names via substitution
    try:
        leg = gl.label("legend")
        if leg is not None:
            # Curve column long name set by caller to title_fit
            nref = len(pls)
            if nref >= 2:
                leg.text = f"\\l({nref - 1}) {title_main}\r\n\\l({nref}) {title_fit}"
            else:
                leg.text = f"\\l(1) {title_fit}"
    except Exception:
        pass
    gl.rescale()
    if not target_graph:
        try:
            from .styling import apply_default_graph_style

            apply_default_graph_style(session, gp)
        except Exception:
            pass
    info = session._inspect_graph(gp, None, max_items=10)
    return {"graph_name": gp.name, "n_layers": info["n_layers"], "data_range": data_range, "fit_curve_range": fit_range}


def run_fit(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    session.ensure_connected()
    model_req = params.get("model") or params.get("function")
    if str(params.get("action") or "").casefold() in ("list_models", "models") or (isinstance(model_req, str) and model_req.casefold() in ("list", "models")):
        all_models = list_fit_models(session, query=str(params.get("query") or ""), limit=None)
        models = all_models[:80]
        return {
            "models": models,
            "count": len(models),
            "total_matched": len(all_models),
            "has_more": len(all_models) > len(models),
        }
    op = session._op()
    po = session._po()

    method_raw = str(params.get("method") or params.get("fit_type") or ("nonlinear" if model_req else "linear")).casefold()
    if method_raw in ("poly", "polynomial", "polyfit"):
        method = "polynomial"
    elif method_raw in ("linear", "linear_fit", "lr", "ols"):
        method = "linear"
    elif method_raw in ("nonlinear", "nl", "nlfit", "nls", "custom"):
        method = "nonlinear"
    else:
        raise OriginMcpError(f"未知拟合方法 method='{params.get('method')}'", hint="method 可选 'linear'（线性）、'polynomial'（多项式）、'nonlinear'（非线性，配合 model 函数名）")

    wks = session.resolve_sheet(params.get("sheet_ref") or params.get("sheet") or params.get("book"))
    y_spec = params.get("y")
    if isinstance(y_spec, list):
        if not y_spec:
            raise OriginMcpError("y 列列表为空", hint="提供至少一个 Y 列引用，如 y='B' 或 y=['B','C']")
        if len(y_spec) == 1:
            # Single-element list (e.g. y=['B']) should behave exactly like y='B'
            y_spec = y_spec[0]
        elif not params.get("_recursive"):
            results = []
            for item in y_spec:
                p = dict(params)
                p["y"] = item
                p["_recursive"] = True
                results.append(run_fit(session, p))
            return {"method": method, "multi_fit_count": len(results), "results": results}
        else:
            y_spec = y_spec[0]

    if y_spec is None or y_spec == "":
        ys_auto = [int(v) for v in session.resolve_y_list(wks, None) if not isinstance(v, str)]
        y0 = ys_auto[0] if ys_auto else 0
    else:
        y0 = int(session.resolve_col(wks, y_spec))

    xref = params.get("x")
    if xref not in (None, ""):
        x0 = int(session.resolve_col(wks, xref))
    else:
        xcands = [i for i in range(int(wks.cols)) if session.designation_of(wks, i) == "X" and i != y0]
        x0 = xcands[0] if xcands else (0 if y0 != 0 else (1 if int(wks.cols) > 1 else 0))

    err_c0 = None
    if params.get("yerr") not in (None, ""):
        err_c0 = int(session.resolve_col(wks, params["yerr"]))

    want_plot = bool(params.get("plot", True))
    keep_curve = bool(params.get("keep_curve", True) or want_plot)
    make_report = bool(params.get("make_report", False))
    source_sheet_name = wks.name
    preview_n = max(0, min(int(params.get("curve_preview_points", 0) or 0), 500))

    result_extra: dict[str, Any] = {
        "method": method,
        "data_sheet_ref": wks.lt_range(False),
        "x_col": col_letter(x0),
        "y_col": col_letter(y0),
    }

    if method == "linear":
        from originpro.analysis import LinearFit

        lr = LinearFit()
        if err_c0 is not None:
            try:
                lr.set_data(wks, x0, y0, err=err_c0)
            except Exception:
                lr.set_data(wks, x0, y0)
        else:
            lr.set_data(wks, x0, y0)
        if params.get("fix_slope") is not None:
            lr.fix_slope(float(params["fix_slope"]))
        if params.get("fix_intercept") is not None:
            lr.fix_intercept(float(params["fix_intercept"]))
        rep_range, cur_range = lr.report()
        rr = lr.result()
        parsed = parse_linearfit_result(rr)
        result_extra.update(parsed)

        cs = _curve_sheet_from_range(op, cur_range)
        curve_cws = cs
        if cs is not None:
            try:
                session.set_col_designation(cs, 0, "X")
                session.set_col_designation(cs, 1, "Y")
            except Exception:
                pass
            curve_cws = cs
            result_extra["curve_points_count"] = len(cs.to_list(0))
            result_extra["equation"] = _linear_equation(parsed.get("parameters", {}))
            if preview_n > 0 or not keep_curve:
                nprev = min(preview_n or 50, len(cs.to_list(0)))
                cx = cs.to_list(0)[:nprev]
                cy = cs.to_list(1)[:nprev]
                result_extra["curve_preview"] = {"x": [clean_value(v) for v in cx], "y": [clean_value(v) for v in cy]}

        if not make_report:
            _safe_destroy_sheet(op, rep_range, {source_sheet_name})
        if curve_cws is None:
            if not make_report:
                pass
            result_extra["curve_warning"] = "未找到拟合曲线工作表"

    elif method == "polynomial":
        order = int(params.get("order") or params.get("polyorder") or 2)
        if order < 1 or order > 10:
            raise OriginMcpError("多项式阶数 order 必须在 1 到 10 之间")
        nrows_data = len(wks.to_list(x0))
        # Dedicated curve output book keeps curve data live for interactive graph curves
        cbook = op.new_book("w", lname=f"PolyFit_d{order}")
        cws = session.resolve_sheet(f"[{cbook.name}]1")
        init_rows = max(int(nrows_data), 100)
        cws.from_list(0, [0.0] * init_rows, lname="X")
        cws.from_list(1, [0.0] * init_rows, lname="Fit")
        oy_str = f"{cws.lt_range(False)}!(1,2)"

        fix_int = params.get("fix_intercept")
        extra = f"fixint:=1 intercept:={float(fix_int)}" if fix_int is not None else ""
        # Pre-declare LabTalk output variables with normal letter-start names (leading '_' is reserved in LabTalk)
        po.LT_execute("vector omcpc; vector omcpce; double omcpn; double omcpadj; double omcpr2;")
        script = (
            f"fitpoly iy:={wks.lt_range(False)}!({x0 + 1},{y0 + 1}) polyorder:={order} "
            f"coef:=omcpc err:=omcpce N:=omcpn AdjRSq:=omcpadj RSqCOD:=omcpr2 oy:={oy_str} {extra}"
        )
        ok = po.LT_execute(script)
        if not ok:
            # Clean empty curve book before raising
            try:
                cbook.destroy()
            except Exception:
                pass
            raise OriginMcpError("多项式拟合失败（fitpoly 未成功执行）", hint="确认 X/Y 列均为数值且无全空；可调整 polyorder 或检查数据长度")

        coef = [_clean_num(po.LT_evaluate(f"omcpc[{i}]")) for i in range(1, order + 2)]
        coef_err = []
        try:
            for i in range(1, order + 2):
                coef_err.append(_clean_num(po.LT_evaluate(f"omcpce[{i}]")))
        except Exception:
            coef_err = []

        xs_all = cws.to_list(0)
        ys_all = cws.to_list(1)
        # Trim trailing placeholder rows outside data x-span
        try:
            data_x = [float(v) for v in wks.to_list(x0) if v is not None and v == v]
        except (TypeError, ValueError) as exc:
            raise OriginMcpError(
                "X 列包含非数值数据，无法进行多项式拟合",
                hint="确认 X 列为数值列（可用 origin_inspect(target='worksheet') 查看列信息）",
            ) from exc
        if not data_x:
            raise OriginMcpError(
                "X 列没有有效数值，无法进行多项式拟合",
                hint="检查 X 列是否为空或全为缺失值",
            )
        xmin_d, xmax_d = min(data_x), max(data_x)
        xs: list[float] = []
        ys: list[float] = []
        tol = max(1e-6, (xmax_d - xmin_d) * 1e-4)
        prev_x = None
        for xv, yv in zip(xs_all, ys_all):
            if xv is None or yv is None:
                break
            try:
                xf, yf = float(xv), float(yv)
            except Exception:
                break
            if not (math.isfinite(xf) and math.isfinite(yf)):
                break
            if prev_x is not None and xf < prev_x - 1e-9:
                break
            if xf < xmin_d - tol or xf > xmax_d + tol:
                break
            xs.append(xf)
            ys.append(yf)
            prev_x = xf

        if not xs:
            raise OriginMcpError(
                "多项式拟合未生成有效曲线数据",
                hint="检查 X/Y 数据范围与 polyorder 是否匹配，或数据中是否含有大量缺失值",
            )

        # Truncate curve sheet rows to exact curve point count so users see clean data
        try:
            cws.lt_exec(f"wks.nrows = {len(xs)};")
        except Exception:
            pass

        session.set_col_designation(cws, 0, "X")
        session.set_col_designation(cws, 1, "Y")
        cws.set_label(0, f"{col_letter(x0)} Fit X", "L")
        cws.set_label(1, f"{col_letter(y0)} PolyFit(d={order})", "L")

        coef_table = []
        for power, cval in enumerate(coef):
            entry: dict[str, Any] = {"power": power, "coefficient": _clean_num(cval)}
            if coef_err and power < len(coef_err):
                entry["error"] = coef_err[power]
            coef_table.append(entry)

        result_extra.update({
            "model": f"Polynomial (order={order})",
            "order": order,
            "coefficients": [_clean_num(c) for c in coef],
            "coefficients_note": "升幂排列: y = c0 + c1*x + c2*x^2 + ...",
            "coefficient_table": coef_table,
            "stats": {
                "r2": _clean_num(po.LT_evaluate("omcpr2")),
                "adj_r2": _clean_num(po.LT_evaluate("omcpadj")),
                "n": _clean_num(po.LT_evaluate("omcpn")),
            },
            "curve_sheet_ref": cws.lt_range(True),
            "curve_points_count": len(xs),
        })
        if preview_n > 0 or not keep_curve:
            nprev = min(preview_n or 50, len(xs))
            result_extra["curve_preview"] = {"x": xs[:nprev], "y": ys[:nprev]}
        curve_cws = cws
        cs = cws

    else:  # nonlinear
        from originpro.analysis import NLFit

        func_req = params.get("model") or params.get("function") or params.get("func")
        if not func_req:
            raise OriginMcpError("非线性拟合需要 model 参数指定拟合函数（如 'Gauss'、'ExpDec1'、'Voigt'；传 model='list' 可检索全部内置函数）")
        func_name = resolve_fit_model_name(session, str(func_req))
        try:
            nl = NLFit(func_name)
        except Exception as exc:
            if "Invalid fitting function" in str(exc) and func_name != func_req:
                nl = NLFit(str(func_req))
                func_name = str(func_req)
            else:
                close = [m["name"] for m in list_fit_models(session, query=str(func_req)[:3])][:6]
                raise OriginMcpError(
                    f"找不到内置拟合函数 '{func_req}'（解析为 '{func_name}'）：{exc}",
                    hint=f"可用 origin_fit(model='list', query='...') 检索全部内置函数。相近函数: {close or '无'}",
                ) from exc

        if err_c0 is not None:
            nl.set_data(wks, x0, y0, yerr=err_c0)
        else:
            nl.set_data(wks, x0, y0)

        init_p = params.get("initial_params") or params.get("params") or {}
        if isinstance(init_p, dict):
            for pk, pv in init_p.items():
                nl.set_param(str(pk), float(pv))
        fix_p = params.get("fix") or params.get("fix_params") or {}
        if isinstance(fix_p, dict):
            for pk, pv in fix_p.items():
                nl.set_param(str(pk), float(pv))
                nl.fix_param(str(pk), True)
        elif isinstance(fix_p, list):
            for pk in fix_p:
                nl.fix_param(str(pk), True)
        bounds = params.get("bounds") or {}
        if isinstance(bounds, dict):
            for pk, lim in bounds.items():
                if not isinstance(lim, (list, tuple)) or len(lim) != 2:
                    continue
                lo, hi = lim[0], lim[1]
                if lo is not None:
                    nl.set_lbound(str(pk), ">", float(lo))
                if hi is not None:
                    nl.set_ubound(str(pk), "<", float(hi))

        nl.fit()
        rep_range, cur_range = nl.report(autoupdate=False)
        nr = nl.result()
        parsed = parse_nlfit_result(nr)
        result_extra.update(parsed)
        result_extra["resolved_function"] = func_name

        cs = _curve_sheet_from_range(op, cur_range)
        curve_cws = cs
        if cs is not None:
            try:
                session.set_col_designation(cs, 0, "X")
                session.set_col_designation(cs, 1, "Y")
            except Exception:
                pass
            try:
                cs.set_label(1, f"{func_name} Fit", "L")
            except Exception:
                pass
            result_extra["curve_points_count"] = len(cs.to_list(0))
            if preview_n > 0 or not keep_curve:
                cx = cs.to_list(0)
                cy = cs.to_list(1)
                nprev = min(preview_n or 60, len(cx))
                result_extra["curve_preview"] = {"x": [clean_value(v) for v in cx[:nprev]], "y": [clean_value(v) for v in cy[:nprev]]}

        if not make_report:
            _safe_destroy_sheet(op, rep_range, {source_sheet_name})
        if not keep_curve and cs is not None and not want_plot:
            _safe_destroy_sheet(op, cs.lt_range(False), {source_sheet_name})
            curve_cws = None

    # Optionally delete curve sheet when not keeping it and plotting disabled
    if not keep_curve and not want_plot and method in ("linear", "nonlinear") and cs is not None:
        _safe_destroy_sheet(op, cs.lt_range(False), {source_sheet_name})
        result_extra.pop("curve_sheet_ref", None)
        curve_cws = None

    if curve_cws is not None and method in ("linear", "nonlinear"):
        # Compute curve_sheet_ref AFTER report-sheet cleanup using short-name lt_range (not 1-based
        # position, which shifts whenever a sibling report sheet in the same book is deleted).
        result_extra["curve_sheet_ref"] = curve_cws.lt_range(True)

    if want_plot and curve_cws is not None:
        y_ln = ""
        try:
            y_ln = wks.get_label(y0, "L") or col_letter(y0)
        except Exception:
            y_ln = col_letter(y0)
        title_fit = result_extra.get("model") or method
        if method == "nonlinear":
            title_fit = f"{result_extra.get('resolved_function', model_req)} 拟合曲线"
        elif method == "linear":
            title_fit = "Linear Fit"
        else:
            title_fit = f"PolyFit (d={result_extra.get('order')})"
        # Set curve long name to nice display label (without unicode issues use English)
        try:
            curve_cws.set_label(1, title_fit.encode("ascii", "ignore").decode() or "Fit Curve", "L")
        except Exception:
            pass
        title_fit_clean = title_fit.encode("ascii", "ignore").decode() or "Fit Curve"
        result_extra["graph"] = _make_fit_graph(session, wks, x0, y0, curve_cws, str(y_ln), title_fit_clean, params)
        if params.get("preview", True):
            from .session_ops import render_graph_preview

            from .formatting import clamp_preview_width

            gname = result_extra["graph"]["graph_name"]
            gp_obj = op.find_graph(gname)
            if gp_obj is not None:
                png = render_graph_preview(gp_obj, width=clamp_preview_width(params.get("preview_width")))
                if png:
                    result_extra["preview_png"] = png

    return result_extra


def _linear_equation(params: dict[str, Any]) -> str | None:
    sl = params.get("Slope")
    ic = params.get("Intercept")
    if not sl or not ic:
        return None
    sv = sl.get("value")
    iv = ic.get("value")
    if sv is None or iv is None:
        return None
    sign = "+" if float(iv) >= 0 else "-"
    return f"y = {float(sv):.6g} * x {sign} {abs(float(iv)):.6g}"


def run_smooth(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    session.ensure_connected()
    op = session._op()
    po = session._po()

    raw_method = str(params.get("method") or "sg").strip().casefold()
    method = SMOOTH_METHOD_ALIASES.get(raw_method)
    if method is None:
        raise OriginMcpError(f"未知平滑方法 '{params.get('method')}'", hint="支持 sg (Savitzky-Golay 默认), aav (相邻平均), pf (百分位滤波), fft (FFT滤波), lw (Lowess), le (Loess), bm (二项式平滑)")

    wks = session.resolve_sheet(params.get("sheet_ref") or params.get("sheet") or params.get("book"))
    sr = wks.lt_range(False)
    xref = params.get("x")
    if xref not in (None, ""):
        x0 = int(session.resolve_col(wks, xref))
    else:
        xcands = [i for i in range(int(wks.cols)) if session.designation_of(wks, i) == "X"]
        x0 = xcands[0] if xcands else 0
    cx1 = x0 + 1

    ys_raw = session.resolve_y_list(wks, params.get("y"))
    ys0 = [int(v) for v in ys_raw if not isinstance(v, str)]
    if not ys0:
        raise OriginMcpError("没有可平滑的 Y 列", hint="传 y 指定要平滑的数值列（如 y='B'）")

    # Method-specific options
    extra_args: list[str] = [f"method:={method}"]
    if params.get("extra_options"):
        extra_args.append(str(params["extra_options"]).strip())
    npts = params.get("npts", params.get("points"))
    if method == "sg":
        npts_v = int(npts if npts is not None else 15)
        poly = int(params.get("polyorder") if params.get("polyorder") is not None else 2)
        extra_args += [f"npts:={max(3, npts_v)}", f"polyorder:={max(1, poly)}"]
    elif method in ("aav", "bm"):
        extra_args.append(f"npts:={int(npts if npts is not None else 11)}")
    elif method == "pf":
        extra_args += [f"npts:={int(npts if npts is not None else 11)}", f"percent:={float(params.get('percent', 50))}"]
    elif method == "fft":
        cutoff = params.get("cutoff", 0.15)
        extra_args.append(f"cutoff:={float(cutoff)}")
    elif method in ("lw", "le"):
        if npts is not None and params.get("use_npts", False):
            extra_args += [f"prop:=pts", f"npts:={int(npts)}"]
        else:
            span = params.get("span", 0.2)
            extra_args.append(f"span:={float(span)}")
    if params.get("boundary"):
        bmap = {"none": "none", "reflect": "reflect", "repeat": "repeat", "periodic": "periodic", "extrap": "extrap"}
        bv = bmap.get(str(params["boundary"]).casefold())
        if bv:
            extra_args.append(f"boundary:={bv}")

    common = " ".join(extra_args)
    in_place = bool(params.get("in_place", False))
    out_cols: list[dict[str, Any]] = []
    cols_written: list[int] = []

    for y_c0 in ys0:
        orig_lname = wks.get_label(y_c0, "L") or col_letter(y_c0)
        orig_vals = list(wks.to_list(y_c0))

        if in_place:
            cols_before = int(wks.cols)
            script = f"smooth iy:={sr}!({cx1},{y_c0 + 1}) {common}"
            ok = po.LT_execute(script)
            if not ok:
                raise OriginMcpError(
                    f"平滑命令执行失败（method={method}）",
                    hint="检查 npts/polyorder/span 等参数是否适合当前数据点数量，或改用其他 method",
                )
            cols_after = int(wks.cols)
            if cols_after > cols_before:
                # Origin appends (X_copy, Y_smoothed) pair at end
                sm_col0 = cols_after - 1
                sm_vals = list(wks.to_list(sm_col0))
                # Trim to original length if needed
                sm_vals = sm_vals[: len(orig_vals)]
                wks.from_list(y_c0, sm_vals)
                try:
                    wks.del_col(cols_before, cols_after - cols_before)
                except Exception:
                    pass
                cols_written.append(y_c0)
                out_cols.append({"col": col_letter(y_c0), "col_num": y_c0 + 1, "long_name": orig_lname, "in_place": True})
            else:
                raise OriginMcpError(f"平滑命令未产生输出（script={script}）")
        else:
            new_c0 = int(wks.cols)
            nrows = int(wks.rows)
            wks.from_list(new_c0, [0.0] * nrows, lname=f"{orig_lname}_Smoothed")
            new_c1 = new_c0 + 1
            oy_str = f"{sr}!({cx1},{new_c1})"
            script = f"smooth iy:={sr}!({cx1},{y_c0 + 1}) {common} oy:={oy_str}"
            ok = po.LT_execute(script)
            if not ok:
                try:
                    wks.del_col(new_c0, 1)
                except Exception:
                    pass
                raise OriginMcpError(
                    f"平滑命令执行失败（method={method}）",
                    hint="检查 npts/polyorder/span 等参数是否适合当前数据点数量，或改用其他 method",
                )
            new_lname = f"{orig_lname}_Smoothed"
            wks.set_label(new_c0, new_lname, "L")
            session.set_col_designation(wks, new_c0, "Y")
            sm_vals = list(wks.to_list(new_c0))
            # Compute residual std (noise estimate) when lengths align and non-zero
            rms = None
            try:
                diffs = []
                for a, b in zip(orig_vals, sm_vals):
                    if a is not None and b is not None and a == a and b == b:
                        diffs.append((float(a) - float(b)) ** 2)
                if diffs:
                    rms = round(math.sqrt(sum(diffs) / len(diffs)), 6)
            except Exception:
                rms = None
            info = {
                "col": col_letter(new_c0),
                "col_num": new_c0 + 1,
                "long_name": wks.get_label(new_c0, "L") or new_lname,
                "in_place": False,
                "rms_difference": rms,
                "preview": [clean_value(v) for v in sm_vals[:8]],
            }
            out_cols.append(info)
            cols_written.append(new_c0)

    out: dict[str, Any] = {
        "method": method,
        "sheet_ref": sr,
        "in_place": in_place,
        "smoothed_columns": out_cols,
    }

    if params.get("plot", False):
        # Plot raw vs first smoothed curve for visual confirmation
        gp = op.new_graph(template="LINE")
        gl = gp[0]
        first_y = ys0[0]
        if not in_place and cols_written:
            gl.add_plot(f"{sr}!({cx1},{first_y + 1})", type="l")
            gl.add_plot(f"{sr}!({cx1},{cols_written[0] + 1})", type="l")
            set_legend = "\\l(1) Raw\r\n\\l(2) Smoothed"
            try:
                leg = gl.label("legend")
                if leg is not None:
                    leg.text = set_legend
            except Exception:
                pass
        else:
            gl.add_plot(f"{sr}!({cx1},{first_y + 1})", type="l")
        gl.rescale()
        try:
            from .styling import apply_default_graph_style

            apply_default_graph_style(session, gp)
        except Exception:
            pass
        out["graph_name"] = gp.name
        if params.get("preview", True):
            from .session_ops import render_graph_preview

            png = render_graph_preview(gp, width=int(params.get("preview_width", 1000) or 1000))
            if png:
                out["preview_png"] = png

    return out
