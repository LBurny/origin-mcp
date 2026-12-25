from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import struct
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ImageContent

from origin_mcp.bridge import OriginBridge
from origin_mcp.recipes import RECIPES
from origin_mcp.server import create_server
from origin_mcp.watchdog import origin_pids

RUN_INTEG = os.environ.get("ORIGIN_MCP_RUN_INTEGRATION") == "1"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not RUN_INTEG, reason="Set ORIGIN_MCP_RUN_INTEGRATION=1 to run real-Origin integration tests"),
]

ROOT = Path(__file__).resolve().parent.parent
REPORT_DIR = ROOT / "build" / "integration_report"
PNG_DIR = REPORT_DIR / "pngs"


class Harness:
    """Synchronous facade over one dedicated Origin instance owned by child bridge."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.bridge = OriginBridge()
        self.server = create_server(bridge=self.bridge)
        self.pre_pids: set[int] = set()
        self.test_pid: int | None = None
        self.ctx: dict[str, Any] = {}

    def run(self, coro):
        return self.loop.run_until_complete(coro)

    def bridge_call(self, cmd: str, params: dict[str, Any] | None = None, timeout: float = 180.0):
        return self.run(self.bridge.call(cmd, params or {}, timeout=timeout))

    def call_tool(self, name: str, args: dict[str, Any] | None = None):
        return self.run(self.server.call_tool(name, args or {}))

    def data(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        res = self.call_tool(name, args)
        assert res.structured_content is not None, f"{name} returned no structured content"
        return res.structured_content

    def start(self) -> None:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        self.pre_pids = set(origin_pids())
        os.environ["ORIGIN_MCP_MODE"] = "new"
        st = self.bridge_call("session.action", {"action": "connect", "mode": "new", "visible": True}, timeout=180.0)
        assert st.get("connected") is True
        assert st.get("owned") is True
        self.test_pid = st.get("origin_pid")
        assert self.test_pid and self.test_pid not in self.pre_pids

    def close(self) -> None:
        errors: list[str] = []
        try:
            if self.test_pid:
                # Only ever close our own owned instance via its COM handle
                try:
                    self.bridge_call("session.close_owned", {"confirm": True}, timeout=60.0)
                except Exception as exc:
                    errors.append(f"close_owned error: {exc}")
                deadline = time.time() + 20.0
                while time.time() < deadline and self.test_pid in origin_pids():
                    time.sleep(0.5)
                if self.test_pid in origin_pids():
                    # Last resort: terminate ONLY the exact PID this harness created
                    errors.append(f"owned Origin pid {self.test_pid} still alive after close_owned; terminating exact PID")
                    import subprocess

                    subprocess.run(["taskkill", "/PID", str(self.test_pid), "/F"], capture_output=True)
        finally:
            try:
                self.run(self.bridge.aclose())
            except Exception as exc:
                errors.append(f"bridge.aclose error: {exc}")
            self.loop.close()
            os.environ.pop("ORIGIN_MCP_MODE", None)

        time.sleep(2.0)
        after = set(origin_pids())
        leaked = after - self.pre_pids
        missing_pre = self.pre_pids - after
        assert not leaked, f"Leaked Origin64.exe PIDs after integration tests: {leaked} (extra notes: {errors})"
        assert not missing_pre, f"Pre-existing Origin64.exe PIDs were closed: {missing_pre}"


@pytest.fixture(scope="module")
def harness():
    h = Harness()
    h.start()
    try:
        yield h
    finally:
        h.close()


def _copy_png(res, stem: str) -> Path:
    d = res.structured_content or {}
    png = d.get("preview_png")
    assert png and Path(png).exists(), f"{stem} missing preview PNG: {png}"
    assert Path(png).stat().st_size > 3000, f"{stem} preview PNG suspiciously small: {Path(png).stat().st_size}"
    imgs = [c for c in res.content if isinstance(c, ImageContent)]
    assert imgs, f"{stem} result did not include ImageContent"
    dest = PNG_DIR / f"{stem}.png"
    shutil.copyfile(png, dest)
    return dest


def test_01_session_and_project_status(harness: Harness) -> None:
    st = harness.data("origin_session", {"action": "status"})
    assert st["connected"] is True
    assert st["origin_pid"] == harness.test_pid
    pr = harness.data("origin_project", {"action": "status"})
    harness.ctx["project_status_keys"] = sorted(pr.keys())


def test_02_data_import_write_matrix_and_sheet_ops(harness: Harness, tmp_path: Path) -> None:
    # 1. Inline columns write
    d = harness.data("origin_write_data", {
        "columns": [
            {"name": "Time", "values": [0, 1, 2, 3, 4, 5], "designation": "X"},
            {"name": "Signal", "values": [1.0, 2.2, 3.1, 4.4, 5.2, 6.1], "units": "V", "designation": "Y"},
        ],
        "book_long_name": "InlineBook",
    })
    ref_inline = d["sheet_ref"]
    assert d["n_cols"] == 2 and d["n_rows"] == 6
    cols = {c["long_name"]: c for c in d["columns"]}
    assert cols["Time"]["designation"] == "X"
    assert cols["Signal"]["units"] == "V"

    # 2. table_text CSV
    d2 = harness.data("origin_write_data", {"table_text": "x,y1\n10,20\n30,40\n", "has_header": True})
    assert d2["n_rows"] == 2

    # 3. Local CSV file import via parser
    csv_path = tmp_path / "sample_data.csv"
    csv_path.write_text("X,Intensity,Err\n0,1.2,0.1\n1,2.3,0.15\n2,3.4,0.12\n3,4.1,0.2\n", encoding="utf-8")
    di = harness.data("origin_import_file", {"file_path": str(csv_path), "book_name": "CsvImport"})
    assert di["n_rows"] == 4 and di["n_cols"] == 3
    ref_csv = di["sheet_ref"]

    # sheet_ops: set_designation on col C -> YErr, configure_columns long names, formula, read
    harness.data("origin_sheet_ops", {
        "action": "configure_columns", "sheet_ref": ref_csv,
        "columns": [
            {"col": "A", "designation": "X", "long_name": "Time", "units": "s"},
            {"col": "B", "designation": "Y", "long_name": "Intensity"},
            {"col": "C", "designation": "YErr", "long_name": "SD"},
        ],
    })
    rf = harness.data("origin_sheet_ops", {
        "action": "set_formula", "sheet_ref": ref_csv, "col": "D", "formula": "col(B)*2",
    })
    assert rf["preview"][:4] == [2.4, 4.6, 6.8, 8.2]

    rs = harness.data("origin_sheet_ops", {"action": "sort", "sheet_ref": ref_csv, "by": "A", "order": "desc"})
    assert rs["after_first"][0] == 3
    rd = harness.data("origin_sheet_ops", {"action": "read", "sheet_ref": ref_csv, "start_row": 0, "max_rows": 2})
    assert rd["count"] == 2 and rd["has_more"] is True

    # add_sheet / set_labels / set_designation / delete_columns / clear
    a_sh = harness.data("origin_sheet_ops", {"action": "add_sheet", "book": d["book_name"], "name": "Scratch"})
    ref_scratch = a_sh["sheet_ref"]
    harness.data("origin_write_data", {
        "columns": {"a": [3, 1, 2], "b": [30, 10, 20]}, "mode": "replace_sheet", "sheet_ref": ref_scratch,
    })
    harness.data("origin_sheet_ops", {"action": "set_designation", "sheet_ref": ref_scratch, "col": "B", "designation": "Y"})
    harness.data("origin_sheet_ops", {"action": "set_labels", "sheet_ref": ref_scratch, "col": "A", "long_name": "LabelA"})
    harness.data("origin_sheet_ops", {"action": "delete_columns", "sheet_ref": ref_scratch, "col": "B"})
    rop = harness.data("origin_sheet_ops", {"action": "read", "sheet_ref": ref_scratch})
    assert len(rop["columns"]) == 1
    harness.data("origin_sheet_ops", {"action": "clear", "sheet_ref": ref_scratch})
    harness.data("origin_sheet_ops", {"action": "activate", "sheet_ref": ref_csv})

    # 4. Excel .xlsx import (parser path) + native=True CSV Data Connector import
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "SheetA"
    ws.append(["U", "I"])
    ws.append([1, 0.01])
    ws.append([2, 0.02])
    ws.append([3, 0.03])
    xlsx_path = tmp_path / "elec.xlsx"
    wb.save(xlsx_path)
    dx = harness.data("origin_import_file", {"file_path": str(xlsx_path), "sheet": "SheetA"})
    assert dx["n_rows"] == 3 and dx["n_cols"] == 2

    dn = harness.data("origin_import_file", {"file_path": str(csv_path), "native": True})
    assert dn["n_rows"] >= 4  # native connector imported content

    # 5. npy and npz imports
    arr = np.column_stack([np.linspace(0, 1, 8), np.linspace(10, 17, 8)])
    npy_path = tmp_path / "arr.npy"
    np.save(npy_path, arr)
    assert harness.data("origin_import_file", {"file_path": str(npy_path)})["n_rows"] == 8
    npz_path = tmp_path / "arr.npz"
    np.savez(npz_path, x=np.array([1, 2, 3]), y=np.array([4, 5, 6]))
    assert harness.data("origin_import_file", {"file_path": str(npz_path)})["n_cols"] == 2

    # 6. Matrix write
    mat = (np.sin(np.linspace(0, 3, 12))[:, None] * np.cos(np.linspace(0, 3, 14))[None, :]).tolist()
    dm = harness.data("origin_write_matrix", {"data": mat, "name": "Field2D", "x_range": [0, 5], "y_range": [0, 8]})
    assert dm["shape"] == [12, 14]
    assert dm["matrix_ref"]
    harness.ctx["matrix_ref"] = dm["matrix_ref"]
    harness.ctx["ref_csv"] = ref_csv
    harness.ctx["ref_inline"] = ref_inline


def _make_recipe_datasets(h: Harness) -> dict[str, Any]:
    rng = np.random.default_rng(2026)
    n = 300
    x = np.linspace(0.2, 12.0, n)
    y1 = 4 + 2.0 * np.sin(x * 0.8) + rng.normal(0, 0.25, n)
    y2 = 3 + 1.6 * np.cos(x * 0.8) + rng.normal(0, 0.25, n)
    y3 = 2 + 0.25 * x + rng.normal(0, 0.2, n)
    yerr = np.full(n, 0.35)
    xerr = np.full(n, 0.12)
    size = np.linspace(4, 36, n)
    cval = np.linspace(10, 99, n)
    low = np.maximum(0.1, y1 - rng.uniform(0.5, 1.5, n))
    high = y1 + rng.uniform(0.5, 1.5, n)
    groups = [["Alpha", "Beta", "Gamma", "Delta"][i % 4] for i in range(n)]

    d_xy = h.data("origin_write_data", {
        "columns": [
            {"name": "X", "values": x.round(4).tolist(), "designation": "X"},
            {"name": "Y1", "values": y1.round(4).tolist(), "designation": "Y"},
            {"name": "Y2", "values": y2.round(4).tolist(), "designation": "Y"},
            {"name": "Y3", "values": y3.round(4).tolist(), "designation": "Y"},
            {"name": "YErr", "values": yerr.tolist(), "designation": "YErr"},
            {"name": "XErr", "values": xerr.tolist(), "designation": "XErr"},
            {"name": "Size", "values": size.round(2).tolist(), "designation": "Y"},
            {"name": "CVal", "values": cval.round(2).tolist(), "designation": "Y"},
            {"name": "Low", "values": low.round(4).tolist(), "designation": "Y"},
            {"name": "High", "values": high.round(4).tolist(), "designation": "Y"},
            {"name": "Group", "values": groups, "designation": "Group"},
        ],
        "book_long_name": "RecipeXY",
    })
    ref_xy = d_xy["sheet_ref"]

    m = 160
    d_y = h.data("origin_write_data", {
        "columns": [
            {"name": "SampA", "values": rng.normal(10, 2.0, m).round(3).tolist(), "designation": "Y"},
            {"name": "SampB", "values": rng.normal(12.5, 2.5, m).round(3).tolist(), "designation": "Y"},
            {"name": "SampC", "values": rng.normal(9.2, 1.6, m).round(3).tolist(), "designation": "Y"},
        ],
        "designations": ["Y", "Y", "Y"],
        "book_long_name": "RecipeYOnly",
    })

    d_cat = h.data("origin_write_data", {
        "columns": {
            "Category": ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"],
            "Series1": [24.5, 31.0, 18.2, 27.6, 15.4],
            "Series2": [19.0, 22.5, 29.0, 21.0, 25.5],
        },
        "book_long_name": "RecipeCat",
    })

    th = np.linspace(0, 350, 36)
    d_pol = h.data("origin_write_data", {
        "columns": {
            "Theta": th.round(2).tolist(),
            "R": (5 + 3 * np.cos(np.radians(2 * th))).round(3).tolist(),
        },
        "book_long_name": "RecipePolar",
    })

    d_wind = h.data("origin_write_data", {
        "columns": {
            "Dir": rng.uniform(0, 360, 260).round(2).tolist(),
            "Speed": rng.gamma(2.5, 2.0, 260).round(2).tolist(),
        },
        "book_long_name": "RecipeWind",
    })

    gx, gy = np.meshgrid(np.linspace(0, 10, 15), np.linspace(0, 8, 13))
    xs = gx.ravel()
    ys = gy.ravel()
    zs = np.exp(-((xs - 5.0) ** 2 / 10 + (ys - 4.0) ** 2 / 6)) * 10 + 0.2 * xs
    d_xyz = h.data("origin_write_data", {
        "columns": {
            "X": xs.round(4).tolist(),
            "Y": ys.round(4).tolist(),
            "Z": zs.round(4).tolist(),
        },
        "designations": ["X", "Y", "Z"],
        "book_long_name": "RecipeXYZ",
    })

    a_frac = rng.dirichlet([2.0, 2.0, 2.0], size=60) * 100.0
    d_tern = h.data("origin_write_data", {
        "columns": {
            "CompA": a_frac[:, 0].round(3).tolist(),
            "CompB": a_frac[:, 1].round(3).tolist(),
            "CompC": a_frac[:, 2].round(3).tolist(),
        },
        "book_long_name": "RecipeTernary",
    })

    mx = np.linspace(0, 10, 24)[None, :]
    my = np.linspace(0, 8, 20)[:, None]
    mz = (np.exp(-((mx - 3.5) ** 2 + (my - 3.0) ** 2) / 4.0) + 0.7 * np.exp(-((mx - 7.0) ** 2 + (my - 5.5) ** 2) / 3.0)) * 10.0
    dm = h.data("origin_write_matrix", {
        "data": mz.round(4).tolist(), "name": "PeakField", "x_range": [0, 10], "y_range": [0, 8],
    })

    return {
        "xy": ref_xy,
        "yonly": d_y["sheet_ref"],
        "cat": d_cat["sheet_ref"],
        "polar": d_pol["sheet_ref"],
        "wind": d_wind["sheet_ref"],
        "xyz": d_xyz["sheet_ref"],
        "ternary": d_tern["sheet_ref"],
        "matrix": dm["matrix_ref"],
    }


def _args_for_recipe(r, ds: dict[str, Any]) -> dict[str, Any]:
    st = r.strategy
    args: dict[str, Any] = {"plot_type": r.key, "preview": True, "title": f"{r.key} | {r.label_zh}"}
    if st == "add_loop":
        args.update(sheet_ref=ds["xy"], x="A", y=["B", "C"])
    elif st == "plotxy":
        ylist = ["B", "C", "D"] if r.key in ("waterfall_3d", "ribbon_3d", "offset_stack") else ["B", "C"]
        if r.category == "bar_column":
            # Use 5-category workbook so grouped/stacked bars are visually meaningful (not 300 continuous bars)
            args.update(sheet_ref=ds["cat"], x="A", y=["B", "C"])
        else:
            args.update(sheet_ref=ds["xy"], x="A", y=ylist)
    elif st == "offset_stack":
        args.update(sheet_ref=ds["xy"], x="A", y=["B", "C", "D"])
    elif st == "plotxy_yonly":
        if r.key == "histogram_prob":
            args.update(sheet_ref=ds["yonly"], y=["A"])
        else:
            args.update(sheet_ref=ds["yonly"], y=["A", "B", "C"])
    elif st == "box":
        args.update(sheet_ref=ds["yonly"], y=["A", "B", "C"])
    elif st == "floating":
        args.update(sheet_ref=ds["xy"], x="A", low="I", high="J")
    elif st == "errorbar":
        args.update(sheet_ref=ds["xy"], x="A", y="B")
        if r.key in ("errorbar_y", "errorbar_xy"):
            args["y_err"] = "E"
        if r.key in ("errorbar_x", "errorbar_xy"):
            args["x_err"] = "F"
    elif st == "gin_summary":
        args.update(sheet_ref=ds["xy"], y="B", group="K")
    elif st == "bubble":
        args.update(sheet_ref=ds["xy"], x="A", y="B", size="G")
    elif st == "bubble_color":
        args.update(sheet_ref=ds["xy"], x="A", y="B", size="G")
    elif st == "colormap_scatter":
        args.update(sheet_ref=ds["xy"], x="A", y="B", color_col="H")
    elif st in ("marginal", "heatmapxy"):
        args.update(sheet_ref=ds["xy"], x="A", y="B")
    elif st in ("pie", "doughnut"):
        args.update(sheet_ref=ds["cat"], x="A", y="B")
    elif st == "radar":
        args.update(sheet_ref=ds["cat"], x="A", y=["B", "C"])
    elif st == "polar":
        args.update(sheet_ref=ds["polar"], theta="A", r="B")
    elif st == "windrose":
        args.update(sheet_ref=ds["wind"], direction="A", speed="B")
    elif r.source == "matrix":
        args.update(matrix=ds["matrix"])
    elif st in ("surface3d", "wireframe3d"):
        args.update(matrix=ds["matrix"])
    elif st == "ternary":
        args.update(sheet_ref=ds["ternary"], x="A", y="B", z="C")
    elif st == "plotxyz":
        args.update(sheet_ref=ds["xyz"], x="A", y="B", z="C")
    else:
        raise AssertionError(f"No test data mapping for recipe {r.key} strategy {st}")
    return args


def test_03_all_57_recipes_render_live_native_graphs(harness: Harness) -> None:
    ds = _make_recipe_datasets(harness)
    harness.ctx["recipe_ds"] = ds

    # Plot catalog via tool matches registry
    cat = harness.data("origin_plot", {"plot_type": "list"})
    assert cat["count"] == len(RECIPES) == 57

    results: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    for key, r in RECIPES.items():
        args = _args_for_recipe(r, ds)
        try:
            res = harness.call_tool("origin_plot", args)
            png_dest = _copy_png(res, key)
            d = res.structured_content or {}
            assert d.get("n_layers", 0) >= 1
            if key == "marginal":
                assert d["n_layers"] == 3, f"marginal expected 3 layers, got {d['n_layers']}"
            results.append({
                "key": key,
                "graph_name": d["graph_name"],
                "n_layers": d["n_layers"],
                "data_sheet_ref": d.get("data_sheet_ref"),
                "png": str(png_dest),
            })
        except Exception as exc:  # noqa: BLE001
            failures.append({"key": key, "error": str(exc)})

    # Bonus: XYZ-grid surface_3d (worksheet XYZ path, not matrix path)
    try:
        res_xyz_surf = harness.call_tool("origin_plot", {
            "plot_type": "surface_3d", "sheet_ref": ds["xyz"], "x": "A", "y": "B", "z": "C", "title": "surface_3d from XYZ",
        })
        _copy_png(res_xyz_surf, "bonus_surface_3d_xyz")
    except Exception as exc:  # noqa: BLE001
        failures.append({"key": "bonus_surface_3d_xyz", "error": str(exc)})

    # Bonus: custom template mode via plot_type='custom' and template-only
    try:
        res_custom = harness.call_tool("origin_plot", {
            "template": "scatter", "sheet_ref": ds["xy"], "x": "A", "y": "B", "title": "custom template scatter",
        })
        _copy_png(res_custom, "bonus_custom_template")
    except Exception as exc:  # noqa: BLE001
        failures.append({"key": "bonus_custom_template", "error": str(exc)})

    # Bonus: grouped box via group column
    try:
        res_gbox = harness.call_tool("origin_plot", {
            "plot_type": "box", "sheet_ref": ds["xy"], "y": "B", "group": "K", "title": "grouped box",
        })
        _copy_png(res_gbox, "bonus_box_indexed")
    except Exception as exc:  # noqa: BLE001
        failures.append({"key": "bonus_box_indexed", "error": str(exc)})

    (REPORT_DIR / "recipes_summary.json").write_text(
        json.dumps({"succeeded": len(results), "failures": failures, "items": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    harness.ctx["recipe_graphs"] = {row["key"]: row["graph_name"] for row in results}
    assert not failures, f"{len(failures)} recipe failures:\n" + "\n".join(f"{f['key']}: {f['error']}" for f in failures)
    assert len(results) == 57

    # All 57 live graphs exist in Origin
    wl = harness.data("origin_list_windows", {"kind": "graph", "limit": 200})
    win_names = {w["name"] for w in (wl.get("items") or wl.get("windows") or [])}
    for key, gname in harness.ctx["recipe_graphs"].items():
        assert gname in win_names, f"{key} graph {gname} not found in Origin graph windows"


def test_04_layout_double_y_inset_merge_link_annotate(harness: Harness) -> None:
    ds = harness.ctx["recipe_ds"]
    # Two clean base graphs for layout tests
    g1 = harness.data("origin_plot", {"plot_type": "line_symbol", "sheet_ref": ds["xy"], "x": "A", "y": "B", "title": "Layout Main"})["graph_name"]
    g2 = harness.data("origin_plot", {"plot_type": "scatter", "sheet_ref": ds["xy"], "x": "A", "y": "C", "title": "Layout Sub2"})["graph_name"]
    g3 = harness.data("origin_plot", {"plot_type": "column", "sheet_ref": ds["xy"], "x": "A", "y": "D", "title": "Layout Sub3"})["graph_name"]
    harness.ctx["layout_graphs"] = [g1, g2, g3]

    # Add curve to layer 1
    r_add = harness.data("origin_add_plot", {"graph_name": g1, "sheet_ref": ds["xy"], "x": "A", "y": "D", "curve_type": "scatter"})
    assert r_add["added_plots"] == 1

    # Double-Y on g1 with data into layer 2
    r_dy = harness.data("origin_graph_layout", {
        "action": "double_y", "graph_name": g1, "sheet_ref": ds["xy"], "x": "A", "y": "D", "curve_type": "l",
    })
    assert r_dy["n_layers"] == 2 and r_dy["new_layer"] == 2
    _copy_png(harness.call_tool("origin_graph_layout", {"action": "link_axes", "graph_name": g1, "source_layer": 1, "target_layers": [2], "x_axis": True, "y_axis": False}), "layout_double_y")

    # Inset on g2
    r_ins = harness.data("origin_graph_layout", {
        "action": "inset", "graph_name": g2, "sheet_ref": ds["xy"], "x": "A", "y": "B",
        "left": 54, "top": 14, "width": 38, "height": 34,
    })
    assert r_ins["n_layers"] == 2 and r_ins["added_plots"] == 1
    shutil.copyfile(r_ins["preview_png"], PNG_DIR / "layout_inset.png")

    # Merge 3 source graphs with keep_source=True and panel labels 'A'
    r_mg = harness.data("origin_graph_layout", {
        "action": "merge", "graphs": [g1, g2, g3], "rows": 1, "cols": 3,
        "keep_source": True, "panel_labels": "A", "xgap": 8,
    })
    g_merged = r_mg["graph_name"]
    assert r_mg["n_layers"] >= 3
    shutil.copyfile(r_mg["preview_png"], PNG_DIR / "layout_merge_3.png")
    assert r_mg["keep_source"] is True
    wl = harness.data("origin_list_windows", {"kind": "graph", "limit": 200})
    names = {w["name"] for w in (wl.get("items") or wl.get("windows") or [])}
    assert {g1, g2, g3, g_merged} <= names, "Source graphs must still exist when keep_source=True"

    # Link axes on merged
    harness.data("origin_graph_layout", {"action": "link_axes", "graph_name": g_merged, "source_layer": 1, "x_axis": True, "y_axis": True})

    # Annotations on g1
    ins_before = harness.data("origin_inspect", {"target": "graph", "name": g1, "preview": False})
    # Get axis range via labtalk or inspect layers
    x1, x2 = 2.0, 6.0
    y1, y2 = 3.0, 6.0
    try:
        gl0 = ins_before["layers"][0]
        xr = gl0.get("x_range") or (gl0.get("axes") or {}).get("x")
        if isinstance(xr, dict) and "from" in xr:
            x1, x2 = xr["from"] + 1, xr["to"] - 1
    except Exception:
        pass
    r_an = harness.data("origin_annotate", {
        "graph_name": g1, "layer": 1, "annotations": [
            {"type": "text", "text": "\\b(\\g(a)\\+(2) phase)", "x": x1, "y": y2, "font_size": 14, "color": "#D62728"},
            {"type": "arrow", "x1": x1, "y1": y2 - 1, "x2": x1 + 1.5, "y2": y2 - 0.5, "color": "#1f77b4", "width": 1.5},
            {"type": "hline", "value": (y1 + y2) / 2, "color": "#2ca02c", "line_style": "dash"},
            {"type": "vline", "value": (x1 + x2) / 2, "color": "#9467bd"},
        ],
    })
    assert r_an["applied_count"] == 4
    shutil.copyfile(r_an["preview_png"], PNG_DIR / "layout_annotations.png")
    harness.ctx["g1"] = g1


def test_05_styling_presets_and_overrides(harness: Harness) -> None:
    ds = harness.ctx["recipe_ds"]
    g = harness.data("origin_plot", {"plot_type": "line_symbol", "sheet_ref": ds["xy"], "x": "A", "y": ["B", "C"], "title": "Style Target"})["graph_name"]
    harness.ctx["style_graph"] = g
    for preset in ("origin_default", "clean", "nature", "acs"):
        r = harness.data("origin_format", {"graph_name": g, "preset": preset, "preview": True})
        assert r["preset"] == preset and r["n_layers_styled"] == 1
        shutil.copyfile(r["preview_png"], PNG_DIR / f"style_{preset}.png")

    r2 = harness.data("origin_format", {
        "graph_name": g, "preset": "nature", "x_title": "Time (s)", "y_title": "Signal \\g(a)",
        "x_from": 0, "x_to": 12, "tick_direction": "in", "line_width": 1.8, "legend": {"frame": False, "font_size": 11},
    })
    assert r2["n_layers_styled"] == 1
    shutil.copyfile(r2["preview_png"], PNG_DIR / "style_nature_custom.png")

    # Per-plot color list must be applied to each curve in order
    r_col = harness.data("origin_format", {"graph_name": g, "plots": {"color": ["#D62728", "#1F77B4"]}})
    assert r_col["layer_results"][0]["plots"]["styled_plots"] == 2
    ins_col = harness.data("origin_inspect", {"target": "graph", "name": g, "preview": False})
    plots_col = ins_col["layers"][0]["plots"]
    assert len(plots_col) >= 2 and plots_col[0]["color_rgb"] != plots_col[1]["color_rgb"]

    # Inspect readbacks show titles and limits
    ins = harness.data("origin_inspect", {"target": "graph", "name": g})
    assert ins["graph_name"] == g


def test_06_fit_and_smooth_accuracy_and_non_destructive(harness: Harness) -> None:
    rng = np.random.default_rng(12345)
    n = 80
    x = np.linspace(0, 10, n)
    y_lin = 2.3 * x + 1.1 + rng.normal(0, 0.15, n)
    y_quad = 1.5 + 2.0 * x + 0.8 * x ** 2 + rng.normal(0, 0.2, n)
    y_gauss = 1.2 + 12.0 * np.exp(-0.5 * ((x - 5.0) / 1.5) ** 2) + rng.normal(0, 0.15, n)
    y_noisy = np.sin(x) + rng.normal(0, 0.35, n)

    d = harness.data("origin_write_data", {
        "columns": [
            {"name": "X", "values": x.round(5).tolist(), "designation": "X"},
            {"name": "Lin", "values": y_lin.round(5).tolist(), "designation": "Y"},
            {"name": "Quad", "values": y_quad.round(5).tolist(), "designation": "Y"},
            {"name": "GaussY", "values": y_gauss.round(5).tolist(), "designation": "Y"},
            {"name": "Noisy", "values": y_noisy.round(5).tolist(), "designation": "Y"},
        ],
        "book_long_name": "FitSmoothData",
    })
    ref = d["sheet_ref"]
    harness.ctx["fit_sheet"] = ref

    # Linear fit
    r_lin = harness.data("origin_fit", {"method": "linear", "sheet_ref": ref, "x": "A", "y": "B"})
    ps = r_lin["parameters"]
    assert ps["Slope"]["value"] == pytest.approx(2.3, abs=0.04)
    assert ps["Intercept"]["value"] == pytest.approx(1.1, abs=0.2)
    assert r_lin["stats"]["r2"] > 0.99
    _copy_png(harness.call_tool("origin_fit", {"method": "linear", "sheet_ref": ref, "x": "A", "y": "B"}), "fit_linear")

    # Single-element y list must behave like a scalar column reference (not a batch wrapper)
    r_lin_list = harness.data("origin_fit", {
        "method": "linear", "sheet_ref": ref, "x": "A", "y": ["B"], "plot": False,
    })
    assert "results" not in r_lin_list and r_lin_list["parameters"]["Slope"]["value"] == pytest.approx(2.3, abs=0.04)

    # Polynomial fit order 2
    r_poly = harness.data("origin_fit", {"method": "polynomial", "order": 2, "sheet_ref": ref, "x": "A", "y": "C"})
    coefs = r_poly["coefficients"]
    assert coefs[0] == pytest.approx(1.5, abs=0.1)
    assert coefs[1] == pytest.approx(2.0, abs=0.05)
    assert coefs[2] == pytest.approx(0.8, abs=0.01)
    assert r_poly["stats"]["r2"] > 0.999
    shutil.copyfile(r_poly["preview_png"], PNG_DIR / "fit_poly.png")

    # Nonlinear Gauss fit (Origin Gauss: y0 + A/(w*sqrt(pi/2))*exp(-2*((x-xc)/w)^2), so w = 2*sigma and A = peak area)
    r_g = harness.data("origin_fit", {
        "method": "nonlinear", "model": "Gauss", "sheet_ref": ref, "x": "A", "y": "D",
        "initial_params": {"xc": 4.8, "w": 3.0, "A": 45.0, "y0": 1.0},
    })
    gp = r_g["parameters"]
    assert gp["xc"]["value"] == pytest.approx(5.0, abs=0.05)
    assert gp["w"]["value"] == pytest.approx(3.0, abs=0.15)
    derived = r_g.get("derived_parameters", {})
    if derived.get("sigma", {}).get("value") is not None:
        assert derived["sigma"]["value"] == pytest.approx(1.5, abs=0.08)
    if derived.get("Height", {}).get("value") is not None:
        assert derived["Height"]["value"] == pytest.approx(12.0, abs=0.4)
    else:
        assert gp["A"]["value"] / (gp["w"]["value"] * (3.14159265 / 2) ** 0.5) == pytest.approx(12.0, abs=0.4)
    assert r_g["stats"]["r2"] > 0.99
    shutil.copyfile(r_g["preview_png"], PNG_DIR / "fit_gauss.png")

    # Fit curve worksheet stays alive for live graph references
    cws_ref = r_g.get("curve_sheet_ref")
    assert cws_ref
    ins_cws = harness.data("origin_inspect", {"target": "worksheet", "name": cws_ref})
    assert ins_cws

    # Model catalog query
    lm = harness.data("origin_fit", {"model": "list", "query": "Gauss"})
    assert lm["count"] >= 1 and any(m["name"] == "Gauss" for m in lm["models"])

    # Smooth: non-destructive default
    before_noisy = harness.data("origin_sheet_ops", {"action": "read", "sheet_ref": ref, "cols": ["E"], "max_rows": 200})["rows"]
    sm = harness.data("origin_smooth", {"sheet_ref": ref, "x": "A", "y": "E", "method": "sg", "npts": 21, "polyorder": 3, "plot": True})
    assert sm["method"] == "sg" and sm.get("in_place") is False
    after_noisy = harness.data("origin_sheet_ops", {"action": "read", "sheet_ref": ref, "cols": ["E"], "max_rows": 200})["rows"]
    assert before_noisy == after_noisy, "in_place=False smooth must not modify original Y column"
    if sm.get("preview_png"):
        shutil.copyfile(sm["preview_png"], PNG_DIR / "smooth_sg.png")

    # Explicit in_place=True must overwrite the target Y column (destructive opt-in)
    sm_ip = harness.data("origin_smooth", {
        "sheet_ref": ref, "x": "A", "y": "E", "method": "sg", "npts": 21, "polyorder": 3, "in_place": True,
    })
    assert sm_ip["in_place"] is True and sm_ip["smoothed_columns"][0]["in_place"] is True
    after_inplace = harness.data("origin_sheet_ops", {"action": "read", "sheet_ref": ref, "cols": ["E"], "max_rows": 200})["rows"]
    assert after_inplace != before_noisy


def _png_width(p: Path) -> int:
    b = p.read_bytes()
    assert b[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">I", b[16:20])[0]


def test_07_export_formats_and_project_guard_and_roundtrip(harness: Harness, tmp_path: Path) -> None:
    g = harness.ctx.get("style_graph") or harness.ctx["recipe_graphs"]["line"]
    out_dir = tmp_path / "exports"

    # Batch PNG width check
    r_png = harness.data("origin_export", {"graph_name": g, "format": "png", "output_dir": str(out_dir), "width": 1200})
    assert r_png["exported_count"] == 1 and r_png["exported"][0]["ok"]
    png_path = Path(r_png["exported"][0]["path"])
    assert _png_width(png_path) == 1200

    # overwrite='rename' preserves old file
    r_png2 = harness.data("origin_export", {"graph_name": g, "format": "png", "output_dir": str(out_dir), "width": 800, "overwrite": "rename"})
    p2 = Path(r_png2["exported"][0]["path"])
    assert p2 != png_path and p2.exists() and png_path.exists()

    # overwrite='skip' skips existing
    r_skip = harness.data("origin_export", {"graph_name": g, "format": "png", "file": str(png_path), "overwrite": "skip"})
    assert r_skip["exported"][0].get("skipped") is True

    # Other formats magic bytes
    magics = {
        "pdf": [b"%PDF"],
        "eps": [b"%!PS"],
        "svg": [b"<?xml", b"<svg", b" "],
        "tif": [b"II*\x00", b"MM\x00*"],
        "jpg": [b"\xff\xd8\xff"],
        "emf": None,  # EMF header record type = 1, check size > 1KB and non-ASCII zero content
    }
    for fmt, prefixes in magics.items():
        res = harness.data("origin_export", {
            "graph_name": g, "format": fmt,
            "file": str(out_dir / f"vector_test_{fmt}.{fmt}"),
            **({"dpi": 200} if fmt in ("tif", "jpg") else {}),
        })
        assert res["exported"][0]["ok"], f"export {fmt} failed: {res}"
        fp = Path(res["exported"][0]["path"])
        b = fp.read_bytes()
        assert len(b) > 500, f"{fmt} file too small: {len(b)}"
        if fmt == "emf":
            assert struct.unpack("<I", b[:4])[0] == 1  # EMR_HEADER record type 1
        elif prefixes and fmt != "svg":
            assert any(b.startswith(m) for m in prefixes), f"{fmt} bad magic: {b[:8]!r}"
        elif fmt == "svg":
            assert b"<svg" in b[:2000]

    # Project save/open roundtrip with unsaved guard
    # Currently project has unsaved changes -> new without discard_unsaved must raise ToolError
    with pytest.raises(ToolError) as ei:
        harness.call_tool("origin_project", {"action": "new"})
    assert "未保存" in str(ei.value) or "save" in str(ei.value).lower()
    # Project still intact after guard raised
    wl = harness.data("origin_list_windows", {"kind": "graph", "limit": 200})
    assert wl["total"] >= 10

    proj_file = tmp_path / "roundtrip.opju"
    r_save = harness.data("origin_project", {"action": "save", "file": str(proj_file)})
    assert proj_file.exists() and proj_file.stat().st_size > 50_000
    assert r_save["file"]

    # Save then new (project now saved & clean or save again) -> new succeeds with save_path
    harness.data("origin_plot", {"plot_type": "line", "sheet_ref": harness.ctx["fit_sheet"], "x": "A", "y": "B", "title": "PostSaveGraph"})
    r_new = harness.data("origin_project", {"action": "new", "save_path": str(tmp_path / "autosaved_before_new.opju")})
    assert r_new["action"] == "new"

    r_open = harness.data("origin_project", {"action": "open", "file": str(proj_file)})
    assert r_open["action"] == "open"
    wl_after = harness.data("origin_list_windows", {"kind": "graph", "limit": 200})
    g_names_after = {w["name"] for w in (wl_after.get("items") or wl_after.get("windows") or [])}
    assert g in g_names_after or harness.ctx["recipe_graphs"]["scatter"] in g_names_after

    save_as_p = tmp_path / "saved_as_copy.opju"
    harness.data("origin_project", {"action": "save_as", "file": str(save_as_p)})
    assert save_as_p.exists() and save_as_p.stat().st_size > 50_000

    # Template search tool works while Origin session is open too
    ts = harness.data("origin_search_templates", {"query": "ternary"})
    assert ts["total"] >= 1
