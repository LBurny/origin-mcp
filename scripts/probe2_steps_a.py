"""Probe2 steps A: setup datasets + 2D Cartesian, bar/column, hist, pie, polar, radar recipes."""
from __future__ import annotations


def steps_a() -> list[tuple[str, str, float]]:
    S: list[tuple[str, str, float]] = []

    S.append(("setup_env", r"""
import math, struct, json, traceback
from pathlib import Path
import numpy as np
import originpro as op
from originpro.config import po

OUT = Path(r"build/probe2_pngs")
OUT.mkdir(parents=True, exist_ok=True)
C = {}

def gnames():
    try:
        return [g.name for g in op.pages("g")]
    except Exception:
        try:
            return [p.GetName() for p in po.GetGraphPages()]
        except Exception:
            return []

def bnames():
    try:
        return [b.name for b in op.pages("w")]
    except Exception:
        return []

def save_gp(gp, key):
    name = ""
    try:
        name = gp.name
    except Exception:
        pass
    gls = [gl for gl in gp]
    n_plots = []
    layers_info = []
    for gl in gls:
        try:
            n_plots.append(len(gl.plot_list()))
        except Exception:
            n_plots.append(-1)
        info = {}
        for ax_name in ("x", "y"):
            try:
                ax = gl.axis(ax_name)
                info[ax_name] = [round(float(ax.sfrom), 4), round(float(ax.sto), 4), int(ax.scale)]
            except Exception:
                info[ax_name] = None
            try:
                info[ax_name + "_title"] = str(gl.axis(ax_name).title)
            except Exception:
                pass
        try:
            leg = gl.label("legend")
            info["legend"] = (leg.text if leg else None)
        except Exception:
            info["legend"] = None
        layers_info.append(info)
    png_path = OUT / f"{key}.png"
    err1 = None
    try:
        gp.save_fig(str(png_path), type="png", width=1000, replace=True)
    except Exception as e:
        err1 = str(e)
    if not png_path.exists() or png_path.stat().st_size < 100:
        try:
            gp.lt_exec(f'expGraph -sw type:=png path:="{OUT}" filename:="{key}" overwrite:=replace tr1.Unit:=2 tr1.Width:=1000;')
        except Exception as e:
            err1 = str(err1) + " | " + str(e)
    px = None
    nbytes = png_path.stat().st_size if png_path.exists() else 0
    if nbytes >= 24:
        raw = png_path.read_bytes()
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            px = list(struct.unpack(">II", raw[16:24]))
    return {"name": name, "n_layers": len(gls), "n_plots": n_plots, "layers": layers_info[:4],
            "png": key + ".png", "px": px, "bytes": nbytes, "save_err": err1}

def put(wks, i, vals, lname="", units="", type_code=None):
    try:
        wks.from_list(i, list(vals), lname=lname, units=units)
    except TypeError:
        wks.from_list(i, list(vals), lname=lname)
    if lname:
        try:
            wks.set_label(i, lname, "L")
        except Exception:
            pass
    if units:
        try:
            wks.set_label(i, units, "U")
        except Exception:
            pass
    if type_code is not None:
        wks.obj[i].SetType(int(type_code))

def get_wks(wb, idx=0):
    return op.find_sheet("w", f"[{wb.name}]{idx+1}")

def sheet_ref(wks):
    return wks.lt_range(False)

def col_ref(wks, col1):
    return f"{wks.lt_range(False)}!col({col1})"

def run_lt_graphs(script, ctx=None):
    before = set(gnames())
    try:
        if ctx is not None:
            r = ctx.lt_exec(script)
        else:
            r = po.LT_execute(script)
    except Exception as e:
        r = f"ERR: {e}"
    newn = [n for n in gnames() if n not in before]
    gps = []
    for n in newn:
        g = op.find_graph(n)
        if g is not None:
            gps.append(g)
    return gps, r, script

def run_plotxy(iy, pid, tpl=None, extra="", ctx=None):
    ogl = f"ogl:=[<new template:={tpl}>]" if tpl else "ogl:=[<new>]"
    script = f"plotxy iy:={iy} plot:={pid} rescale:=1 {ogl} {extra}"
    return run_lt_graphs(script, ctx=ctx)

def first_gp(gps, fallback_active=True):
    if gps:
        return gps[0]
    if fallback_active:
        try:
            return op.find_graph("")
        except Exception:
            return None
    return None

RET = {"new_graph_sig_ok": True, "op_new_book": hasattr(op, "new_book")}
""", 60.0))

    S.append(("create_datasets", r"""
import numpy as np
rng = np.random.default_rng(42)

# 1. w_xy: X (Time), Y1,Y2,Y3 (Signal A/B/C), YErr (Err), XErr, Size, ColorVal, GroupCat
wb_xy = op.new_book("w", lname="XYProbe")
w_xy = get_wks(wb_xy, 0)
t = np.linspace(0.0, 10.0, 31)
y1 = np.sin(t) * 2.0 + 0.4 * np.cos(2.7 * t) + rng.normal(0, 0.22, len(t)) + 2.0
y2 = np.cos(t * 0.9) * 1.6 + 0.15 * t + rng.normal(0, 0.2, len(t)) + 1.0
y3 = 0.6 * np.sin(1.8 * t + 0.5) + 0.1 * t + rng.normal(0, 0.15, len(t)) - 1.0
err = np.linspace(0.2, 0.45, len(t)).round(3)
put(w_xy, 0, t.round(3), "Time", "s", 4)
put(w_xy, 1, y1.round(4), "Signal A", "V", 1)
put(w_xy, 2, y2.round(4), "Signal B", "V", 1)
put(w_xy, 3, y3.round(4), "Signal C", "V", 1)
put(w_xy, 4, err, "StdErr", "V", 3)
put(w_xy, 5, np.full(len(t), 0.06).round(4), "XErr", "s", 7)
put(w_xy, 6, (12 + 25 * (0.5 + 0.5 * np.sin(1.5 * t))).round(2), "Size", "", 1)
put(w_xy, 7, np.linspace(5, 95, len(t)).round(2), "ColorVal", "", 1)
put(w_xy, 8, ["Ctrl" if i % 2 == 0 else "Treat" for i in range(len(t))], "Condition", "", 5)
# Floating bar low/high cols 9, 10
lo = np.minimum(y1, y2) - 0.3
hi = np.maximum(y1, y2) + 0.3
put(w_xy, 9, lo.round(3), "Low", "", 1)
put(w_xy, 10, hi.round(3), "High", "", 1)
C["w_xy"] = sheet_ref(w_xy)

# 2. w_cat: 5 categories with clean values for pie/doughnut/radar
wb_cat = op.new_book("w", lname="CatProbe")
w_cat = get_wks(wb_cat, 0)
put(w_cat, 0, ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"], "Category", "", 5)
put(w_cat, 1, [12.0, 25.0, 18.0, 30.0, 15.0], "Series1", "", 1)
put(w_cat, 2, [8.0, 15.0, 22.0, 14.0, 19.0], "Series2", "", 1)
put(w_cat, 3, [30.0, 22.0, 19.0, 16.0, 25.0], "Series3", "", 1)
C["w_cat"] = sheet_ref(w_cat)

# 3. w_grp: raw grouped observations (Group text A/B, SubGroup S1/S2, Measurement)
wb_grp = op.new_book("w", lname="GroupProbe")
w_grp = get_wks(wb_grp, 0)
groups, subs, meas = [], [], []
for g, mu in [("Ctrl", 10.0), ("DrugA", 14.0), ("DrugB", 18.0)]:
    for s, off in [("S1", 0.0), ("S2", 1.5)]:
        for _ in range(15):
            groups.append(g)
            subs.append(s)
            meas.append(round(float(mu + off + rng.normal(0, 1.8)), 3))
put(w_grp, 0, groups, "Group", "", 5)
put(w_grp, 1, subs, "SubGroup", "", 5)
put(w_grp, 2, meas, "Measurement", "", 1)
C["w_grp"] = sheet_ref(w_grp)

# 4. Matrix 40x40 with xymap (-3,3,-3,3)
mbook = op.new_book("m", lname="MatProbe")
ms = op.find_sheet("m", f"[{mbook.name}]1")
gx = np.linspace(-3, 3, 40)
gy = np.linspace(-3, 3, 40)
XX, YY = np.meshgrid(gx, gy)
ZZ = np.exp(-((XX - 0.7) ** 2 + (YY + 0.5) ** 2) / 1.5) - 0.75 * np.exp(-((XX + 1.1) ** 2 + (YY - 0.8) ** 2) / 2.0)
ms.from_np(np.asarray(ZZ, dtype=np.float64))
ms.xymap = (-3.0, 3.0, -3.0, 3.0)
C["m_book"] = mbook.name
C["m_im"] = f"[{mbook.name}]1!1"
C["m_xymap"] = [float(v) for v in ms.xymap]

# 5. w_xyz regular grid XYZ (x 25x25 grid) + Z noise col for error/4D
wb_xyz = op.new_book("w", lname="XYZProbe")
w_xyz = get_wks(wb_xyz, 0)
xs = np.linspace(-3, 3, 21)
ys = np.linspace(-3, 3, 21)
XXf, YYf = np.meshgrid(xs, ys)
xf, yf = XXf.ravel(), YYf.ravel()
zf = np.exp(-(xf ** 2 + yf ** 2) / 5.0) * np.cos(1.5 * xf) + 0.1 * yf
z2 = np.sqrt(xf ** 2 + yf ** 2) + 1.0
put(w_xyz, 0, xf.round(4), "XCoord", "", 4)
put(w_xyz, 1, yf.round(4), "YCoord", "", 1)
put(w_xyz, 2, zf.round(4), "ZSurf", "", 6)
put(w_xyz, 3, z2.round(4), "ZValue", "", 6)
C["w_xyz"] = sheet_ref(w_xyz)

# 6. w_pol theta(deg) 0..360 and r
wb_pol = op.new_book("w", lname="PolarProbe")
w_pol = get_wks(wb_pol, 0)
th = np.linspace(0, 360, 73)
rad = np.deg2rad(th)
put(w_pol, 0, th.round(2), "Theta", "deg", 4)
put(w_pol, 1, (2.0 + 1.3 * np.cos(rad)).round(4), "RThetaR", "", 1)
put(w_pol, 2, (3.0 + 1.2 * np.sin(2 * rad)).round(4), "RSin2", "", 1)
C["w_pol"] = sheet_ref(w_pol)

# 7. w_wr wind direction & speed (300 samples)
wb_wr = op.new_book("w", lname="WindProbe")
w_wr = get_wks(wb_wr, 0)
base_dirs = rng.choice(np.array([0, 45, 90, 135, 180, 225, 270, 315], dtype=float), size=300)
dirs = np.mod(base_dirs + rng.normal(0, 8, 300), 360.0)
dirs = np.mod(dirs, 360.0).round(1)
spd = np.clip(rng.gamma(3.0, 3.2, 300), 0.5, 30).round(2)
put(w_wr, 0, dirs, "WindDir", "deg", 4)
put(w_wr, 1, spd, "WindSpeed", "m/s", 1)
C["w_wr"] = sheet_ref(w_wr)

# 8. w_tern compositions A,B,C summing to 100 + Zvalue
wb_t = op.new_book("w", lname="TernaryProbe")
w_t = get_wks(wb_t, 0)
raw = rng.dirichlet([2.5, 2.0, 3.0], size=60) * 100.0
put(w_t, 0, raw[:, 0].round(2), "CompA", "%", 4)
put(w_t, 1, raw[:, 1].round(2), "CompB", "%", 1)
put(w_t, 2, raw[:, 2].round(2), "CompC", "%", 6)
put(w_t, 3, np.linalg.norm(raw - 35, axis=1).round(3), "PropZ", "", 6)
C["w_tern"] = sheet_ref(w_t)

RET = {
    "w_xy_ref": sheet_ref(w_xy),
    "m_im": C["m_im"],
    "m_xymap": C["m_xymap"],
    "designations_xy": [int(w_xy.obj[i].GetNumProp("type")) for i in range(w_xy.cols)],
    "long_names_xy": [w_xy.get_label(i, "L") for i in range(5)],
}
""", 90.0))

    # ---- Basic line / scatter / connection / symbol / drop / area / fill ----
    S.append(("line_and_multi_line", r"""
w = op.find_sheet("w", C["w_xy"])
out = {}
gp = op.new_graph(template="LINE")
gp[0].add_plot(w, coly=1, colx=0, type="l")
out["line_single"] = save_gp(gp, "line_single")

gp2 = op.new_graph(template="LINE")
for cy in (1, 2, 3):
    gp2[0].add_plot(w, coly=cy, colx=0, type="l")
out["line_multi_add_plot_loop"] = save_gp(gp2, "line_multi")

# scatter
gps, r, _ = run_plotxy(f"{sheet_ref(w)}!(1,2)", 201, None)
gp3 = first_gp(gps)
out["scatter_plotxy201"] = save_gp(gp3, "scatter_201") if gp3 is not None else None

# line+symbol multi via add_plot 'y'
gp4 = op.new_graph(template="LINESYMB")
for cy in (1, 2):
    p = gp4[0].add_plot(w, coly=cy, colx=0, type="y")
out["line_symbol_multi"] = save_gp(gp4, "linesymb_multi")

RET = out
""", 60.0))

    S.append(("connections_spline_step", r"""
w = op.find_sheet("w", C["w_xy"])
out = {}
for key, code in [("spline_l9", 9), ("step_horz_l11", 11), ("step_vert_l12", 12), ("bspline_l8", 8)]:
    gp = op.new_graph(template="LINE")
    gl = gp[0]
    p = gl.add_plot(w, coly=1, colx=0, type="l")
    p.set_cmd("-l", code)
    # read back connect via COM plot object
    conn = None
    try:
        conn = p.obj.GetNumProp("connect")
    except Exception:
        pass
    out[key] = save_gp(gp, key)
    out[key]["connect_readback"] = conn
RET = out
""", 60.0))

    S.append(("symbol_and_drop_line_and_lollipop", r"""
w = op.find_sheet("w", C["w_xy"])
out = {}
# Styled scatter: circle open? test -k 2 -kf 1 -z 7 -c color
gp = op.new_graph(template="SCATTER")
gl = gp[0]
p = gl.add_plot(w, coly=1, colx=0, type="s")
p.set_cmd("-k", 2)
p.set_cmd("-kf", 1)  # open interior
p.set_cmd("-z", 7)
p.set_cmd("-kh", 1.2)
out["scatter_open_circle"] = save_gp(gp, "scatter_open_circle")

# Drop lines on scatter (-lv 1 vertical drop lines to X)
gp2 = op.new_graph(template="SCATTER")
p2 = gp2[0].add_plot(w, coly=1, colx=0, type="s")
p2.set_cmd("-z", 5)
p2.set_cmd("-lv", 1)
p2.set_cmd("-lvs", 2)  # dot style
out["drop_line_scatter_lv1"] = save_gp(gp2, "drop_line_lv1")

# DROPLINE template native
gp3 = op.new_graph(template="DROPLINE")
p3 = gp3[0].add_plot(w, coly=1, colx=0, type="?")
out["dropline_template"] = save_gp(gp3, "dropline_template")

# Lollipop template via add_plot type '?'
gp4 = op.new_graph(template="Lollipop")
p4 = gp4[0].add_plot(w, coly=1, colx=0, type="?")
out["lollipop_template"] = save_gp(gp4, "lollipop_add")

# Lollipop via plotxy 230
gps, r, scr = run_plotxy(f"{sheet_ref(w)}!(1,2)", 230, "Lollipop")
gp5 = first_gp(gps, fallback_active=False)
out["lollipop_plotxy230"] = {"script": scr, "found_new": len(gps)}
if gp5 is not None:
    out["lollipop_plotxy230"].update(save_gp(gp5, "lollipop_230"))
RET = out
""", 60.0))

    S.append(("area_fill_errorband", r"""
w = op.find_sheet("w", C["w_xy"])
sr = sheet_ref(w)
out = {}
gp = op.new_graph(template="AREA")
gp[0].add_plot(w, coly=1, colx=0, type="?")
out["area_single"] = save_gp(gp, "area_single")

gps, r, scr = run_plotxy(f"{sr}!(1,2:4)", 214, "StackArea")
gp2 = first_gp(gps, fallback_active=False)
out["stacked_area_214"] = {"found_new": len(gps)}
if gp2 is not None:
    out["stacked_area_214"].update(save_gp(gp2, "stacked_area_214"))

# Also StackArea via add_plot loop with colx=-1 vs 0
gp2b = op.new_graph(template="StackArea")
for cy in (1, 2, 3):
    gp2b[0].add_plot(w, coly=cy, colx=0, type="?")
out["stacked_area_add_loop"] = save_gp(gp2b, "stacked_area_add")

# FILLAREA between 2 curves (XYY: 1,2:3) plot 249
gps, r, scr = run_plotxy(f"{sr}!(1,2:3)", 249, "FILLAREA")
gp3 = first_gp(gps, fallback_active=False)
out["fill_between_249"] = {"found_new": len(gps)}
if gp3 is not None:
    out["fill_between_249"].update(save_gp(gp3, "fill_between_249"))

# ERRORBAND with yerr col4 (0-based index 4 = col E)
gp4 = op.new_graph(template="ERRORBAND")
p4 = gp4[0].add_plot(w, coly=1, colx=0, colyerr=4, type="?")
out["errorband_add"] = save_gp(gp4, "errorband_add")
RET = out
""", 60.0))

    S.append(("error_bars", r"""
w = op.find_sheet("w", C["w_xy"])
out = {}
gp = op.new_graph(template="ERRBAR")
gp[0].add_plot(w, coly=1, colx=0, colyerr=4, type="?")
out["errorbar_y"] = save_gp(gp, "errorbar_y")

gp2 = op.new_graph(template="ERRBAR")
gp2[0].add_plot(w, coly=1, colx=0, colyerr=4, colxerr=5, type="?")
out["errorbar_xy_add"] = save_gp(gp2, "errorbar_xy_add")

# plotxy 255 XY error bars with (x, y, xerr, yerr)? Official 255 = XY error bars, 231=(x,y,yerr), 233=(x,y,xerr)
gps, r, scr = run_plotxy(f"{sheet_ref(w)}!(1,2,5,6)", 255, "ERRBAR")
gp3 = first_gp(gps, fallback_active=False)
out["errorbar_xy_255"] = {"found_new": len(gps), "n_plots_layers": None}
if gp3 is not None:
    out["errorbar_xy_255"].update(save_gp(gp3, "errorbar_xy_255"))
RET = out
""", 60.0))

    # ---- Columns / Bars ----
    S.append(("columns_and_bars", r"""
w = op.find_sheet("w", C["w_xy"])
sr = sheet_ref(w)
out = {}
# Multi column add_plot loop
gp = op.new_graph(template="COLUMN")
for cy in (1, 2, 3):
    gp[0].add_plot(w, coly=cy, colx=0, type="?")
out["column_add_loop"] = save_gp(gp, "column_add_loop")

# Column via plotxy 203 with (1,2:4)
gps, r, scr = run_plotxy(f"{sr}!(1,2:4)", 203, "COLUMN")
gp1b = first_gp(gps, fallback_active=False)
if gp1b is not None:
    out["column_203_xyrange"] = save_gp(gp1b, "column_203")

# Grouped template 230
gp_g = op.new_graph(template="Grouped")
for cy in (1, 2, 3):
    gp_g[0].add_plot(w, coly=cy, colx=0, type="?")
out["grouped_template_add_loop"] = save_gp(gp_g, "grouped_add_loop")

# Bar horizontal 215
gps, r, scr = run_plotxy(f"{sr}!(1,2)", 215, "BAR")
gb = first_gp(gps, fallback_active=False)
if gb is not None:
    out["bar_215"] = save_gp(gb, "bar_215")

# Bar via BAR template add_plot type '?'
gb2 = op.new_graph(template="BAR")
gb2[0].add_plot(w, coly=1, colx=0, type="?")
out["bar_add"] = save_gp(gb2, "bar_add")

# Stacked column (StackColumn 230) and stack percent (StackColP)
for key, tpl in [("stacked_column", "StackColumn"), ("stacked_col_pct", "StackColP"), ("stacked_bar", "STACKBAR")]:
    gpx = op.new_graph(template=tpl)
    for cy in (1, 2, 3):
        gpx[0].add_plot(w, coly=cy, colx=0, type="?")
    out[key] = save_gp(gpx, key)
    # Also plotxy 230 with (1,2:4)
    gps2, r2, scr2 = run_plotxy(f"{sr}!(1,2:4)", 230, tpl)
    gpy = first_gp(gps2, fallback_active=False)
    out[key + "_plotxy230"] = save_gp(gpy, key + "_230") if gpy is not None else {"found_new": len(gps2), "script": scr2}

# Floating bar 207 with (1,10:11) -> cols K(10?) careful: lo is index 9 = col J (10), hi index 10 = col K (11)
gpsf, rf, scrf = run_plotxy(f"{sr}!(1,10:11)", 207, "FLOATBAR")
gpf = first_gp(gpsf, fallback_active=False)
out["floating_bar_207"] = save_gp(gpf, "floating_bar_207") if gpf is not None else {"found_new": len(gpsf), "script": scrf}
RET = out
""", 90.0))

    # ---- Histogram ----
    S.append(("histograms", r"""
w = op.find_sheet("w", C["w_xy"])
sr = sheet_ref(w)
out = {}
gh = op.new_graph(template="Hist")
gh[0].add_plot(w, coly=1, colx=-1, type="?")
out["hist_single_add"] = save_gp(gh, "hist_single")

# Histogram via plotxy 219 Y range !(2)
gps, r, scr = run_plotxy(f"{sr}!(2)", 219, "Hist")
gp2 = first_gp(gps, fallback_active=False)
if gp2 is not None:
    out["hist_219_yrange"] = save_gp(gp2, "hist_219")

# HistProb 252
gpsp, rp, scrp = run_plotxy(f"{sr}!(2)", 252, "HistProb")
gpp = first_gp(gpsp, fallback_active=False)
if gpp is not None:
    out["hist_prob_252"] = save_gp(gpp, "hist_prob_252")

# HistStacked: Y range 2:4 (no X) with 213? HistStacked via plotxy 219 (2:4) or 230
gps3, r3, scr3 = run_plotxy(f"{sr}!(2:4)", 219, "HistStacked")
gp3 = first_gp(gps3, fallback_active=False)
out["hist_stacked_219_yrange"] = {"found_new": len(gps3)}
if gp3 is not None:
    out["hist_stacked_219_yrange"].update(save_gp(gp3, "hist_stacked_219"))

RET = out
""", 60.0))

    # ---- Pie / Doughnut ----
    S.append(("pie_and_doughnut", r"""
w = op.find_sheet("w", C["w_cat"])
sr = sheet_ref(w)
out = {}
for key, tpl, pid, rng_s in [
    ("pie_225_xy", "PIE", 225, f"{sr}!(1,2)"),
    ("pie_add_yonly", "PIE", None, None),
    ("pie2d_230", "Pie2D", 230, f"{sr}!(1,2)"),
    ("doughnut_230_xy", "Doughnut", 230, f"{sr}!(1,2)"),
    ("doughnut_266", "Doughnut", 266, f"{sr}!(1,2)"),
]:
    if pid is None:
        gp = op.new_graph(template=tpl)
        gp[0].add_plot(w, coly=1, colx=-1, type="?")
    else:
        gps, r, scr = run_plotxy(rng_s, pid, tpl)
        gp = first_gp(gps, fallback_active=False)
    if gp is not None:
        out[key] = save_gp(gp, key)
    else:
        out[key] = None
RET = out
""", 60.0))

    # ---- Polar / Radar ----
    S.append(("polar_and_radar", r"""
w = op.find_sheet("w", C["w_pol"])
sr = sheet_ref(w)
out = {}
for key, tpl, pid in [
    ("polar_line_192_polar", "POLAR", 192),
    ("polar_line_rtheta_tpl230", "PolarRThetaLine", 230),
    ("polar_line_thetar_tpl230", "POLARTHETARLINE", 230),
    ("polar_scatter_rtheta", "PolarRThetaScatter", 230),
    ("polar_scatter_thetar", "PolarThetaRScatter", 230),
]:
    gps, r, scr = run_plotxy(f"{sr}!(1,2)", pid, tpl)
    gp = first_gp(gps, fallback_active=False)
    out[key] = save_gp(gp, key) if gp is not None else {"found_new": len(gps), "script": scr}

# polar bar candidates
for key, tpl, pid in [("polar_bar_rtheta", "PolarRThetaBar", 230), ("polar_bar_thetar", "PolarThetaRBar", 230)]:
    gps, r, scr = run_plotxy(f"{sr}!(1,2)", pid, tpl)
    gp = first_gp(gps, fallback_active=False)
    out[key] = save_gp(gp, key) if gp is not None else {"found_new": len(gps)}

# Polar r(X) theta(Y) plot 186: theta col is X designation; make sheet where col1=r(X), col2=theta(Y)
wb_p2 = op.new_book("w", lname="PolarSwap")
ws_p2 = get_wks(wb_p2, 0)
w_pol = op.find_sheet("w", C["w_pol"])
th_vals = w_pol.to_list(0)
r_vals = w_pol.to_list(1)
put(ws_p2, 0, r_vals, "Radius", "", 4)   # X = r
put(ws_p2, 1, th_vals, "AngleDeg", "", 1) # Y = theta
gps, r, scr = run_plotxy(f"{sheet_ref(ws_p2)}!(1,2)", 186, "PolarXrYTheta")
gp = first_gp(gps, fallback_active=False)
out["polar_186_rX_thetaY"] = save_gp(gp, "polar_186") if gp is not None else None

# Radar on categorical data: col0 Label Category, cols 1,2,3 Y series (5 rows -> 5 spokes!)
wc = op.find_sheet("w", C["w_cat"])
gp_r = op.new_graph(template="Radar")
for cy in (1, 2):
    gp_r[0].add_plot(wc, coly=cy, colx=0, type="?")
out["radar_add_with_label_colx"] = save_gp(gp_r, "radar_add")

gpsr, rr, scrr = run_plotxy(f"{sheet_ref(wc)}!(1,2:3)", 230, "Radar")
gp_r2 = first_gp(gpsr, fallback_active=False)
out["radar_230_plotxy"] = save_gp(gp_r2, "radar_230") if gp_r2 is not None else {"found_new": len(gpsr), "script": scrr}
RET = out
""", 90.0))

    # ---- Windrose ----
    S.append(("windrose", r"""
w = op.find_sheet("w", C["w_wr"])
sr = sheet_ref(w)
out = {}
# 1. plot_windrose -r 1 with explicit iy
b0 = set(bnames())
gps, r, scr = run_lt_graphs(f"plot_windrose -r 1 iy:={sr}!(1,2) labels:=1")
out["windrose_xf_r1"] = {"ret": str(r), "n_new_graphs": len(gps), "script": scr, "new_books": [b for b in bnames() if b not in b0]}
if gps:
    out["windrose_xf_r1"].update(save_gp(gps[0], "windrose_xf"))

# 2. WindRose template via plotxy 230
gps2, r2, scr2 = run_plotxy(f"{sr}!(1,2)", 230, "WindRose")
out["windrose_tpl230"] = {"n_new_graphs": len(gps2), "script": scr2}
if gps2:
    out["windrose_tpl230"].update(save_gp(gps2[0], "windrose_tpl230"))

# 3. WindRoseRaw template via add_plot with w active & selected columns (worksheet -s)
w.activate()
# Try wks -s syntax variants inside separate lt_exec calls (harmless if one fails)
sel_err = []
for s in [f"wks -s 1 2;", "wks -s (1,2);"]:
    try:
        w.lt_exec(s)
        break
    except Exception as e:
        sel_err.append(str(e))
gp3 = op.new_graph(template="WindRoseRaw")
# Re-activate w and re-select then plot into gp3 layer? Use plotxy ogl:=[gp3]1
try:
    w.activate()
    w.lt_exec("wks -s 1 2;")
except Exception:
    pass
before = set(gnames())
gp3.lt_exec(f"plotxy iy:={sr}!(1,2) plot:=230 ogl:=[{gp3.name}]1")
out["windrose_raw_into_layer"] = save_gp(gp3, "windrose_raw_layer")
out["windrose_raw_into_layer"]["sel_err"] = sel_err
RET = out
""", 60.0))

    return S
