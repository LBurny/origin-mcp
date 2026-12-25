from __future__ import annotations

import os
import winreg
from pathlib import Path
from typing import Any

# Category keywords (checked in priority order, longest/most-specific first)
_CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("multi_axis_panel", ("doubley", "2ys_", "3ys_", "4ys_", "mYAxes", "doubley_col", "inset", "margin", "pan2", "pan4", "pan9", "merge", "layout", "righttop", "lefttop", "zoom1", "multi_y", "myaxes")),
    ("polar_ternary", ("polar", "radar", "ternary", "tri_contour", "tricontour", "triconline", "triContgray", "windrose", "smith", "piper", "durov", "compass")),
    ("3d_surface", ("3d", "gl3d", "glcmap", "cmap", "contline", "contour", "heatmap", "heat_map", "water3d", "walls", "mesh", "wire", "surface", "3dbars", "ribbon", "glribbon", "glmesh", "glwalls", "glimg", "kdimage", "kdcontour", "3dscatter", "3derror", "contquiver", "streamline")),
    ("stats_distribution", ("box", "violin", "hist", "cdf", "prob", "qq", "pp", "pareto", "kde", "dist", "survival", "anova", "runchart", "meansplot", "variability", "beeswarm", "dot", "beforeafter", "bland", "b_a")),
    ("bar_column", ("col", "bar", "bridge", "bullet", "waterfall", "float", "lollipop", "paretobin", "radialbar", "spiralbar", "gantt", "hband")),
    ("basic", ("scatter", "line", "symbol", "area", "spline", "step", "drop", "band", "basline", "impulse", "origin")),
    ("heatmap_contour", ("heat", "cmap", "contour", "cont", "image", "profile", "matrix", "surface", "xyz2mat", "hexbin", "density")),
    ("fitting_analysis", ("fit", "residual", "nlsf", "peak", "fft", "deriv", "integration", "smooth", "pq", "survival", "scores", "loading", "pls", "pca", "scree", "biplot")),
    ("specialized", ("sankey", "chord", "alluvial", "parallel", "treemap", "tree", "network", "circle", "pack", "sunburst", "doughnut", "pie", "upset", "mosaic", "ridgeline", "lollipop", "bubble", "quiver", "vector", "stream", "candlestick", "stock", "ohlc", "hlclose", "ternary", "kite", "stiff", "symmetry", "butterfly", "pyramid", "annular")),
]

_ROLE_HINTS: dict[str, str] = {
    "SCATTER": "X + 一列或多列Y（可含误差列）",
    "LINE": "X + 一列或多列Y",
    "LINESYMB": "X + 一列或多列Y",
    "ERRBAR": "X + Y + Y误差列（及可选X误差）",
    "COLUMN": "X（或分类列）+ 一列或多列Y",
    "BAR": "分类/X + Y（水平条形）",
    "STACKBAR": "X + 多列Y（堆叠柱/条）",
    "StackColumn": "X + 多列Y（堆叠柱形）",
    "StackColP": "X + 多列Y（百分比堆叠）",
    "STACK": "X + 多列Y（堆叠）",
    "AREA": "X + Y（面积图）",
    "OFFSETY": "多列Y（同X偏置堆叠/瀑布）",
    "BOX": "多列Y（每列一个箱）或分组列+Y",
    "Violin": "一列或多列Y / 分组数据",
    "ViolinBox": "一列或多列Y",
    "HalfViolin": "一列或多列Y",
    "Hist": "单列数值Y",
    "HISTDIST": "单列数值Y",
    "Heat_Map": "Matrix 矩阵 Z（或用 plot_heatmapxy 从XY）",
    "HeatMap": "Matrix 矩阵 Z",
    "CONTOUR": "Matrix 矩阵 Z 或 XYZ",
    "CONTLINE": "Matrix 矩阵 Z 或 XYZ（等高线）",
    "3D": "Matrix Z 或 XYZ（3D 曲面/散点由数据与类型定）",
    "glCMAP": "Matrix Z 或 XYZ（3D 颜色映射曲面）",
    "gl3DScatterMat": "X + Y + Z（三维散点）",
    "POLAR": "Theta(角度) + R(半径) 或 R + Theta（注意角度列指定）",
    "PolarRThetaScatter": "Theta(X) + R(Y) 极坐标散点",
    "PolarRThetaLine": "Theta(X) + R(Y) 极坐标折线",
    "PolarRThetaBar": "Theta(X) + R(Y) 极坐标柱状",
    "TERNARY": "三列组分（如 A,B,C 总和100）",
    "TERNARYLine": "三列组分",
    "Radar": "多列Y或单列分类序列",
    "PIE": "单列Y（每行一个扇区）",
    "Doughnut": "单列Y（每行一个扇区）",
    "Sankey": "源节点列 + 目标节点列 + 数值列（或用Origin模板向导）",
    "bubble": "X + Y + 大小列（可选颜色映射列）",
    "DOUBLEY": "X + 左Y列 + 右Y列（双Y轴）",
    "DoubleY": "X + 左Y列 + 右Y列",
}

_DESCRIPTIONS_ZH: dict[str, str] = {
    "SCATTER": "散点图",
    "LINE": "折线图",
    "LINESYMB": "折线+符号图",
    "ERRBAR": "误差棒图",
    "COLUMN": "柱形图",
    "BAR": "条形图",
    "BOX": "箱线图",
    "Violin": "小提琴图",
    "Hist": "直方图",
    "Heat_Map": "热图",
    "CONTOUR": "等高线图（填充）",
    "TERNARY": "三元相图（散点）",
    "POLAR": "极坐标图",
    "Radar": "雷达图",
    "PIE": "饼图",
    "Sankey": "桑基图",
    "bubble": "气泡图",
    "DOUBLEY": "双Y轴图",
    "DoubleY": "双Y轴图",
}

_INTERNAL_SUBSTRINGS = (
    "preview",
    "report",
    "nlsfwiz",
    "anovadiagnostic",
    "anovasummary",
    "anovares",
    "chi2diagnostic",
    "chi2summary",
    "getngraph",
    "editpal",
    "createpal",
    "pfmfitpreview",
    "digiti",
    "dtfit",
    "qf_test",
    "qtest",
    "cmapproject",
    "nonpreview",
    "conrespre",
    "confitpre",
    "triconfitpre",
    "respreview",
    "impresspre",
    "spfm_preview",
    "derivpreview",
    "fitpreview",
    "filterpreview",
    "fftfpreview",
    "fftfiltercntrl",
    "fftpreview",
    "fftpre",
    "dffilterctrl",
    "dffilterimp",
    "dffiltermag",
    "dffiltersim",
)


def is_internal_template(name: str) -> bool:
    low = name.casefold()
    if low.startswith(("report", "dt")) and low not in ("dtline", "dtarea"):
        return True
    if low.startswith("pp") and low not in ("pp", "ppnormal", "pplog", "pplognormal"):
        # Only filter obviously non-plot PP internals if named like preview
        pass
    return any(sub in low for sub in _INTERNAL_SUBSTRINGS)


def categorize_template(name: str) -> str:
    low = name.casefold()
    # Explicit special cases before keyword rules
    if "tricontour" in low or "tricontline" in low or "triconline" in low:
        return "heatmap_contour"
    if "contour" in low or "heat_map" in low or "heatmap" in low:
        return "heatmap_contour"
    if "polar" in low or "radar" in low or "ternary" in low or "windrose" in low:
        return "polar_ternary"
    for cat, kws in _CATEGORY_RULES:
        for kw in kws:
            if kw.lower() in low:
                return cat
    return "other"


def default_template_dirs(
    exe_dir: str | Path | None = None, user_files_dir: str | Path | None = None
) -> list[Path]:
    dirs: list[Path] = []
    if exe_dir:
        dirs.append(Path(exe_dir))
    if user_files_dir:
        dirs.append(Path(user_files_dir))
    # Registry lookup for installed Origin paths (no Origin launch needed)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\OriginLab") as root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                if sub.lower().startswith("origin "):
                    for hive_sub in (f"{sub}\\International", sub):
                        try:
                            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"SOFTWARE\OriginLab\{hive_sub}") as k:
                                try:
                                    val, _ = winreg.QueryValueEx(k, "Executable Path")
                                    if val:
                                        dirs.append(Path(val))
                                except OSError:
                                    pass
                                try:
                                    val, _ = winreg.QueryValueEx(k, "Path")
                                    if val:
                                        dirs.append(Path(val))
                                except OSError:
                                    pass
                        except OSError:
                            pass
    except OSError:
        pass
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        dirs.append(Path(local_app) / "OriginLab" / "Templates")
    dirs.append(Path.home() / "Documents" / "OriginLab" / "User Files")
    dirs.append(Path(r"C:\Program Files\OriginLab\Origin2027"))

    out: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        key = str(d).rstrip("\\/").casefold()
        if key and key not in seen and d.is_dir():
            seen.add(key)
            out.append(d)
    return out


def scan_template_files(dirs: list[Path]) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for d in dirs:
        if not d.is_dir():
            continue
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        # Sort so .otp before .otpu within same dir, later dirs (user) override? Keep first-seen system templates
        for f in sorted(entries, key=lambda p: (p.suffix.lower(), p.name.casefold())):
            ext = f.suffix.lower()
            if ext not in (".otp", ".otpu"):
                continue
            stem = f.stem
            key = stem.casefold()
            if key in found:
                continue
            cat = categorize_template(stem)
            found[key] = {
                "name": stem,
                "file": str(f),
                "extension": ext,
                "category": cat,
                "roles_hint": _ROLE_HINTS.get(stem) or _ROLE_HINTS.get(stem.upper(), ""),
                "description": _DESCRIPTIONS_ZH.get(stem, ""),
            }
    return list(found.values())


def search_templates(
    templates: list[dict[str, Any]],
    *,
    query: str = "",
    category: str = "all",
    limit: int = 30,
    offset: int = 0,
    include_internal: bool = False,
) -> dict[str, Any]:
    q = query.strip().casefold()
    scored: list[tuple[int, str, dict[str, Any]]] = []
    cat_filter = category.strip().casefold() if category else "all"
    for t in templates:
        name = t["name"]
        if not include_internal and is_internal_template(name):
            continue
        if cat_filter != "all" and t.get("category", "").casefold() != cat_filter:
            continue
        nlow = name.casefold()
        desc = t.get("description", "")
        roles = t.get("roles_hint", "")
        if not q:
            score = 10
        elif nlow == q:
            score = 1000
        elif nlow.startswith(q):
            score = 500 - len(nlow)
        elif q in nlow:
            score = 300 - nlow.index(q)
        elif q in desc.casefold() or q in roles.casefold():
            score = 100
        else:
            continue
        scored.append((-score, nlow, t))
    scored.sort(key=lambda x: (x[0], x[1]))
    filtered = [t for _, _, t in scored]
    total = len(filtered)
    if offset < 0 or limit < 1:
        raise ValueError("offset must be >= 0 and limit >= 1")
    chunk = filtered[offset : offset + limit]
    next_off = offset + len(chunk)
    has_more = next_off < total
    return {
        "total": total,
        "count": len(chunk),
        "offset": offset,
        "items": chunk,
        "has_more": has_more,
        "next_offset": next_off if has_more else None,
        "category": category,
        "query": query,
    }


CHEATSHEET_MD = r"""# Origin 绘图速查（origin_mcp）

## 1. 标准工作流（生成原生 Origin 对象，用户可在 Origin GUI 中交互微调）
1. 数据准备（四选一）：
   - 本地文件 -> `origin_import_file(file_path="D:/data/exp.csv")`，返回 `sheet_ref`（如 `"[Book1]1"`）和列信息。支持 csv/tsv/txt/dat/xlsx/npy/npz，`.xls` 自动走原生连接器。
   - 对话直接给数据 -> `origin_write_data(columns=[...])` 或 `origin_write_data(table_text="x,y\n1,2\n3,4")`。
   - Origin 已打开的工程/工作表 -> `origin_list_windows()` + `origin_inspect(target="worksheet", name="Book1")` 查找。
   - 二维矩阵数据 -> `origin_write_matrix(data=[[...],[...]], x_range=[0,10], y_range=[0,5])`，返回 `matrix_ref`。
2. 画初始图 -> `origin_plot(plot_type="scatter", sheet_ref=..., x="A", y="B", ...)`：
   - 传 `plot_type="list"` 查看全部 57 种内置图型及各自 `requires` 角色（纯本地查询，不启动 Origin）。
   - 默认返回 Origin 图短名 `graph_name` 和 PNG 预览图片（AI 可直接看图检查效果）。
   - 默认静默绘图：首次绘图会新建隐藏的独立 Origin 实例，不弹出窗口，只返回 PNG 预览；需要查看/交互时调用 `origin_session(action="show")` 显示窗口，`action="hide"` 再次隐藏。
   - 默认图样式：坐标轴刻度朝内，英文 Times New Roman、中文宋体（中英混排自动处理）；可用 `origin_format` 覆盖。
3. 迭代微调（用户在 Origin 里也能同步手动改）：
   - `origin_inspect(target="graph", name="Graph1", preview=True)` 查看图层、曲线数量、坐标轴范围。
   - `origin_format(graph_name=..., preset="nature", axes={...}, plots={...}, legend={...})` 改样式/预设。
   - `origin_add_plot(graph_name=..., sheet_ref=..., y="D")` 叠加曲线；传 `new_layer_type="right_y"` 或 `"inset"` 加双 Y 或内嵌图层。
   - `origin_graph_layout`：action 可选 `merge`（多图合并多面板，默认 keep_source=True）、`arrange`（图层网格重排）、`double_y`（加右 Y 图层）、`inset`（内嵌插图）、`add_layer`（加普通/右Y/顶X图层）、`link_axes`（图层间坐标轴联动）。
   - `origin_annotate` 加文字（支持希腊字母/上下标）、箭头、水平/垂直参考线。
   - `origin_fit` / `origin_smooth` 做曲线拟合（线性/多项式/内置非线性）与平滑（结果作为新曲线工作表列保存，图里引用的是活数据）。
   - `origin_sheet_ops` 做列公式、designation 设置、列标签修改、删列、读数（action="read"）、排序等。
4. 导出与保存：
   - `origin_export(format="png"|"pdf"|"tif"|"svg"|"emf"|"eps", graph_name=..., width=2000, dpi=600)`。
   - `origin_project(action="save", file="D:/work/myplot.opju")` 保存完整工程（含数据、活曲线链接、样式），以后可用 `origin_project(action="open", file=...)` 重新打开。
   - 其他未覆盖的 Origin 专属功能：用 `origin_labtalk(script="...")` 执行原生 LabTalk 兜底。

## 2. 列引用规则（统一无歧义）
- 整数 `1` 表示第 1 列（A 列），`2` 表示 B 列，以此类推（**1 基**）。
- 字符串 `"A"`、`"B"` 表示列短名；`"Intensity"` 也可匹配列长名（Long Name）。
- `"#"` 仅在 `x` 里有效，表示用行号作 X。
- `y` 可以是一列 `"B"`/`2`，也可以是多列列表 `["B","C"]` 或 `[2,3]`。
- 省略 `x` 时自动用表中 X 设计类型的列（没有 X 设计列时用行号）；省略 `y` 时自动用所有 Y 设计类型的列。
- 工作表引用：优先用 `sheet_ref="[Book1]1"` 或 `sheet_ref="Book1!Sheet1"`；也可传 `sheet="Book1"`（指定工作簿的当前/首个表）。省略 `sheet` 时用当前活动工作表。
- 列设计类型（designation）：`X, Y, Z, YErr, XErr, Label, Group, None`。可用 `origin_sheet_ops(action="configure_columns", columns=[...])` 修改。

## 3. 角色参数速查（origin_plot）
- 通用：`x`, `y`, `y_err`（或 `yerr`）, `x_err`（或 `xerr`）, `z`。
- 分组统计图：`group`（分组列）+ `y`（数值列），`plot_type="grouped_summary_bar"`（可选 errstats='se' 等），箱线/小提琴也支持 `group`。
- 气泡/色标：`bubble` 用 `x`, `y`, `size`；`color_mapped_scatter` 用 `x`, `y`, `color_col`；`bubble_color` 用 `x`, `y`, `size`（同列控大小与颜色）。
- 浮动条：`floating_bar` 用 `low`, `high`（或 `y=[low_col, high_col]`）。
- 极坐标：`polar_line`/`polar_scatter` 用 `theta`（角度列，度）和 `r`（半径列）。
- 风玫瑰：`windrose` 用 `direction`（风向角度列）和 `speed`（风速列）。
- 矩阵图：`heatmap`/`contour`/`contour_lines`/`mesh_3d` 等传 `matrix`；XYZ 三元/曲面/散点传 `x`, `y`, `z`。

## 4. Origin 文本格式化转义（用于 title、x_title、y_title、origin_annotate 的 text）
- 希腊字母：`\g(a)` -> α，`\g(b)` -> β，`\g(c)` -> γ，`\g(D)` -> Δ，`\g(l)` -> λ，`\g(m)` -> μ，`\g(q)` -> θ，`\g(s)` -> σ，`\g(w)` -> ω
- 上标：`\+(` 内容上标文本 `)`。例：`x\+(2)` 显示为 x²，`s\+(-1)` 显示为 s⁻¹。
- 下标：`\-(` 内容下标文本 `)`。例：`C\-(60)` 显示为 C₆₀，`E\-(f)` 显示为 E_f。
- 组合示例：`Wave number (cm\+(-1))`、`E\-(f)`、`\g(a)\+(2)`。
- 粗体：`\b(text)`；斜体：`\i(text)`；指定字体：`\f:Arial(text)`；字面反斜杠：`\\`。
- 默认字体：英文 Times New Roman、中文宋体；中文字符会自动包成 `\f:宋体(中文)`，也可手动指定。

## 5. 常用调用示例
```json
{"tool": "origin_write_data", "args": {"columns": [{"name":"Time","values":[0,1,2],"designation":"X"},{"name":"Signal","values":[0,1.9,4.1],"designation":"Y"}]}}
{"tool": "origin_plot", "args": {"plot_type": "line_symbol", "x": "A", "y": "B", "x_title": "Time (s)", "y_title": "Signal"}}
{"tool": "origin_plot", "args": {"plot_type": "errorbar_y", "x": "A", "y": "B", "y_err": "C", "x_title": "Time (s)"}}
{"tool": "origin_plot", "args": {"plot_type": "violin_box", "y": ["B", "C", "D"]}}
{"tool": "origin_plot", "args": {"plot_type": "heatmap", "matrix": "[MBook1]1"}}
{"tool": "origin_plot", "args": {"plot_type": "custom", "template": "Scatter", "x": "A", "y": "B"}}
{"tool": "origin_format", "args": {"graph_name": "Graph1", "preset": "nature", "y_scale": "log10"}}
{"tool": "origin_fit", "args": {"method": "nonlinear", "model": "Gauss", "sheet": "Book1", "x": "A", "y": "B"}}
```
"""
