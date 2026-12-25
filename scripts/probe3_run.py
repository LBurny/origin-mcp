"""Probe3: targeted verification using explicit range strings, rescale(), and single-string set_cmd."""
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

RESULTS = ROOT / "build" / "probe3_results.json"
P3_DIR = ROOT / "build" / "probe3_pngs"

STEPS: list[tuple[str, str, float]] = []


def add(key, code, timeout=60.0):
    STEPS.append((key, code, timeout))


add("init_helpers_and_data", r'''
from pathlib import Path
OUT = Path(r"build/probe3_pngs")
OUT.mkdir(parents=True, exist_ok=True)

# Override graph name listing to include embedded report graphs
def gnames():
    out = []
    try:
        out = [g.name for g in op.pages("g")]
    except Exception:
        pass
    try:
        for g in op.graph_list(inc_embed=True):
            if g.name not in out:
                out.append(g.name)
    except Exception:
        pass
    return out

def save_gp(gp, key):
    name = gp.name if gp is not None else ""
    gls = [gl for gl in gp]
    n_plots, layers_info = [], []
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
        for lname, k in [("xb", "xt"), ("yl", "yt")]:
            try:
                lb = gl.label(lname)
                info[k] = lb.text if lb else ""
            except Exception:
                info[k] = ""
        try:
            lg = gl.label("legend")
            info["legend"] = lg.text if lg else None
        except Exception:
            info["legend"] = None
        layers_info.append(info)
    png_path = OUT / f"{key}.png"
    err1 = None
    try:
        gp.save_fig(str(png_path), type="png", width=1000, replace=True)
    except Exception as e:
        err1 = str(e)
    px, nbytes = None, 0
    if png_path.exists():
        nbytes = png_path.stat().st_size
        raw = png_path.read_bytes()
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            import struct
            px = list(struct.unpack(">II", raw[16:24]))
    return {"name": name, "n_layers": len(gls), "n_plots": n_plots, "layers": layers_info,
            "png": key + ".png", "px": px, "bytes": nbytes, "save_err": err1}

def run_plotxy(iy, pid, tpl=None, extra="", ctx=None):
    ogl = f"ogl:=[<new template:={tpl}>]" if tpl else "ogl:=[<new>]"
    scr = f"plotxy iy:={iy} plot:={pid} rescale:=1 {ogl} {extra}"
    before = set(gnames())
    try:
        r = ctx.lt_exec(scr) if ctx is not None else po.LT_execute(scr)
    except Exception as e:
        r = f"ERR: {e}"
    newn = [n for n in gnames() if n not in before]
    gps = [op.find_graph(n) for n in newn if op.find_graph(n) is not None]
    return gps, r, scr

def run_lt_all(script, ctx=None):
    before = set(gnames())
    b0 = set(bnames())
    try:
        r = ctx.lt_exec(script) if ctx is not None else po.LT_execute(script)
    except Exception as e:
        r = f"ERR: {e}"
    newn = [n for n in gnames() if n not in before]
    nb = [b for b in bnames() if b not in b0]
    gps = [op.find_graph(n) for n in newn if op.find_graph(n) is not None]
    return gps, r, script, nb

import numpy as np
rng = np.random.default_rng(123)

# w_d: clean positive multi-series XY + errors + size + color
wb = op.new_book("w", lname="P3Main")
wd = get_wks(wb, 0)
t = np.linspace(0, 12, 25)
y1 = 3.0 + 1.8 * np.sin(1.2 * t)
y2 = 5.0 + 1.5 * np.cos(0.9 * t)
y3 = 2.5 + 1.0 * np.sin(2.1 * t + 0.4)
put(wd, 0, t.round(4), "Time", "s", 4)
put(wd, 1, y1.round(4), "Alpha", "V", 1)
put(wd, 2, y2.round(4), "Beta", "V", 1)
put(wd, 3, y3.round(4), "Gamma", "V", 1)
put(wd, 4, np.linspace(0.2, 0.5, len(t)).round(3), "ErrA", "", 3)
put(wd, 5, np.full(len(t), 0.25).round(3), "ErrX", "", 7)
put(wd, 6, (10 + 15 * (0.5 + 0.5 * np.sin(t))).round(2), "Mag", "", 1)
put(wd, 7, np.linspace(5, 95, len(t)).round(2), "IndexC", "", 1)
C["wd"] = sheet_ref(wd)

# w_yonly: 3 pure Y columns NO X column on sheet
wby = op.new_book("w", lname="P3YOnly")
wy = get_wks(wby, 0)
put(wy, 0, rng.normal(10, 2, 50).round(3), "NormalA", "", 1)
put(wy, 1, rng.normal(15, 3, 50).round(3), "NormalB", "", 1)
put(wy, 2, rng.uniform(2, 22, 50).round(3), "UniformC", "", 1)
C["wy"] = sheet_ref(wy)

# w_tern, w_pol, w_xyz, m_im: recreate small clean versions
wbp = op.new_book("w", lname="P3Polar")
wp = get_wks(wbp, 0)
th = np.linspace(0, 360, 73)
put(wp, 0, th, "Theta", "deg", 4)
put(wp, 1, (2 + 1.2 * np.cos(np.deg2rad(th))).round(4), "Radius", "", 1)
C["wp"] = sheet_ref(wp)

wbt = op.new_book("w", lname="P3Tern")
wt = get_wks(wbt, 0)
raw = rng.dirichlet([2, 2, 2], size=40) * 100
put(wt, 0, raw[:, 0].round(2), "A", "%", 4)
put(wt, 1, raw[:, 1].round(2), "B", "%", 1)
put(wt, 2, raw[:, 2].round(2), "C", "%", 1)
C["wt"] = sheet_ref(wt)

RET = {"wd": C["wd"], "wy": C["wy"]}
''', 60.0)


add("line_spline_step_scatter_symbol_drop", r'''
sr = C["wd"]
out = {}
# line + spline + step via p.set_cmd single-string, with gl.rescale()
for key, tmpl, extra_cmd in [
    ("line_ok", "LINE", None),
    ("spline_ok", "LINE", "-l 9"),
    ("bspline_ok", "LINE", "-l 8"),
    ("step_horz_ok", "LINE", "-l 11"),
    ("step_vert_ok", "LINE", "-l 12"),
]:
    gp = op.new_graph(template=tmpl)
    gl = gp[0]
    p = gl.add_plot(f"{sr}!(1,2)", type="l")
    if extra_cmd:
        p.set_cmd(extra_cmd)
    gl.rescale()
    gl.axis("x").title = "Time (s)"
    gl.axis("y").title = "Signal (V)"
    # Read back connect via get command
    po.LT_execute(f"range __rr={p.lt_range()}; get __rr -l __conn;")
    conn = float(po.LT_evaluate("__conn"))
    d = save_gp(gp, key)
    d["connect_get"] = conn
    out[key] = d

# Multi-line via string range loop + rescale
gp = op.new_graph(template="LINE")
gl = gp[0]
for cy in (2, 3, 4):
    gl.add_plot(f"{sr}!(1,{cy})", type="l")
gl.rescale()
gl.axis("x").title = "Time (s)"
out["multi_line_str_range"] = save_gp(gp, "multi_line_str_range")

# Scatter with open circle via set_cmd single strings + symbol props
gp = op.new_graph(template="SCATTER")
gl = gp[0]
p = gl.add_plot(f"{sr}!(1,2)", type="s")
p.set_cmd("-k 2")
p.set_cmd("-kf 1")
p.symbol_size = 6
p.set_cmd("-kh 1.2")
gl.rescale()
out["scatter_open_circle_ok"] = save_gp(gp, "scatter_open_circle_ok")
out["scatter_open_circle_ok"]["symbol_readback"] = {"kind": p.symbol_kind, "size": p.symbol_size, "interior": p.symbol_interior}

# Drop lines (-lv 1 vertical drop lines) on scatter
gp = op.new_graph(template="SCATTER")
gl = gp[0]
p = gl.add_plot(f"{sr}!(1,2)", type="s")
p.symbol_size = 5
p.set_cmd("-lv 1")
gl.rescale()
out["drop_line_ok"] = save_gp(gp, "drop_line_ok")

# Lollipop template with string range + rescale
gp = op.new_graph(template="Lollipop")
gl = gp[0]
p = gl.add_plot(f"{sr}!(1,2)", type="?")
gl.rescale()
out["lollipop_ok"] = save_gp(gp, "lollipop_ok")

# Area single + multi via add_plot + rescale
gp = op.new_graph(template="AREA")
gl = gp[0]
gl.add_plot(f"{sr}!(1,2)", type="?")
gl.rescale()
out["area_single_ok"] = save_gp(gp, "area_single_ok")
RET = out
''')


add("error_bars_explicit", r'''
sr = C["wd"]
out = {}
# Y error bar: plotxy 231 (X, Y, YErr) = cols (1,2,5)
gps, r, scr = run_plotxy(f"{sr}!(1,2,5)", 231, "ERRBAR")
out["eb_y_231"] = {"found": len(gps)}
if gps:
    gps[0][0].rescale()
    out["eb_y_231"].update(save_gp(gps[0], "eb_y_231"))

# Y error bar via add_plot string range into ERRBAR template
gp = op.new_graph(template="ERRBAR")
gl = gp[0]
p = gl.add_plot(f"{sr}!(1,2,5)", type="?")
gl.rescale()
out["eb_y_add_str"] = save_gp(gp, "eb_y_add_str")

# X error bar 233: (X, Y, XErr) = (1, 2, 6)
gps2, r2, scr2 = run_plotxy(f"{sr}!(1,2,6)", 233, "ERRBAR")
out["eb_x_233"] = {"found": len(gps2)}
if gps2:
    gps2[0][0].rescale()
    out["eb_x_233"].update(save_gp(gps2[0], "eb_x_233"))

# XY error bar 255: try (X, Y, XErr, YErr) = (1,2,6,5) and (X, Y, YErr, XErr) = (1,2,5,6)
for key, rngs in [("eb_xy_255_1265", f"{sr}!(1,2,6,5)"), ("eb_xy_255_1256", f"{sr}!(1,2,5,6)")]:
    gps3, r3, scr3 = run_plotxy(rngs, 255, "ERRBAR")
    out[key] = {"found": len(gps3)}
    if gps3:
        for g in gps3:
            for l in g:
                l.rescale()
        out[key].update(save_gp(gps3[0], key))
RET = out
''')


add("box_and_violin_yonly_syntaxes", r'''
sr = C["wy"]
out = {}
# Pure Y range syntax tests on BOX 206
for tag, rngs in [
    ("colon_parens", f"{sr}!(2:3)"),  # sanity control (wrong expected)
    ("col_fn_colon", f"{sr}!col(1):col(3)"),
    ("bare_colon", f"{sr}!1:3"),
    ("comma_123", f"{sr}!(1,2,3)"),
]:
    gps, r, scr = run_plotxy(rngs, 206, "BOX")
    out[f"box_{tag}"] = {"found": len(gps), "script": scr}
    if gps:
        gps[0][0].rescale()
        out[f"box_{tag}"].update(save_gp(gps[0], f"box_{tag}"))

# add_plot per single-col range string into BOX/Violin/ViolinBox/ViolinData/HalfViolin
for tpl in ["BOX", "Violin", "ViolinBox", "ViolinData", "HalfViolin", "ViolinQuartile"]:
    gp = op.new_graph(template=tpl)
    gl = gp[0]
    for c in (1, 2, 3):
        p = gl.add_plot(f"{sr}!col({c})", type="?")
    gl.rescale()
    out[f"{tpl}_add_col_str"] = save_gp(gp, f"{tpl}_add_str")
    # Also plotxy 230 with col(1):col(3)
    gps2, r2, scr2 = run_plotxy(f"{sr}!col(1):col(3)", 230, tpl)
    if gps2:
        gps2[0][0].rescale()
        out[f"{tpl}_230_colcolon"] = save_gp(gps2[0], f"{tpl}_230_cc")
RET = out
''', 120.0)


add("stacked_explicit_ids_and_noncontig_xy", r'''
sr = C["wd"]
out = {}
# Explicit stack IDs with positive data: 213 col stack, 216 bar stack, 214 area stack
for key, pid, tpl in [
    ("stack_col_213", 213, "StackColumn"),
    ("stack_bar_216", 216, "STACKBAR"),
    ("stack_area_214", 214, "StackArea"),
    ("group_col_230_grouped", 230, "Grouped"),
    ("multi_col_203", 203, "COLUMN"),
]:
    gps, r, scr = run_plotxy(f"{sr}!(1,2:4)", pid, tpl)
    if gps:
        gps[0][0].rescale()
        out[key] = save_gp(gps[0], key)
    else:
        out[key] = {"found": 0, "script": scr}

# Also StackColumn via add_plot string ranges loop + rescale
gp = op.new_graph(template="StackColumn")
gl = gp[0]
for cy in (2, 3, 4):
    gl.add_plot(f"{sr}!(1,{cy})", type="?")
gl.rescale()
out["stack_col_add_loop_rescale"] = save_gp(gp, "stack_col_add_loop")

# Non-contiguous multi-Y: pair-list ((1,2),(1,4)) and LabTalk range union
gps2, r2, scr2 = run_plotxy(f"{sr}!((1,2),(1,4))", 200, "LINE")
out["noncontig_pairlist_line"] = {"found": len(gps2), "script": scr2}
if gps2:
    gps2[0][0].rescale()
    out["noncontig_pairlist_line"].update(save_gp(gps2[0], "noncontig_pairlist_line"))

# Histogram stacked pure Y cols col(1):col(3) on wy
sry = C["wy"]
for key, rngs in [("histstack_colcolon", f"{sry}!col(1):col(3)"), ("histstack_barecolon", f"{sry}!1:3")]:
    gps3, r3, scr3 = run_plotxy(rngs, 219, "HistStacked")
    out[key] = {"found": len(gps3)}
    if gps3:
        gps3[0][0].rescale()
        out[key].update(save_gp(gps3[0], key))
RET = out
''')


add("bubble_colormap_floatbar_via_contiguous_or_dataset", r'''
sr = C["wd"]
out = {}
# Contiguous staging sheets with proper long names
wb = op.new_book("w", lname="P3Stage")
ws = get_wks(wb, 0)
wd = op.find_sheet("w", sr)
t = wd.to_list(0); y1 = wd.to_list(1); mag = wd.to_list(6); colv = wd.to_list(7)
put(ws, 0, t, "Time", "s", 4)
put(ws, 1, y1, "Alpha", "V", 1)
put(ws, 2, mag, "Mag", "", 1)
put(ws, 3, colv, "IndexC", "", 1)
# Low/high for floating bar
lo = [a - 0.8 for a in y1]
hi = [b + 0.5 for b in wd.to_list(2)]
put(ws, 4, lo, "Low", "", 1)
put(ws, 5, hi, "High", "", 1)
bsr = sheet_ref(ws)

for key, pid, tpl, rngs in [
    ("bubble_193_contig_default", 193, None, f"{bsr}!(1,2:3)"),
    ("bubble_193_contig_scatter_tpl", 193, "scatter", f"{bsr}!(1,2:3)"),
    ("bubble_194_contig", 194, None, f"{bsr}!(1,2:3)"),
    ("colormap_247_contig", 247, None, f"{bsr}!(1,2:4)"),  # X,Y,size? Use dedicated colormap cols below
]:
    gps, r, scr = run_plotxy(rngs, pid, tpl)
    out[key] = {"found": len(gps), "script": scr}
    if gps:
        gps[0][0].rescale()
        out[key].update(save_gp(gps[0], key))

# Dedicated X,Y,Color contiguous 3 cols -> colormap 247 on !(1,2:3)
wb2 = op.new_book("w", lname="P3CM")
ws2 = get_wks(wb2, 0)
put(ws2, 0, t, "Time", "s", 4)
put(ws2, 1, y1, "Alpha", "V", 1)
put(ws2, 2, colv, "IndexC", "", 1)
cmsr = sheet_ref(ws2)
for key, pid, tpl in [("cmap_247_123", 247, None), ("cmap_247_colormapped_tpl", 247, "colormapped")]:
    gps, r, scr = run_plotxy(f"{cmsr}!(1,2:3)", pid, tpl)
    out[key] = {"found": len(gps)}
    if gps:
        gps[0][0].rescale()
        out[key].update(save_gp(gps[0], key))

# Bubble via plain scatter + set -z 101 (adjacent Y/size: size immediately right of Y on ws: cols 2=Y, 3=Mag adjacent!)
gp = op.new_graph(template="SCATTER")
gl = gp[0]
p = gl.add_plot(f"{bsr}!(1,2)", type="s")
p.symbol_kind = 2
# Map size to next column right (-z 101): use set on plot dataset via p.set_cmd? set_cmd runs 'set rr -z ...'
p.set_cmd("-z 101")
# Scale symbol sizes bigger via symbol size factor or size multiplier
try:
    p.symbol_size = 25  # test if setting size resets mapping -> check PNG!
except Exception:
    pass
gl.rescale()
out["bubble_set_dash_z_101"] = save_gp(gp, "bubble_set_z101")

# Floating bar 207 with X, Low, High contiguous: make clean 3-col sheet X,Low,High
wb3 = op.new_book("w", lname="P3FB")
ws3 = get_wks(wb3, 0)
put(ws3, 0, t, "Time", "s", 4)
put(ws3, 1, lo, "Low", "", 1)
put(ws3, 2, hi, "High", "", 1)
fbsr = sheet_ref(ws3)
for key, rngs in [("fb_207_123", f"{fbsr}!(1,2:3)"), ("fb_207_123comma", f"{fbsr}!(1,2,3)")]:
    gps, r, scr = run_plotxy(rngs, 207, "FLOATBAR")
    out[key] = {"found": len(gps), "script": scr}
    if gps:
        gps[0][0].rescale()
        out[key].update(save_gp(gps[0], key))
RET = out
''')


add("worksheet_active_xfs_windrose_kde_marginal_heatmapxy", r'''
out = {}
# Windrose: activate worksheet and select columns, then run plot_windrose / plot_windrose -r
wb_wr = op.new_book("w", lname="P3Wind")
ww = get_wks(wb_wr, 0)
import numpy as np
rng = np.random.default_rng(9)
base = rng.choice(np.array([0, 45, 90, 135, 180, 225, 270, 315], dtype=float), size=400)
dirs = np.mod(base + rng.normal(0, 10, 400), 360.0).round(1)
spd = np.clip(rng.gamma(3, 3, 400), 0.5, 30).round(2)
put(ww, 0, dirs, "Direction", "deg", 4)
put(ww, 1, spd, "Speed", "m/s", 1)
wsr = sheet_ref(ww)

# Activate worksheet window and select 2 cols
ww.activate()
po.LT_execute(f"win -a {ww.get_book().name};")
# Find exact selection command syntax via trying candidates
sel_tries = {}
for s in ["wks -s 1 2;", "wks -s (1,2);", "wks -s col(1) col(2);", "wks.sel=1;"]:
    try:
        r = po.LT_execute(s)
        sel_tries[s] = str(r)
    except Exception as e:
        sel_tries[s] = "ERR:" + str(e)[:50]
out["wind_sel_tries"] = sel_tries

for tag, cmd in [
    ("wr_xf_active_iy", f"plot_windrose iy:={wsr}!(1,2) labels:=1"),
    ("wr_xf_sel_noiy", "plot_windrose labels:=1"),
    ("wr_xf_minus_r2", f"plot_windrose -r 2 iy:={wsr}!(1,2) labels:=1"),
]:
    ww.activate()
    gps, r, scr, nb = run_lt_all(cmd)
    out[tag] = {"ret": str(r), "n_graphs": len(gps), "new_books": nb, "script": scr}
    if gps:
        out[tag].update(save_gp(gps[0], tag))

# KDE2 with worksheet active
ww2 = op.find_sheet("w", C["wd"])
ww2.activate()
for tag, cmd in [
    ("kde2_cont_active", f"plot_kde2 iy:={C['wd']}!(1,2) plot:=contour points:=60"),
    ("kde2_img_active", f"plot_kde2 iy:={C['wd']}!(1,2) plot:=image points:=60"),
    ("kde2_img_kdIMAGE_tpl", f"plot_kde2 iy:={C['wd']}!(1,2) plot:=image points:=60 template:=kdIMAGE"),
]:
    ww2.activate()
    gps, r, scr, nb = run_lt_all(cmd)
    out[tag] = {"ret": str(r), "n_graphs": len(gps), "new_books": nb}
    if gps:
        out[tag].update(save_gp(gps[0], tag))
    elif nb:
        # find sheets in new books for heatmap/KDE matrix
        shs = []
        for bn in nb:
            bk = op.find_book("w", bn)
            if bk is not None:
                for sh in bk:
                    shs.append((sh.name, sh.cols, sh.rows))
        out[tag]["new_book_sheets"] = shs

# plot_heatmapxy with worksheet active
for shp in ["hex", "rect"]:
    ww2.activate()
    gps, r, scr, nb = run_lt_all(f"plot_heatmapxy iy:={C['wd']}!(1,2) shape:={shp} stats:=count")
    out[f"heatmapxy_{shp}_active"] = {"ret": str(r), "n_graphs": len(gps), "new_books": nb}
    if gps:
        out[f"heatmapxy_{shp}_active"].update(save_gp(gps[0], f"heatmapxy_{shp}_act"))

# Marginal plot with worksheet active
ww2.activate()
gps, r, scr, nb = run_lt_all(f"plot_marginal iy:={C['wd']}!(1,2) type:=scatter top:=hist right:=hist")
out["marginal_active"] = {"ret": str(r), "n_graphs": len(gps), "new_books": nb}
if gps:
    out["marginal_active"].update(save_gp(gps[0], "marginal_active"))
RET = out
''', 120.0)


add("hexbin_templates_and_density", r'''
sr = C["wd"]
out = {}
# Hexbin via add_plot into Hexbin template with string range (230)
for key, mode in [("hexbin_add_into_tpl", "add"), ("hexbin_plotxy_xy_range_201_then_hex", "p136_xy")]:
    pass
# plotxy 230 Hexbin on (1,2) produced 1 plot earlier -> inspect at 2D with larger N random cloud
wb = op.new_book("w", lname="P3HexData")
wh = get_wks(wb, 0)
import numpy as np
rng = np.random.default_rng(5)
xh = rng.normal(0, 1, 2000)
yh = 0.6 * xh + rng.normal(0, 0.8, 2000)
put(wh, 0, xh.round(4), "HX", "", 4)
put(wh, 1, yh.round(4), "HY", "", 1)
hsr = sheet_ref(wh)
gps, r, scr = run_plotxy(f"{hsr}!(1,2)", 230, "Hexbin")
out["hexbin_230_gauss"] = {"found": len(gps)}
if gps:
    gps[0][0].rescale()
    out["hexbin_230_gauss"].update(save_gp(gps[0], "hexbin_230_gauss"))

# DensityDots on gaussian cloud
gp = op.new_graph(template="DensityDots")
gp[0].add_plot(f"{hsr}!(1,2)", type="?")
gp[0].rescale()
out["densitydots_gauss"] = save_gp(gp, "densitydots_gauss")

# BinnedScatter XF (plot_binnedscatter) with worksheet active
wh.activate()
gps2, r2, scr2, nb2 = run_lt_all(f"plot_binnedscatter iy:={hsr}!(1,2) stats:=count dest:=graph")
out["binnedscatter_xf"] = {"ret": str(r2), "n_graphs": len(gps2), "new_books": nb2}
if gps2:
    out["binnedscatter_xf"].update(save_gp(gps2[0], "binnedscatter_xf"))
RET = out
''')


add("styling_margins_labels_lines_legend_refline", r'''
sr = C["wd"]
gp = op.new_graph(template="LINE")
gl = gp[0]
gl.add_plot(f"{sr}!(1,2)", type="l")
gl.add_plot(f"{sr}!(1,3)", type="l")
gl.rescale()
gl.axis("x").title = "Time (s)"
gl.axis("y").title = "Signal (V)"

res = {}
# Test bottom/left/top margin geometry properties on layer
geom_init = {}
for pr in ("left", "top", "width", "height", "bottom", "right"):
    try:
        geom_init[pr] = gl.obj.GetNumProp(pr)
    except Exception:
        geom_init[pr] = None
res["geom_init"] = geom_init

# Apply nice publication styling: box, inward ticks, grid, axis font size 12, title size 15
gl.obj.SetNumProp("x.showAxes", 3)
gl.obj.SetNumProp("y.showAxes", 3)
gl.obj.SetNumProp("tickstyle", 2)  # inward (major+minor in)
gl.obj.SetNumProp("x.minorTicks", 4)
gl.obj.SetNumProp("y.minorTicks", 4)
gl.obj.SetNumProp("x.showGrids", 1)
gl.obj.SetNumProp("y.showGrids", 1)
gl.obj.SetNumProp("x.grid.majorType", 2)  # dash
gl.obj.SetNumProp("y.grid.majorType", 2)
gl.obj.SetNumProp("x.thickness", 1.5)
gl.obj.SetNumProp("y.thickness", 1.5)
gl.obj.SetNumProp("x.label.pt", 12)
gl.obj.SetNumProp("y.label.pt", 12)
gl.lt_exec('layer.x.label.font = font("Arial"); layer.y.label.font = font("Arial");')
# Title font size via xb.fsize = 15
gl.label("xb").set_float("fsize", 15)
gl.label("yl").set_float("fsize", 15)

# Read layer geometry after setting explicit margins via LabTalk layer.left etc.
# Find how to increase bottom space: try SetNumProp('bottom', 18) -> check GetNumProp('height'/'top')
try:
    gl.obj.SetNumProp("bottom", 18.0)
except Exception as e:
    res["bottom_set_err"] = str(e)
geom_after = {}
for pr in ("left", "top", "width", "height", "bottom", "right"):
    try:
        geom_after[pr] = gl.obj.GetNumProp(pr)
    except Exception:
        geom_after[pr] = None
res["geom_after_set_bottom_18"] = geom_after
# Also try layarrange single-layer margins via layer -m? Use laysetpos XF? Check layer margin via 'layer -b'?
# Simpler: set layer top and height explicitly so bottom margin = 18% of page: top:=14 height:=68 (14+68=82 -> 18% bottom margin)
for pr, val in [("left", 13.0), ("top", 10.0), ("width", 82.0), ("height", 72.0)]:
    try:
        gl.obj.SetNumProp(pr, val)
    except Exception:
        pass
geom_set = {pr: gl.obj.GetNumProp(pr) for pr in ("left", "top", "width", "height")}
res["geom_explicit_set"] = geom_set

# Legend: move to right inside, test frame/background
leg = gl.label("legend")
res["leg_init_pos"] = [leg.get_float("x1"), leg.get_float("y1")]
leg.set_float("x1", 9.5)
leg.set_float("y1", 6.2)
leg.set_float("fsize", 11)
res["leg_pos_after"] = [leg.get_float("x1"), leg.get_float("y1")]
# Check candidate border/background props via GetNumProp non-None
leg_props = {}
for pr in ["background", "bordercolor", "borderwidth", "bkg", "transparency", "fsize", "color"]:
    try:
        v = leg.get_float(pr)
        if v is not None:
            leg_props[pr] = v
    except Exception:
        pass
res["leg_nonnull_props"] = leg_props

# Text label bold via rich text \b() and candidate props
lbl = gl.add_label("Peak A", 5.0, 5.8)
cand_bold = {}
for pr in ["bold", "fontbold", "b", "weight", "fontweight", "fsize", "font", "color", "background", "bordercolor", "linewidth"]:
    v = lbl.get_float(pr)
    if v is not None:
        cand_bold[pr] = v
lbl.text = r"\b(Bold Peak) A"
lbl.set_float("fsize", 14)
lbl.color = "#D62728"
res["label_bold_cands"] = cand_bold

# Line in scale coords: set attach=0 explicitly!
ln = gl.add_line(1.0, 6.5, 10.0, 5.8)
res["ln_init_attach"] = ln.get_int("attach")
ln.set_int("attach", 0)
ln.set_float("x1", 1.0); ln.set_float("y1", 6.5); ln.set_float("x2", 10.0); ln.set_float("y2", 5.8)
ln.width = 2.0  # linewidth prop
ln.set_int("linetype", 1)  # dashed
ln.set_int("arrowendshape", 2)
ln.set_float("color", float(po.LT_evaluate("color(0,120,60)")))
res["ln_coords_after"] = {pr: ln.get_float(pr) for pr in ("x1", "y1", "x2", "y2", "linewidth", "linetype", "arrowendshape", "attach")}

out_png = save_gp(gp, "style_final_combo")
res["combo_plot"] = out_png

# Test addline XF in LAYER context (gl.lt_exec and po.LT_execute after gl.activate())
def addline_test(tval):
    g = op.new_graph(template="LINE")
    l0 = g[0]
    l0.add_plot(f"{sr}!(1,2)", type="l")
    l0.rescale()
    def cnt():
        try:
            return int(l0.obj.GraphObjects.Count)
        except Exception:
            return -1
    c0 = cnt()
    l0.activate()
    r1 = l0.lt_exec(f"addline type:={tval} value:=3.5 color:=color(200,0,0) style:=dash;")
    c1 = cnt()
    return {"type": tval, "c0": c0, "c1": c1, "plot": save_gp(g, f"refline_type{tval}")}

res["addline_layer_t0"] = addline_test(0)
res["addline_layer_t1"] = addline_test(1)
RET = res
''')


add("fit_extra_and_poly_curve", r'''
from originpro.analysis import LinearFit, NLFit
import json
wb = op.new_book("w", lname="P3Fit")
wf = get_wks(wb, 0)
import numpy as np
rng = np.random.default_rng(21)
x = np.linspace(0.5, 10, 60)
y_exp = 3.0 * np.exp(-x / 2.2) + 1.2 + rng.normal(0, 0.06, len(x))
y_lor = 4.0 / (1 + ((x - 4.5) / 1.1) ** 2) + 0.5 + rng.normal(0, 0.05, len(x))
put(wf, 0, x.round(4), "XF", "", 4)
put(wf, 1, y_exp.round(5), "ExpDecay", "", 1)
put(wf, 2, y_lor.round(5), "LorentzPeak", "", 1)
sr = sheet_ref(wf)
out = {}

# 1. LinearFit fix_slope test
try:
    lr = LinearFit()
    lr.set_data(wf, 0, 1)
    lr.fix_slope(0.0)  # fix slope = 0 -> pure mean intercept model
    rep, cur = lr.report()
    rr = lr.result()
    out["lr_fix_slope_0"] = {"slope": rr.get("Parameters", {}).get("Slope"), "intercept": rr.get("Parameters", {}).get("Intercept")}
    # clean up temp sheets
    for rgs in (rep, cur):
        sh = op.find_sheet("w", str(rgs).rstrip("!"))
        if sh is not None and sh.name != wf.name and sh.get_book().name == wb.name:
            sh.destroy()
except Exception as e:
    out["lr_fix_err"] = str(e)

# 2. NLFit ExpDec1 on exponential data
try:
    nl = NLFit("ExpDec1")
    nl.set_data(wf, 0, 1)
    nl.fit()
    rep, cur = nl.report(autoupdate=False)
    nr = nl.result()
    n_names = [k[2:] for k in nr if k.startswith("n_")]
    params = {p: {"value": nr.get(p), "error": nr.get("e_" + p), "fixed": nr.get("f_" + p)} for p in n_names}
    cs = op.find_sheet("w", str(cur).rstrip("!"))
    curve = None
    if cs is not None:
        cx, cy = cs.to_list(0), cs.to_list(1)
        curve = {"n": len(cx), "x0": cx[0], "xlast": cx[-1], "y0": cy[0], "ylast": cy[-1]}
    out["nlfit_expdec1"] = {"func": nr.get("func"), "fitstatus": nr.get("fitstatus"), "params": params, "stats": {k: nr.get(k) for k in ("cod", "adjr", "rmse", "chisqr", "ssr", "dof", "niter", "pts")}, "curve": curve, "derived_keys": [k for k in nr if k.startswith("ndp_")]}
    for rgs in (rep, cur):
        sh = op.find_sheet("w", str(rgs).rstrip("!"))
        if sh is not None and sh.name != wf.name and sh.get_book().name == wb.name:
            sh.destroy()
except Exception as e:
    import traceback
    out["nlfit_exp_err"] = traceback.format_exc(limit=3)

# 3. Smoke-test other built-in FDF names non-modally
model_results = {}
for fname in ["Lorentz", "GaussAmp", "Boltzman", "Logistic", "DoseResp", "Hill", "MichaelisMenten"]:
    try:
        nl = NLFit(fname)
        col = 2 if fname in ("Lorentz", "Hill", "MichaelisMenten") else 1
        nl.set_data(wf, 0, col)
        nl.fit()
        rep, cur = nl.report(autoupdate=False)
        nr = nl.result()
        pnames = [k[2:] for k in nr if k.startswith("n_")]
        model_results[fname] = {"ok": True, "fitstatus": nr.get("fitstatus"), "func": nr.get("func"), "params": pnames, "n_curve_pts": None}
        cs = op.find_sheet("w", str(cur).rstrip("!"))
        if cs is not None:
            model_results[fname]["n_curve_pts"] = len(cs.to_list(0))
        for rgs in (rep, cur):
            sh = op.find_sheet("w", str(rgs).rstrip("!"))
            if sh is not None and sh.name != wf.name and sh.get_book().name == wb.name:
                sh.destroy()
    except Exception as e:
        model_results[fname] = {"ok": False, "err": str(e)[:120]}
out["model_smoke"] = model_results

# 4. fitpoly explicit oy into new curve book/range
try:
    before_books = set(bnames())
    # Create dedicated 2-col curve book to receive oy XY
    wbc = op.new_book("w", lname="PolyCurveOut")
    wc = get_wks(wbc, 0)
    wbc.cols = 2
    put(wc, 0, [0.0]*60, "FitX", "", 4)
    put(wc, 1, [0.0]*60, "FitY", "", 1)
    oy_s = f"{sheet_ref(wc)}!(1,2)"
    script = f"fitpoly iy:={sr}!(1,2) polyorder:=3 coef:=pc3 N:=pn3 AdjRSq:=padj3 RSqCOD:=pr3 oy:={oy_s}"
    rpf = po.LT_execute(script)
    coef = [round(float(session._po().LT_evaluate(f"pc3[{i}]")), 5) for i in range(1, 5)]
    xs_o = [float(v) for v in wc.to_list(0)]
    ys_o = [float(v) for v in wc.to_list(1)]
    # Check formula match at sample indices: c0 + c1*x + c2*x^2 + c3*x^3
    idx = [0, 10, 30]
    pred = [coef[0] + coef[1]*xs_o[i] + coef[2]*xs_o[i]**2 + coef[3]*xs_o[i]**3 for i in idx]
    actual = [ys_o[i] for i in idx]
    out["fitpoly_explicit_curve"] = {"ret": str(rpf), "coef": coef, "r2": float(session._po().LT_evaluate("pr3")), "xs_head": xs_o[:4], "n_pts": len(xs_o), "formula_matches_y": all(abs(p - a) < 1e-6 for p, a in zip(pred, actual)), "oy_rows": wc.rows}
    # Also test fitpoly default oy (no oy arg) -> where does curve go?
    b1 = set(bnames())
    wfc_cols_before = wf.cols
    rpf2 = po.LT_execute(f"fitpoly iy:={sr}!(1,2) polyorder:=2 coef:=pc2 RSqCOD:=pr2b")
    out["fitpoly_default_oy"] = {"ret": str(rpf2), "wf_cols_before": wfc_cols_before, "wf_cols_after": wf.cols, "new_books": [b for b in bnames() if b not in b1], "c0": float(session._po().LT_evaluate("pc2[1]")), "c2": float(session._po().LT_evaluate("pc2[3]")), "r2": float(session._po().LT_evaluate("pr2b"))}
except Exception as e:
    import traceback
    out["fitpoly_err"] = traceback.format_exc(limit=3)

RET = out
''', 120.0)


add("export_project_clean_and_saveas", r'''
from pathlib import Path
out = {}
wd = op.find_sheet("w", C["wd"])
gp = op.new_graph(template="LINE")
gp[0].add_plot(f"{C['wd']}!(1,2)", type="l")
gp[0].rescale()
out["png_width_check"] = save_gp(gp, "export_probe")

exp_dir = Path(r"build/probe3_exports")
exp_dir.mkdir(parents=True, exist_ok=True)
for fmt in ["png", "pdf", "svg", "emf", "eps", "tif"]:
    p = exp_dir / f"g1.{fmt}"
    if p.exists():
        p.unlink()
    kw = {"type": fmt, "replace": True}
    if fmt in ("png", "tif"):
        kw["width"] = 1600
    try:
        gp.save_fig(str(p), **kw)
    except Exception as e:
        out[f"savefig_{fmt}_err"] = str(e)
    out[f"savefig_{fmt}"] = {"exists": p.exists(), "bytes": p.stat().st_size if p.exists() else 0}

# Check PNG 1600 width pixels
import struct
raw = (exp_dir / "g1.png").read_bytes()
out["png_1600_px"] = list(struct.unpack(">II", raw[16:24])) if len(raw) > 24 else None

# Save project .opju via op.save and open via op.open(file, readonly=False, asksave=False)
opju = exp_dir / "p3proj.opju"
if opju.exists():
    opju.unlink()
r_save = op.save(str(opju))
out["op_save"] = {"ret": str(r_save), "exists": opju.exists(), "bytes": opju.stat().st_size if opju.exists() else 0}
r_open = op.open(str(opju), readonly=False, asksave=False)
out["op_open"] = {"ret": str(r_open), "wd_found": op.find_sheet("w", C["wd"]) is not None}

# Status fields check
st = session.status()
out["session_status"] = {k: st.get(k) for k in ("connected", "visible", "is_modified", "project_name", "project_dir", "window_counts") if k in st}

# Test export DPI option: expgraph -sw with tr1 width & resolution
p_dpi = exp_dir / "g_dpi.png"
script = f'expGraph -sw type:=png path:="{exp_dir}" filename:="g_dpi" overwrite:=replace tr1.Unit:=2 tr1.Width:=1200 tr1.Res:=300;'
gp.lt_exec(script)
out["expgraph_dpi_try"] = {"exists": p_dpi.exists(), "bytes": p_dpi.stat().st_size if p_dpi.exists() else 0}
RET = out
''', 120.0)


async def main() -> int:
    P3_DIR.mkdir(parents=True, exist_ok=True)
    before = origin_pids()
    bridge = OriginBridge(worker_script=str(ROOT / "scripts" / "probe_worker.py"))
    results = {}
    try:
        st = await bridge.call("connect", {"mode": "new", "visible": True}, timeout=150.0)
        print("Connected pid", st.get("origin_pid"), flush=True)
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
                results[key] = {"ok": False, "error": str(getattr(exc, "message", exc))[:600], "hint": str(getattr(exc, "hint", ""))[-800:]}
                print(f"[{i}/{len(STEPS)}] {key} FAIL -> {results[key]['error'][:180]}", flush=True)
            RESULTS.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            await bridge.call("eval", {"code": "RET = session.close_owned(confirm=True)"}, timeout=40.0)
        except Exception as e:  # noqa: BLE001
            print("close err:", e, flush=True)
    finally:
        await bridge.aclose()
    await asyncio.sleep(2.5)
    leaked = sorted(p for p in origin_pids() if p not in before)
    print("Leaked Origin PIDs:", leaked, flush=True)
    print("Done, failed steps:", [k for k, v in results.items() if not v.get("ok")], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
