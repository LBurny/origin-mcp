"""Probe2 steps C: layout, styling properties, fit/smooth, export/project."""
from __future__ import annotations


def steps_c() -> list[tuple[str, str, float]]:
    S: list[tuple[str, str, float]] = []

    S.append(("meta_sources_and_xf_vars", r"""
import inspect, xml.etree.ElementTree as ET
from pathlib import Path
from originpro.base import BaseObject
out = {}
out["BaseObject_get_int"] = inspect.getsource(BaseObject.get_int)
out["BaseObject_set_float"] = inspect.getsource(BaseObject.set_float)
out["BaseObject_lt_exec"] = inspect.getsource(BaseObject.lt_exec)
try:
    ag = op.find_graph("")
    out["add_label_src"] = inspect.getsource(ag[0].add_label) if ag is not None else ""
except Exception:
    out["add_label_src"] = ""
# Find a graph layer for gl methods
gn = gnames()
if gn:
    gl0 = op.find_graph(gn[0])[0]
    out["GLayer_add_label_src"] = inspect.getsource(gl0.add_label)
    out["GLayer_add_line_src"] = inspect.getsource(gl0.add_line)
    out["GLayer_class_has"] = [m for m in dir(gl0) if not m.startswith("_")]
    gp0 = op.find_graph(gn[0])
    out["GPage_methods"] = [m for m in dir(gp0) if not m.startswith("_")]

# OXF var dump for expGraph, laylink, layadd, expgraph path
base = Path(r"C:\Program Files\OriginLab\Origin2027\X-Functions")
for target in ["expgraph", "laylink"]:
    for p in base.rglob("*"):
        if p.suffix.lower() == ".oxf" and p.stem.lower() == target:
            root = ET.parse(p).getroot()
            vs = []
            for v in root.find("vars"):
                tx = {c.tag: (c.text or "").strip() for c in v}
                cs = tx.get("comboString", "").replace("\n", "/")
                vs.append(f"{tx.get('name')}:{tx.get('type')}" + (f"[{cs[:100]}]" if cs else ""))
            out["xf_" + target] = vs
            break

# List built-in .fdf names (sample of common nonlinear functions)
fdf_dir = Path(r"C:\Program Files\OriginLab\Origin2027\FitFunc")
fdf_names = sorted(p.stem for p in fdf_dir.rglob("*.fdf"))
out["fdf_count"] = len(fdf_names)
want_fdf = [n for n in fdf_names if n.lower() in {
    "gauss", "gaussamp", "lorentz", "voigt", "pseudovoigt", "expdec1", "expdec2", "expdec3",
    "expgrow1", "expgrow2", "expsat", "boltzmann", "logistic", "hill", "sine", "sinc", "doseResp".lower(),
    "polynomial", "hyperbl", "gausasym", "biexponential", "doubleexponential", "lorentzian", "breitwigner",
}]
out["common_fdf_names"] = want_fdf
out["sample_poly_fdf"] = [n for n in fdf_names if "poly" in n.lower()][:15]
RET = out
""", 60.0))

    S.append(("layout_double_y_and_inset", r"""
w = op.find_sheet("w", C["w_xy"])
out = {}
# Double Y via gp.add_layer(2)
gp = op.new_graph(template="LINE")
gp[0].add_plot(w, coly=1, colx=0, type="l")
add_layer_err = None
try:
    gp.add_layer(2)
except Exception as e:
    add_layer_err = str(e)
gls = [gl for gl in gp]
out["double_y_gls_count_after_add_layer_2"] = len(gls)
if len(gls) >= 2:
    gls[1].add_plot(w, coly=3, colx=0, type="l")
out["double_y_info"] = save_gp(gp, "double_y_add_layer")
out["double_y_info"]["add_layer_err"] = add_layer_err
if len(gls) >= 2:
    try:
        out["double_y_layer2_yaxis"] = [round(float(gls[1].axis("y").sfrom), 3), round(float(gls[1].axis("y").sto), 3)]
        out["double_y_layer1_yaxis"] = [round(float(gls[0].axis("y").sfrom), 3), round(float(gls[0].axis("y").sto), 3)]
    except Exception:
        pass

# Double Y via layadd type:=righty on new graph
gp2 = op.new_graph(template="LINE")
gp2[0].add_plot(w, coly=1, colx=0, type="l")
try:
    gp2.activate()
except Exception:
    pass
layadd_r = po.LT_execute("layadd type:=righty")
gls2 = [gl for gl in gp2]
out["double_y_layadd_count"] = len(gls2)
if len(gls2) >= 2:
    gls2[1].add_plot(w, coly=3, colx=0, type="l")
out["double_y_layadd_info"] = save_gp(gp2, "double_y_layadd")

# Inset via layadd type:=inset on scatter+line graph, then add zoomed plot into inset layer
gp3 = op.new_graph(template="LINE")
gl3 = gp3[0]
gl3.add_plot(w, coly=1, colx=0, type="l")
gl3.add_plot(w, coly=2, colx=0, type="l")
try:
    gp3.activate()
except Exception:
    pass
po.LT_execute("layadd type:=inset")
gls3 = [gl for gl in gp3]
out["inset_layer_count"] = len(gls3)
if len(gls3) >= 2:
    gl_in = gls3[-1]
    gl_in.add_plot(w, coly=1, colx=0, type="s")
    # Read/position inset layer geometry via SetNumProp on layer
    props_before = {}
    for prop in ("left", "top", "width", "height", "x1", "y1"):
        try:
            props_before[prop] = gl_in.obj.GetNumProp(prop)
        except Exception:
            props_before[prop] = None
    # Try setting position/size in % of page
    for prop, val in [("left", 55), ("top", 22), ("width", 38), ("height", 34)]:
        try:
            gl_in.obj.SetNumProp(prop, float(val))
        except Exception:
            pass
    props_after = {}
    for prop in ("left", "top", "width", "height", "x1", "y1"):
        try:
            props_after[prop] = gl_in.obj.GetNumProp(prop)
        except Exception:
            props_after[prop] = None
    ax = gl_in.axis("x")
    ax.set_limits(2.0, 5.0)
    out["inset_geom_before"] = props_before
    out["inset_geom_after"] = props_after
out["inset_info"] = save_gp(gp3, "inset_demo")
RET = out
""", 90.0))

    S.append(("layout_merge_and_link", r"""
w = op.find_sheet("w", C["w_xy"])
out = {}
src_names = []
src_gps = []
for i, (cy, typ) in enumerate([(1, "l"), (1, "s"), (2, "y"), (3, "l")]):
    gp = op.new_graph(template="LINE" if typ != "s" else "SCATTER")
    gp[0].add_plot(w, coly=cy, colx=0, type=typ)
    src_gps.append(gp)
    src_names.append(gp.name)

gstr = "+char(10)$+".join(f'"{n}"' for n in src_names)
script = f'merge_graph option:=specified graphs:="{gstr}" row:=2 col:=2 keep:=1 xgap:=10 ygap:=12 leftmg:=12 bottommg:=12 labeltext:=a'
before = set(gnames())
r = po.LT_execute(script)
newn = [n for n in gnames() if n not in before]
out["merge_ret"] = str(r)
out["merge_new_names"] = newn
out["merge_source_still_present"] = {n: (n in gnames()) for n in src_names}
mg = op.find_graph(newn[0]) if newn else None
if mg is not None:
    out["merge_info"] = save_gp(mg, "merge_2x2")
    # Test layarrange on merged graph
    mg.lt_exec("layarrange row:=2 col:=2 xgap:=12 ygap:=12 left:=14 bottom:=14 right:=4 top:=6;")
    out["merge_info_after_layarrange"] = save_gp(mg, "merge_2x2_arranged")
    # Read layer positions
    pos = []
    for gl in mg:
        p = {}
        for pr in ("left", "top", "width", "height"):
            try:
                p[pr] = round(float(gl.obj.GetNumProp(pr)), 2)
            except Exception:
                p[pr] = None
        pos.append(p)
    out["merge_layer_positions_after_arrange"] = pos

# Test laylink: merge 2 graphs vertically row:=2 col:=1, link X of layer 1 to layer 2
g2s = src_names[:2]
gs2 = "+char(10)$+".join(f'"{n}"' for n in g2s)
before2 = set(gnames())
po.LT_execute(f'merge_graph option:=specified graphs:="{gs2}" row:=2 col:=1 keep:=1')
new2 = [n for n in gnames() if n not in before2]
if new2:
    lg = op.find_graph(new2[0])
    lg.activate()
    lk_r = lg.lt_exec('laylink igl:=1 destlayers:="2" XAxis:=1 YAxis:=0;')
    gls_lg = [gl for gl in lg]
    # Set layer1 x limits and rescale link
    gls_lg[0].axis("x").set_limits(2.0, 7.0)
    # Trigger update of dependent layers: doc -uw or layer -a? try LabTalk rescale on link
    lg.lt_exec("doc -uw;")
    lg.lt_exec("win -u;")
    x0 = [round(float(gls_lg[0].axis("x").sfrom), 3), round(float(gls_lg[0].axis("x").sto), 3)]
    x1 = [round(float(gls_lg[1].axis("x").sfrom), 3), round(float(gls_lg[1].axis("x").sto), 3)]
    out["laylink_check"] = {"ret": str(lk_r), "layer1_x": x0, "layer2_x": x1}
RET = out
""", 120.0))

    S.append(("style_axes_properties_sweep", r"""
w = op.find_sheet("w", C["w_xy"])
gp = op.new_graph(template="LINESYMB")
gl = gp[0]
gl.add_plot(w, coly=1, colx=0, type="y")
gl.add_plot(w, coly=2, colx=0, type="y")
ax_x = gl.axis("x")
ax_y = gl.axis("y")
res = {}

# Helper for SetNumProp/GetNumProp roundtrip
def prop_roundtrip(prop, val):
    out = {"set_ok": False}
    try:
        gl.obj.SetNumProp(prop, val)
        out["set_ok"] = True
    except Exception as e:
        out["set_err"] = str(e)
    try:
        out["read"] = gl.obj.GetNumProp(prop)
    except Exception as e:
        out["read_err"] = str(e)
    return out

# tickstyle sweep 0,1,2,3 -> read x.ticks and y.ticks
tick_tests = {}
for ts in (0, 1, 2, 3):
    try:
        gl.obj.SetNumProp("tickstyle", ts)
        tick_tests[str(ts)] = {"tickstyle": gl.obj.GetNumProp("tickstyle"), "x.ticks": gl.obj.GetNumProp("x.ticks"), "y.ticks": gl.obj.GetNumProp("y.ticks")}
    except Exception as e:
        tick_tests[str(ts)] = {"err": str(e)}
res["tickstyle_map"] = tick_tests
# Set ticks in (2? check map): choose ts whose x.ticks == 5 (major+minor in) or 1 (major in)
for ts in (1, 2):
    gl.obj.SetNumProp("tickstyle", ts)
    if gl.obj.GetNumProp("x.ticks") in (1, 5):
        break
res["chosen_inward_tickstyle"] = gl.obj.GetNumProp("tickstyle")

# Frame box showAxes=3
res["x.showAxes=3"] = prop_roundtrip("x.showAxes", 3)
res["y.showAxes=3"] = prop_roundtrip("y.showAxes", 3)
# Check tick labels for top/right (x2 / y2 properties)
for pr in ("x.showLabels", "y.showLabels", "x.opposite", "x.showopposite", "x2.showLabels"):
    try:
        res["init_" + pr] = gl.obj.GetNumProp(pr)
    except Exception as e:
        res["init_" + pr] = str(e)[:80]

res["x.thickness"] = prop_roundtrip("x.thickness", 1.5)
res["y.thickness"] = prop_roundtrip("y.thickness", 1.5)
res["x.minorTicks"] = prop_roundtrip("x.minorTicks", 4)
res["x.label.pt"] = prop_roundtrip("x.label.pt", 13)
res["y.label.pt"] = prop_roundtrip("y.label.pt", 13)
res["x.grid.show"] = prop_roundtrip("x.showGrids", 1)
# also grid.majorColor with color() int via po.LT_evaluate
try:
    cval = float(po.LT_evaluate("color(180,180,180)"))
    res["grid_color"] = prop_roundtrip("x.grid.majorColor", cval)
    res["grid_type_dash"] = prop_roundtrip("x.grid.majorType", 2)
    res["grid_width"] = prop_roundtrip("x.grid.majorWidth", 0.6)
except Exception as e:
    res["grid_color_err"] = str(e)

# log scale on separate test later; here keep linear + margins
res["x.rescaleMargin"] = prop_roundtrip("x.rescaleMargin", 8)

# Font family via LabTalk on layer: run inside layer context via gl.lt_exec
lt_font_r = gl.lt_exec('layer.x.label.font = font("Arial"); layer.y.label.font = font("Arial");')
res["label_font_lt_ret"] = str(lt_font_r)
res["x.label.font_after"] = prop_roundtrip("x.label.font", 0)  # readback after (set 0 would overwrite! fix below)
# Restore Arial after the test above:
gl.lt_exec('layer.x.label.font = font("Arial"); layer.y.label.font = font("Arial");')
res["x.label.font_verified"] = gl.obj.GetNumProp("x.label.font")

# Axis titles & font sizes via axis.title and label props
ax_x.title = "Time (s)"
ax_y.title = "Voltage (mV)"
res["x_title_readback"] = str(ax_x.title)
res["y_title_readback"] = str(ax_y.title)

lbl_xb = gl.label("xb")
lbl_yl = gl.label("yl")
def label_prop_sweep(lbl, props):
    d = {}
    for p in props:
        rec = {}
        try:
            rec["init"] = lbl.get_float(p)
        except Exception as e:
            rec["init_err"] = str(e)[:60]
        if p == "bold":
            val = 1.0
        elif "color" in p:
            val = float(po.LT_evaluate("color(220,30,30)"))
        else:
            val = 18.0
        try:
            lbl.set_float(p, val)
            rec["set_ok"] = True
            rec["after"] = lbl.get_float(p)
        except Exception as e:
            rec["set_err"] = str(e)[:80]
        d[p] = rec
    return d

res["xb_label_props"] = label_prop_sweep(lbl_xb, ["fontSize", "fsize", "size", "pt", "font", "bold", "color", "rotate"])
# Reset color back to black for xb so plot is clean
try:
    lbl_xb.color = "#000000"
except Exception:
    pass
# Try bold int setter on label
try:
    lbl_yl.set_int("bold", 1)
    res["yl_bold_int"] = lbl_yl.get_int("bold")
except Exception as e:
    res["yl_bold_err"] = str(e)

# BaseObject source so we know underlying COM methods
import inspect
from originpro.base import BaseObject
res["BaseObject_get_float_src"] = inspect.getsource(BaseObject.get_float)
res["BaseObject_set_float_src"] = inspect.getsource(BaseObject.set_float)
res["BaseObject_set_int_src"] = inspect.getsource(BaseObject.set_int)

# Page font / legendtranslationmode & legend props
gp_sweep = {}
try:
    gp.obj.SetNumProp("legendtranslationmode", 4)
    gp_sweep["legendtranslationmode"] = gp.obj.GetNumProp("legendtranslationmode")
except Exception as e:
    gp_sweep["legendtranslationmode_err"] = str(e)[:80]
leg = gl.label("legend")
if leg:
    for pr in ("attach", "x1", "y1", "x", "y", "dx", "dy", "fontSize", "border", "frame", "backColor", "background"):
        try:
            gp_sweep["leg_init_" + pr] = leg.get_float(pr)
        except Exception as e:
            gp_sweep["leg_init_" + pr] = "ERR"
    # Try setting fontSize=12 and position
    try:
        leg.set_float("fontSize", 12)
        gp_sweep["leg_fontSize_after"] = leg.get_float("fontSize")
    except Exception as e:
        gp_sweep["leg_fontSize_err"] = str(e)[:80]
    # Try border via set_int('border', 1) or LabTalk legend.border
    for pr in ("border", "frame"):
        try:
            leg.set_int(pr, 1)
            gp_sweep[f"leg_{pr}_after_setint1"] = leg.get_int(pr)
        except Exception as e:
            gp_sweep[f"leg_{pr}_err"] = str(e)[:60]
res["page_and_legend"] = gp_sweep

# legendupdate reconstruct to Long Names (mode 4 already set)
lu_r = gl.lt_exec("legendupdate dest:=layer update:=reconstruct mode:=lu hide:=0;")
res["legendupdate_ret"] = str(lu_r)
if leg:
    try:
        res["legend_text_after"] = leg.text[:200]
    except Exception as e:
        res["legend_text_err"] = str(e)

out_png = save_gp(gp, "styled_axes_demo")
res["plot_info"] = out_png

# Also verify log scale on a positive dataset + inward ticks + box frame rendered cleanly
wb_lg = op.new_book("w", lname="LogTest")
wlg = get_wks(wb_lg, 0)
import numpy as np
xl = np.logspace(0, 3, 20)
put(wlg, 0, xl, "Freq", "Hz", 4)
put(wlg, 1, 1.0 / (1.0 + (xl / 50.0) ** 2), "Response", "", 1)
gp_lg = op.new_graph(template="LINE")
gp_lg[0].add_plot(wlg, coly=1, colx=0, type="l")
gl_lg = gp_lg[0]
gl_lg.axis("x").scale = 2  # log10 if setter works
res["log_x_scale_after_setter"] = gl_lg.axis("x").scale
res["log_x_limits"] = [float(gl_lg.axis("x").sfrom), float(gl_lg.axis("x").sto)]
gl_lg.lt_exec("layer.x.label.font = font(\"Arial\");")
res["log_plot_info"] = save_gp(gp_lg, "log_scale_demo")

RET = res
""", 90.0))

    S.append(("style_text_line_addline_annotations", r"""
w = op.find_sheet("w", C["w_xy"])
gp = op.new_graph(template="LINE")
gl = gp[0]
gl.add_plot(w, coly=1, colx=0, type="l")

res = {}
lbl = gl.add_label("Peak position", 4.0, 2.0)
res["lbl_name"] = lbl.name
res["lbl_attach_init"] = lbl.get_int("attach")
props = {}
for pr, val in [
    ("fontSize", 15), ("fsize", 15), ("size", 15), ("bold", 1), ("italic", 1), ("rotate", 25),
    ("border", 1), ("frame", 1), ("backColor", 1), ("dx", 1.0), ("dy", 0.5),
]:
    try:
        lbl.set_float(pr, float(val))
        props[pr] = lbl.get_float(pr)
    except Exception as e:
        props[pr] = "ERR:" + str(e)[:40]
res["lbl_props_float"] = props
# LabTalk direct property read on named label via lt_exec into numeric variables / LT_evaluate in layer context
# In layer context, label properties accessible as lbl.name.prop? Test via LT_evaluate with full object path
lt_reads = {}
for expr in [f"{lbl.name}.fontSize", f"{lbl.name}.bold", f"{lbl.name}.rotate", f"{lbl.name}.x", f"{lbl.name}.y", f"{lbl.name}.attach"]:
    try:
        lt_reads[expr] = gl.lt_exec(f"double __t = {expr};")
        # read via op.get_lt_str? use session LT_evaluate via po._app.LT_evaluate in context? use layer lt_exec with assignment to project var
    except Exception as e:
        lt_reads[expr] = str(e)[:60]
# Use session po LT_evaluate after activating layer
try:
    gl.activate()
except Exception:
    pass
po_lt = {}
for prop in ["fontSize", "bold", "rotate", "x", "y", "attach"]:
    for qn in [lbl.name]:
        try:
            po_lt[prop] = float(session._po()._app.LT_evaluate(f"{qn}.{prop}"))
        except Exception as e:
            po_lt[prop] = str(e)[:60]
res["label_dot_prop_LT_evaluate"] = po_lt

# LabTalk set on label via set <name> -ts / -tr test (does it affect text label object?)
set_r = gl.lt_exec(f"set {lbl.name} -ts 16;")
res["set_ts_ret"] = str(set_r)
for prop in ["fontSize", "fsize", "size"]:
    try:
        res[f"after_set_ts_{prop}"] = lbl.get_float(prop)
    except Exception:
        pass

# Color of label via GObject.color
try:
    lbl.color = "#D62728"
    res["lbl_color_prop"] = str(lbl.color)
except Exception as e:
    res["lbl_color_err"] = str(e)

# Line object
ln = gl.add_line(2.0, -1.0, 8.0, 3.0)
import inspect
res["Line_source"] = inspect.getsource(type(ln))
line_props = {}
for pr, val in [("width", 2.0), ("type", 1), ("arrowendshape", 2), ("arrowbeginshape", 0), ("arrowendwidth", 6), ("arrowendlength", 10), ("color", 2)]:
    try:
        ln.set_float(pr, float(val))
        line_props[pr] = ln.get_float(pr)
    except Exception as e:
        line_props[pr] = "ERR:" + str(e)[:40]
res["line_props"] = line_props
try:
    ln.width = 2
    res["ln_width_prop"] = ln.width
except Exception as e:
    res["ln_width_err"] = str(e)

# addline XF reference lines: test type:=0 and type:=1 on separate fresh layers
def probe_addline(tval, with_name=True):
    g = op.new_graph(template="LINE")
    l0 = g[0]
    l0.add_plot(w, coly=1, colx=0, type="l")
    # enumerate existing graphic objects on layer COM via l0.obj.GraphObjects
    def obj_coords():
        res_o = []
        try:
            gos = l0.obj.GraphObjects
            for i in range(gos.Count):
                go = gos.Item(i)
                try:
                    nm = go.GetName() if hasattr(go, "GetName") else ""
                except Exception:
                    nm = ""
                coords = {}
                for pr in ("x1", "y1", "x2", "y2", "type"):
                    try:
                        coords[pr] = round(float(go.GetNumProp(pr)), 3)
                    except Exception:
                        coords[pr] = None
                res_o.append((nm, coords))
        except Exception as e:
            res_o.append(("ERR", str(e)[:80]))
        return res_o
    c0 = obj_coords()
    nm_arg = ' name:="refprobe"' if with_name else ""
    r = g.lt_exec(f"addline type:={tval} value:=1.5 color:=color(220,40,40) style:=dash select:=0{nm_arg};")
    c1 = obj_coords()
    added = [x for x in c1 if x not in c0]
    return {"ret": str(r), "before_count": len(c0), "after_count": len(c1), "added": added[:5]}

res["addline_type0_named"] = probe_addline(0, True)
res["addline_type1_named"] = probe_addline(1, True)

out_png = save_gp(gp, "annotations_demo")
res["plot_info"] = out_png
RET = res
""", 90.0))

    S.append(("fit_linear_nl_poly", r"""
import json
from pathlib import Path
from originpro.analysis import LinearFit, NLFit, lt_tree_to_dict

wb = op.new_book("w", lname="FitProbe")
wf = get_wks(wb, 0)
import numpy as np
rng = np.random.default_rng(7)
x = np.linspace(0, 10, 41)
ylin = 1.5 + 2.3 * x + rng.normal(0, 0.15, len(x))
ygauss = 2.0 + 5.0 * np.exp(-((x - 5.2) ** 2) / (2 * 0.9 ** 2)) + rng.normal(0, 0.06, len(x))
put(wf, 0, x.round(4), "XFit", "", 4)
put(wf, 1, ylin.round(5), "YLinear", "", 1)
put(wf, 2, ygauss.round(5), "YGauss", "", 1)
src_book_name = wb.name
src_sheet_ref = f"[{wb.name}]{wf.name}"
out = {}

def cleanup_report_books(*ranges):
    books_seen = []
    import re as _re
    targets = []
    for rg in ranges:
        try:
            rgs = str(rg).rstrip("!")
            sh = op.find_sheet("w", rgs)
            if sh is not None:
                bk = sh.get_book()
                bn = bk.name
                sname = sh.name
                if sname != wf.name:
                    targets.append((bn, sname))
        except Exception:
            pass
    seen = []
    for bn, sname in targets:
        if (bn, sname) in seen:
            continue
        seen.append((bn, sname))
        try:
            if bn != src_book_name:
                b = op.find_book("w", bn)
                if b is not None:
                    b.destroy()
            else:
                sh2 = op.find_sheet("w", f"[{bn}]{sname}")
                if sh2 is not None:
                    sh2.destroy()
        except Exception:
            pass
    return [f"{bn}/{sname}" for bn, sname in seen]

# 1. LinearFit
try:
    lr = LinearFit()
    lr.set_data(wf, 0, 1)
    rep, cur = lr.report()
    rr = lr.result()
    cs = op.find_sheet("w", cur)
    cdata = {"n": len(cs.to_list(0)), "x_head": cs.to_list(0)[:3], "y_head": cs.to_list(1)[:3]} if cs is not None else None
    out["linearfit"] = {"params_keys": list(rr.keys())[:12], "curve": cdata, "rep_range": str(rep), "cur_range": str(cur)}
    # Find Slope/Intercept/Adj R-Square recursively
    def find_keys(d, wanted, acc):
        if isinstance(d, dict):
            for k, v in d.items():
                if k in wanted and not isinstance(v, (dict, list)):
                    acc[k] = v
                find_keys(v, wanted, acc)
        elif isinstance(d, list):
            for v in d:
                find_keys(v, wanted, acc)
    acc = {}
    find_keys(rr, {"Value", "Error", "Slope", "Intercept", "Adj.R-Square", "R-Square"}, acc)
    out["linearfit"]["slope_node"] = rr.get("Parameters", {}).get("Slope") if isinstance(rr.get("Parameters"), dict) else None
    out["linearfit"]["intercept_node"] = rr.get("Parameters", {}).get("Intercept") if isinstance(rr.get("Parameters"), dict) else None
    # save full result for fixtures
    Path(r"build/lf_result_full.json").write_text(json.dumps(rr, ensure_ascii=False, indent=1), encoding="utf-8")
    out["linearfit"]["cleaned_books"] = cleanup_report_books(rep, cur)
    # Check LinearFit fix_slope/fix_intercept methods signature
    import inspect
    out["linearfit"]["fix_slope_sig"] = str(inspect.signature(lr.fix_slope))
    out["linearfit"]["fix_intercept_sig"] = str(inspect.signature(lr.fix_intercept))
except Exception as e:
    import traceback
    out["linearfit_err"] = traceback.format_exc(limit=4)

# 2. NLFit Gauss
try:
    nl = NLFit("Gauss")
    nl.set_data(wf, 0, 2)
    fit_ok = nl.fit()
    rep, cur = nl.report(autoupdate=False)
    nr = nl.result()
    cs = op.find_sheet("w", cur)
    cdata = {"n": len(cs.to_list(0)), "x_head": [round(float(v), 4) for v in cs.to_list(0)[:3]], "y_head": [round(float(v), 4) for v in cs.to_list(1)[:3]]} if cs is not None else None
    out["nlfit_gauss"] = {"fit_ret": str(fit_ok), "top_keys": list(nr.keys())[:15], "curve": cdata}
    if isinstance(nr.get("Parameters"), dict):
        out["nlfit_gauss"]["params_sample"] = nr["Parameters"]
    else:
        # print nested structure snippet
        out["nlfit_gauss"]["nr_snippet"] = json.dumps(nr, default=str)[:1200]
    Path(r"build/nlfit_result_full.json").write_text(json.dumps(nr, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    out["nlfit_gauss"]["cleaned_books"] = cleanup_report_books(rep, cur)

    # Test fix_param + bounds + set_param on 2nd fit
    nl2 = NLFit("Gauss")
    nl2.set_data(wf, 0, 2)
    nl2.set_param("y0", 1.5)
    nl2.fix_param("y0", True)
    nl2.set_lbound("w", ">", 0.1)
    nl2.set_ubound("w", "<", 5.0)
    nl2.fit()
    rep2, cur2 = nl2.report(autoupdate=False)
    nr2 = nl2.result()
    out["nlfit_fix_param_y0"] = {"y0": nr2.get("y0"), "f_y0": nr2.get("f_y0"), "xc": nr2.get("xc")}
    cleanup_report_books(rep2, cur2)
except Exception as e:
    import traceback
    out["nlfit_err"] = traceback.format_exc(limit=5)

# Check source book still exists and intact
out["source_book_intact"] = (op.find_sheet("w", src_sheet_ref) is not None) and (len(wf.to_list(0)) == 41)

# 3. fitpoly polynomial XF
wf_poly_y = 1.0 + 0.5 * x - 0.3 * (x - 5) ** 2 + rng.normal(0, 0.2, len(x))
put(wf, 3, wf_poly_y.round(4), "YPoly", "", 1)
for oy_mode in ["new", "explicit"]:
    try:
        if oy_mode == "new":
            script = f"fitpoly iy:={sheet_ref(wf)}!(1,4) polyorder:=2 coef:=pcoef err:=perr N:=pn AdjRSq:=padj RSqCOD:=pr2 oy:=<new>"
        else:
            script = f"fitpoly iy:={sheet_ref(wf)}!(1,4) polyorder:=2 coef:=pcoef err:=perr N:=pn AdjRSq:=padj RSqCOD:=pr2"
        r_pf = po.LT_execute(script)
        coef_vals = []
        try:
            for ci in range(1, 5):
                coef_vals.append(float(session._po().LT_evaluate(f"pcoef[{ci}]")))
        except Exception as e:
            coef_vals = "ERR:" + str(e)
        r2_val = session._po().LT_evaluate("pr2")
        adj_val = session._po().LT_evaluate("padj")
        entry = {"ret": str(r_pf), "coef": coef_vals if not isinstance(coef_vals, list) else [round(float(v), 4) for v in coef_vals], "r2": float(r2_val), "adj_r2": float(adj_val)}
        # Find any newly created fit curve sheet/graph
        gn_now = gnames()
        out[f"fitpoly_{oy_mode}"] = entry
        out[f"fitpoly_{oy_mode}"]["new_graphs_now_count"] = len(gn_now)
        # Check sheets in source book for new curve columns or new books
        all_sheets_names = []
        try:
            all_sheets_names = [s.name for s in op.find_book('w', src_book_name)] if hasattr(op.find_book('w', src_book_name), "__iter__") else []
        except Exception:
            pass
        # Find new workbooks added since start
        b_after = bnames()
        out[f"fitpoly_{oy_mode}"]["all_books"] = b_after
    except Exception as e:
        out[f"fitpoly_{oy_mode}_err"] = str(e)

# Save freshly generated fitted curve into our own new columns on a SEPARATE book via oy range to verify exact oy syntax
try:
    # Find where fitpoly wrote its curve: look for new books created after fitpoly
    pass
except Exception:
    pass

RET = out
""", 120.0))

    S.append(("smooth_methods_and_oy", r"""
wb = op.new_book("w", lname="SmoothProbe")
ws = get_wks(wb, 0)
import numpy as np
rng = np.random.default_rng(11)
xs = np.linspace(0, 6 * np.pi, 300)
ys = np.sin(xs) + rng.normal(0, 0.35, len(xs))
put(ws, 0, xs.round(4), "Time", "s", 4)
put(ws, 1, ys.round(5), "NoisyY", "", 1)
sr = sheet_ref(ws)
out = {"cols_before": ws.cols, "rows": ws.rows}

# 1. smooth without oy: does Origin auto-append column?
cols_b = ws.cols
r1 = po.LT_execute(f"smooth iy:={sr}!(1,2) method:=sg npts:=15 polyorder:=3")
out["sg_default_oy"] = {"ret": str(r1), "cols_after": ws.cols}
if ws.cols > cols_b:
    vals = ws.to_list(ws.cols - 1)
    # Also check last col long name and where X came from
    xnew = ws.to_list(ws.cols - 2)
    out["sg_default_oy"]["last_col_lname"] = ws.get_label(ws.cols - 1, "L")
    out["sg_default_oy"]["prev_col_lname"] = ws.get_label(ws.cols - 2, "L")
    out["sg_default_oy"]["vals_head"] = [round(float(v), 4) for v in vals[:5]]
    out["sg_default_oy"]["vals_len"] = len(vals)
    out["sg_default_oy"]["prev_col_is_x"] = abs(float(xnew[0]) - float(xs[0])) < 1e-3

# 2. smooth with explicit oy into a newly allocated column (preserving raw col 1!)
raw_before = list(ws.to_list(1))
# Add fresh Y column via wks.obj add? originpro wks has add_col or set cols? Check methods:
out["wks_col_methods"] = [m for m in dir(ws) if "col" in m.lower() and not m.startswith("_")]
try:
    ws.add_col()
except Exception as e:
    # fallback: from_list at index ws.cols
    w = ws.cols
    put(ws, w, [0.0] * ws.rows, "Smoothed", "", 1)
n_y_col0 = ws.cols - 1  # 0-based index of last column
oy_1based = n_y_col0 + 1
oy_str = f"{sr}!(1,{oy_1based})"
r2 = po.LT_execute(f"smooth iy:={sr}!(1,2) method:=sg npts:=21 polyorder:=3 oy:={oy_str}")
vals2 = ws.to_list(n_y_col0)
out["sg_explicit_oy"] = {
    "ret": str(r2), "oy_str": oy_str,
    "col_len_nonnull": sum(1 for v in vals2 if v is not None and v == v),
    "raw_col_unchanged": list(ws.to_list(1))[:10] == raw_before[:10],
    "smoothed_head": [round(float(v), 4) for v in vals2[:5]],
    "col_lname": ws.get_label(n_y_col0, "L"),
}

# 3. Test lw (Lowess) and fft and aav into separate explicit new columns
for meth, extra in [("aav", "npts:=11"), ("fft", "cutoff:=0.15"), ("lw", "span:=0.2")]:
    widx = ws.cols
    put(ws, widx, [0.0] * ws.rows, f"Sm_{meth}", "", 1)
    oy_c = f"{sr}!(1,{widx+1})"
    rr = po.LT_execute(f"smooth iy:={sr}!(1,2) method:={meth} {extra} oy:={oy_c}")
    vv = ws.to_list(widx)
    valid = [v for v in vv if v is not None and v == v and abs(v) < 1e200]
    out[f"smooth_{meth}"] = {"ret": str(rr), "n_valid": len(valid), "head": [round(float(v), 4) for v in vv[:4]]}

# Check any new graphs created by smooth
out["graphs_total_now"] = len(gnames())
# Plot raw + smoothed into new graph for visual check
gp = op.new_graph(template="LINE")
gp[0].add_plot(ws, coly=1, colx=0, type="l")
gp[0].add_plot(ws, coly=n_y_col0, colx=0, type="l")
out["smooth_compare_plot"] = save_gp(gp, "smooth_compare")
RET = out
""", 90.0))

    S.append(("export_and_project_save", r"""
from pathlib import Path
import json
w = op.find_sheet("w", C["w_xy"])
gp = op.new_graph(template="LINE")
gl = gp[0]
for cy in (1, 2):
    gl.add_plot(w, coly=cy, colx=0, type="l")
gl.axis("x").title = "Time (s)"
gl.axis("y").title = "Signal"

exp_dir = Path(r"build/probe2_exports")
exp_dir.mkdir(parents=True, exist_ok=True)
out = {}

# DPI and raster size check via expGraph / save_fig
for key, fmt, width in [("png_1000", "png", 1000), ("png_1600", "png", 1600), ("tif_1200", "tif", 1200), ("jpg_1000", "jpg", 1000), ("pdf", "pdf", 0), ("svg", "svg", 0), ("eps", "eps", 0), ("emf", "emf", 0)]:
    p = exp_dir / f"test_{key}.{fmt}"
    if p.exists():
        p.unlink()
    err = None
    try:
        kw = {"type": fmt, "replace": True}
        if fmt in ("png", "tif", "jpg") and width:
            kw["width"] = width
        r = gp.save_fig(str(p), **kw)
    except Exception as e:
        err = str(e)
    # If pdf/svg/eps/emf failed or missing, try expGraph directly
    if not p.exists() or p.stat().st_size == 0:
        script = f'expGraph -sw type:={fmt} path:="{exp_dir}" filename:="test_{key}" overwrite:=replace'
        try:
            gp.lt_exec(script)
        except Exception as e2:
            err = str(err) + " | " + str(e2)
    exists = p.exists()
    info = {"exists": exists, "bytes": p.stat().st_size if exists else 0, "err": err}
    if exists:
        raw = p.read_bytes()
        info["magic"] = raw[:8].hex()
        info["ascii_head"] = raw[:16].decode("ascii", errors="replace").replace("\n", " ")
        if fmt == "png" and raw[:8] == b"\x89PNG\r\n\x1a\n":
            import struct
            info["px"] = list(struct.unpack(">II", raw[16:24]))
        if fmt == "svg":
            txt = raw[:400].decode("utf-8", errors="ignore")
            info["svg_head"] = txt[:200]
    out[key] = info

# Inspect expGraph OXF tr/tr1 DPI child nodes to know DPI setting syntax
try:
    import xml.etree.ElementTree as ET
    from pathlib import Path as P2
    for x in P2(r"C:\Program Files\OriginLab\Origin2027\X-Functions").rglob("expGraph.OXF"):
        tree = ET.parse(x)
        root = tree.getroot()
        vars_el = root.find("vars")
        tr_nodes = {}
        for v in vars_el:
            tx = {c.tag: (c.text or "") for c in v}
            nm = tx.get("name", "")
            if nm in ("tr", "tr1"):
                # dump inner tree XML tags
                for ch in v:
                    if ch.tag in ("tr", "tr1", "value") or "XML" in ch.tag.upper() or ch.tag == "tree":
                        tr_nodes[nm + "_" + ch.tag] = (ch.text or "")[:1500]
        out["expgraph_tr_xml"] = tr_nodes
        break
except Exception as e:
    out["expgraph_tr_err"] = str(e)

# Save project .opju and check IsModified transitions
mod_before_save = bool(session._po()._app.GetIsModified())
opju_path = exp_dir / "probe_project.opju"
if opju_path.exists():
    opju_path.unlink()
save_ok = None
save_err = None
try:
    import inspect
    out["op_save_sig"] = str(inspect.signature(op.save))
    save_ok = op.save(str(opju_path))
except Exception as e:
    save_err = str(e)
mod_after_save = bool(session._po()._app.GetIsModified())
out["opju_save"] = {"ret": str(save_ok), "err": save_err, "exists": opju_path.exists(),
                    "bytes": opju_path.stat().st_size if opju_path.exists() else 0,
                    "modified_before": mod_before_save, "modified_after": mod_after_save}
st = session.status()
out["session_status_fields"] = list(st.keys())
out["session_is_modified"] = st.get("is_modified")

# Test opening .opju into current session (only after save so nothing unsaved is lost!)
# Make small new change so modified=True again, then save again, then open
wb_extra = op.new_book("w", lname="TempBeforeOpen")
_ = wb_extra.name
try:
    session._po()._app.SetIsModified(True) if hasattr(session._po()._app, "SetIsModified") else None
except Exception:
    pass
# Save once more cleanly, then call op.open on saved opju and see behavior
op.save(str(opju_path))
# Create temp dirty marker column on wb_extra, save to temp2 instead so opju is clean, then op.open(opju)
opju2 = exp_dir / "probe_project_dirty.opju"
# Just call op.open(opju_path) directly after save (project saved, modified False -> safe!)
open_err = None
open_ret = None
try:
    open_ret = op.open(str(opju_path))
except Exception as e:
    open_err = str(e)
out["op_open_after_save"] = {"ret": str(open_ret), "err": open_err, "w_xy_still_found": op.find_sheet("w", sheet_ref(w)) is not None}

RET = out
""", 120.0))

    return S
