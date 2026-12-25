"""Probe4: final verification round for error bars with symbols, bubble circles, stacked 100%, fit models."""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from origin_mcp.bridge import OriginBridge  # noqa: E402
from origin_mcp.watchdog import origin_pids  # noqa: E402

OUT_DIR = ROOT / "build" / "probe4_pngs"

STEPS = []


def add(key, code, tmo=60.0):
    STEPS.append((key, code, tmo))


add("setup_p4", r'''
from pathlib import Path
import numpy as np
OUT = Path(r"build/probe4_pngs")
OUT.mkdir(parents=True, exist_ok=True)

def save_gp(gp, key):
    name = gp.name if gp is not None else ""
    gls = [gl for gl in gp]
    n_plots = []
    layers_info = []
    for gl in gls:
        try:
            n_plots.append(len(gl.plot_list()))
        except Exception:
            n_plots.append(-1)
        info = {}
        for axn in ("x", "y"):
            try:
                ax = gl.axis(axn)
                info[axn] = [round(float(ax.sfrom), 3), round(float(ax.sto), 3), int(ax.scale)]
            except Exception:
                info[axn] = None
        layers_info.append(info)
    p = OUT / f"{key}.png"
    try:
        gp.save_fig(str(p), type="png", width=1000, replace=True)
    except Exception as e:
        pass
    return {"name": name, "n_layers": len(gls), "n_plots": n_plots, "layers": layers_info,
            "bytes": p.stat().st_size if p.exists() else 0}

def put(wks, i, vals, lname="", units="", type_code=None):
    try:
        wks.from_list(i, list(vals), lname=lname, units=units)
    except TypeError:
        wks.from_list(i, list(vals), lname=lname)
    if lname:
        wks.set_label(i, lname, "L")
    if units:
        wks.set_label(i, units, "U")
    if type_code is not None:
        wks.obj[i].SetType(int(type_code))

rng = np.random.default_rng(42)
wb = op.new_book("w", lname="P4Data")
wd = wb[0] if hasattr(wb, "__getitem__") else op.find_sheet("w", f"[{wb.name}]1")
t = np.linspace(0, 10, 21)
y1 = (3 + 1.8 * np.sin(1.2 * t)).round(4)
y2 = (5 + 1.5 * np.cos(0.9 * t)).round(4)
y3 = (2.5 + 1.0 * np.sin(2.1 * t + 0.4)).round(4)
put(wd, 0, t.round(3), "Time", "s", 4)
put(wd, 1, y1, "Alpha", "V", 1)
put(wd, 2, y2, "Beta", "V", 1)
put(wd, 3, y3, "Gamma", "V", 1)
put(wd, 4, np.linspace(0.2, 0.5, len(t)).round(3), "ErrY", "", 3)
put(wd, 5, np.linspace(0.15, 0.4, len(t)).round(3), "ErrX", "", 7)
put(wd, 6, (8 + 14 * (0.5 + 0.5 * np.sin(t))).round(2), "SizeV", "", 1)
put(wd, 7, np.linspace(5, 95, len(t)).round(2), "ColorV", "", 1)
C["p4sr"] = wd.lt_range(False)
C["p4book"] = wb.name
RET = {"sr": C["p4sr"]}
''')


add("error_bars_set_o_and_symbols", r'''
sr = C["p4sr"]
out = {}
# Method A: scatter plot + add err columns + set -o / -ox in one LT block in layer context
gp = op.new_graph(template="SCATTER")
gl = gp[0]
p_main = gl.add_plot(f"{sr}!(1,2)", type="s")
p_main.symbol_kind = 2
p_main.symbol_size = 5
# Add Y err col as dataset on same X
gl.add_plot(f"{sr}!(1,5)", type="l")
# Add X err col (plot vs X err so X position matches? set -ox doc example plots C vs same X index: range rc = [Book]!C; range rb = [Book]!B)
gl.add_plot(f"{sr}!({5},{6})", type="l")  # ErrY col 5 vs ErrX? Use bare col range for err dataset
gl.lt_exec(f"range e1 = {sr}!5; range m1 = {sr}!2; set e1 -o m1;")
# Clean extra experimental second error col we added: remove it by deleting last plot if not attached
# Simpler: separate fresh graphs for clean isolated tests below
gp.destroy()

# Clean Y error bars via set -o on scatter:
def make_err_plot(mode):
    g = op.new_graph(template="SCATTER")
    l0 = g[0]
    pm = l0.add_plot(f"{sr}!(1,2)", type="s")
    pm.symbol_kind = 2
    pm.symbol_size = 5
    extra_layers = 0
    if mode in ("y", "xy"):
        l0.add_plot(f"{sr}!(1,5)", type="l")
    if mode in ("x", "xy"):
        # Plot X error column against Y so dataset Y values match? Origin XErr dataset values are X errors attached to plotted Y dataset!
        # Per doc: 'if column B and C displayed as line plots ... set rc -ox rb displays C as X error bars for B' -> C plotted vs its left X (col 1)!
        l0.add_plot(f"{sr}!(1,6)", type="l")
    if mode in ("y", "xy"):
        l0.lt_exec(f"{{range e = {sr}!5; range m = {sr}!2; set e -o m;}}")
    if mode in ("x", "xy"):
        l0.lt_exec(f"{{range ex = {sr}!6; range mx = {sr}!2; set ex -ox mx;}}")
    l0.rescale()
    return save_gp(g, f"seto_{mode}")

for m in ("y", "x", "xy"):
    out[f"seto_{m}"] = make_err_plot(m)

# Method B: plotxy 231 ERRBAR template then turn on symbols on all plots in layer
gp2 = op.new_graph(template="ERRBAR")
gl2 = gp2[0]
# Add via string range (1,2,5) directly to ERRBAR layer (type '?' -> ERRBAR template plot type)
p = gl2.add_plot(f"{sr}!(1,2,5)", type="?")
gl2.rescale()
pls = gl2.plot_list()
for pl in pls:
    try:
        pl.symbol_kind = 2
        pl.symbol_size = 4.5
    except Exception:
        pass
out["errbar_231_str_with_sym"] = save_gp(gp2, "errbar_231_with_sym")
out["errbar_231_str_with_sym"]["n_plot_list"] = len(pls)
RET = out
''')


add("bubbles_and_stacked100_and_groupbar", r'''
sr = C["p4sr"]
out = {}

# Contiguous stage for X,Y,Size and X,Y,Size,Color
wb = op.new_book("w", lname="P4Bub")
ws = op.find_sheet("w", f"[{wb.name}]1")
wd = op.find_sheet("w", C["p4sr"])
t = wd.to_list(0); y1 = wd.to_list(1); sz = wd.to_list(6); cv = wd.to_list(7)
put(ws, 0, t, "Time", "s", 4)
put(ws, 1, y1, "Alpha", "V", 1)
put(ws, 2, sz, "SizeV", "", 1)
put(ws, 3, cv, "ColorV", "", 1)
bsr = ws.lt_range(False)

# 193 bubble template + scatter template on (1,2:3) with circle + transparency
for tpl in ("bubble", "scatter"):
    gp = op.new_graph(template=tpl)
    gl = gp[0]
    # Use plotxy 193 into this graph layer? Or add_plot string range type=193 via gl.add_plot(..., type=193)!
    # add_plot type accepts int -> _plot_type passes int directly to AddPlotFromString!
    p = gl.add_plot(f"{bsr}!(1,2:3)", type=193)
    if p is not None:
        p.set_cmd("-k 2")
        p.transparency = 25
    gl.rescale()
    out[f"bubble_193_{tpl}_add"] = save_gp(gp, f"bubble_193_{tpl}_add")

# plotxy 193 + bubble template then style circle on all plots
gps_before = [g.name for g in op.pages("g")]
po.LT_execute(f"plotxy iy:={bsr}!(1,2:3) plot:=193 rescale:=1 ogl:=[<new template:=bubble>]")
newn = [n for n in [g.name for g in op.pages("g")] if n not in gps_before]
if newn:
    gpb = op.find_graph(newn[0])
    glb = gpb[0]
    for pl in glb.plot_list():
        pl.set_cmd("-k 2")
        pl.transparency = 25
    glb.rescale()
    out["bubble_193_plotxy_bubble_circle"] = save_gp(gpb, "bubble_193_plotxy_circle")

# 194 (size & color same column) on (1,2:3) into bubblecmap template
gp = op.new_graph(template="bubblecmap")
gl = gp[0]
p = gl.add_plot(f"{bsr}!(1,2:3)", type=194)
if p is not None:
    p.set_cmd("-k 2")
    p.transparency = 20
gl.rescale()
out["bubble_194_bubblecmap"] = save_gp(gp, "bubble_194_bubblecmap")

# 248 (size & color separate XYYY): stage X, Y, Size, Color contiguous -> (1,2:4) works only if range 2:4 is 3 Ys
wb4 = op.new_book("w", lname="P4Bub4")
ws4 = op.find_sheet("w", f"[{wb4.name}]1")
put(ws4, 0, t, "Time", "s", 4)
put(ws4, 1, y1, "Alpha", "V", 1)
put(ws4, 2, sz, "SizeV", "", 1)
put(ws4, 3, cv, "ColorV", "", 1)
s4 = ws4.lt_range(False)
gp = op.new_graph(template="colormapped")
gl = gp[0]
p = gl.add_plot(f"{s4}!(1,2:4)", type=248)
if p is not None:
    p.set_cmd("-k 2")
    p.transparency = 20
gl.rescale()
out["bubble_248_colormapped"] = save_gp(gp, "bubble_248_colormapped")

# 100% stacked col/bar: 213 into StackColP, 216 into StackBarP
sr_main = C["p4sr"]
for key, pid, tpl in [("stack100_col_213_StackColP", 213, "StackColP"), ("stack100_bar_216_StackBarP", 216, "StackBarP")]:
    gp = op.new_graph(template=tpl)
    gl = gp[0]
    # plot into gl via gl.lt_exec plotxy with ogl:=gl
    gl.lt_exec(f"plotxy iy:={sr_main}!(1,2:4) plot:={pid} rescale:=1 ogl:=[<{gl.name}>]1" if False else f"plotxy iy:={sr_main}!(1,2:4) plot:={pid} rescale:=1 ogl:={gl.lt_range()}")
    gl.rescale()
    out[key] = save_gp(gp, key)

# Grouped horizontal bar 187 into BAR or BARCHART
for tpl in ("bar", "BARCHART"):
    gp = op.new_graph(template=tpl)
    gl = gp[0]
    gl.lt_exec(f"plotxy iy:={sr_main}!(1,2:4) plot:=187 rescale:=1 ogl:={gl.lt_range()}")
    gl.rescale()
    out[f"grouped_bar_187_{tpl}"] = save_gp(gp, f"grouped_bar_187_{tpl}")

# Multi-line with layer -g group + auto color increment + legend update
gp = op.new_graph(template="LINESYMB")
gl = gp[0]
for cy in (2, 3, 4):
    gl.add_plot(f"{sr_main}!(1,{cy})", type="y")
gl.rescale()
gl.lt_exec("layer -g;")
try:
    gl.lt_exec("legendupdate dest:=layer update:=reconstruct;")
except Exception:
    pass
out["multiline_grouped_layer_g"] = save_gp(gp, "multiline_grouped_layer_g")
RET = out
''')


add("windrose_calm0", r'''
wb = op.new_book("w", lname="P4Wind")
ww = op.find_sheet("w", f"[{wb.name}]1")
import numpy as np
rng = np.random.default_rng(9)
base = rng.choice(np.array([0, 45, 90, 135, 180, 225, 270, 315], dtype=float), size=400)
dirs = np.mod(base + rng.normal(0, 10, 400), 360.0).round(1)
spd = np.clip(rng.gamma(3, 3, 400), 0.5, 30).round(2)
put(ww, 0, dirs, "Direction", "deg", 4)
put(ww, 1, spd, "Speed", "m/s", 1)
ww.activate()
po.LT_execute(f"win -a {wb.name};")
sr = ww.lt_range(False)
before = [g.name for g in op.pages("g")]
r = po.LT_execute(f"plot_windrose iy:={sr}!(1,2) labels:=1 calm:=0")
newn = [n for n in [g.name for g in op.pages("g")] if n not in before]
out = {"ret": str(r), "n_new": len(newn)}
if newn:
    gp = op.find_graph(newn[0])
    out.update(save_gp(gp, "windrose_calm0"))
RET = out
''')


add("nlfit_boltz_voigt_and_poly_check", r'''
from originpro.analysis import NLFit
import json
wb = op.new_book("w", lname="P4Fit")
wf = op.find_sheet("w", f"[{wb.name}]1")
import numpy as np
rng = np.random.default_rng(3)
x = np.linspace(0, 10, 80)
# Boltzmann sigmoid: y0 + (A-y0)/(1+exp((x-x0)/dx)) or Origin Boltzmann: A2 + (A1-A2)/(1+exp((x-x0)/dx))
y_b = 2 + (20 - 2) / (1 + np.exp((x - 5) / 0.8)) + rng.normal(0, 0.15, len(x))
# Voigt-ish peak
y_v = 1.0 + 8.0 / (1 + ((x - 4.5) / 0.7) ** 2) + rng.normal(0, 0.05, len(x))
put(wf, 0, x.round(4), "X", "", 4)
put(wf, 1, y_b.round(5), "YB", "", 1)
put(wf, 2, y_v.round(5), "YV", "", 1)
src_book = wb.name
out = {}
for fname, col in [("Boltzmann", 1), ("Voigt", 2)]:
    try:
        nl = NLFit(fname)
        nl.set_data(wf, 0, col)
        nl.fit()
        rep, cur = nl.report(autoupdate=False)
        nr = nl.result()
        pnames = [k[2:] for k in nr if k.startswith("n_")]
        ps = {p: {"value": nr.get(p), "error": nr.get("e_" + p)} for p in pnames}
        cs = op.find_sheet("w", str(cur).rstrip("!"))
        npts = len(cs.to_list(0)) if cs is not None else 0
        out[fname] = {"fitstatus": nr.get("fitstatus"), "params": ps, "n_curve": npts, "r2": nr.get("cod")}
        for rgs in (rep, cur):
            sh = op.find_sheet("w", str(rgs).rstrip("!"))
            if sh is not None and sh.name != wf.name and sh.get_book().name == src_book:
                sh.destroy()
    except Exception as e:
        out[fname] = {"err": str(e)[:200]}

# Poly formula check relaxed tolerance
wbc = op.new_book("w", lname="P4PolyOut")
wc = op.find_sheet("w", f"[{wbc.name}]1")
put(wc, 0, [0.0] * 50, "FX", "", 4)
put(wc, 1, [0.0] * 50, "FY", "", 1)
sr_f = wf.lt_range(False)
oy = f"{wc.lt_range(False)}!(1,2)"
rpf = po.LT_execute(f"fitpoly iy:={sr_f}!(1,2) polyorder:=3 coef:=pc3 N:=pn3 RSqCOD:=pr3 oy:={oy}")
xs_o = wc.to_list(0); ys_o = wc.to_list(1)
coef = [float(session._po().LT_evaluate(f"pc3[{i}]")) for i in range(1, 5)]
diffs = [abs((coef[0] + coef[1]*x_ + coef[2]*x_**2 + coef[3]*x_**3) - y_) for x_, y_ in zip(xs_o, ys_o)]
out["fitpoly_formula_max_abs_err"] = max(diffs)
out["fitpoly_r2"] = float(session._po().LT_evaluate("pr3"))
out["fitpoly_N"] = float(session._po().LT_evaluate("pn3"))
RET = out
''')


async def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    before = origin_pids()
    bridge = OriginBridge(worker_script=str(ROOT / "scripts" / "probe_worker.py"))
    results = {}
    try:
        await bridge.call("connect", {"mode": "new", "visible": True}, timeout=150.0)
        for i, (key, code, tmo) in enumerate(STEPS, 1):
            t0 = time.time()
            try:
                r = await bridge.call("eval", {"code": code}, timeout=tmo)
                e = {"ok": True, "elapsed": round(time.time() - t0, 2), "ret": r.get("ret")}
                if r.get("origin_dialogs"):
                    e["origin_dialogs"] = r["origin_dialogs"]
                results[key] = e
                print(f"[{i}/{len(STEPS)}] {key} OK {e['elapsed']}s dialogs={len(e.get('origin_dialogs', []))}", flush=True)
            except Exception as exc:  # noqa: BLE001
                results[key] = {"ok": False, "error": str(getattr(exc, "message", exc))[:800], "hint": str(getattr(exc, "hint", ""))[-800:]}
                print(f"[{i}/{len(STEPS)}] {key} FAIL -> {results[key]['error'][:250]}", flush=True)
            (ROOT / "build" / "probe4_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        await bridge.call("eval", {"code": "RET = session.close_owned(confirm=True)"}, timeout=40.0)
    finally:
        await bridge.aclose()
    await asyncio.sleep(2.5)
    print("Leaked:", sorted(p for p in origin_pids() if p not in before), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
