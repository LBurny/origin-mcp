"""Capability probe for Origin 2027 via originpro/OriginExt.

Launches its own multi-instance Origin.Application, never touches pre-existing
Origin processes, never opens modal dialogs, and writes results to build/.
"""

from __future__ import annotations

import json
import math
import struct
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
PNG_DIR = BUILD / "probe_pngs"
BUILD.mkdir(exist_ok=True)
PNG_DIR.mkdir(exist_ok=True)
RESULTS_PATH = BUILD / "probe_results.json"

R: dict = {}
EXISTING_ORIGIN_PIDS: set[int] = set()


def save() -> None:
    RESULTS_PATH.write_text(json.dumps(R, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def current_origin_pids() -> set[int]:
    out = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", "(Get-Process Origin64 -ErrorAction SilentlyContinue).Id"],
        capture_output=True, text=True, timeout=20,
    ).stdout.split()
    return {int(x) for x in out if x.strip().isdigit()}


def safe_jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): safe_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [safe_jsonable(v) for v in obj[:60]]
    if isinstance(obj, (int, float, bool)) or obj is None:
        if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
            return str(obj)
        return obj
    return str(obj)[:300]


def run_case(section: str, name: str, fn):
    try:
        t0 = time.time()
        val = fn()
        R.setdefault(section, {})[name] = {"ok": True, "sec": round(time.time() - t0, 3), "data": safe_jsonable(val)}
    except Exception as exc:  # noqa: BLE001
        R.setdefault(section, {})[name] = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "trace": traceback.format_exc()[-700:],
        }
    save()
    st = R[section][name]
    print(f"[{section}/{name}] {'OK' if st['ok'] else 'FAIL'} " + ("" if st["ok"] else st["error"][:160]), flush=True)


def main() -> int:
    global EXISTING_ORIGIN_PIDS
    EXISTING_ORIGIN_PIDS = current_origin_pids()
    R["pre_existing_origin_pids"] = sorted(EXISTING_ORIGIN_PIDS)
    print("Pre-existing Origin PIDs:", EXISTING_ORIGIN_PIDS, flush=True)

    import OriginExt  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    app = OriginExt.Application()
    po = app
    # Wait until Origin COM/LabTalk is ready
    t_end = time.time() + 90
    while time.time() < t_end:
        try:
            po.LT_execute("sec -poc")
            v = po.LT_evaluate("@V")
            if v and v > 8:
                break
        except Exception:
            pass
        time.sleep(0.5)
    sys.modules["originpro.config"] if "originpro.config" in sys.modules else None
    import originpro.config as opcfg  # noqa: PLC0415

    opcfg.po._app = app  # bind originpro namespace to OUR dedicated multi-instance

    import originpro as op  # noqa: PLC0415

    try:
        op.set_show(False)  # hidden during bulk probes for speed; visible tested later

        run_case("session", "basics", lambda: {
            "version": op.lt_float("@V"),
            "exe_dir": op.path("e"),
            "user_files": op.path("u"),
            "visible_initial": op.get_show(),
            "has_IsModified": hasattr(app, "IsModified"),
            "is_modified": bool(getattr(app, "IsModified", None)),
            "po_lt_range_note": "ok",
        })

        # Worksheet & designations & missing values & formula
        wks = op.new_sheet("w", lname="ProbeData")

        def probe_cols():
            cols_vals = [
                ("X", list(range(1, 31)), "X"),
                ("Y", [math.sin(i / 3) for i in range(30)], "Y"),
                ("E", [0.1 + (i % 3) * 0.02 for i in range(30)], "E"),
                ("M", [0.05 for _ in range(30)], "M"),
                ("Z", [math.cos(i / 4) for i in range(30)], "Z"),
                ("L", [f"pt{i}" for i in range(30)], "L"),
            ]
            info = {}
            for idx, (tag, vals, ax) in enumerate(cols_vals):
                wks.from_list(idx, vals, lname=tag, units="u" if ax != "L" else "", axis=ax)
                cobj = wks.obj[idx]
                props = {}
                for p in ("type", "LongName", "Units"):
                    try:
                        props[p] = cobj.GetNumProp(p) if p == "type" else str(cobj.GetStrProp(p))
                    except Exception as e:  # noqa: BLE001
                        props[p] = str(e)
                info[tag] = props
            # Group letter candidates via SetColDesignations
            wks.obj.Cols = 9
            wks.cols_axis("xye", 0, 2, True)  # check SetColDesignations letters
            for letter in ("G", "g", "N", "O", "C"):
                try:
                    wks.obj.SetColDesignations(letter, False, 8, 8)
                    info[f"desig_{letter}"] = wks.obj[8].GetNumProp("type")
                except Exception as e:  # noqa: BLE001
                    info[f"desig_{letter}"] = str(e)
            # Restore known designations cleanly
            wks.cols_axis("xyeymxz", 0, 7, False)
            info["after_cols_axis"] = [wks.obj[i].GetNumProp("type") for i in range(min(wks.cols, 8))]
            return {
                "col_info": info,
                "cols": wks.cols,
                "rows": wks.rows,
                "lt_range_False": wks.lt_range(False),
                "col_methods": [m for m in dir(wks.obj[0]) if any(k in m for k in ("Type", "Desig", "Long", "Unit", "Comm", "Data"))][:40],
                "labels_L": wks.get_labels("L"),
            }

        run_case("worksheet", "columns_and_designations", probe_cols)

        def probe_missing():
            w = op.new_sheet("w", lname="MissingProbe")
            w.from_list(0, [1, 2, 3])
            w.from_list(1, [10.0, None, 30.0])
            w.from_list(2, [10.0, float("nan"), 30.0])
            w.from_list(3, [1.0, 2.0, 3.0])
            w.set_formula("D", "A*2+1")
            # ensure recalc via worksheet method
            recalc_ret = None
            try:
                w.activate()
                recalc_ret = w.method_int("recalculate")
            except Exception as e:  # noqa: BLE001
                recalc_ret = str(e)
            l_none = w.to_list(1)
            l_nan = w.to_list(2)
            l_f = w.to_list(3)

            def norm(vals):
                out = []
                for v in vals:
                    if v is None:
                        out.append("None")
                    elif isinstance(v, float) and math.isnan(v):
                        out.append("NaN")
                    elif isinstance(v, float) and abs(v) > 1e290:
                        out.append(f"HUGE({v:.3e})")
                    else:
                        out.append(round(float(v), 4) if isinstance(v, (int, float)) else str(v))
                return out

            # String column via from_list
            w.from_list(4, ["alpha", "beta", "gamma"], lname="Names")
            str_vals = w.to_list(4)
            return {
                "none_col": norm(l_none),
                "nan_col": norm(l_nan),
                "formula_col_D": norm(l_f),
                "recalc_ret": str(recalc_ret),
                "string_col": str_vals,
                "missing_value_double": float(w.obj[1].GetMissingValue()) if hasattr(w.obj[1], "GetMissingValue") else "n/a",
            }

        run_case("worksheet", "missing_and_formula_and_text", probe_missing)

        def probe_ws_more():
            wb = wks.get_book()
            s2 = wb.add_sheet("ExtraSheet")
            s2.from_list(0, [5, 6])
            s2.from_list(1, [7, 8])
            ref = f"{wb.name}!{s2.name}"
            w_find = op.find_sheet("w", ref)
            w_find2 = op.find_sheet("w", s2.lt_range(False))
            out = {
                "wb_short_name": wb.name,
                "wb_lname": wb.lname,
                "wb_layers_count": sum(1 for _ in wb) if hasattr(wb, "__iter__") else "no_iter",
                "s2_name": s2.name,
                "s2_ltrange": s2.lt_range(False),
                "find_by_name": w_find is not None,
                "find_by_ltrange": w_find2 is not None,
            }
            wb2 = op.new_book("w", lname="TempToDestroy")
            out["destroy_book_return"] = str(wb2.destroy()) if hasattr(wb2, "destroy") else "no_destroy"
            out["find_destroyed_book"] = op.find_sheet("w", wb2.name) is not None if op.find_sheet("w", wb2.name) is not None else False
            # clear + del_col behavior
            tmpw = op.new_sheet("w")
            tmpw.from_list(0, [1, 2, 3])
            tmpw.from_list(1, [4, 5, 6])
            tmpw.clear()
            out["clear_rows_cols"] = [tmpw.cols, tmpw.rows]
            tmpw.from_list(0, [1, 2])
            tmpw.from_list(1, [3, 4])
            tmpw.del_col(1)
            out["after_del_col_cols"] = tmpw.cols
            s2.get_book()  # keep
            return out

        run_case("worksheet", "book_sheets_and_lifecycle", probe_ws_more)

        def probe_matrix():
            ms = op.new_sheet("m", lname="MatProbe")
            arr = np.fromfunction(lambda r, c: np.sin(r * 0.3) * np.cos(c * 0.2), (15, 20), dtype=np.float64)
            arr[0, 0] = np.nan
            ms.from_np(arr)
            xymap_before = list(ms.xymap)
            ms.xymap = (-3.0, 3.0, -2.0, 2.0)
            xymap_after = list(ms.xymap)
            back = ms.to_np2d()
            mo = ms.obj[0]
            return {
                "shape": list(ms.shape) if hasattr(ms, "shape") else None,
                "ms_ltrange": ms.lt_range(False),
                "xymap_before": xymap_before,
                "xymap_after": xymap_after,
                "np2d_shape": list(back.shape),
                "nan00_readback": float(back[0, 0]),
                "val_at_5_6": float(back[5, 6]) if back.shape[0] > 5 and back.shape[1] > 6 else None,
                "expected_sin1_5_cos1_2": math.sin(5 * 0.3) * math.cos(6 * 0.2),
                "missing_val": float(ms.get_missing_value()) if hasattr(ms, "get_missing_value") else None,
                "mo_methods": [m for m in dir(mo) if any(k in m for k in ("XY", "Get", "Set", "Data"))][:30],
                "mo_rows_cols": (mo.GetNumProp("Rows") if hasattr(mo, "GetNumProp") else None, mo.GetNumProp("Cols") if hasattr(mo, "GetNumProp") else None),
            }

        run_case("matrix", "matrix_basics", probe_matrix)

        # Reusable clean dataset for plotting recipes
        x = [i * 0.2 for i in range(40)]
        y1 = [math.sin(v) for v in x]
        y2 = [math.cos(v) + 1.5 for v in x]
        y3 = [abs(math.sin(v * 0.7)) + 0.5 for v in x]
        yerr = [0.05 + 0.02 * (i % 4) for i in range(40)]
        xerr = [0.03 for _ in range(40)]
        z = [math.sin(a) * math.cos(b) for a, b in zip([i * 0.2 for i in range(40)], [i * 0.15 for i in range(40)])]
        size = [5 + (i % 7) * 3 for i in range(40)]
        grp = ["A" if i % 2 == 0 else "B" for i in range(40)]
        lbl = [f"P{i}" for i in range(40)]
        pw = op.new_sheet("w", lname="PlotSource")
        pw.from_list(0, x, lname="Time", units="s", axis="X")
        pw.from_list(1, y1, lname="Signal A", units="a.u.", axis="Y")
        pw.from_list(2, y2, lname="Signal B", units="a.u.", axis="Y")
        pw.from_list(3, y3, lname="Signal C", units="a.u.", axis="Y")
        pw.from_list(4, yerr, lname="Err", axis="E")
        pw.from_list(5, xerr, lname="XErr", axis="M")
        pw.from_list(6, z, lname="Zval", axis="Z")
        pw.from_list(7, size, lname="Size")
        pw.from_list(8, grp, lname="Group", axis="L")
        pw.from_list(9, lbl, lname="Label", axis="L")

        # Create polar-friendly X=theta(deg), Y=r and two-group categorical data
        pw2 = op.new_sheet("w", lname="PolarAndTernary")
        theta = [i * 10 for i in range(36)]
        rad = [3 + math.sin(math.radians(t)) * 2 for t in theta]
        pw2.from_list(0, theta, lname="ThetaDeg", axis="X")
        pw2.from_list(1, rad, lname="Radius", axis="Y")
        # Ternary composition (rows sum to 100)
        comp = []
        for i in range(20):
            a = 20 + i * 2
            b = 30 + (i % 5) * 3
            c = 100 - a - b
            comp.append((a, b, c))
        pw2.from_list(3, [c[0] for c in comp], lname="CompA", axis="X")
        pw2.from_list(4, [c[1] for c in comp], lname="CompB", axis="Y")
        pw2.from_list(5, [c[2] for c in comp], lname="CompC", axis="Z")
        # XY (theta, r) raw pair and xyz separate
        pw2.from_list(6, rad, lname="R_col")
        # Raw multi-group table for box/indexed: groups in col G? Use separate columns of different lengths
        pw3 = op.new_sheet("w", lname="RawGroups")
        pw3.from_list(0, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], lname="G1", axis="Y")
        pw3.from_list(1, [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13], lname="G2", axis="Y")
        pw3.from_list(2, [3, 5, 2, 6, 4, 7, 3, 8, 5, 9, 6, 10], lname="G3", axis="Y")

        pm = op.new_sheet("m", lname="SurfaceMat")
        marr = np.fromfunction(lambda r, c: np.sin(r * 0.35) * np.cos(c * 0.25), (24, 24), dtype=np.float64)
        pm.from_np(marr)
        pm.xymap = (-3.0, 3.0, -3.0, 3.0)
        pm_range = pm.lt_range(False)

        pr = pw.lt_range(False)  # e.g. [Book3]1
        pr2 = pw2.lt_range(False)
        pr3 = pw3.lt_range(False)
        pz = f"{pr}!col(7)"  # group col is index 8 -> col(9); label is col(10), size col(8)

        # Track baseline workbooks/graphs to find newly created graphs
        def all_graph_names() -> set[str]:
            names = set()
            for p in po.GetGraphPages():
                names.add(p.GetName())
            return names

        def count_layers(gp) -> int:
            return sum(1 for _ in gp)

        def check_graph_png(gp, save_sample: str | None) -> dict:
            nl = count_layers(gp)
            counts = []
            for i in range(nl):
                try:
                    counts.append(len(gp[i].plot_list()))
                except Exception:  # noqa: BLE001
                    counts.append(-1)
            fname = (save_sample or f"tmp_{gp.name}_{time.time_ns()}") + ".png"
            fpath = PNG_DIR / fname if save_sample else BUILD / fname
            ret = gp.save_fig(str(fpath), type="png", width=700)
            exists = fpath.exists() and fpath.stat().st_size > 1500
            wh = None
            if fpath.exists():
                b = fpath.read_bytes()
                if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) > 24:
                    wh = list(struct.unpack(">II", b[16:24]))
            ok = exists and nl >= 1 and sum(max(0, c) for c in counts) >= 1
            out = {"ok": ok, "layers": nl, "plot_counts": counts, "save_fig_ret": str(ret), "png_bytes": fpath.stat().st_size if fpath.exists() else 0, "wh": wh}
            if not save_sample and fpath.exists():
                fpath.unlink(missing_ok=True)
            return out

        # Candidate recipe testers: each returns GPage or raises
        def try_add_plot(tpl, coly, colx=0, colz=-1, yerr=-1, xerr=-1, type_="?", sheet=None, multiple_y=None):
            s = sheet or pw
            gp = op.new_graph(template=tpl, hidden=True)
            if gp is None:
                raise RuntimeError(f"new_graph template {tpl} returned None")
            gl = gp[0]
            ys = multiple_y if multiple_y is not None else [coly]
            for cy in ys:
                p = gl.add_plot(s, coly=cy, colx=colx, colz=colz, type=type_, colyerr=yerr, colxerr=xerr)
                if p is None and not multiple_y:
                    gp.destroy()
                    raise RuntimeError("add_plot returned None")
            try:
                gl.rescale()
            except Exception:
                pass
            return gp

        def try_plotxy(tpl, cols: list[int], plot_code=230, sheet=None):
            s = sheet or pw
            sr = s.lt_range(False)
            # Build single range with non-contiguous or contiguous columns
            iy = f"{sr}!({','.join(str(c + 1) for c in cols)})"
            before = all_graph_names()
            cmd = f'plotxy iy:={iy} plot:={plot_code} ogl:=[<new template:={tpl}>] hide:=0 rescale:=1 legend:=1'
            ok = po.LT_execute(cmd)
            after = all_graph_names()
            new_names = sorted(after - before)
            if new_names:
                gp = op.find_graph(new_names[0])
            else:
                gp = op.find_graph("")
            if gp is None:
                raise RuntimeError(f"plotxy failed ok={ok} cmd={cmd}")
            return gp

        def try_plotxyz(tpl, cols: list[int], plot_code=230, sheet=None):
            s = sheet or pw
            sr = s.lt_range(False)
            iz = f"{sr}!({','.join(str(c + 1) for c in cols)})"
            before = all_graph_names()
            cmd = f'plotxyz iz:={iz} plot:={plot_code} ogl:=[<new template:={tpl}>] rescale:=1 hide:=0'
            ok = po.LT_execute(cmd)
            new_names = sorted(all_graph_names() - before)
            gp = op.find_graph(new_names[0]) if new_names else op.find_graph("")
            if gp is None:
                raise RuntimeError(f"plotxyz failed ok={ok}")
            return gp

        def try_plotm(tpl, plot_code, sheet_m=None):
            ms_sheet = sheet_m or pm
            # Matrix range for plotm: [Book]Sheet!ObjIndex (1-based object)
            base = ms_sheet.lt_range(False).rstrip("!")
            im = f"{base}!1"
            before = all_graph_names()
            ogl_part = f" ogl:=[<new template:={tpl}>]" if tpl else ""
            cmd = f"plotm im:={im} plot:={plot_code}{ogl_part} rescale:=1 hide:=0"
            ok = po.LT_execute(cmd)
            new_names = sorted(all_graph_names() - before)
            gp = op.find_graph(new_names[0]) if new_names else op.find_graph("")
            if gp is None:
                raise RuntimeError(f"plotm failed ok={ok} cmd={cmd}")
            return gp

        # Sample plot codes enumeration via plotxy with (x, y) and (x, y, yerr)
        plot_codes = {}
        sr = pw.lt_range(False)
        for code in list(range(200, 251)) + [100, 101, 102, 103, 104, 105]:
            try:
                before = all_graph_names()
                po.LT_execute(f"plotxy iy:={sr}!(1,2) plot:={code} ogl:=[<new>] hide:=1 rescale:=1")
                new_names = sorted(all_graph_names() - before)
                if new_names:
                    gp = op.find_graph(new_names[0])
                    pls = gp[0].plot_list()
                    plot_codes[str(code)] = {"n_layers": count_layers(gp), "n_plots": len(pls), "ltrange": pls[0].lt_range() if pls else None}
                    gp.destroy()
            except Exception as e:  # noqa: BLE001
                plot_codes[str(code)] = {"err": str(e)[:100]}
        R["plotxy_codes_xy"] = plot_codes
        save()
        print("plotxy codes enumerated", flush=True)

        # Recipes with ordered candidates (name, list of lambdas returning gp)
        C = {}
        C["line"] = [lambda: try_add_plot("LINE", 1, type_="l")]
        C["scatter"] = [lambda: try_add_plot("SCATTER", 1, type_="s")]
        C["line_symbol"] = [lambda: try_add_plot("LINESYMB", 1, type_="y")]
        C["line_multi"] = [lambda: try_add_plot("LINESYMB", 1, type_="y", multiple_y=[1, 2, 3])]
        C["spline"] = [
            lambda: try_plotxy("line", [0, 1], plot_code=200) if False else None,
        ]
        # Spline / step use LabTalk set -l connection after add_plot type 200
        def make_line_conn(conn_code: int):
            def _f():
                gp = try_add_plot("LINE", 1, type_="l")
                p = gp[0].plot_list()[0]
                p.set_cmd(f"-l {conn_code}")
                return gp
            return _f
        C["spline"] = [make_line_conn(2), make_line_conn(4), lambda: try_plotxy("spline", [0, 1], 200)]
        C["step"] = [make_line_conn(6), make_line_conn(5), make_line_conn(7)]
        C["area"] = [
            lambda: try_add_plot("AREA", 1, type_="?"),
            lambda: try_add_plot("AREA", 1, type_=204),
            lambda: try_plotxy("AREA", [0, 1], 204),
        ]
        C["stacked_area"] = [
            lambda: try_add_plot("StackArea", 1, type_="?", multiple_y=[1, 2, 3]),
            lambda: try_plotxy("StackArea", [0, 1, 2, 3], 230),
            lambda: try_add_plot("AREA", 1, type_=204, multiple_y=[1, 2, 3]),
        ]
        C["drop_line"] = [
            lambda: try_add_plot("DROPLINE", 1, type_="?"),
            lambda: try_plotxy("DROPLINE", [0, 1], 230),
        ]
        C["lollipop"] = [
            lambda: try_add_plot("Lollipop", 1, type_="?"),
            lambda: try_plotxy("Lollipop", [0, 1], 230),
        ]
        C["errorbar_y"] = [
            lambda: try_add_plot("ERRBAR", 1, colx=0, yerr=4, type_="?"),
            lambda: try_plotxy("ERRBAR", [0, 1, 4], 230),
            lambda: try_plotxy("ERRBAR", [0, 1, 4], 207),
        ]
        C["errorbar_xy"] = [
            lambda: try_add_plot("ERRBAR", 1, colx=0, yerr=4, xerr=5, type_="?"),
            lambda: try_plotxy("ERRBAR", [0, 1, 4, 5], 230),
        ]
        C["column"] = [
            lambda: try_add_plot("COLUMN", 1, type_="c"),
            lambda: try_add_plot("COLUMN", 1, type_="?"),
        ]
        C["column_multi_grouped"] = [
            lambda: try_add_plot("COLUMN", 1, type_="c", multiple_y=[1, 2, 3]),
            lambda: try_plotxy("COLUMN", [0, 1, 2, 3], 203),
            lambda: try_plotxy("Grouped", [0, 1, 2, 3], 203),
        ]
        C["bar_horizontal"] = [
            lambda: try_add_plot("BAR", 1, type_="?"),
            lambda: try_plotxy("BAR", [0, 1], 230),
            lambda: try_plotxy("BAR", [0, 1], 212),
        ]
        C["stacked_column"] = [
            lambda: try_add_plot("StackColumn", 1, type_="?", multiple_y=[1, 2, 3]),
            lambda: try_plotxy("STACKBAR", [0, 1, 2, 3], 230),
            lambda: try_plotxy("StackColumn", [0, 1, 2, 3], 230),
        ]
        C["stacked_bar"] = [
            lambda: try_add_plot("STACKBAR", 1, type_="?", multiple_y=[1, 2, 3]),
            lambda: try_plotxy("STACKBAR", [0, 1, 2, 3], 230),
        ]
        C["percent_column"] = [
            lambda: try_add_plot("StackColP", 1, type_="?", multiple_y=[1, 2, 3]),
            lambda: try_plotxy("StackColP", [0, 1, 2, 3], 230),
        ]
        C["column_error"] = [
            lambda: try_add_plot("COLUMN", 1, colx=0, yerr=4, type_="c"),
            lambda: try_plotxy("ERRBAR", [0, 1, 4], 203),
            lambda: try_plotxy("COLUMN", [0, 1, 4], 203),
        ]
        C["box_raw_multi_y"] = [
            lambda: try_add_plot("BOX", 1, type_="?", multiple_y=[0, 1, 2]),
            lambda: try_add_plot("BOX", 0, type_="?", sheet=pw3),
            lambda: try_plotxy("BOX", [1, 2, 3], 230, sheet=pw3),
        ]
        C["box_y_only"] = [lambda: try_add_plot("BOX", 0, type_="?", sheet=pw3, multiple_y=[0, 1, 2])]
        C["box_indexed_group"] = [
            lambda: (lambda before: (po.LT_execute(f"plotgroup iy:={pr}!col(2) pgrp:={pr}!col(9) type:=scatter"), op.find_graph(sorted(all_graph_names() - before)[0]) if (all_graph_names() - before) else op.find_graph("")))(all_graph_names()),
        ]
        C["box_data_overlay"] = [
            lambda: try_add_plot("BOX+DATA+NORMAL", 0, type_="?", sheet=pw3, multiple_y=[0, 1, 2]),
            lambda: try_add_plot("BOX+DATA+OVERLAP", 0, type_="?", sheet=pw3, multiple_y=[0, 1, 2]),
        ]
        C["violin"] = [
            lambda: try_add_plot("Violin", 0, type_="?", sheet=pw3, multiple_y=[0, 1, 2]),
            lambda: try_plotxy("Violin", [1, 2, 3], 230, sheet=pw3),
        ]
        C["violin_box"] = [
            lambda: try_add_plot("ViolinBox", 0, type_="?", sheet=pw3, multiple_y=[0, 1, 2]),
        ]
        C["half_violin"] = [
            lambda: try_add_plot("HalfViolin", 0, type_="?", sheet=pw3, multiple_y=[0, 1, 2]),
        ]
        C["histogram"] = [
            lambda: try_add_plot("Hist", 1, colx=-1, type_="?"),
            lambda: try_plotxy("Hist", [2], 230, sheet=pw),
            lambda: try_add_plot("Hist", 1, colx=-1, type_=200),
        ]
        C["histogram_stacked"] = [
            lambda: try_add_plot("HistStacked", 1, colx=-1, type_="?", sheet=pw3, multiple_y=[0, 1, 2]),
        ]
        C["pie"] = [
            lambda: try_plotxy("PIE", [2], 230, sheet=pw),
            lambda: try_add_plot("PIE", 2, colx=-1, type_="?"),
        ]
        C["doughnut"] = [
            lambda: try_plotxy("Doughnut", [2], 230, sheet=pw),
            lambda: try_add_plot("Doughnut", 2, colx=-1, type_="?"),
        ]
        C["bubble"] = [
            lambda: try_plotxy("bubble", [0, 1, 7], 230),
            lambda: try_add_plot("bubble", 1, colx=0, colz=7, type_="?"),
            lambda: try_add_plot("bubblecmap", 1, colx=0, colz=7, type_="?"),
        ]
        C["heatmap_matrix"] = [
            lambda: try_plotm("Heat_Map", 103),
            lambda: try_plotm("HeatMap", 103),
            lambda: try_plotm("Heat_Map", 230),
            lambda: try_plotm("Heat_Map", 226),
            lambda: try_plotm("Heat_Map", 105),
            lambda: try_plotm(None, 105),
        ]
        C["contour_matrix"] = [
            lambda: try_plotm("contour", 226),
            lambda: try_plotm("CONTOUR", 226),
            lambda: try_plotm("contour", 230),
            lambda: try_plotm("CONTOUR", 103),
        ]
        C["contour_line_matrix"] = [
            lambda: try_plotm("CONTLINE", 226),
            lambda: try_plotm("CONTLINE", 230),
            lambda: try_plotm("CONTLINE", 103),
        ]
        C["surface_3d_matrix"] = [
            lambda: try_plotm("3D", 103),
            lambda: try_plotm("glCMAP", 103),
            lambda: try_plotm("CMAP", 103),
            lambda: try_plotm("gl3D", 103),
            lambda: try_plotm("3D", 105),
        ]
        C["wireframe_3d_matrix"] = [
            lambda: try_plotm("WIREFRM", 103),
            lambda: try_plotm("GlWireFrm", 103),
            lambda: try_plotm("MESH", 103),
        ]
        C["scatter_3d_xyz"] = [
            lambda: try_add_plot("gl3DScatterMat", 1, colx=0, colz=6, type_="?"),
            lambda: try_plotxyz("gl3DScatterMat", [0, 1, 6], 230),
            lambda: try_plotxyz("3DScatterMat", [0, 1, 6], 230),
            lambda: try_add_plot("3DScatterMat", 1, colx=0, colz=6, type_="?"),
        ]
        C["surface_3d_xyz"] = [
            lambda: try_plotxyz("glCMAP", [0, 1, 6], 230),
            lambda: try_plotxyz("3D", [0, 1, 6], 230),
            lambda: try_add_plot("glCMAP", 1, colx=0, colz=6, type_="?"),
            lambda: try_add_plot("glCMAP", 1, colx=0, colz=6, type_=103),
        ]
        C["scatter_3d_error"] = [
            lambda: try_add_plot("3DError", 1, colx=0, colz=6, type_="?"),
        ]
        C["waterfall_3d_matrix"] = [
            lambda: try_plotm("WATER3D", 103),
            lambda: try_plotm("glWater3D", 103),
            lambda: try_plotm("WALLS", 103),
        ]
        C["offset_stack_2d"] = [
            lambda: try_add_plot("OffsetY", 1, type_="?", sheet=pw3, multiple_y=[0, 1, 2]),
            lambda: try_add_plot("OffsetY", 0, type_="?", multiple_y=[1, 2, 3]),
            lambda: try_add_plot("OffsetStackY", 0, type_="?", sheet=pw3, multiple_y=[0, 1, 2]),
            lambda: try_plotxy("WATERFAL", [0, 1, 2, 3], 230),
        ]
        C["polar_line"] = [
            lambda: try_add_plot("POLAR", 1, colx=0, type_="?"),
            lambda: try_add_plot("PolarRThetaLine", 1, colx=0, type_="?", sheet=pw2),
            lambda: try_add_plot("PolarRThetaLine", 6, colx=0, type_="?", sheet=pw2),
            lambda: try_plotxy("POLAR", [1, 2], 230, sheet=pw2),
        ]
        C["polar_scatter"] = [
            lambda: try_add_plot("PolarRThetaScatter", 1, colx=0, type_="?", sheet=pw2),
            lambda: try_add_plot("POLAR", 1, colx=0, type_="s", sheet=pw2),
            lambda: try_add_plot("PolarRThetaScatter", 6, colx=0, type_="?", sheet=pw2),
        ]
        C["polar_bar"] = [
            lambda: try_add_plot("PolarRThetaBar", 1, colx=0, type_="?", sheet=pw2),
        ]
        C["radar"] = [
            lambda: try_add_plot("Radar", 1, colx=-1, type_="?", sheet=pw, multiple_y=[1, 2, 3]),
            lambda: try_plotxy("Radar", [2, 3, 4], 230),
            lambda: try_add_plot("Radar", 0, colx=-1, type_="?", sheet=pw3, multiple_y=[0, 1, 2]),
        ]
        C["wind_rose"] = [
            lambda: (lambda before: (po.LT_execute(f'plot_windrose iy:=[{pw2.name}]1!({1},{2}) xintervals:=8'), op.find_graph(sorted(all_graph_names() - before)[0]) if (all_graph_names() - before) else None))(all_graph_names()),
            lambda: try_add_plot("WindRoseRaw", 6, colx=0, type_="?", sheet=pw2),
        ]
        C["ternary_scatter"] = [
            lambda: try_plotxyz("TERNARY", [4, 5, 6], 230, sheet=pw2),
            lambda: try_plotxyz("TERNARY", [4, 5, 6], 201, sheet=pw2),
            lambda: try_add_plot("TERNARY", 4, colx=3, colz=5, type_="?", sheet=pw2),
        ]
        C["ternary_line"] = [
            lambda: try_plotxyz("TERNARYLine", [4, 5, 6], 230, sheet=pw2),
            lambda: try_add_plot("TERNARYLine", 4, colx=3, colz=5, type_="?", sheet=pw2),
        ]
        C["ternary_contour"] = [
            lambda: try_plotxyz("TernaryContour", [4, 5, 6], 226, sheet=pw2),
            lambda: try_add_plot("TernaryContour", 4, colx=3, colz=5, type_="?", sheet=pw2),
            lambda: try_plotxyz("TriContour", [4, 5, 6], 226, sheet=pw2),
        ]
        C["tricontour_xyz"] = [
            lambda: try_plotxyz("TRICONTOUR", [0, 1, 6], 226),
            lambda: try_add_plot("TRICONTOUR", 1, colx=0, colz=6, type_="?"),
            lambda: try_plotxyz("TriContour", [0, 1, 6], 230),
        ]
        C["vector_quiver"] = [
            lambda: (lambda before: (po.LT_execute(f'plot_xyzquiver iz:={pr}!(1,2,7)'), op.find_graph(sorted(all_graph_names() - before)[0]) if (all_graph_names() - before) else None))(all_graph_names()),
        ]
        C["kde_2d_contour"] = [
            lambda: (lambda before: (po.LT_execute(f'plot_kde2 iy:={pr}!(1,2) plot:=contour'), op.find_graph(sorted(all_graph_names() - before)[0]) if (all_graph_names() - before) else None))(all_graph_names()),
            lambda: (lambda before: (po.LT_execute(f'plot_kde2 iy:={pr}!(1,2) plot:=image'), op.find_graph(sorted(all_graph_names() - before)[0]) if (all_graph_names() - before) else None))(all_graph_names()),
        ]
        C["heatmap_xy_density"] = [
            lambda: (lambda before: (po.LT_execute(f'plot_heatmapxy iy:={pr}!(1,2) shape:=hex'), op.find_graph(sorted(all_graph_names() - before)[0]) if (all_graph_names() - before) else None))(all_graph_names()),
        ]
        C["qq_plot"] = [
            lambda: try_add_plot("QQ", 1, colx=-1, type_="?"),
            lambda: try_plotxy("QQ", [2], 230),
        ]
        C["multi_panel_stack"] = [
            lambda: (lambda before: (po.LT_execute(f'plotstack iy:={pr}!(1,2:4) plottype:=line legend:=combine'), op.find_graph(sorted(all_graph_names() - before)[0]) if (all_graph_names() - before) else None))(all_graph_names()),
        ]
        C["bar_error_group_by"] = [
            lambda: (lambda before: (po.LT_execute(f'plot_bygroup iy:={pr}!({2}) hgroup:={pr}!col(9) type:=scatter'), op.find_graph(sorted(all_graph_names() - before)[0]) if (all_graph_names() - before) else None))(all_graph_names()),
        ]

        # Try generic `template` passthrough with explicit plot_type auto code
        # For box via plotxy range `(x, y1:y3)` grouped vs raw semantics:
        C["box_raw_plotxy_range"] = [
            lambda: try_plotxy("BOX", [1, 2, 3], 230, sheet=pw3),
        ]

        recipe_results = {}
        save_sample_keys = {
            "scatter", "line", "line_symbol", "errorbar_y", "errorbar_xy", "column_multi_grouped", "stacked_column",
            "box_raw_multi_y", "box_data_overlay", "box_indexed_group", "violin", "violin_box", "histogram", "pie",
            "doughnut", "bubble", "lollipop", "area", "stacked_area", "heatmap_matrix", "contour_matrix", "contour_line_matrix",
            "surface_3d_matrix", "wireframe_3d_matrix", "scatter_3d_xyz", "waterfall_3d_matrix", "offset_stack_2d",
            "polar_line", "polar_scatter", "radar", "wind_rose", "ternary_scatter", "ternary_line", "ternary_contour",
            "tricontour_xyz", "kde_2d_contour", "heatmap_xy_density", "qq_plot", "multi_panel_stack",
        }
        for key, candidates in C.items():
            attempts = []
            chosen = None
            for ci, cand in enumerate(candidates):
                gp = None
                try:
                    gp = cand()
                    if gp is None:
                        attempts.append({"ci": ci, "ok": False, "error": "candidate returned None"})
                        continue
                    info = check_graph_png(gp, key if (key in save_sample_keys) else None)
                    if not info["ok"]:
                        attempts.append({"ci": ci, "ok": False, "info": info})
                        try:
                            gp.destroy()
                        except Exception:
                            pass
                        continue
                    attempts.append({"ci": ci, "ok": True, "info": info})
                    chosen = {"ci": ci, "info": info}
                    gp.destroy()
                    break
                except Exception as exc:  # noqa: BLE001
                    attempts.append({"ci": ci, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:250]})
                    if gp is not None:
                        try:
                            gp.destroy()
                        except Exception:
                            pass
            recipe_results[key] = {"verified": chosen is not None, "chosen": chosen, "attempts": attempts}
            R["recipes"] = recipe_results
            save()
            print(f"RECIPE {key}: {'VERIFIED ci=' + str(chosen['ci']) if chosen else 'NOT VERIFIED'}", flush=True)

        # Styling probes on a simple scatter graph
        def probe_styling():
            gp = op.new_graph(template="SCATTER", hidden=False)
            gp.name = "ProbeStyleGraph" if False else gp.name
            gp.set_str("longname", "Styled Long Name") if hasattr(gp, "set_str") else None
            gl = gp[0]
            p = gl.add_plot(pw, 1, 0, type="s")
            gl.rescale()
            out = {}
            # Axis basic via originpro Axis
            ax = gl.axis("x")
            ax.title = "Time (s)"
            ax.scale = "log10"
            out["ax_scale_after_log10"] = ax.scale
            out["x_type_prop"] = gl.get_int("x.type")
            ax.scale = "linear"
            ax.set_limits(0.1, 10.0, 1.0)
            out["x_limits"] = [gl.get_float("x.from"), gl.get_float("x.to"), gl.get_float("x.inc")]

            # Sentinel write-read for candidate numeric props via layer obj SetNumProp/GetNumProp
            cand_props = [
                "x.minorTicks", "x.majorTicks", "x.showAxes", "x.showLabels", "x.showticks",
                "x.majorGrid", "x.minorGrid", "x.majorgrid", "x.minorgrid", "x.grid", "x.grid.show",
                "x.ticks", "x.tickIn", "x.lineWidth", "x.thickness", "x.width",
                "x2.showaxes", "y2.showaxes", "layer.showaxes",
            ]
            sent = {}
            for cp in cand_props:
                try:
                    before_v = gl.obj.GetNumProp(cp)
                    ok_set = gl.obj.SetNumProp(cp, 17.0)
                    after_v = gl.obj.GetNumProp(cp)
                    # restore if changed and known
                    if after_v == 17.0:
                        gl.obj.SetNumProp(cp, before_v)
                    sent[cp] = {"before": before_v, "set_ret": ok_set, "after": after_v, "writable": after_v == 17.0}
                except Exception as e:  # noqa: BLE001
                    sent[cp] = {"err": str(e)[:120]}
            out["sentinel_props"] = sent

            # axis -ps / -pg commands in gl context via gl.lt_exec
            axis_cmd_results = {}
            for cmd, read_cmd in [
                ("axis -ps X G 3", "axis -pg X G __g"),
                ("axis -ps X M 5", "axis -pg X M __m"),
                ("axis -ps X A 3", "axis -pg X A __a"),
                ("axis -ps Y A 3", "axis -pg Y A __a"),
                ("axis -ps X S 1", "axis -pg X S __s"),
            ]:
                try:
                    gl.lt_exec(cmd)
                    gl.lt_exec(read_cmd)
                    var = read_cmd.split()[-1]
                    axis_cmd_results[cmd] = float(op.lt_float(var))
                except Exception as e:  # noqa: BLE001
                    axis_cmd_results[cmd] = str(e)[:120]
            out["axis_ps_pg"] = axis_cmd_results

            # Tick direction via LabTalk layer properties search: try tick direction props
            td_cands = ["x.tickdirection", "x.tickdir", "x.ticksdir", "x.inward", "x.tickInOut", "x.style"]
            td = {}
            for cp in td_cands:
                try:
                    bv = gl.obj.GetNumProp(cp)
                    gl.obj.SetNumProp(cp, 1.0)
                    av = gl.obj.GetNumProp(cp)
                    gl.obj.SetNumProp(cp, bv)
                    td[cp] = {"before": bv, "after": av}
                except Exception as e:  # noqa: BLE001
                    td[cp] = str(e)[:80]
            out["tickdir_cands"] = td

            # Plot properties
            p.color = "#E41A1C"
            out["p_color_rgb"] = p.color
            p.symbol_size = 10
            out["p_symbol_size"] = p.symbol_size
            sym_map = {}
            for code in range(0, 12):
                try:
                    p.symbol_kind = code
                    sym_map[str(code)] = p.symbol_kind
                except Exception as e:  # noqa: BLE001
                    sym_map[str(code)] = str(e)[:60]
            out["symbol_kind_roundtrip"] = sym_map
            # line width via set_cmd -wp vs -w, check via LabTalk get
            lw_checks = {}
            for flag, val in [("-wp", 2.5), ("-w", 1250)]:
                try:
                    p.set_cmd(f"{flag} {val}")
                    # Read via get into LabTalk var
                    lt = f"range __r={p.lt_range()}; get __r {flag} __lw;"
                    gl.lt_exec(lt)
                    lw_checks[flag] = op.lt_float("__lw")
                except Exception as e:  # noqa: BLE001
                    lw_checks[flag] = str(e)[:100]
            out["line_width_checks"] = lw_checks
            # Line style codes readback
            ls = {}
            for code in range(0, 6):
                try:
                    p.set_cmd(f"-d {code}")
                    gl.lt_exec(f"range __r={p.lt_range()}; get __r -d __ls;")
                    ls[str(code)] = op.lt_float("__ls")
                except Exception as e:  # noqa: BLE001
                    ls[str(code)] = str(e)[:80]
            out["line_style_roundtrip"] = ls

            # Text label font size and Greek/superscript rendering
            lbl_obj = gl.add_label(r"\g(a)\+(2) fit test", 3.0, 5.0)
            lbl_props = {}
            for prop in ("fontSize", "fsize", "size", "font", "color", "rotate", "attach"):
                try:
                    lbl_obj.set_float(prop, 14.0) if prop in ("fontSize", "fsize", "size") else None
                    lbl_props[prop] = lbl_obj.get_float(prop)
                except Exception as e:  # noqa: BLE001
                    lbl_props[prop] = str(e)[:80]
            out["label_props"] = lbl_props
            out["label_set_cmd_ts"] = str(lbl_obj.set_cmd("-ts 15") if hasattr(lbl_obj, "set_cmd") else "no_set_cmd")
            try:
                lbl_obj.set_float("fontSize", 15.0)
                out["label_fontsize_after_set_float"] = lbl_obj.get_float("fontSize")
            except Exception as e:  # noqa: BLE001
                out["label_fontsize_after_set_float"] = str(e)

            # Page size props via gp obj GetNumProp sentinel
            pg_props = {}
            for cp in ("width", "height", "units", "unit", "resx"):
                try:
                    bv = gp.obj.GetNumProp(cp)
                    gp.obj.SetNumProp(cp, bv)  # keep same
                    pg_props[cp] = bv
                except Exception as e:  # noqa: BLE001
                    pg_props[cp] = str(e)[:80]
            out["page_props"] = pg_props
            out["page_prop_list"] = [m for m in dir(gp.obj) if "Size" in m or "Dim" in m or "Unit" in m or "Frame" in m][:30]

            # Legend object inspection
            leg = None
            try:
                leg = gl.label("legend")
                out["legend_found"] = leg is not None
                if leg is not None:
                    out["legend_text"] = leg.text
                    out["legend_x_y"] = [leg.get_float("x"), leg.get_float("y")]
                    out["legend_show"] = leg.get_int("show")
                    out["legend_props_try"] = {p: leg.get_float(p) for p in ("fontSize", "border", "frame", "shadow", "dx", "dy") if True}
            except Exception as e:  # noqa: BLE001
                out["legend_err"] = str(e)

            # frame mode via showaxes readback (x.showaxes bit meanings)
            try:
                orig_x = gl.obj.GetNumProp("x.showaxes")
                vals = []
                for v in (0, 1, 2, 3):
                    gl.obj.SetNumProp("x.showaxes", v)
                    vals.append([v, gl.obj.GetNumProp("x.showaxes")])
                gl.obj.SetNumProp("x.showaxes", orig_x)
                out["showaxes_roundtrip"] = vals
            except Exception as e:  # noqa: BLE001
                out["showaxes_roundtrip"] = str(e)

            gp.save_fig(str(PNG_DIR / "styling_sample.png"), type="png", width=900)
            out["export_ok"] = True
            gp.destroy()
            return out

        run_case("styling", "axis_plot_label_legend_props", probe_styling)

        # Layers: add_layer, layadd, layarrange, laylink, addline, merge_graph
        def probe_layers():
            out = {}
            gp = op.new_graph(template="LINE", hidden=True)
            gl1 = gp[0]
            gl1.add_plot(pw, 1, 0, type="l")
            gname = gp.name
            # right_y via gp.add_layer(2)
            try:
                gl2 = gp.add_layer(2)
                out["add_layer_2_layers"] = count_layers(gp)
                p2 = gl2.add_plot(pw, 2, 0, type="l")
                out["layer2_added_plot"] = p2 is not None
            except Exception as e:  # noqa: BLE001
                out["add_layer_2_err"] = str(e)
            # inset via layadd type:=inset
            try:
                ok = gp.lt_exec("layadd type:=inset linkto:=1 xaxis:=1 yaxis:=1")
                out["layadd_inset_ret"] = str(ok)
                out["layers_after_inset"] = count_layers(gp)
            except Exception as e:  # noqa: BLE001
                out["layadd_inset_err"] = str(e)
            # Test layadd keyword type:=righty directly in fresh graph
            gp2 = op.new_graph(template="LINE", hidden=True)
            ok_kw = po.LT_execute(f"layadd igp:={gp2.name} type:=righty")
            out["layadd_kw_righty"] = {"ret": ok_kw, "layers": count_layers(gp2)}
            gp2.destroy()

            # addline orientation & layer context
            gp3 = op.new_graph(template="LINE", hidden=True)
            l3 = gp3[0]
            l3.add_plot(pw, 1, 0, type="l")
            l3.rescale()
            l3.lt_exec("addline type:=0 value:=1.5 select:=0 name:=vl1")
            l3.lt_exec("addline type:=1 value:=0.5 select:=0 name:=hl1")
            names = []
            for go in l3.obj.GraphObjects:
                try:
                    names.append((go.GetName(), go.GetType()))
                except Exception:
                    pass
            out["addline_graphobjects"] = names
            for nm in ("vl1", "hl1"):
                try:
                    lb = l3.label(nm)
                    out[f"line_{nm}"] = {"x1": lb.get_float("x1"), "x2": lb.get_float("x2"), "y1": lb.get_float("y1"), "y2": lb.get_float("y2"), "found": lb is not None}
                except Exception as e:  # noqa: BLE001
                    out[f"line_{nm}"] = str(e)
            gp3.destroy()

            # arrange & laylink on multi-layer
            try:
                gp.lt_exec("layarrange row:=2 col:=2 xgap:=5 ygap:=5")
                out["layarrange_layers"] = count_layers(gp)
                laylink_ok = po.LT_execute(f"laylink igp:={gp.name} igl:=1 destlayers:=2 XAxis:=1 YAxis:=0")
                out["laylink_ret"] = laylink_ok
            except Exception as e:  # noqa: BLE001
                out["layarrange_err"] = str(e)
            gp.destroy()

            # merge_graph specified via char(10)$ and newline
            g_names = []
            gps = []
            for k in range(3):
                g = op.new_graph(template="LINE", hidden=True)
                g[0].add_plot(pw, k + 1, 0, type="l")
                gps.append(g)
                g_names.append(g.name)
            before = all_graph_names()
            expr = "+char(10)$+".join(f'"{n}"' for n in g_names)
            m_ok = po.LT_execute(f'merge_graph option:=specified graphs:={expr} row:=2 col:=2 keep:=1')
            new_g = sorted(all_graph_names() - before)
            out["merge_graph_char10"] = {
                "ret": m_ok,
                "new_graphs": new_g,
                "layers_in_merged": [count_layers(op.find_graph(n)) for n in new_g],
            }
            # Cleanup created merge graph & sources
            for n in new_g:
                mg = op.find_graph(n)
                if mg:
                    mg.destroy()
            for g in gps:
                try:
                    if g.is_open():
                        g.destroy()
                except Exception:
                    pass
            return out

        run_case("layers", "layer_ops_and_merge", probe_layers)

        # Fit probes (non-modal!)
        def probe_fit():
            import originpro.analysis as opa  # noqa: PLC0415

            fw = op.new_sheet("w", lname="FitProbe")
            xs = [0.5 + i * 0.1 for i in range(40)]
            ys_lin = [2.5 * xv + 1.2 + math.sin(i * 3.7) * 0.05 for i, xv in enumerate(xs)]
            ys_g = [2.0 + 5.0 * math.exp(-((xv - 2.3) ** 2) / (2 * 0.6 ** 2)) + math.sin(i * 2.1) * 0.05 for i, xv in enumerate(xs)]
            fw.from_list(0, xs, axis="X")
            fw.from_list(1, ys_lin, axis="Y")
            fw.from_list(2, ys_g, axis="Y")
            out = {}
            lr = opa.LinearFit()
            lr.set_data(fw, 0, 1)
            r = lr.result()
            (BUILD / "linearfit_result.json").write_text(json.dumps(safe_jsonable(r), indent=2, ensure_ascii=False), encoding="utf-8")
            out["linear_keys_top"] = list(r.keys())
            out["linear_parameters"] = r.get("Parameters")
            out["linear_stats_keys"] = list(r.get("Statistics", r.get("Stats", {})).keys()) if isinstance(r.get("Statistics", r.get("Stats")), dict) else str(r.keys())

            # NLFit without param_box (no modal)
            m = opa.NLFit("Gauss")
            m.set_data(fw, 0, 2)
            m.fit()
            rr = m.result()
            (BUILD / "nlfit_result.json").write_text(json.dumps(safe_jsonable(rr), indent=2, ensure_ascii=False), encoding="utf-8")
            out["nl_result_keys"] = list(rr.keys())[:30]
            # Report-first sequence on fresh model for curve extraction
            m2 = opa.NLFit("Gauss")
            m2.set_data(fw, 0, 2)
            m2.fit()
            r_range, c_range = m2.report()
            out["nl_report_ranges"] = [r_range, c_range]
            cs = op.find_sheet("w", c_range)
            rs = op.find_sheet("w", r_range)
            out["curve_sheet_info"] = {
                "shape": list(cs.shape) if hasattr(cs, "shape") else None,
                "cols": cs.cols,
                "ltrange": cs.lt_range(False),
                "book_name": cs.get_book().name,
                "x0": cs.to_list(0)[:5],
                "y0": cs.to_list(1)[:5],
                "labels": cs.get_labels("L"),
            }
            out["report_book_name"] = rs.get_book().name if rs else None
            out["nl_result_after_report"] = m2.result().get("Parameters") if not m2._ended else "ended_flag_true"

            # Check NLFit tree params order from FDF XML
            import xml.etree.ElementTree as ET  # noqa: PLC0415
            tree = ET.fromstring(po.LT_get_str('GetFDFAsXML("Gauss")$'))
            for tag in ("Parameters", "parameterList", "Params", "NumberOfParameters", "GeneralInformation"):
                el = tree.find(tag) if tag != "GeneralInformation" else tree.find("GeneralInformation")
                if el is not None:
                    out[f"fdf_{tag}"] = ET.tostring(el, encoding="unicode")[:1200]

            # Smooth test: into new columns explicitly
            sw = op.new_sheet("w", lname="SmoothProbe")
            sx = [i * 0.1 for i in range(100)]
            sy = [math.sin(v) + 0.3 * math.sin(i * 7.3) for i, v in enumerate(sx)]
            sw.from_list(0, sx, axis="X")
            sw.from_list(1, sy, axis="Y")
            sw.cols = 4  # ensure 4 columns exist (C, D)
            sw.clear(2)  # clear from C
            iy_range = sw.to_xy_range(0, 1, -1)
            oy_range = f"{sw.lt_range(False)}!(3,4)"  # columns C(3), D(4) 1-based
            lt_ret = sw.lt_exec(f"smooth iy:={iy_range} method:=sg npts:=15 polyorder:=2 oy:={oy_range};")
            out["smooth_lt_ret"] = str(lt_ret)
            out["smooth_col_d_first5"] = sw.to_list(3)[:5]
            out["smooth_rows"] = sw.rows

            # EvaluateFDF test
            try:
                param_names_order = []
                sec = tree.find("Parameters")
                if sec is not None:
                    for sub in sec.iter("Parameter"):
                        nm = sub.find("Name") or sub.find("name")
                        if nm is not None and nm.text:
                            param_names_order.append(nm.text)
                out["param_names_from_xml"] = param_names_order
                # Try via LabTalk FDF evaluation function or po.EvaluateFDF with DoubleVector
                import OriginExt as oext_mod  # noqa: PLC0415
                dv_x = oext_mod.DoubleVector(11)
                for i in range(11):
                    dv_x[i] = float(i)
                out["evaluate_fdf_attempt"] = "skipped_until_param_order_known"
            except Exception as e:  # noqa: BLE001
                out["evaluate_fdf_err"] = str(e)

            fw.get_book().destroy()
            sw.get_book().destroy()
            return out

        run_case("analysis", "fit_and_smooth_nonmodal", probe_fit)

        # Export formats & DPI & expGraph direct params
        def probe_export():
            ex = BUILD / "probe_exports"
            ex.mkdir(exist_ok=True)
            gp = op.new_graph(template="LINE", hidden=True)
            gp[0].add_plot(pw, 1, 0, type="l")
            gp.rescale() if hasattr(gp, "rescale") else gp[0].rescale()
            out = {}
            for fmt in ["png", "jpg", "tif", "bmp", "pdf", "eps", "svg", "emf"]:
                p = ex / f"test_export.{fmt}"
                try:
                    ret = gp.save_fig(str(p), type=fmt, width=800 if fmt in ("png", "jpg", "tif", "bmp") else 0)
                    p_exists = p.exists() and p.stat().st_size > 100
                    magic = p.read_bytes()[:12].decode("latin1") if p_exists else ""
                    out[f"save_fig_{fmt}"] = {"ret": str(ret), "ok": p_exists, "bytes": p.stat().st_size if p.exists() else 0, "magic": repr(magic)}
                except Exception as e:  # noqa: BLE001
                    out[f"save_fig_{fmt}"] = str(e)[:120]

            # expGraph direct XF with explicit type keyword and tr1 settings
            for fmt in ["png", "pdf", "svg"]:
                p = ex / f"expgraph_direct.{fmt}"
                if p.exists():
                    p.unlink()
                cmd = f'expgraph -sw igp:={gp.name} type:={fmt} path:="{ex}" filename:="expgraph_direct" overwrite:=replace tr1.Unit:=2 tr1.Width:=1234'
                ret = po.LT_execute(cmd)
                p2 = ex / "expgraph_direct" / f"expgraph_direct.{fmt}"
                # expGraph path arg may create subfolder or use direct path; find any produced file
                found = list(ex.rglob(f"expgraph_direct.{fmt}"))
                wh = None
                for f in found:
                    if f.suffix == ".png" and f.stat().st_size > 24:
                        wh = list(struct.unpack(">II", f.read_bytes()[16:24]))
                out[f"expgraph_xf_{fmt}"] = {"ret": ret, "files": [str(f) for f in found], "png_wh": wh, "lastexp": po.LT_get_str("__LASTEXP")}

            # DPI via tr tree
            p_dpi = ex / "dpi_test.png"
            if p_dpi.exists():
                p_dpi.unlink()
            try:
                # Try expGraph with tree node settings via XF option tr1
                lt = f'expgraph -sw igp:={gp.name} type:=png path:="{ex}" filename:="dpi_test" overwrite:=replace tr1.Unit:=0 tr1.Width:=3.5 tr1.Resolution:=600'
                r1 = po.LT_execute(lt)
                found = list(ex.rglob("dpi_test.png"))
                wh = list(struct.unpack(">II", found[0].read_bytes()[16:24])) if found else None
                out["expgraph_dpi_test"] = {"ret": r1, "wh": wh}
            except Exception as e:  # noqa: BLE001
                out["expgraph_dpi_test"] = str(e)
            gp.destroy()
            return out

        run_case("export", "formats_and_dpi", probe_export)

        # Project save/open and modified flag
        def probe_project():
            p = BUILD / "probe_project.opju"
            if p.exists():
                p.unlink()
            before_mod = bool(app.IsModified)
            op.lt_exec("doc -s")  # clear modified only on OUR dedicated test instance project
            clean_mod = bool(app.IsModified)
            op.lt_exec("doc -nt")  # new project (clean)
            w = op.new_sheet("w", lname="SavedSheet")
            w.from_list(0, [1, 2, 3])
            w.from_list(1, [4, 5, 6])
            mod_after_edit = bool(app.IsModified)
            ok_save = op.save(str(p))
            mod_after_save = bool(app.IsModified)
            gp = op.new_graph(template="LINE")
            gp[0].add_plot(w, 1, 0, type="l")
            op.save(str(p))
            # Open into same instance
            ok_open = op.open(str(p), readonly=False, asksave=False)
            wb_found = op.find_sheet("w", "SavedSheet") is not None
            graphs_found = [pg.GetName() for pg in po.GetGraphPages()]
            return {
                "before_mod": before_mod,
                "clean_mod": clean_mod,
                "mod_after_edit": mod_after_edit,
                "ok_save": ok_save,
                "mod_after_save": mod_after_save,
                "ok_open": ok_open,
                "wb_found": wb_found,
                "graphs_found": graphs_found,
            }

        run_case("project", "save_open_modified", probe_project)

        # Lifecycle: detach via Exit(True) leaves process running; ApplicationSI attaches
        def probe_detach_and_si():
            pids_before = current_origin_pids()
            # Create separate handle via ApplicationSI (attaches to running instance)
            app_si = OriginExt.ApplicationSI()
            ver = app_si.LT_evaluate("@V")
            app_si.Exit(True)  # release only
            pids_after_release = current_origin_pids()
            # Rebind originpro to a fresh ApplicationSI attach and detach again
            app_si2 = OriginExt.ApplicationSI()
            opcfg.po._app = app_si2
            v2 = op.lt_float("@V")
            op.detach()  # calls Exit(True)
            pids_after_op_detach = current_origin_pids()
            still_alive = len(pids_after_op_detach & pids_before) > 0
            # Reattach for remaining tests
            opcfg.po._app = app
            return {
                "si_version": ver,
                "pids_count_before": len(pids_before),
                "alive_after_app_exit_true": len(pids_after_release & pids_before) == len(pids_before) and len(pids_before) > 0,
                "alive_after_op_detach": still_alive,
                "reattached_version": v2,
            }

        run_case("lifecycle", "detach_and_si_attach", probe_detach_and_si)

        # Visible interactive mode check
        def probe_visible():
            op.set_show(True)
            vis = op.get_show()
            gp = op.new_graph(template="SCATTER")
            gp[0].add_plot(pw, 1, 0, type="s")
            gp[0].rescale()
            gp.activate()
            p = PNG_DIR / "visible_mode_scatter.png"
            ret = gp.save_fig(str(p), type="png", width=900)
            ok = p.exists() and p.stat().st_size > 2000
            gp.destroy()
            op.set_show(False)
            return {"visible_flag": vis, "export_ok": ok, "save_ret": str(ret)}

        run_case("lifecycle", "visible_mode", probe_visible)

        # Clean all workbooks/graphs we created before exit (not strictly needed as we exit owned instance)
        return 0
    finally:
        R["post_new_pids_before_exit"] = sorted(current_origin_pids() - EXISTING_ORIGIN_PIDS)
        save()
        # Close ONLY our own dedicated multi-instance app (bReleaseOnly=False actually exits it)
        try:
            app.Exit(False)
        except Exception:
            pass
        time.sleep(3.0)
        pids_after = current_origin_pids()
        R["pids_after_exit"] = sorted(pids_after)
        R["pre_existing_still_present"] = sorted(EXISTING_ORIGIN_PIDS & pids_after)
        R["leaked_new_pids"] = sorted((pids_after - EXISTING_ORIGIN_PIDS) & set(R["post_new_pids_before_exit"]))
        save()
        print("Post-exit leaked new Origin PIDs:", R["leaked_new_pids"], "pre-existing still present:", R["pre_existing_still_present"], flush=True)


if __name__ == "__main__":
    sys.exit(main())
