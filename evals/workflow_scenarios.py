"""End-to-end scientific plotting workflow scenarios driven via origin-mcp tools.

Creates real, live, interactively editable Origin projects (.opju) plus exported
publication files (PNG/PDF/SVG/TIF) that you can open in OriginPro GUI afterwards
and continue editing interactively.

Safety: Runs in ONE dedicated `mode='new'` Origin instance created by this script.
Each scenario starts with `origin_project(action='new', discard_unsaved=True)` on
THIS dedicated test instance only (never touches pre-existing user Origin windows).
At teardown only that dedicated owned Origin is closed cleanly.

Usage:
    uv run python evals/workflow_scenarios.py [--out build/workflow_outputs]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from origin_mcp.bridge import OriginBridge
from origin_mcp.server import create_server
from origin_mcp.watchdog import origin_pids

ROOT = Path(__file__).resolve().parent.parent


async def call_tool(server: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    res = await server.call_tool(name, args)
    if res.structured_content is None:
        raise RuntimeError(f"{name} failed or returned no structured content: {res.content}")
    return res.structured_content


async def fresh_project(server: Any, out_dir: Path, name: str) -> Path:
    await call_tool(server, "origin_project", {"action": "new", "discard_unsaved": True})
    return out_dir / f"{name}.opju"


async def scenario_1_peak_fit(server: Any, out: Path) -> dict[str, Any]:
    rng = np.random.default_rng(202612)
    x = np.linspace(420, 580, 161)
    y = 120 + 820 * np.exp(-0.5 * ((x - 503.4) / 9.5) ** 2) + 35 * np.exp(-0.5 * ((x - 535.0) / 6.0) ** 2) + rng.normal(0, 18, len(x))
    yerr = np.full(len(x), 18.0)

    d = await call_tool(server, "origin_write_data", {
        "columns": [
            {"name": "Wavenumber", "values": x.round(3).tolist(), "designation": "X", "units": "cm-1"},
            {"name": "Intensity", "values": y.round(2).tolist(), "designation": "Y", "units": "a.u."},
            {"name": "SD", "values": yerr.tolist(), "designation": "YErr"},
        ],
        "book_long_name": "Raman_Peak",
    })
    sref = d["sheet_ref"]

    p = await call_tool(server, "origin_plot", {
        "plot_type": "errorbar_y", "sheet_ref": sref, "x": "A", "y": "B", "y_err": "C",
        "x_title": "Wavenumber (cm\\+(-1))", "y_title": "Intensity (a.u.)", "title": "Raman Peak + Gauss Fit",
    })
    gname = p["graph_name"]

    fit = await call_tool(server, "origin_fit", {
        "method": "nonlinear", "model": "Gauss", "sheet_ref": sref, "x": "A", "y": "B",
        "initial_params": {"y0": 100, "xc": 503, "w": 20, "A": 8000},
        "bounds": {"xc": [480, 520], "w": [1, 60]}, "graph_name": gname, "keep_curve": True, "plot": True, "preview": False,
    })
    await call_tool(server, "origin_format", {
        "graph_name": gname, "preset": "nature", "x_title": "Wavenumber (cm\\+(-1))", "y_title": "Intensity (a.u.)", "preview": True,
    })
    await call_tool(server, "origin_annotate", {
        "graph_name": gname, "annotations": [
            {"type": "vline", "value": float(fit["parameters"]["xc"]["value"]), "color": "#d62728", "line_style": "dash"},
            {"type": "text", "text": f"Gauss Fit\nx\\-(c) = {fit['parameters']['xc']['value']:.2f} cm\\+(-1)\nR\\+(2) = {fit['stats']['r2']:.4f}",
             "x": 515, "y": float(max(y)) * 0.85, "font_size": 12, "color": "#333333"},
        ],
    })

    exp_png = await call_tool(server, "origin_export", {"graph_name": gname, "format": "png", "output_dir": str(out), "width": 2000})
    exp_pdf = await call_tool(server, "origin_export", {"graph_name": gname, "format": "pdf", "output_dir": str(out)})
    proj_path = out / "scenario1_raman_gauss_fit.opju"
    await call_tool(server, "origin_project", {"action": "save_as", "file": str(proj_path)})

    assert proj_path.exists() and Path(exp_png["exported"][0]["path"]).exists() and Path(exp_pdf["exported"][0]["path"]).exists()
    assert fit["parameters"]["xc"]["value"] is not None and abs(fit["parameters"]["xc"]["value"] - 503.4) < 1.5
    return {
        "scenario": "raman_gauss_fit",
        "graph": gname,
        "fit_xc": fit["parameters"]["xc"]["value"],
        "r2": fit["stats"]["r2"],
        "curve_sheet_ref": fit.get("curve_sheet_ref"),
        "project": str(proj_path),
    }


async def scenario_2_multipanel(server: Any, out: Path) -> dict[str, Any]:
    rng = np.random.default_rng(42)
    x = np.linspace(0, 10, 80)
    d = await call_tool(server, "origin_write_data", {
        "columns": [
            {"name": "X", "values": x.round(3).tolist(), "designation": "X"},
            {"name": "Cond1", "values": (2 * np.exp(-x / 4) + rng.normal(0, 0.08, 80)).round(3).tolist(), "designation": "Y"},
            {"name": "Cond2", "values": (1.5 * np.exp(-x / 6) + rng.normal(0, 0.08, 80)).round(3).tolist(), "designation": "Y"},
            {"name": "Cond3", "values": (1.2 * np.exp(-x / 8) + rng.normal(0, 0.08, 80)).round(3).tolist(), "designation": "Y"},
            {"name": "Group", "values": [["A", "B"][i % 2] for i in range(80)], "designation": "Group"},
        ],
        "book_long_name": "MultiPanelData",
    })
    sref = d["sheet_ref"]

    graphs = []
    specs = [
        {"plot_type": "line", "x": "A", "y": ["B", "C"], "title": "Kinetics"},
        {"plot_type": "scatter", "x": "B", "y": "C", "title": "Correlation"},
        {"plot_type": "histogram", "y": ["B"], "title": "Distribution"},
        {"plot_type": "box", "y": ["B", "C", "D"], "title": "Comparison"},
    ]
    for sp in specs:
        r = await call_tool(server, "origin_plot", {"sheet_ref": sref, "preview": True, **sp})
        graphs.append(r["graph_name"])

    mg = await call_tool(server, "origin_graph_layout", {
        "action": "merge", "graphs": graphs, "rows": 2, "cols": 2,
        "keep_source": True, "panel_labels": "A", "xgap": 8, "ygap": 8, "left": 10, "bottom": 12, "top": 6, "right": 5,
    })
    gmg = mg["graph_name"]
    await call_tool(server, "origin_format", {"graph_name": gmg, "preset": "clean", "preview": True})

    exp_png = await call_tool(server, "origin_export", {"graph_name": gmg, "format": "png", "output_dir": str(out), "dpi": 300})
    exp_tif = await call_tool(server, "origin_export", {"graph_name": gmg, "format": "tif", "output_dir": str(out), "dpi": 600})
    proj_path = out / "scenario2_multipanel_2x2.opju"
    await call_tool(server, "origin_project", {"action": "save_as", "file": str(proj_path)})

    assert Path(exp_png["exported"][0]["path"]).exists() and Path(exp_tif["exported"][0]["path"]).exists()
    # Verify source graphs preserved
    wl = await call_tool(server, "origin_list_windows", {"kind": "graph", "limit": 50})
    gnames = {w["name"] for w in wl["items"]}
    assert set(graphs) <= gnames and gmg in gnames
    return {"scenario": "multipanel_2x2", "merged_graph": gmg, "n_layers": mg["n_layers"], "source_graphs": graphs, "project": str(proj_path)}


async def scenario_3_3d_heatmaps(server: Any, out: Path) -> dict[str, Any]:
    mx = np.linspace(0, 10, 30)[None, :]
    my = np.linspace(0, 8, 26)[:, None]
    z = (np.exp(-((mx - 3.2) ** 2 + (my - 3.0) ** 2) / 4.0) + 0.85 * np.exp(-((mx - 7.2) ** 2 + (my - 5.2) ** 2) / 3.0)).round(5)
    dm = await call_tool(server, "origin_write_matrix", {"data": z.tolist(), "name": "SurfaceField", "x_range": [0, 10], "y_range": [0, 8]})
    mref = dm["matrix_ref"]

    names = []
    for pt in ("heatmap", "contour", "surface_3d"):
        r = await call_tool(server, "origin_plot", {"plot_type": pt, "matrix": mref, "title": f"3D Demo {pt}"})
        names.append(r["graph_name"])

    exports = []
    for g in names:
        r = await call_tool(server, "origin_export", {"graph_name": g, "format": "png", "output_dir": str(out), "width": 1600})
        exports.extend(e["path"] for e in r["exported"] if e.get("ok"))
        r_pdf = await call_tool(server, "origin_export", {"graph_name": g, "format": "svg", "output_dir": str(out)})
        exports.extend(e["path"] for e in r_pdf["exported"] if e.get("ok"))

    proj_path = out / "scenario3_heatmap_contour_3d.opju"
    await call_tool(server, "origin_project", {"action": "save_as", "file": str(proj_path)})
    assert proj_path.exists() and all(Path(p).exists() for p in exports)
    return {"scenario": "heatmap_contour_surface3d", "graphs": names, "exports_count": len(exports), "project": str(proj_path)}


async def scenario_4_specialty_polar_ternary(server: Any, out: Path) -> dict[str, Any]:
    rng = np.random.default_rng(99)
    dirs = rng.uniform(0, 360, 300)
    speeds = rng.gamma(2.5, 2.2, 300)
    th = np.linspace(0, 350, 36)
    r_vals = 4 + 2.5 * np.cos(np.radians(3 * th)) + 1.0 * np.sin(np.radians(5 * th))
    comps = rng.dirichlet([3, 3, 3], size=50) * 100.0

    d = await call_tool(server, "origin_write_data", {
        "columns": [
            {"name": "WindDir", "values": dirs.round(2).tolist(), "designation": "X"},
            {"name": "WindSpd", "values": speeds.round(2).tolist(), "designation": "Y"},
            {"name": "Theta", "values": th.round(2).tolist(), "designation": "Y"},
            {"name": "Radius", "values": r_vals.round(3).tolist(), "designation": "Y"},
            {"name": "CA", "values": comps[:, 0].round(2).tolist(), "designation": "X"},
            {"name": "CB", "values": comps[:, 1].round(2).tolist(), "designation": "Y"},
            {"name": "CC", "values": comps[:, 2].round(2).tolist(), "designation": "Y"},
        ],
        "book_long_name": "SpecialtyData",
    })
    sref = d["sheet_ref"]

    specs = [
        {"plot_type": "windrose", "sheet_ref": sref, "direction": "A", "speed": "B"},
        {"plot_type": "polar_line", "sheet_ref": sref, "theta": "C", "r": "D"},
        {"plot_type": "ternary", "sheet_ref": sref, "x": "E", "y": "F", "z": "G"},
    ]
    graphs = []
    for sp in specs:
        r = await call_tool(server, "origin_plot", {**sp, "preview": True})
        graphs.append(r["graph_name"])

    exported = await call_tool(server, "origin_export", {"graph_names": graphs, "format": "png", "output_dir": str(out), "width": 1400})
    proj_path = out / "scenario4_windrose_polar_ternary.opju"
    await call_tool(server, "origin_project", {"action": "save_as", "file": str(proj_path)})
    assert exported["exported_count"] == 3 and proj_path.exists()
    return {"scenario": "windrose_polar_ternary", "graphs": graphs, "project": str(proj_path)}


async def main_async(out_dir: Path) -> None:
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pre_pids = set(origin_pids())
    import os
    os.environ["ORIGIN_MCP_MODE"] = "new"
    bridge = OriginBridge()
    server = create_server(bridge=bridge)
    results = []
    t0 = time.time()
    try:
        st = await bridge.call("session.action", {"action": "connect", "mode": "new", "visible": True}, timeout=180.0)
        print(f"Workflow scenarios running in dedicated Origin pid={st['origin_pid']} (pre-existing pids: {sorted(pre_pids)})")

        for label, fn in [
            ("Scenario 1: Raman peak Gauss fit + annotate + export", scenario_1_peak_fit),
            ("Scenario 2: 2x2 multi-panel layout + clean preset + TIF export", scenario_2_multipanel),
            ("Scenario 3: Matrix heatmap / contour / 3D surface + PNG/SVG export", scenario_3_3d_heatmaps),
            ("Scenario 4: Windrose / polar line / ternary specialty plots", scenario_4_specialty_polar_ternary),
        ]:
            ts = time.time()
            print(f"\n>>> {label} ...", flush=True)
            res = await fn(server, out_dir)
            res["seconds"] = round(time.time() - ts, 1)
            results.append(res)
            print(f"    OK in {res['seconds']}s: {res['project']}", flush=True)

        (out_dir / "scenarios_summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nAll 4 workflow scenarios succeeded in {round(time.time() - t0, 1)}s.")
        print(f"Outputs (open .opju in Origin GUI to interactively edit native graphs): {out_dir}")
    finally:
        try:
            await bridge.call("session.close_owned", {"confirm": True}, timeout=60.0)
        except Exception as exc:
            print("close_owned note:", exc)
        await bridge.aclose()
        os.environ.pop("ORIGIN_MCP_MODE", None)
        await asyncio.sleep(1.5)
        assert set(origin_pids()) == pre_pids, f"Origin processes leaked/missing: now={origin_pids()}, pre={pre_pids}"


def main() -> None:
    p = argparse.ArgumentParser(description="Run origin-mcp end-to-end workflow scenarios and produce .opju projects")
    p.add_argument("--out", default=str(ROOT / "build" / "workflow_outputs"), help="Output directory for .opju and exported images")
    args = p.parse_args()
    asyncio.run(main_async(Path(args.out)))


if __name__ == "__main__":
    main()
