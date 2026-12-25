"""Verified Origin plot recipes (canonical key + aliases -> exact Origin strategy).

Every recipe here was probed and visually inspected (exported PNG checked) on
OriginPro 2027 in this environment. Built-in templates live in the Origin install
root directory; plot IDs come from Origin's Plot Type IDs reference / oPlotIDs.h.

Strategy kinds consumed by ``plotting.py``:
- ``add_loop``: per-Y ``gl.add_plot(range_str, type=...)`` + optional set options + group/rescale.
- ``plotxy``: ``plotxy iy:=<range> plot:=<id> ogl:=[<new template:=<tpl>>] rescale:=1``.
- ``plotm``: matrix ``plotm im:=<range> plot:=<id> ...``.
- ``plotxyz``: worksheet XYZ ``plotxyz iz:=<range> plot:=<id> ...``.
- Named special strategies handled explicitly in ``plotting.py`` (bubble staging,
  error-bar association via ``set -o/-ox``, windrose XF + label cleanup, etc.).
"""
from __future__ import annotations

from dataclasses import dataclass
from difflib import get_close_matches

from .errors import OriginMcpError


@dataclass(frozen=True)
class Recipe:
    key: str
    label_zh: str
    category: str
    source: str
    strategy: str
    template: str
    aliases: tuple[str, ...] = ()
    plot_code: int | None = None
    type_code: str | int = "?"
    connect_code: int | None = None
    extra_set: tuple[str, ...] = ()
    requires: tuple[str, ...] = ("y",)
    supports_multi_y: bool = True
    notes: str = ""


_R_LIST: list[Recipe] = [
    # ---------------- Basic XY ----------------
    Recipe("line", "折线图", "basic", "xy", "add_loop", "LINE", ("折线", "line", "折线曲线"), type_code="l", requires=("y",)),
    Recipe("scatter", "散点图", "basic", "xy", "add_loop", "SCATTER", ("散点", "scatter"), type_code="s", requires=("y",)),
    Recipe("line_symbol", "点线图（线+符号）", "basic", "xy", "add_loop", "LINESYMB", ("linesymb", "line+symbol", "点线图", "折线加符号", "线符号图"), type_code="y", requires=("y",)),
    Recipe("spline", "样条平滑曲线", "basic", "xy", "add_loop", "LINE", ("spline", "样条", "平滑曲线", "bspline_line"), type_code="l", connect_code=9, requires=("y",)),
    Recipe("step_horz", "水平阶梯图", "basic", "xy", "add_loop", "LINE", ("step", "阶梯图", "阶梯线", "水平阶梯"), type_code="l", connect_code=11, requires=("y",), notes="先水平后垂直阶梯；垂直优先用 step_vert"),
    Recipe("step_vert", "垂直阶梯图", "basic", "xy", "add_loop", "LINE", ("step_vert", "垂直阶梯", "竖直阶梯", "step_vertical"), type_code="l", connect_code=12, requires=("y",)),
    Recipe("area", "面积图", "basic", "xy", "add_loop", "AREA", ("area", "面积", "填充面积图"), type_code=204, requires=("y",)),
    Recipe("drop_line", "垂线散点图（点到X轴垂线）", "basic", "xy", "add_loop", "SCATTER", ("drop_line", "drop", "垂线图", "落线图"), type_code="s", extra_set=("-lv 1",), requires=("y",)),
    Recipe("lollipop", "棒棒糖图", "basic", "xy", "add_loop", "SCATTER", ("lollipop", "棒棒糖"), type_code="s", extra_set=("-lv 1",), requires=("y",)),
    # ---------------- Column / Bar / Stack ----------------
    Recipe("column", "柱状图", "bar_column", "xy", "plotxy", "COLUMN", ("column", "柱图", "竖直柱状图", "条形柱状"), plot_code=203, requires=("y",)),
    Recipe("grouped_column", "分组并排柱状图", "bar_column", "xy", "plotxy", "COLUMN", ("grouped_column", "分组柱状图", "并排柱状图", "簇状柱图"), plot_code=203, requires=("y",)),
    Recipe("bar", "水平条形图", "bar_column", "xy", "plotxy", "BAR", ("bar", "条形图", "横条图", "横向柱状图"), plot_code=215, requires=("y",)),
    Recipe("stacked_column", "堆积柱状图", "bar_column", "xy", "plotxy", "StackColumn", ("stacked_column", "堆积柱", "堆叠柱状图", "stackcolumn"), plot_code=213, requires=("y",)),
    Recipe("stacked_bar", "堆积条形图", "bar_column", "xy", "plotxy", "STACKBAR", ("stacked_bar", "堆积条形图", "堆叠横条图"), plot_code=216, requires=("y",)),
    Recipe("percent_stacked_column", "百分比堆积柱状图", "bar_column", "xy", "plotxy", "StackColP", ("percent_stacked_column", "百分比堆积柱", "归一化堆积柱", "stackcolp"), plot_code=213, requires=("y",)),
    Recipe("percent_stacked_bar", "百分比堆积条形图", "bar_column", "xy", "plotxy", "StackBarP", ("percent_stacked_bar", "百分比堆积条", "百分比堆积条形图"), plot_code=216, requires=("y",)),
    Recipe("stacked_area", "堆积面积图", "bar_column", "xy", "plotxy", "StackArea", ("stacked_area", "堆积面积", "堆叠面积图"), plot_code=214, requires=("y",)),
    Recipe("floating_bar", "浮动区间条形图", "bar_column", "floating", "floating", "FLOATBAR", ("floating_bar", "floating_column", "floatbar", "浮动条", "区间条形图", "甘特条"), plot_code=207, requires=("x", "low", "high"), supports_multi_y=False, notes="需要 low/high 两列上下界（或 y 给两列）"),
    # ---------------- Statistical: box / violin / hist ----------------
    Recipe("box", "箱线图", "statistical", "y_only", "box", "BOX", ("box", "boxplot", "箱型图", "盒子图"), plot_code=206, requires=("y",), notes="不给 group 时每个 Y 列一个箱体；给 group 分组列时画索引箱线图"),
    Recipe("box_scatter", "箱线+散点叠加图", "statistical", "y_only", "plotxy_yonly", "BOX+DATA+NORMAL", ("box_data", "box_scatter", "box+data", "箱线带散点"), plot_code=230, requires=("y",)),
    Recipe("violin", "小提琴图", "statistical", "y_only", "plotxy_yonly", "Violin", ("violin", "小提琴"), plot_code=230, requires=("y",)),
    Recipe("violin_box", "小提琴+箱线图", "statistical", "y_only", "plotxy_yonly", "ViolinBox", ("violin_box", "带箱小提琴", "小提琴箱线"), plot_code=230, requires=("y",)),
    Recipe("violin_data", "小提琴+数据点图", "statistical", "y_only", "plotxy_yonly", "ViolinData", ("violin_data", "小提琴散点"), plot_code=230, requires=("y",)),
    Recipe("half_violin", "半小提琴+抖动散点图", "statistical", "y_only", "plotxy_yonly", "HalfViolin", ("half_violin", "半小提琴", "雨云图基础版"), plot_code=230, requires=("y",)),
    Recipe("violin_quartile", "四分位小提琴图", "statistical", "y_only", "plotxy_yonly", "ViolinQuartile", ("violin_quartile", "四分位小提琴"), plot_code=230, requires=("y",)),
    Recipe("histogram", "直方图", "statistical", "y_only", "plotxy_yonly", "Hist", ("hist", "histogram", "频率分布直方图"), plot_code=219, requires=("y",)),
    Recipe("histogram_multi", "多系列对比直方图", "statistical", "y_only", "plotxy_yonly", "HistStacked", ("histogram_stacked", "hist_stacked", "多系列直方图", "并列直方图"), plot_code=219, requires=("y",)),
    Recipe("histogram_prob", "概率百分比直方图（直方图+累计概率曲线）", "statistical", "y_only", "plotxy_yonly", "HistProb", ("hist_prob", "histogram_prob", "概率直方图", "百分比直方图"), plot_code=219, requires=("y",), supports_multi_y=False, notes="画直方图并自动生成右轴累计百分比曲线（官方 HistProb 模板）"),
    Recipe("errorbar_y", "Y 误差棒图", "statistical", "xy", "errorbar", "SCATTER", ("errorbar", "errorbar_y", "yerr", "y误差棒", "误差棒图", "带误差棒散点"), requires=("y", "yerr"), notes="默认散点+Y误差棒；base 参数可指定 line/linesymb"),
    Recipe("errorbar_x", "X 误差棒图", "statistical", "xy", "errorbar", "SCATTER", ("errorbar_x", "xerr", "x误差棒"), requires=("x", "y", "xerr"), supports_multi_y=False),
    Recipe("errorbar_xy", "XY 双向误差棒图", "statistical", "xy", "errorbar", "SCATTER", ("errorbar_xy", "xyerr", "双向误差棒"), requires=("x", "y", "xerr", "yerr"), supports_multi_y=False),
    Recipe("grouped_summary_bar", "分组均值/统计柱状图（带误差）", "statistical", "group", "gin_summary", "COLUMN", ("mean_bar", "summary_bar", "均值柱状图", "带误差柱形图", "gindexed"), requires=("y", "group"), notes="按 group 分组统计 mean/SE/SD 等并画带误差棒的柱/条图"),
    # ---------------- Bubble / color / density ----------------
    Recipe("bubble", "气泡图（第三列控制大小）", "statistical", "bubble", "bubble", "bubble", ("bubble", "气泡", "气泡散点图"), plot_code=193, requires=("x", "y", "size"), supports_multi_y=False),
    Recipe("color_mapped_scatter", "色标映射散点图", "statistical", "color_xy", "colormap_scatter", "colormapped", ("colormap_scatter", "color_mapped_scatter", "色标散点", "颜色映射散点", "彩色散点图"), plot_code=247, requires=("x", "y", "color"), supports_multi_y=False),
    Recipe("bubble_color", "彩色气泡图（同列控大小与颜色）", "statistical", "bubble", "bubble_color", "bubblecmap", ("bubble_colormap", "bubble_color", "彩色气泡", "色标气泡"), plot_code=194, requires=("x", "y", "size"), supports_multi_y=False),
    Recipe("marginal", "边际分布散点图（主图+边缘直方图）", "statistical", "xy", "marginal", "MarginHist", ("marginal", "marginal_scatter", "边际图", "边缘分布图", "jointplot"), requires=("x", "y"), supports_multi_y=False),
    Recipe("hexbin", "六边形分箱密度图", "density", "xy", "heatmapxy", "Hexbin", ("hexbin", "hex", "六边形密度图", "蜂巢密度图"), requires=("x", "y"), supports_multi_y=False, notes="可选参数 shape='hex'，stats='count'"),
    Recipe("density_heatmap", "二维密度热图", "density", "xy", "heatmapxy", "Heatmap", ("heatmap_xy", "density_heatmap", "二维密度热图", "xy密度图"), requires=("x", "y"), supports_multi_y=False, notes="XY 点密度统计热图（非矩阵热图）"),
    # ---------------- Pie / Polar / Windrose / Radar ----------------
    Recipe("pie", "饼图", "polar_special", "categorical_xy", "pie", "PIE", ("pie", "饼状图", "饼图"), plot_code=225, requires=("x", "y"), supports_multi_y=False),
    Recipe("doughnut", "环形图（甜甜圈图）", "polar_special", "categorical_xy", "doughnut", "Doughnut", ("donut", "doughnut", "环形图", "甜甜圈图"), plot_code=230, requires=("x", "y"), supports_multi_y=False),
    Recipe("polar_line", "极坐标折线图", "polar_special", "polar", "polar", "PolarRThetaLine", ("polar", "polar_line", "极坐标", "极坐标曲线"), plot_code=230, requires=("theta", "r"), supports_multi_y=False, notes="theta 为角度列（度），r 为半径列"),
    Recipe("polar_scatter", "极坐标散点图", "polar_special", "polar", "polar", "PolarRThetaScatter", ("polar_scatter", "极坐标散点"), plot_code=230, requires=("theta", "r"), supports_multi_y=False),
    Recipe("radar", "雷达图", "polar_special", "categorical_xy", "radar", "Radar", ("radar", "spider", "蜘蛛图", "雷达图"), plot_code=230, requires=("x", "y"), supports_multi_y=True, notes="x 给分类标签列，y 给一到多个数值系列列"),
    Recipe("windrose", "风玫瑰图（风向风速分箱）", "polar_special", "windrose", "windrose", "WindRose", ("windrose", "wind_rose", "风玫瑰", "风向玫瑰图"), requires=("direction", "speed"), supports_multi_y=False),
    # ---------------- Matrix / Contour / Heatmap ----------------
    Recipe("heatmap", "矩阵热图", "contour_heatmap", "matrix", "plotm", "HeatMap", ("heatmap", "heat_map", "热图", "热力图", "矩阵热图"), plot_code=105, requires=(), supports_multi_y=False),
    Recipe("contour", "填充等高线图", "contour_heatmap", "matrix", "plotm", "CONTOUR", ("contour", "contourf", "等高线图", "填充等高线"), plot_code=226, requires=(), supports_multi_y=False),
    Recipe("contour_lines", "等高线线图（带数值标注）", "contour_heatmap", "matrix", "plotm", "CONTLINE", ("contline", "contour_line", "等高线线", "等高线"), plot_code=226, requires=(), supports_multi_y=False),
    Recipe("tricontour", "XYZ 等高线图（散点/三角剖分）", "contour_heatmap", "xyz", "plotxyz", "TRICONTOUR", ("tricontour", "contour_xyz", "xyz_contour", "xyz等高线", "三角等高线"), plot_code=243, requires=("z",), supports_multi_y=False),
    # ---------------- 3D ----------------
    Recipe("surface_3d", "3D 色图曲面图", "three_d", "xyz_or_matrix", "surface3d", "glCMAP", ("surface_3d", "surface", "3d", "3d曲面", "三维曲面", "曲面图"), plot_code=103, requires=(), supports_multi_y=False),
    Recipe("mesh_3d", "3D 网格曲面图", "three_d", "matrix", "plotm", "glMesh", ("mesh_3d", "mesh", "三维网格曲面"), requires=(), supports_multi_y=False),
    Recipe("wireframe_3d", "3D 线框曲面图", "three_d", "xyz_or_matrix", "wireframe3d", "WIREFRM", ("wireframe_3d", "wireframe", "线框图", "三维线框"), plot_code=242, requires=(), supports_multi_y=False),
    Recipe("scatter_3d", "3D 散点图", "three_d", "xyz", "plotxyz", "gl3D", ("scatter_3d", "3d_scatter", "三维散点", "3d散点"), plot_code=240, requires=("z",), supports_multi_y=False),
    Recipe("bar_3d", "3D 柱状图", "three_d", "xyz", "plotxyz", "gl3DBars", ("bar_3d", "bar3d", "三维柱状图", "3d柱图"), plot_code=242, requires=("z",), supports_multi_y=False),
    Recipe("waterfall_3d", "3D 瀑布图", "three_d", "xy", "plotxy", "glWater3D", ("waterfall_3d", "waterfall", "三维瀑布图", "瀑布图3d"), plot_code=210, requires=("y",), supports_multi_y=True),
    Recipe("ribbon_3d", "3D 带状图", "three_d", "xy", "plotxy", "RIBBON", ("ribbon_3d", "ribbon", "三维带状图"), plot_code=211, requires=("y",), supports_multi_y=True),
    # ---------------- Ternary & Offset stack ----------------
    Recipe("ternary", "三元相图（三元散点）", "ternary", "ternary", "ternary", "TERNARY", ("ternary", "三元图", "三元相图", "三角图"), plot_code=245, requires=("x", "y", "z"), supports_multi_y=False),
    Recipe("offset_stack", "二维偏移堆叠谱线（叠谱图）", "basic", "xy", "offset_stack", "OffsetStackY", ("offset_stack", "waterfall_2d", "叠谱图", "偏移堆叠", "堆叠谱线", "光谱堆叠"), plot_code=230, requires=("y",), notes="XRD/Raman/IR 等多条光谱共用一套坐标轴纵向错开"),
]

RECIPES: dict[str, Recipe] = {r.key: r for r in _R_LIST}
if len(RECIPES) != len(_R_LIST):  # pragma: no cover
    raise RuntimeError("Duplicate recipe keys in recipes.py")

_ALIAS_MAP: dict[str, str] = {}
for _r in RECIPES.values():
    for _tok in (_r.key, _r.label_zh, *_r.aliases):
        _cf = _tok.strip().casefold()
        if _cf and _cf not in _ALIAS_MAP:
            _ALIAS_MAP[_cf] = _r.key


def find_recipe(plot_type: str) -> Recipe:
    if not plot_type or not isinstance(plot_type, str) or not plot_type.strip():
        raise OriginMcpError("plot_type 不能为空", hint="传入图类型名称（中英文均可，如 'scatter'、'violin'、'热图'），或用 recipe_catalog() 查看全部支持图型")
    s = plot_type.strip().casefold().replace(" ", "_")
    if s in _ALIAS_MAP:
        return RECIPES[_ALIAS_MAP[s]]
    raw = plot_type.strip().casefold()
    if raw in _ALIAS_MAP:
        return RECIPES[_ALIAS_MAP[raw]]
    candidates = list(_ALIAS_MAP.keys())
    close = get_close_matches(s, candidates, n=5, cutoff=0.45)
    matched_keys = []
    for m in close:
        k = _ALIAS_MAP[m]
        if k not in matched_keys:
            matched_keys.append(k)
    hint = "可用 plot_type='list' 查看全部内置图型，或传 template='<Origin模板名>' 使用自定义模板。"
    if matched_keys:
        hint = f"你是不是想要: {', '.join(matched_keys)}？{hint}"
    raise OriginMcpError(f"未知图类型 '{plot_type}'", hint=hint)


def recipe_catalog(category: str = "all", query: str = "") -> list[dict]:
    q = query.strip().casefold()
    out = []
    for r in RECIPES.values():
        if category and category != "all" and r.category != category:
            continue
        if q:
            hay = " ".join([r.key, r.label_zh, *r.aliases]).casefold()
            if q not in hay:
                continue
        out.append({
            "key": r.key,
            "label_zh": r.label_zh,
            "aliases": list(r.aliases),
            "category": r.category,
            "source": r.source,
            "requires": list(r.requires),
            "supports_multi_y": r.supports_multi_y,
            "notes": r.notes,
        })
    return out
