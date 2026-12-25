from __future__ import annotations

import os
import re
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


def _discover_originlab_install_dirs(root: Path) -> list[Path]:
    """Return existing Origin* directories under root sorted ascending by version year."""
    out: list[Path] = []
    try:
        for p in root.iterdir():
            if p.is_dir() and p.name.lower().startswith("origin"):
                out.append(p)
    except OSError:
        return []
    def _ver_key(d: Path) -> tuple[int, str]:
        m = re.search(r"(20\d{2})", d.name)
        return (int(m.group(1)) if m else 0, d.name.casefold())
    out.sort(key=_ver_key)
    return out


def default_template_dirs(
    exe_dir: str | Path | None = None, user_files_dir: str | Path | None = None
) -> list[Path]:
    dirs: list[Path] = []
    if exe_dir:
        dirs.append(Path(exe_dir))
    if user_files_dir:
        dirs.append(Path(user_files_dir))
    # Registry lookup for installed Origin paths (HKCU + HKLM, no Origin launch needed)
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\OriginLab") as root:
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
                                with winreg.OpenKey(hive, rf"SOFTWARE\OriginLab\{hive_sub}") as k:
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
    originlab_root = Path(r"C:\Program Files\OriginLab")
    dirs.append(originlab_root / "Origin2027")
    dirs.extend(_discover_originlab_install_dirs(originlab_root))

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
   - 本地文件 -> `origin_import_file(file_path="D:/data/exp.csv")`，返回 `sheet_ref`（如 `"[Book1]1"`）和列信息。支持 csv/tsv/txt/dat/xlsx/npy/npz，`.xls` 自动走原生连接器。原生导入可传 `sheet`（工作表名或 1 基序号）导入到指定工作表。
   - 对话直接给数据 -> `origin_write_data(columns=[...])`（列 dict 键为 `name`、`values`、`designation`、可选 `units`）或 `origin_write_data(table_text="x,y\n1,2\n3,4")`；`mode="new_sheet"` 可向已有工作簿追加新工作表。
   - Origin 已打开的工程/工作表 -> `origin_list_windows(kind="workbook")`（工作簿条目含 `sheet_names` 列出所有工作表）+ `origin_inspect(target="worksheet", name="[Book]Sheet")` 查找。
   - 二维矩阵数据 -> `origin_write_matrix(data=[[...],[...]], x_range=[0,10], y_range=[0,5])`，返回 `matrix_ref`（矩阵 `shape` 为 `[行数, 列数]`，`xymap` 为 `[x1, x2, y1, y2]`）。
2. 画初始图 -> `origin_plot(plot_type="scatter", sheet_ref=..., x="A", y="B", ...)`：
   - `origin_plot(plot_type="list", query="关键词")` 查看全部 57 种内置图型（纯本地查询，不启动 Origin）。默认返回精简字段 `key, label_zh, category, requires, supports_multi_y`；需要别名、备注等完整信息时传 `verbose=True`。
   - 默认返回 Origin 图短名 `graph_name` 和 PNG 预览图片（AI 可直接看图检查效果）；批量步骤可传 `preview=False` 省流量，用 `preview_width`（200-4000，默认 1000）调预览宽度。
   - 默认静默绘图：首次绘图会新建隐藏的独立 Origin 实例，不弹出窗口，只返回 PNG 预览；需要查看/交互时调用 `origin_session(action="show")` 显示窗口，`action="hide"` 再次隐藏。
   - 默认图样式：坐标轴刻度朝内，英文 Times New Roman、中文宋体（中英混排自动处理）；可用 `origin_format` 覆盖。
3. 迭代微调（用户在 Origin 里也能同步手动改）：
   - `origin_inspect(target="graph", name="Graph1", preview=True)` 查看图层、曲线、坐标轴范围与刻度。曲线 `data_range` 是源数据范围字符串（如 `[Book1]Sheet1!(A,B)`，用于追溯数据列），`range` 是图内曲线索引范围；颜色为 `color_rgb` `[r,g,b]`。图层曲线数受 `max_items` 限制（看 `has_more_plots`）。
   - 读表内数据用 `origin_sheet_ops(action="read", sheet_ref=..., cols=["A","B"], start_row=0, max_rows=100)`：`start_row` 为 0 基行号。列数超限时看 `cols_truncated` 与 `next_cols`（下一批列字母），行未完时 `has_more=True` 且 `next_start_row` 给出下一页起点（读完为 `None`）。`origin_inspect` 的工作表预览最多前 20 列（`preview_cols_shown`/`has_more_cols`）和前 `max_items` 列信息（`has_more_columns`）。
   - `origin_format(graph_name=..., preset="nature", axes={...}, plots={...}, legend={...})` 改样式/预设。多图层图页慎传 `axes.margins`（会把各图层位置重置成同一个页边距框）。
   - `origin_add_plot(graph_name=..., sheet_ref=..., y="D")` 叠加曲线；传 `new_layer_type="right_y"` 或 `"inset"` 加双 Y 或内嵌图层。
   - `origin_graph_layout`：action 可选 `merge`（多图合并多面板，`rows`/`cols` 指定网格、`panel_labels='a'` 加子图标签、默认 keep_source=True）、`arrange`（图层网格重排）、`double_y`（加右 Y 图层）、`inset`（内嵌插图）、`add_layer`（配 `layer_type='normal'|'righty'|'topx'|'lefty'|'inset'` 加图层）、`link_axes`（图层间坐标轴联动，配 `source_layer`、`target_layers='2:3'`、`x_axis=True`、`y_axis=False`）。
   - `origin_annotate` 加文字（支持希腊字母/上下标）、箭头、水平/垂直参考线。
   - `origin_fit` / `origin_smooth` 做曲线拟合与平滑（结果作为新工作表列保存的活曲线绘图，不破坏源列；`origin_smooth` 默认 `in_place=False`）。检索内置拟合函数用 `origin_fit(model="list", query="关键词")`（需连接 Origin，不执行拟合；返回 `total_matched`/`has_more`，`has_more=True` 时用更具体的 `query` 缩小范围）。
4. 导出与保存：
   - `origin_export(format="png"|"pdf"|"tif"|"svg"|"emf"|"eps", graph_name=..., dpi=600)`：`width`（像素）与 `dpi` 二选一，`width` 优先。默认 `overwrite="replace"` 直接覆盖同名文件（可选 `"rename"`/`"skip"`）；不传 `file`（或别名 `path`）/`output_dir` 时保存到 `ORIGIN_MCP_EXPORT_DIR`（未设则为 `<工程目录>/origin_exports` 或 `~/Documents/origin_exports`），不会写进当前工作目录。批量导出可传 `preview=False`；某张图失败且全部失败时返回工具错误，部分成功看 `partial`/`failed_count`。
   - `origin_project(action="save", file="D:/work/myplot.opju")` 保存完整工程。`action="new"`/`"open"` 遇到未保存修改会被拦截，须先给 `save_path` 自动保存或用户明确同意 `discard_unsaved=True`。
   - 其他未覆盖的 Origin 专属功能：用 `origin_labtalk(script="...")` 执行原生 LabTalk 兜底。LabTalk 返回失败状态时会抛工具错误（部分语句可能已执行，先用 `origin_inspect` 核对）；`return_vars` 单项读取失败只记入 `warnings`。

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
- 分组统计图：`group`（分组列）+ `y`（数值列），`plot_type="grouped_summary_bar"`（可选 `errstats='se_mean'`（默认）或 `'sd'` 等），箱线/小提琴也支持 `group`。
- 气泡/色标：`bubble` 用 `x`, `y`, `size`；`color_mapped_scatter` 用 `x`, `y`, `color_col`；`bubble_color` 用 `x`, `y`, `size`（同列控大小与颜色）。
- 浮动条：`floating_bar` 用 `low`, `high`（或 `y=[low_col, high_col]`）。
- 极坐标：`polar_line`/`polar_scatter` 用 `theta`（角度列，度）和 `r`（半径列）。
- 风玫瑰：`windrose` 用 `direction`（风向角度列）和 `speed`（风速列）。
- 矩阵图：`heatmap`/`contour`/`contour_lines`/`mesh_3d` 等传 `matrix`；XYZ 三元/曲面/散点传 `x`, `y`, `z`。
- 特殊图型的额外专有参数放进 `extra_options={...}`；顶层参数名严格校验，拼错参数名会直接报错（不会静默忽略）。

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
{"tool": "origin_format", "args": {"graph_name": "Graph1", "preset": "nature", "axes": {"y_scale": "log10"}}}
{"tool": "origin_fit", "args": {"method": "nonlinear", "model": "Gauss", "sheet": "Book1", "x": "A", "y": "B"}}
{"tool": "origin_sheet_ops", "args": {"action": "read", "sheet_ref": "[Book1]1", "cols": ["A", "B"], "start_row": 0, "max_rows": 50}}
```

## 6. 卡死恢复、弹窗看门狗与内置 Prompts
- 弹窗看门狗只在有 MCP 命令执行期间（含超时后子进程仍在跑该命令的期间）工作，只处理目标 Origin PID 的 `#32770` 模态对话框，且只在单个安全按钮（确定/取消/稍后）时点按；绝不点保存/是/否/新建，也绝不向主窗口发 WM_CLOSE 强关。
- 若某个 Origin 命令超时且迟迟未完成，后续新命令会短暂等待宽限期（`ORIGIN_MCP_BUSY_GRACE` 秒，默认 5，受命令 timeout 的 25% 与 10s 上限约束），超时仍未完成则快速报错而不是无限排队；旧命令完成后自动恢复。
- 若宿主进程彻底卡死，调用 `origin_session(action="restart_host")`：重启 MCP 自己的 Python 宿主进程（绝不 kill Origin64.exe），只清理无窗口且属于本服务的隐藏实例；若关闭时弹出未保存对话框或超时，会把窗口显示给用户而不丢数据。
- 内置 4 个 MCP Prompts（在支持 slash command 的客户端里可直接选用）：`origin-quick-plot`（快速出图微调）、`origin-fit-curves`（拟合与参数解读）、`origin-multi-panel-figure`（多面板/双Y 排版）、`origin-open-existing-project`（安全打开已有工程继续编辑）。
"""
