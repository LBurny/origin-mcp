"""Probe2 steps B: box/violin/grouped/bubble/density + matrix/3D/XYZ/ternary/offset recipes."""
from __future__ import annotations


def steps_b() -> list[tuple[str, str, float]]:
    S: list[tuple[str, str, float]] = []

    S.append(("box_variants", r"""
w = op.find_sheet("w", C["w_xy"])
sr = sheet_ref(w)
out = {}
# 1. plotxy 206 with pure Y range !(2:4)
gps, r, scr = run_plotxy(f"{sr}!(2:4)", 206, "BOX")
gp = first_gp(gps, fallback_active=False)
out["box_206_yrange_2_4"] = save_gp(gp, "box_206_234") if gp is not None else {"found_new": len(gps), "script": scr}

# 2. add_plot per Y with colx=-1 into BOX template
gp2 = op.new_graph(template="BOX")
for cy in (1, 2, 3):
    gp2[0].add_plot(w, coly=cy, colx=-1, type="?")
out["box_add_colx_minus1"] = save_gp(gp2, "box_add_colx_m1")

# 3. Single Y box with colx=-1
gp3 = op.new_graph(template="BOX")
gp3[0].add_plot(w, coly=1, colx=-1, type="?")
out["box_single_y"] = save_gp(gp3, "box_single")

# 4. BOX+DATA+NORMAL with add_plot loop
gp4 = op.new_graph(template="BOX+DATA+NORMAL")
for cy in (1, 2, 3):
    gp4[0].add_plot(w, coly=cy, colx=-1, type="?")
out["box_data_normal"] = save_gp(gp4, "box_data_normal")

# 5. plotxy 206 via col range string [Book]1!col(2):col(4)? Use direct range [Book]1!(2:4) already done; also test wks.lt_range + !(2:4) with plot:=230 BOX
gp5s = run_plotxy(f"{sr}!(2:4)", 230, "BOX")
gp5 = first_gp(gp5s[0], fallback_active=False)
out["box_230_yrange"] = save_gp(gp5, "box_230") if gp5 is not None else None
RET = out
""", 90.0))

    S.append(("indexed_box_group_summary_plot_group", r"""
wg = op.find_sheet("w", C["w_grp"])
srg = sheet_ref(wg)
out = {}

# 1. Indexed box plot_gboxindexed with dest:=graph
b0 = set(bnames())
gps, r, scr = run_lt_graphs(f"plot_gboxindexed irng:={col_ref(wg, 3)} group:={col_ref(wg, 1)} dest:=graph")
out["indexed_box_xf"] = {"ret": str(r), "n_new_graphs": len(gps), "script": scr, "new_books": [b for b in bnames() if b not in b0]}
if gps:
    out["indexed_box_xf"].update(save_gp(gps[0], "indexed_box_xf"))
else:
    # activate graph fallback: check active graph name
    try:
        ag = op.find_graph("")
        out["indexed_box_xf"]["active_graph"] = ag.name if ag else None
        if ag is not None and len(gps) == 0:
            out["indexed_box_xf"].update(save_gp(ag, "indexed_box_active"))
    except Exception:
        pass

# 2. Grouped summary bar with error bars: plot_gindexed dataf:=raw (or summarized?) -> test dataf:=raw
for dval in ("raw", 0):
    b1 = set(bnames())
    script = f"plot_gindexed dataf:={dval} iy:={col_ref(wg, 3)} group:={col_ref(wg, 1)} plottype:=column errstats:=se_mean dest:=graph"
    if isinstance(dval, int):
        # int 0 may mean summarized; skip if raw worked and produced graph
        pass
    gps2, r2, scr2 = run_lt_graphs(script)
    key = f"gin_d{dval}"
    out[key] = {"ret": str(r2), "n_new_graphs": len(gps2), "script": scr2, "new_books": [b for b in bnames() if b not in b1]}
    if gps2:
        out[key].update(save_gp(gps2[0], f"gindexed_{dval}"))

# 3. Two grouping columns (main group + subgroup): group:=range of 2 cols [Book]!(1,2)
gcol2 = f"{srg}!(1,2)"
gps3, r3, scr3 = run_lt_graphs(f"plot_gindexed dataf:=raw iy:={col_ref(wg, 3)} group:={gcol2} plottype:=bar errstats:=sd dest:=graph")
out["gin_two_groups"] = {"ret": str(r3), "n_new_graphs": len(gps3), "script": scr3}
if gps3:
    out["gin_two_groups"].update(save_gp(gps3[0], "gin_two_groups"))

# 4. plot_group with multi-Y columns and horz group col on w_xy (Condition col 9 = col I, Y cols 2:4)
wx = op.find_sheet("w", C["w_xy"])
gx_before = set(gnames())
pg_script = f"plot_group iy:={sheet_ref(wx)}!(2:4) type:=column horz:={col_ref(wx, 9)}"
r4 = po.LT_execute(pg_script)
new4 = [n for n in gnames() if n not in gx_before]
gp4 = op.find_graph(new4[0]) if new4 else None
out["plot_group_column"] = {"ret": str(r4), "n_new": len(new4), "script": pg_script}
if gp4 is not None:
    out["plot_group_column"].update(save_gp(gp4, "plot_group_col"))

# 5. plot_group scatter with group column horz on w_grp (x=? need X numeric: use w_xy col1 Y vs col2 Y grouped by Condition col9)
gx_b2 = set(gnames())
pg_s = f"plot_group iy:={sheet_ref(wx)}!((1,2),(1,3)) type:=scatter horz:={col_ref(wx, 9)}"
try:
    r5 = po.LT_execute(pg_s)
except Exception as e:
    r5 = str(e)
new5 = [n for n in gnames() if n not in gx_b2]
out["plot_group_xy_pairs"] = {"ret": str(r5), "n_new": len(new5), "script": pg_s}
if new5:
    gp5 = op.find_graph(new5[0])
    out["plot_group_xy_pairs"].update(save_gp(gp5, "plot_group_pairs"))
RET = out
""", 90.0))

    S.append(("violin_variants", r"""
w = op.find_sheet("w", C["w_xy"])
sr = sheet_ref(w)
out = {}
for tpl in ["Violin", "ViolinBox", "ViolinData", "HalfViolin", "ViolinQuartile"]:
    # A: add_plot per Y with colx=-1 type '?'
    gp = op.new_graph(template=tpl)
    for cy in (1, 2, 3):
        try:
            gp[0].add_plot(w, coly=cy, colx=-1, type="?")
        except Exception:
            pass
    out[f"{tpl}_add"] = save_gp(gp, f"{tpl}_add")

    # B: plotxy 230 with Y range (2:4) or XY range (1,2:4)?
    gps, r, scr = run_plotxy(f"{sr}!(2:4)", 230, tpl)
    gp2 = first_gp(gps, fallback_active=False)
    out[f"{tpl}_230_yrange"] = save_gp(gp2, f"{tpl}_230") if gp2 is not None else {"found_new": len(gps), "script": scr}
RET = out
""", 120.0))

    S.append(("bubble_and_colormapped", r"""
w = op.find_sheet("w", C["w_xy"])
sr = sheet_ref(w)
out = {}
# Bubble indexed size 193: XYY = x(1), y(2), size(7)
for key, pid, tpl, rng_s in [
    ("bubble_193_default_tpl", 193, None, f"{sr}!(1,2,7)"),
    ("bubble_193_bubble_tpl", 193, "bubble", f"{sr}!(1,2,7)"),
    ("bubble_193_scatter_tpl", 193, "scatter", f"{sr}!(1,2,7)"),
    ("bubble_194_cmap", 194, "bubblecmap", f"{sr}!(1,2,7)"),
    ("bubble_248_size_color", 248, None, f"{sr}!(1,2,7,8)"),
    ("bubble_248_t3cols", 248, "scatter", f"{sr}!(1,2:4)"),
    ("colormapped_247", 247, "colormapped", f"{sr}!(1,2,8)"),
    ("colormapped_247_scatter_tpl", 247, "scatter", f"{sr}!(1,2,8)"),
]:
    gps, r, scr = run_plotxy(rng_s, pid, tpl)
    gp = first_gp(gps, fallback_active=False)
    out[key] = save_gp(gp, key) if gp is not None else {"found_new": len(gps), "script": scr}
RET = out
""", 90.0))

    S.append(("hexbin_kde_marginal", r"""
w = op.find_sheet("w", C["w_xy"])
sr = sheet_ref(w)
out = {}
# Hexbin via plotxy 136 and template Hexbin 230
for key, pid, tpl in [("hexbin_136", 136, None), ("hexbin_136_tpl", 136, "Hexbin"), ("hexbin_230", 230, "Hexbin")]:
    gps, r, scr = run_plotxy(f"{sr}!(1,2)", pid, tpl)
    gp = first_gp(gps, fallback_active=False)
    out[key] = save_gp(gp, key) if gp is not None else {"found_new": len(gps), "script": scr}

# DensityDots template
gpd = op.new_graph(template="DensityDots")
try:
    gpd[0].add_plot(w, coly=1, colx=0, type="?")
except Exception as e:
    out["densitydots_err"] = str(e)
out["densitydots_add"] = save_gp(gpd, "densitydots_add")

# plot_heatmapxy XF (rect and hex) -> find new graphs AND new workbooks
for shp in ["rect", "hex"]:
    b0 = set(bnames())
    gps, r, scr = run_lt_graphs(f"plot_heatmapxy iy:={sr}!(1,2) shape:={shp} stats:=count")
    nb = [b for b in bnames() if b not in b0]
    key = f"heatmapxy_{shp}_xf"
    out[key] = {"ret": str(r), "n_new_graphs": len(gps), "new_books": nb, "script": scr}
    if gps:
        out[key].update(save_gp(gps[0], key))
    elif nb:
        # Inspect whether report book holds embedded graph
        try:
            mb = op.find_book('w', nb[0])
            info_emb = []
            for s in mb:
                try:
                    # worksheet embedded objects via wks.obj.GraphObjects?
                    go = s.obj.GraphObjects
                    info_emb.append((s.name, go.Count))
                except Exception:
                    pass
            out[key]["emb"] = info_emb
        except Exception as e:
            out[key]["emb_err"] = str(e)

# plot_kde2 (2D KDE) contour & image
for pl in ["contour", "image"]:
    b0 = set(bnames())
    gps, r, scr = run_lt_graphs(f"plot_kde2 iy:={sr}!(1,2) plot:={pl} points:=60")
    nb = [b for b in bnames() if b not in b0]
    key = f"kde2_{pl}_xf"
    out[key] = {"ret": str(r), "n_new_graphs": len(gps), "new_books": nb, "script": scr}
    if gps:
        out[key].update(save_gp(gps[0], key))

# plot_kde2 on larger smoother dataset? Use w_xyz col1,2 or normal 2D data for better KDE shape
# plot_marginal
b0 = set(bnames())
gps, r, scr = run_lt_graphs(f"plot_marginal iy:={sr}!(1,2) type:=scatter top:=hist right:=hist")
out["marginal_xf"] = {"ret": str(r), "n_new_graphs": len(gps), "script": scr}
if gps:
    out["marginal_xf"].update(save_gp(gps[0], "marginal_xf"))
RET = out
""", 120.0))

    # ---- Matrix heatmap / contour / 3D surface / wireframe ----
    S.append(("matrix_heatmap_contour", r"""
im = C["m_im"]
out = {}
# Heatmap 105 variants
for key, pid, tpl, omit_ogl in [
    ("heatmap_105_default", 105, None, True),
    ("heatmap_105_heatMap_tpl", 105, "HeatMap", False),
    ("heatmap_230_heatMap_tpl", 230, "HeatMap", False),
    ("image_220", 220, "image", False),
]:
    before = set(gnames())
    if omit_ogl:
        scr = f"plotm im:={im} plot:={pid} rescale:=1"
    else:
        scr = f"plotm im:={im} plot:={pid} rescale:=1 ogl:=[<new template:={tpl}>]"
    r = po.LT_execute(scr)
    newn = [n for n in gnames() if n not in before]
    gp = op.find_graph(newn[0]) if newn else None
    out[key] = {"script": scr, "found_new": len(newn)}
    if gp is not None:
        out[key].update(save_gp(gp, key))

# Contour 226 + CONTLINE
for key, tpl in [("contour_226_contour", "CONTOUR"), ("contline_226", "CONTLINE"), ("contour_226_default", None)]:
    before = set(gnames())
    ogl = f"ogl:=[<new template:={tpl}>]" if tpl else "ogl:=[<new template:=contour>]"
    scr = f"plotm im:={im} plot:=226 rescale:=1 {ogl}"
    r = po.LT_execute(scr)
    newn = [n for n in gnames() if n not in before]
    gp = op.find_graph(newn[0]) if newn else None
    if gp is not None:
        out[key] = save_gp(gp, key)
    else:
        out[key] = {"found_new": len(newn), "script": scr}
RET = out
""", 90.0))

    S.append(("matrix_3d_surface_wireframe", r"""
im = C["m_im"]
out = {}
cands = [
    ("surf_103_glCMAP", 103, "glCMAP"),
    ("surf_103_glMesh", 103, "glMesh"),
    ("surf_242_cmap_gdi", 242, "CMAP"),
    ("surf_242_mesh_gdi", 242, "MESH"),
    ("surf_103_cmap_gdi", 103, "CMAP"),
    ("wire_242_wirefrm_gdi", 242, "WIREFRM"),
    ("wire_103_glWireFrm", 103, "GlWireFrm"),
    ("wireface_242", 242, "WIREFACE"),
]
for key, pid, tpl in cands:
    before = set(gnames())
    scr = f"plotm im:={im} plot:={pid} rescale:=1 ogl:=[<new template:={tpl}>]"
    r = po.LT_execute(scr)
    newn = [n for n in gnames() if n not in before]
    gp = op.find_graph(newn[0]) if newn else None
    out[key] = save_gp(gp, key) if gp is not None else {"found_new": len(newn), "script": scr}
RET = out
""", 120.0))

    S.append(("xyz_surface_scatter_contour", r"""
w = op.find_sheet("w", C["w_xyz"])
iz = f"{sheet_ref(w)}!(1,2,3)"
out = {}
cands = [
    ("surf_xyz_103_glCMAP", 103, "glCMAP"),
    ("surf_xyz_103_CMAP_gdi", 103, "CMAP"),
    ("surf_xyz_236_CMAP", 236, "CMAP"),
    ("surf_xyz_238_WIREFRM", 238, "WIREFRM"),
    ("scat3d_xyz_240_gl3D", 240, "gl3D"),
    ("scat3d_xyz_240_3D_gdi", 240, "3D"),
    ("traj3d_xyz_240_TRAJECT", 240, "TRAJECT"),
    ("tricontour_243", 243, "TRICONTOUR"),
    ("tricontline_243", 243, "TRIcontline"),
    ("contour_xyz_243_CONTOUR", 243, "CONTOUR"),
    ("bar3d_xyz_242_gl3DBars", 242, "gl3DBars"),
    ("bar3d_xyz_212_BAR3D", 212, "BAR3D"),
]
for key, pid, tpl in cands:
    script = f"plotxyz iz:={iz} plot:={pid} rescale:=1 ogl:=[<new template:={tpl}>]"
    gps, r, scr = run_lt_graphs(script)
    gp = first_gp(gps, fallback_active=False)
    out[key] = save_gp(gp, key) if gp is not None else {"found_new": len(gps), "script": scr, "ret": str(r)}
RET = out
""", 150.0))

    S.append(("xyy_3d_waterfall_ribbon_bars_and_3dvec", r"""
w = op.find_sheet("w", C["w_xy"])
sr = sheet_ref(w)
out = {}
for key, pid, tpl in [
    ("waterfall_210_glWater3D", 210, "glWater3D"),
    ("waterfall_210_WATERFAL_gdi", 210, "WATERFAL"),
    ("walls_210_WALLS_gdi", 210, "WALLS"),
    ("ribbon_211_RIBBON", 211, "RIBBON"),
    ("ribbonchart_211", 211, "RibbonChart"),
    ("bar3d_xyy_212_BAR3D", 212, "BAR3D"),
    ("bar3d_xyy_212_glBar3D", 212, "glBar3D"),
]:
    gps, r, scr = run_plotxy(f"{sr}!(1,2:4)", pid, tpl)
    gp = first_gp(gps, fallback_active=False)
    out[key] = save_gp(gp, key) if gp is not None else {"found_new": len(gps), "script": scr}

# 3D vector: XYZXYZ 6 cols on small table: x,y,z, dx,dy,dz
wb_v = op.new_book("w", lname="Vec3Probe")
wv = get_wks(wb_v, 0)
import numpy as np
pts = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 1]], dtype=float)
for i in range(3):
    put(wv, i, pts[:, i], f"O{i}", "", 4 if i == 0 else 1)
    put(wv, i + 3, np.array([1.0, 0.6, -0.5, 0.3, 0.8]) * (i + 1), f"V{i}", "", 1)
vsr = sheet_ref(wv)
gps, r, scr = run_lt_graphs(f"plotxyz iz:={vsr}!(1,2,3,4,5,6) plot:=183 ogl:=[<new template:=gl3DVector>]")
gpv = first_gp(gps, fallback_active=False)
out["vector3d_183"] = save_gp(gpv, "vector3d_183") if gpv is not None else {"found_new": len(gps), "script": scr}

# XYAM vector 208: x, y, angle, mag
wb_va = op.new_book("w", lname="VecAM")
wva = get_wks(wb_va, 0)
xx, yy = np.meshgrid(np.linspace(0, 4, 5), np.linspace(0, 4, 5))
ang = np.arctan2(yy - 2, xx - 2)
mag = np.hypot(xx - 2, yy - 2) + 0.5
put(wva, 0, xx.ravel(), "VX", "", 4)
put(wva, 1, yy.ravel(), "VY", "", 1)
put(wva, 2, np.rad2deg(ang).ravel(), "VAng", "", 1)
put(wva, 3, mag.ravel(), "VMag", "", 1)
put(wva, 2, (ang.ravel()).round(4))  # radians safer for angle
gps2, r2, scr2 = run_plotxy(f"{sheet_ref(wva)}!(1,2:4)", 208, "VECTOR")
gpv2 = first_gp(gps2, fallback_active=False)
out["vector_xyam_208"] = save_gp(gpv2, "vector_xyam_208") if gpv2 is not None else {"found_new": len(gps2), "script": scr2}
RET = out
""", 120.0))

    S.append(("ternary_variants", r"""
wt = op.find_sheet("w", C["w_tern"])
tsr = sheet_ref(wt)
out = {}
for key, pid, tpl in [
    ("ternary_245", 245, "TERNARY"),
    ("ternary_line_245", 245, "TERNARYLine"),
]:
    gps, r, scr = run_lt_graphs(f"plotxyz iz:={tsr}!(1,2,3) plot:={pid} rescale:=1 ogl:=[<new template:={tpl}>]")
    gp = first_gp(gps, fallback_active=False)
    out[key] = save_gp(gp, key) if gp is not None else {"found_new": len(gps), "script": scr}

# ternary via add_plot with colz
gp = op.new_graph(template="TERNARY")
try:
    p = gp[0].add_plot(wt, coly=1, colx=0, colz=2, type="?")
    out["ternary_add_colz"] = save_gp(gp, "ternary_add_colz")
except Exception as e:
    out["ternary_add_err"] = str(e)

# ternary contour 185 XYZZ (X=1,Y=2,Z=3,value=4)
for method_tag, cmd in [
    ("plotxy_iy4", f"plotxy iy:={tsr}!(1,2,3,4) plot:=185 ogl:=[<new template:=TernaryContour>]"),
    ("plotxyz_iz4", f"plotxyz iz:={tsr}!(1,2,3,4) plot:=185 ogl:=[<new template:=TernaryContour>]"),
]:
    gps, r, scr = run_lt_graphs(cmd)
    gp2 = first_gp(gps, fallback_active=False)
    out[method_tag] = {"found_new": len(gps), "script": scr}
    if gp2 is not None:
        out[method_tag].update(save_gp(gp2, "ternary_contour_" + method_tag))
RET = out
""", 90.0))

    S.append(("offset_stack_2d", r"""
w = op.find_sheet("w", C["w_xy"])
sr = sheet_ref(w)
out = {}
# A: OffsetStackY template plot:=230 with (1,2:4)
for key, tpl in [("offset_stack_OffsetY_230", "OffsetY"), ("offset_stack_OffsetStackY_230", "OffsetStackY"), ("offset_stack_OffsetXY_230", "OffsetXY")]:
    gps, r, scr = run_plotxy(f"{sr}!(1,2:4)", 230, tpl)
    gp = first_gp(gps, fallback_active=False)
    out[key] = save_gp(gp, key) if gp is not None else {"found_new": len(gps), "script": scr}

# B: LINE graph + 3 add_plot into layer 0 + layer -Y
gp = op.new_graph(template="LINE")
gl = gp[0]
for cy in (1, 2, 3):
    gl.add_plot(w, coly=cy, colx=0, type="l")
try:
    gp.activate()
except Exception:
    pass
gl.lt_exec("layer -Y")
out["offset_layer_dashY_auto"] = save_gp(gp, "offset_layer_dashY")

# Also explicit offset value syntax: layer -Y 0 0.8? test second graph
gp2 = op.new_graph(template="LINE")
gl2 = gp2[0]
for cy in (1, 2, 3):
    gl2.add_plot(w, coly=cy, colx=0, type="l")
try:
    gp2.activate()
except Exception:
    pass
# query after layer -Y: read X and Y registers via lt_exec
gl2.lt_exec("layer -Y; double xo, yo; layer -Y ?;")
gp2.lt_exec("layer -Y")
out["offset_layer_dashY_2"] = save_gp(gp2, "offset_layer_dashY_2")
RET = out
""", 90.0))

    return S
