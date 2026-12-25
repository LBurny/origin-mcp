"""Plot creation, adding curves, graph layout, and annotation tools."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from .errors import OriginMcpError, as_tool_error
from .recipes import recipe_catalog
from .tools_common import (
    PLOT_CREATE,
    BridgeGetter,
    BookArg,
    ColumnRefArg,
    PreviewArg,
    PreviewWidthArg,
    SheetArg,
    SheetRefArg,
    bridge_result,
    clean_params,
    normalize_curve_type,
    ok_result,
    register_tool,
)
from .tools_data import compose_sheet_ref

LAYOUT_ACTIONS = ("merge", "arrange", "add_layer", "double_y", "inset", "link_axes")


def _merge_mapping_args(
    x: Any, y: Any, z: Any, yerr: Any, xerr: Any, size: Any, color_col: Any, group: Any, mapping: dict[str, Any] | None
) -> dict[str, Any]:
    m = dict(mapping or {})
    out = {
        "x": x if x is not None else m.get("x"),
        "y": y if y is not None else m.get("y"),
        "z": z if z is not None else m.get("z"),
        "yerr": yerr if yerr is not None else (m.get("yerr") if m.get("yerr") is not None else m.get("y_err")),
        "xerr": xerr if xerr is not None else (m.get("xerr") if m.get("xerr") is not None else m.get("x_err")),
        "size": size if size is not None else m.get("size"),
        "color": color_col if color_col is not None else m.get("color"),
        "group": group if group is not None else m.get("group"),
    }
    return out


def _collect_quick_style(params: dict[str, Any]) -> dict[str, Any]:
    quick: dict[str, Any] = {}
    for k in ("axes", "plots", "legend", "x_scale", "y_scale", "x_from", "x_to", "y_from", "y_to", "tick_direction", "tick_label_size"):
        if params.get(k) is not None:
            quick[k] = params[k]
    if params.get("line_color") is not None:
        quick["color"] = params["line_color"]
    if params.get("line_width") is not None:
        quick["line_width"] = params["line_width"]
    return quick


def register_plot_tools(mcp: Any, get_bridge: BridgeGetter) -> None:
    @register_tool(
        mcp,
        name="origin_plot",
        title="科研绘图（57 种内置图型 + 任意 Origin 模板）",
        description=(
            "在 Origin 中创建原生、可交互编辑的图窗口，返回图名、图层结构和 PNG 预览图（图本身保留在隐藏/可见 Origin 中供用户继续微调，可用 origin_session(action='show') 显示窗口）。\n"
            "先传 plot_type='list' 可查看全部内置图型（纯本地查询，不启动 Origin），包括：line/scatter/line_symbol/spline/step_horz/step_vert/area/lollipop、"
            "column/grouped_column/bar/stacked_column/stacked_bar/percent_stacked_*/stacked_area/floating_bar、box/violin/histogram/errorbar_y/errorbar_x/errorbar_xy、"
            "grouped_summary_bar/bubble/color_mapped_scatter/bubble_color/marginal/hexbin/density_heatmap、pie/doughnut/polar_line/polar_scatter/radar/windrose、"
            "heatmap/contour/contour_lines/tricontour/surface_3d/mesh_3d/wireframe_3d/scatter_3d/bar_3d/waterfall_3d/ribbon_3d/ternary/offset_stack。\n"
            "数据引用：传 sheet_ref='[Book1]1'（或 sheet='Book1'）并指定 x/y/z/yerr/xerr/size/color_col/low/high/theta/r/direction/speed/group 列（列字母如 'A'/'B'、1 基整数列号或列长名；x='#' 表示行号作 X）。\n"
            "矩阵图（heatmap/contour/surface_3d 等）：传 matrix=matrix_ref（如 '[MBook1]1'）。\n"
            "自定义模板：传 template='Origin模板名' 并配合 plot_type='custom'（只传 template 时也会自动按模板自定义模式处理），可用 origin_search_templates 查找模板名。\n"
            "叠加到已有图：传 target_graph='Graph1'（可配合 layer 指定图层序号）。\n"
            "默认样式：坐标轴刻度朝内（tick_direction='in'），英文 Times New Roman、中文宋体（自动处理中英混排），不覆盖各配方验证过的其他外观；"
            "如需改样式可传 style_preset='clean'|'nature'|'acs'|'origin_default' 或 axes/plots/legend 参数（显式参数优先）。"
        ),
        annotations=PLOT_CREATE,
    )
    async def origin_plot(
        plot_type: Annotated[
            str,
            Field(
                description=(
                    "图类型 key/别名（如 'line'、'scatter'、'violin'、'heatmap'、'ternary'、'offset_stack'），"
                    "或 'list' 查看全部内置配方（本地查询，不启动 Origin），'custom' 配合 template 使用任意 Origin 模板。"
                )
            ),
        ] = "",
        sheet_ref: SheetRefArg = None,
        sheet: SheetArg = None,
        book: BookArg = None,
        matrix: Annotated[str | None, Field(description="矩阵图数据引用，如 '[MBook1]1'（与 matrix_ref 等价）。")] = None,
        matrix_ref: Annotated[str | None, Field(description="矩阵图数据引用（优先于 matrix）。")] = None,
        x: Annotated[ColumnRefArg, Field(description="X 列引用（列号/列字母/长名；'#' 表示行号）；省略时自动取 X 角色列。")] = None,
        y: Annotated[ColumnRefArg, Field(description="Y 列引用或列引用列表（如 ['B','C']）；省略时自动取所有 Y 角色列。")] = None,
        z: Annotated[ColumnRefArg, Field(description="Z 列引用（3D 曲面/三元图/XYZ 等高线图必需）。")] = None,
        y_err: Annotated[ColumnRefArg, Field(description="Y 误差列引用或列表（误差棒图使用；yerr 为等价别名）。")] = None,
        x_err: Annotated[ColumnRefArg, Field(description="X 误差列引用或列表（误差棒图使用；xerr 为等价别名）。")] = None,
        yerr: Annotated[ColumnRefArg, Field(description="y_err 的别名。")] = None,
        xerr: Annotated[ColumnRefArg, Field(description="x_err 的别名。")] = None,
        size: Annotated[ColumnRefArg, Field(description="气泡大小映射列（bubble/bubble_color 必需）。")] = None,
        color_col: Annotated[ColumnRefArg, Field(description="颜色/色标映射列（color_mapped_scatter 必需）。")] = None,
        group: Annotated[ColumnRefArg, Field(description="分组列（分组箱线/小提琴/grouped_summary_bar 使用）。")] = None,
        low: Annotated[ColumnRefArg, Field(description="浮动条形图下限列（floating_bar 使用）。")] = None,
        high: Annotated[ColumnRefArg, Field(description="浮动条形图上限列（floating_bar 使用）。")] = None,
        theta: Annotated[ColumnRefArg, Field(description="极坐标角度列（polar_line/polar_scatter 使用，单位为度）。")] = None,
        r: Annotated[ColumnRefArg, Field(description="极坐标半径列（polar_line/polar_scatter 使用）。")] = None,
        direction: Annotated[ColumnRefArg, Field(description="风向角度列（windrose 使用）。")] = None,
        speed: Annotated[ColumnRefArg, Field(description="风速列（windrose 使用）。")] = None,
        mapping: Annotated[
            dict[str, Any] | None,
            Field(description="列角色映射字典，如 {'x':'A','y':'B','yerr':'C'}（可替代散落的 x/y/y_err 参数）。"),
        ] = None,
        template: Annotated[str | None, Field(description="Origin 模板名（plot_type='custom' 时使用；可用 origin_search_templates 查找）。")] = None,
        target_graph: Annotated[str | None, Field(description="叠加到已有图窗口名（与 graph_name 等价；默认新建图）。")] = None,
        layer: Annotated[int | None, Field(description="叠加到 target_graph 时指定 1 基图层序号（默认 1）。", ge=1)] = None,
        title: Annotated[str | None, Field(description="图窗口长名/标题（graph_title 为等价别名）。")] = None,
        graph_title: Annotated[str | None, Field(description="title 的别名。")] = None,
        x_title: Annotated[str | None, Field(description="X 轴标题（x_label 为等价别名）；支持 Origin 富文本转义 \\g(a)、\\+(2)。")] = None,
        y_title: Annotated[str | None, Field(description="Y 轴标题（y_label 为等价别名）。")] = None,
        z_title: Annotated[str | None, Field(description="Z 轴/色标标题（3D/矩阵图使用）。")] = None,
        x_label: Annotated[str | None, Field(description="x_title 的别名。")] = None,
        y_label: Annotated[str | None, Field(description="y_title 的别名。")] = None,
        style_preset: Annotated[str | None, Field(description="绘图后立即应用的样式预设：'origin_default'、'clean'、'nature'、'acs'。")] = None,
        axes: Annotated[dict[str, Any] | None, Field(description="快捷坐标轴样式字典（同 origin_format 的 axes 参数）。")] = None,
        plots: Annotated[dict[str, Any] | None, Field(description="快捷曲线样式字典（同 origin_format 的 plots 参数）。")] = None,
        legend: Annotated[dict[str, Any] | None, Field(description="快捷图例样式字典（同 origin_format 的 legend 参数）。")] = None,
        line_color: Annotated[str | None, Field(description="曲线颜色快捷参数（如 '#D62728' 或 'red'，映射到 plots.color）。")] = None,
        line_width: Annotated[float | None, Field(description="曲线线宽（pt）快捷参数。")] = None,
        x_scale: Annotated[str | int | None, Field(description="X 轴刻度类型（'linear'/'log10'/'ln'/'log2'/'probability' 等）。")] = None,
        y_scale: Annotated[str | int | None, Field(description="Y 轴刻度类型（'linear'/'log10'/'ln'/'log2'/'probability' 等）。")] = None,
        x_from: Annotated[float | None, Field(description="X 轴起点快捷参数。")] = None,
        x_to: Annotated[float | None, Field(description="X 轴终点快捷参数。")] = None,
        y_from: Annotated[float | None, Field(description="Y 轴起点快捷参数。")] = None,
        y_to: Annotated[float | None, Field(description="Y 轴终点快捷参数。")] = None,
        tick_direction: Annotated[str | None, Field(description="刻度方向：'in'/'out'/'inout'/'none'。")] = None,
        tick_label_size: Annotated[int | None, Field(description="刻度标签字号（pt）。")] = None,
        base: Annotated[str | None, Field(description="errorbar_y 的基础图型：'scatter'（默认）/'line'/'linesymb'。")] = None,
        shape: Annotated[str | None, Field(description="hexbin/density_heatmap 分箱形状：'hex'/'rect'。")] = None,
        stats: Annotated[str | None, Field(description="hexbin/density_heatmap 统计量（如 'count'）。")] = None,
        main_type: Annotated[str | None, Field(description="marginal 主图类型（如 'scatter'/'hist'）。")] = None,
        top: Annotated[str | None, Field(description="marginal 顶部边缘图类型（如 'hist'）。")] = None,
        right: Annotated[str | None, Field(description="marginal 右侧边缘图类型（如 'hist'）。")] = None,
        transparency: Annotated[int | None, Field(description="气泡/符号透明度（0-100）。", ge=0, le=100)] = None,
        symbol_kind: Annotated[str | int | None, Field(description="符号形状（'circle'/'square'/'triangle'/'none' 或 Origin 数值代码）。")] = None,
        symbol_size: Annotated[float | None, Field(description="符号大小（pt）。")] = None,
        bar_type: Annotated[str | None, Field(description="grouped_summary_bar 输出柱/条类型（'column'/'bar' 等）。")] = None,
        errstats: Annotated[str | None, Field(description="grouped_summary_bar 误差统计量（如 'se_mean'、'sd'）。")] = None,
        stack: Annotated[str | None, Field(description="grouped_summary_bar 堆叠选项。")] = None,
        xintervals: Annotated[int | None, Field(description="windrose 风向分箱数（X 间隔数）。", ge=1)] = None,
        spoke: Annotated[Any, Field(description="windrose 辐条/扇区数量选项。")] = None,
        extra_options: Annotated[
            dict[str, Any] | None,
            Field(description="图型专属附加参数（直接透传给宿主绘图处理器，如 {'xintervals': 16}）。"),
        ] = None,
        preview: PreviewArg = True,
        query: Annotated[str | None, Field(description="plot_type='list' 时的配方搜索关键词。")] = None,
        category: Annotated[str, Field(description="plot_type='list' 时的类别筛选（'all' 或类别名）。")] = "all",
    ):
        try:
            pt = str(plot_type or "").strip()
            if pt.casefold() in ("list", "catalog", "help", "?"):
                cat = recipe_catalog(category=category or "all", query=query or "")
                all_cats = sorted({r["category"] for r in recipe_catalog()})
                return ok_result({"count": len(cat), "categories": all_cats, "recipes": cat})

            ref = compose_sheet_ref(sheet_ref, book, sheet)
            mapped = _merge_mapping_args(x, y, z, yerr if yerr is not None else y_err, xerr if xerr is not None else x_err, size, color_col, group, mapping)

            p: dict[str, Any] = clean_params({
                "plot_type": pt or None,
                "template": template,
                "sheet_ref": ref,
                "matrix_ref": matrix_ref or matrix,
                **{k: v for k, v in mapped.items() if v is not None},
                "low": low,
                "high": high,
                "theta": theta,
                "r": r,
                "direction": direction,
                "speed": speed,
                "target_graph": target_graph,
                "layer": layer,
                "title": title or graph_title,
                "x_title": x_title or x_label,
                "y_title": y_title or y_label,
                "z_title": z_title,
                "base": base, "shape": shape, "stats": stats,
                "main_type": main_type, "top": top, "right": right,
                "transparency": transparency, "symbol_kind": symbol_kind, "symbol_size": symbol_size,
                "bar_type": bar_type, "errstats": errstats, "stack": stack,
                "xintervals": xintervals, "spoke": spoke,
                "preview": preview,
            })
            if extra_options:
                for k, v in extra_options.items():
                    if v is not None and k not in ("sheet_ref", "plot_type", "preview"):
                        p[k] = v

            # Forward extra recipe-specific parameters carried in axes/plots? No: pass direct kwargs via extra dict below
            b = get_bridge()
            result = await b.call("plot.create", p, timeout=180.0)

            # Optional follow-up styling (single final preview)
            gname = result.get("graph_name") if isinstance(result, dict) else None
            quick_style = _collect_quick_style({
                "axes": axes, "plots": plots, "legend": legend,
                "x_scale": x_scale, "y_scale": y_scale, "x_from": x_from, "x_to": x_to, "y_from": y_from, "y_to": y_to,
                "tick_direction": tick_direction, "tick_label_size": tick_label_size,
                "line_color": line_color, "line_width": line_width,
            })
            if style_preset or quick_style:
                sp_params: dict[str, Any] = {
                    "graph_name": gname or target_graph or "active",
                    "layer": "all" if layer is None else layer,
                    "preview": preview,
                }
                if style_preset:
                    sp_params["preset"] = style_preset
                sp_params.update(quick_style)
                styled = await b.call("style.apply", sp_params, timeout=120.0)
                if isinstance(result, dict):
                    result["style_applied"] = {"preset": style_preset, "layers_styled": styled.get("n_layers_styled")}
                    if preview and styled.get("preview_png"):
                        result["preview_png"] = styled["preview_png"]

            images = [result["preview_png"]] if isinstance(result, dict) and result.get("preview_png") else None
            return ok_result(result, image_path=images)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_add_plot",
        title="向已有图添加曲线（含双Y/内嵌图层）",
        description=(
            "把指定工作表的列作为新曲线叠加到已有图窗口，返回叠加后的图结构和 PNG 预览。\n"
            "默认加到指定 layer（默认 1）；如需加到新的右 Y 轴图层（双 Y 图）或内嵌插图图层，传 new_layer_type='right_y' 或 'inset'（也可 'top_x'、'left_y'）。\n"
            "curve_type 可选 'line'/'l'、'scatter'/'s'、'line_symbol'/'y'、'column'/'c' 或 Origin 数值绘图代码。"
        ),
        annotations=PLOT_CREATE,
    )
    async def origin_add_plot(
        sheet_ref: SheetRefArg = None,
        sheet: SheetArg = None,
        book: BookArg = None,
        graph_name: Annotated[str, Field(description="目标图窗口名（默认 'active' 当前激活图）。")] = "active",
        x: Annotated[ColumnRefArg, Field(description="X 列引用（省略时自动取 X 角色列）。")] = None,
        y: Annotated[ColumnRefArg, Field(description="要叠加的 Y 列引用或列列表。")] = None,
        curve_type: Annotated[Any, Field(description="曲线类型：'line'/'l'、'scatter'/'s'、'line_symbol'/'y'、'column'/'c' 或 Origin 数值绘图代码。")] = "line",
        color: Annotated[Any, Field(description="新增曲线颜色（如 '#D62728' 或 'red'）。")] = None,
        line_width: Annotated[float | None, Field(description="新增曲线线宽（pt）。")] = None,
        layer: Annotated[int, Field(description="目标 1 基图层序号（默认 1）。", ge=1)] = 1,
        new_layer_type: Annotated[
            Literal["right_y", "left_y", "top_x", "inset", "normal"] | None,
            Field(description="新建图层类型：'right_y' 右 Y 轴（双 Y 图）、'inset' 内嵌插图、'top_x' 顶 X 轴、'left_y' 左 Y 轴、'normal' 普通图层。"),
        ] = None,
        preview: PreviewArg = True,
    ):
        try:
            b = get_bridge()
            ref = compose_sheet_ref(sheet_ref, book, sheet)
            ctype = normalize_curve_type(curve_type)
            if new_layer_type:
                lay_type_map = {"right_y": "righty", "left_y": "lefty", "top_x": "topx", "inset": "inset", "normal": "normal"}
                params = clean_params({
                    "action": "double_y" if new_layer_type == "right_y" else "add_layer",
                    "graph_name": graph_name or "active",
                    "layer_type": lay_type_map[new_layer_type],
                    "sheet_ref": ref,
                    "x": x,
                    "y": y,
                    "curve_type": ctype if ctype is not None else "l",
                    "preview": preview,
                })
                result = await b.call("plot.layout", params, timeout=120.0)
                gname = result.get("graph_name")
                if (color is not None or line_width is not None) and gname and result.get("new_layer"):
                    styled = await b.call("style.apply", {
                        "graph_name": gname, "layer": result["new_layer"],
                        "plots": clean_params({"color": color, "line_width": line_width}),
                        "preview": preview,
                    }, timeout=90.0)
                    if preview and styled.get("preview_png"):
                        result["preview_png"] = styled["preview_png"]
                return ok_result(result, image_path=[result["preview_png"]] if result.get("preview_png") else None)

            params = clean_params({
                "graph_name": graph_name or "active",
                "sheet_ref": ref,
                "x": x,
                "y": y,
                "curve_type": ctype,
                "color": color,
                "line_width": line_width,
                "layer": layer,
                "preview": preview,
            })
            return await bridge_result(b, "plot.add", params, timeout=120.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_graph_layout",
        title="多面板布局与多图层排布",
        description=(
            "对已有图窗口做多图合并、图层排列与轴联动：\n"
            "- merge：把多个独立图合并成一张多面板图，传 graphs=['Graph1','Graph2',...]（或 'all'），可选 rows/cols（如 rows=2, cols=2）、keep_source=True（默认保留原图不销毁）、"
            "panel_labels='a'（或 'A'、'none'）、xgap/ygap/left/right/top/bottom（页边距 %）。返回新合并图的名称，原图默认保留以便追溯。\n"
            "- arrange：把当前多图层图（如已有 2-4 个图层）按 rows x cols 网格重新排列（传 graph_name + rows + cols）。\n"
            "- double_y：给 graph_name 添加右侧 Y 轴图层（双 Y 图）；可同时传 sheet/y 直接把曲线画进右轴层（自动联动 X 轴）。\n"
            "- inset：给 graph_name 添加内嵌插图图层；可传 sheet/y 画入曲线，left/top/width/height（页面百分比，默认 left=56, top=12, width=36, height=34）调整位置大小。\n"
            "- add_layer：通用添加图层（layer_type='normal'|'righty'|'topx'|'inset' 等），可选传 sheet/x/y/curve_type 直接绘图。\n"
            "- link_axes：把一个图层的坐标轴链接到其他图层（source_layer 默认 1，target_layers 默认其余全部，x_axis=True, y_axis=False）。"
        ),
        annotations=PLOT_CREATE,
    )
    async def origin_graph_layout(
        action: Annotated[
            Literal["merge", "arrange", "add_layer", "double_y", "inset", "link_axes"],
            Field(
                description=(
                    "布局操作：merge 多图合并为多面板；arrange 重排现有图层网格；add_layer 添加图层；"
                    "double_y 添加右 Y 轴图层；inset 添加内嵌插图图层；link_axes 链接图层坐标轴。"
                )
            ),
        ],
        graphs: Annotated[list[str] | str | None, Field(description="merge 时的图名列表，或 'all'（全部图窗口）。")] = None,
        graph_name: Annotated[str | None, Field(description="目标图窗口名（非 merge 操作使用，默认 'active'）。")] = None,
        rows: Annotated[int | None, Field(description="网格行数（merge/arrange 使用）。", ge=1)] = None,
        cols: Annotated[int | None, Field(description="网格列数（merge/arrange 使用）。", ge=1)] = None,
        keep_source: Annotated[bool, Field(description="merge 时是否保留原始独立图窗口（默认 True，不销毁原图）。")] = True,
        panel_labels: Annotated[Literal["none", "a", "A"], Field(description="merge 子图标签：'none' 无、'a' 小写 a/b/c、'A' 大写 A/B/C。")] = "none",
        xgap: Annotated[float | None, Field(description="merge/arrange 水平间距（页面 %，默认 5）。")] = None,
        ygap: Annotated[float | None, Field(description="merge/arrange 垂直间距（页面 %，默认 5）。")] = None,
        left: Annotated[float | None, Field(description="页边距：左边距（%；merge 为 leftmg，inset 为图层 left 位置）。")] = None,
        right: Annotated[float | None, Field(description="页边距：右边距（%；merge 为 rightmg）。")] = None,
        top: Annotated[float | None, Field(description="页边距/位置：上边距（%；merge 为 topmg，inset 为图层 top 位置）。")] = None,
        bottom: Annotated[float | None, Field(description="页边距：下边距（%；merge 为 bottommg）。")] = None,
        width: Annotated[float | None, Field(description="inset 图层宽度（页面 %，默认 36）。")] = None,
        height: Annotated[float | None, Field(description="inset 图层高度（页面 %，默认 34）。")] = None,
        layer_type: Annotated[str | None, Field(description="add_layer 的图层类型：'normal'/'righty'/'topx'/'lefty'/'inset'（double_y/inset 自动设置）。")] = None,
        sheet_ref: SheetRefArg = None,
        sheet: SheetArg = None,
        book: BookArg = None,
        x: Annotated[ColumnRefArg, Field(description="向新图层绘图的 X 列引用（double_y/inset/add_layer 使用）。")] = None,
        y: Annotated[ColumnRefArg, Field(description="向新图层绘图的 Y 列引用或列列表（double_y/inset/add_layer 使用）。")] = None,
        curve_type: Annotated[Any, Field(description="向新图层绘图时的曲线类型（'l'/'s'/'y' 或数值代码）。")] = None,
        link_x: Annotated[bool | None, Field(description="add_layer/double_y 时是否自动把 X 轴链接到第 1 图层（默认 double_y 为 True）。")] = None,
        source_layer: Annotated[int, Field(description="link_axes 的源 1 基图层序号（默认 1）。", ge=1)] = 1,
        target_layers: Annotated[list[int] | str | None, Field(description="link_axes 的目标图层列表或范围字符串（如 '2:3'；默认除源层外全部）。")] = None,
        x_axis: Annotated[bool, Field(description="link_axes 是否链接 X 轴（默认 True）。")] = True,
        y_axis: Annotated[bool, Field(description="link_axes 是否链接 Y 轴（默认 False）。")] = False,
        preview: PreviewArg = True,
    ):
        try:
            act = str(action).strip().casefold()
            if act not in LAYOUT_ACTIONS:
                raise OriginMcpError(f"未知布局 action='{action}'", hint=f"可选: {', '.join(LAYOUT_ACTIONS)}")
            ref = compose_sheet_ref(sheet_ref, book, sheet)
            params = clean_params({
                "action": act,
                "graphs": graphs,
                "graph_name": graph_name or ("active" if act != "merge" else None),
                "rows": rows,
                "cols": cols,
                "keep_source": keep_source,
                "panel_labels": panel_labels if act == "merge" else None,
                "xgap": xgap,
                "ygap": ygap,
                "left": left, "right": right, "top": top, "bottom": bottom, "width": width, "height": height,
                "layer_type": layer_type,
                "sheet_ref": ref if act in ("double_y", "inset", "add_layer") else None,
                "x": x if act in ("double_y", "inset", "add_layer") else None,
                "y": y if act in ("double_y", "inset", "add_layer") else None,
                "curve_type": normalize_curve_type(curve_type) if act in ("double_y", "inset", "add_layer") else None,
                "link_x": link_x,
                "source_layer": source_layer if act == "link_axes" else None,
                "target_layers": target_layers if act == "link_axes" else None,
                "x_axis": x_axis if act == "link_axes" else None,
                "y_axis": y_axis if act == "link_axes" else None,
                "preview": preview,
            })
            return await bridge_result(get_bridge(), "plot.layout", params, timeout=150.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_annotate",
        title="图内标注（文字/箭头/参考线）",
        description=(
            "在 Origin 图图层上添加可交互编辑的文字标签、线段、箭头、水平/垂直参考线，或按名称删除标签。\n"
            "单条标注可直接传 type + 对应字段；批量标注传 annotations=[...]，每条字段相同：\n"
            "- type='text': text（支持 Origin 转义如 \\g(a)、\\+(2)、\\b(...)）、x, y（默认数据坐标；attach=2 为页面百分比坐标）、font_size, color, bold, rotate\n"
            "- type='arrow' 或 'line': x1, y1, x2, y2, color, width（线宽 pt）, line_style（'solid'/'dash'/'dot'）\n"
            "- type='hline' 或 'vline': value（Y 值或 X 值）, color（默认红）, line_style（默认 dash）\n"
            "- type='remove_label': name（要删除的标签名）\n"
            "可用 origin_inspect(target='graph', name=..., preview=True) 查看坐标范围以确定标注位置。"
        ),
        annotations=PLOT_CREATE,
    )
    async def origin_annotate(
        graph_name: Annotated[str, Field(description="目标图窗口名（默认 'active' 当前激活图）。")] = "active",
        layer: Annotated[int, Field(description="目标 1 基图层序号（默认 1）。", ge=1)] = 1,
        type: Annotated[
            Literal["text", "line", "arrow", "hline", "vline", "remove_label"] | None,
            Field(description="单条标注类型：text 文字、line 线段、arrow 箭头、hline 水平参考线、vline 竖直参考线、remove_label 按名删除标签。"),
        ] = None,
        text: Annotated[str | None, Field(description="文字标注内容（支持 Origin 转义 \\g(a)、\\+(2)、\\b(...)）。")] = None,
        x: Annotated[float | None, Field(description="文字标注锚点 X 坐标（默认为数据坐标）。")] = None,
        y: Annotated[float | None, Field(description="文字标注锚点 Y 坐标（默认为数据坐标）。")] = None,
        x1: Annotated[float | None, Field(description="线段/箭头起点 X 坐标。")] = None,
        y1: Annotated[float | None, Field(description="线段/箭头起点 Y 坐标。")] = None,
        x2: Annotated[float | None, Field(description="线段/箭头终点 X 坐标。")] = None,
        y2: Annotated[float | None, Field(description="线段/箭头终点 Y 坐标。")] = None,
        value: Annotated[float | None, Field(description="hline/vline 参考线的位置数值（Y 值或 X 值）。")] = None,
        name: Annotated[str | None, Field(description="标注对象名称（remove_label 时指定要删除的标签名；text 时可命名新标签）。")] = None,
        font_size: Annotated[float | None, Field(description="文字字号（pt）。")] = None,
        color: Annotated[str | None, Field(description="标注颜色（如 '#D62728' 或 'red'）。")] = None,
        bold: Annotated[bool | None, Field(description="文字是否加粗（自动包 \\b(...)）。")] = None,
        rotate: Annotated[float | None, Field(description="文字旋转角度（度）。")] = None,
        width: Annotated[float | None, Field(description="线段/箭头线宽（pt）。")] = None,
        line_style: Annotated[str | None, Field(description="线型：'solid'/'dash'/'dot'（参考线默认 'dash'）。")] = None,
        attach: Annotated[int | None, Field(description="坐标附着模式：0 数据坐标（默认）、2 页面百分比坐标（用于 hline/vline/text）。")] = None,
        annotations: Annotated[
            list[dict[str, Any]] | None,
            Field(description="批量标注列表（每项字段同单条参数：{'type':'text','text':...,'x':...,'y':...}）。"),
        ] = None,
        preview: PreviewArg = True,
    ):
        try:
            b = get_bridge()
            items: list[dict[str, Any]]
            if annotations is not None:
                if not isinstance(annotations, list) or not annotations:
                    raise OriginMcpError("annotations 必须是非空列表")
                items = [clean_params(dict(a)) for a in annotations]
            else:
                if not type:
                    raise OriginMcpError("origin_annotate 需要 type 参数，或提供 annotations 列表")
                single = clean_params({
                    "type": type, "text": text, "x": x, "y": y, "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                    "value": value, "name": name, "font_size": font_size, "color": color, "bold": bold,
                    "rotate": rotate, "width": width, "line_style": line_style, "attach": attach,
                })
                items = [single]
            params = {"graph_name": graph_name or "active", "layer": int(layer), "annotations": items, "preview": preview}
            return await bridge_result(b, "plot.annotate", params, timeout=90.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc
