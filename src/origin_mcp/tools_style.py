"""Styling and publication formatting tool."""
from __future__ import annotations

from typing import Annotated, Any

from mcp_types import ToolAnnotations
from pydantic import Field

from .errors import as_tool_error
from .tools_common import BridgeGetter, PreviewArg, PreviewWidthArg, bridge_result, clean_params, register_tool

STYLE_PRESET_NAMES = ("origin_default", "clean", "nature", "acs")


def register_style_tools(mcp: Any, get_bridge: BridgeGetter) -> None:
    @register_tool(
        mcp,
        name="origin_format",
        title="图形样式美化与出版预设",
        description=(
            "修改 Origin 图坐标轴、曲线、图例样式（原生 Origin 属性，用户在 GUI 中仍可继续手动调整）。返回修改后的图层状态和 PNG 预览。\n"
            "预设 preset: 'origin_default'（默认左下轴内刻度、Times New Roman）、'clean'（四边框内刻度无框图例）、'nature'（Nature 期刊风格左下轴）、'acs'（ACS 风格四边框内刻度）。\n"
            "绘图默认样式为刻度朝内、英文 Times New Roman、中文宋体；不传 font_family/tick_direction 时不会覆盖这些默认值。\n"
            "axes 字典常用键: x_title/y_title/z_title, x_scale/y_scale('linear'|'log10'|'ln'|'log2'|'probability'|...), "
            "x_from/x_to/y_from/y_to 或 x_limits=[min,max]/y_limits=[min,max], x_step/y_step, frame('full'|'left_bottom'|'none'), "
            "tick_direction('in'|'out'|'inout'|'none'), tick_label_size, title_font_size, axis_line_width, minor_ticks, "
            "grid('none'|'major'|'minor'|'both'), font_family(默认 'Times New Roman'；中文自动使用宋体), margins({left,right,top,bottom} 页边距%；多图层/合并面板图的预设会自动保留已排好的图层位置，仅显式传 axes.margins 时才调整)。\n"
            "plots 字典常用键: color('#D62728' 或 'red' 或颜色列表), line_width(pt), line_style('solid'|'dash'|'dot'), "
            "connection('line'|'scatter'|'spline'|'step_horz'|...), symbol_kind('circle'|'square'|'triangle'|'none'|...), "
            "symbol_size, symbol_interior('solid'|'open'|'hollow'), transparency(0-100), colormap(如 'Maple.pal'), fill_color。\n"
            "legend 字典常用键: show(bool), frame(bool), font_size, position('top_right'|'top_left'|'bottom_right'|'bottom_left'|...), xy=[x, y]（指定数据坐标位置）。\n"
            "layer 默认 'all'（作用于全部图层）；也可传单个图层号 1 或列表 [1,2]。许多便捷键也可直接放顶层参数（x_title, y_scale, line_width 等）。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False),
    )
    async def origin_format(
        graph_name: Annotated[str, Field(description="目标图窗口名（默认 'active' 当前激活图）。")] = "active",
        preset: Annotated[str | None, Field(description="样式预设：'origin_default'、'clean'、'nature'、'acs'。")] = None,
        layer: Annotated[int | str | list[int], Field(description="作用图层：'all'（默认全部图层）、单个 1 基图层号或图层号列表。")] = "all",
        axes: Annotated[
            dict[str, Any] | None,
            Field(description="坐标轴样式字典：x_title/y_title/z_title、x_scale/y_scale、x_from/x_to、x_limits=[min,max]、x_step/y_step、frame、tick_direction、tick_label_size、title_font_size、axis_line_width、minor_ticks、grid、font_family、margins、rescale 等。"),
        ] = None,
        plots: Annotated[
            dict[str, Any] | None,
            Field(description="曲线样式字典：color（单色/颜色列表）、line_width、line_style、connection、symbol_kind、symbol_size、symbol_interior、transparency、colormap、fill_color、fill_area、bar_gap、data_labels、plot_index 等。"),
        ] = None,
        legend: Annotated[
            dict[str, Any] | None,
            Field(description="图例样式字典：show(bool)、frame(bool)、font_size、color、font_family、position('top_right'/'top_left'/'bottom_right'/...)、xy=[x,y]。"),
        ] = None,
        x_title: Annotated[str | None, Field(description="X 轴标题快捷参数（支持 Origin 富文本转义 \\g(a)、\\+(2)）。")] = None,
        y_title: Annotated[str | None, Field(description="Y 轴标题快捷参数。")] = None,
        z_title: Annotated[str | None, Field(description="Z 轴/色标标题快捷参数。")] = None,
        x_scale: Annotated[str | int | None, Field(description="X 轴刻度类型（'linear'/'log10'/'ln'/'log2'/'probability'/'probit'/'reciprocal'/'logit'）。")] = None,
        y_scale: Annotated[str | int | None, Field(description="Y 轴刻度类型（同 x_scale）。")] = None,
        x_from: Annotated[float | None, Field(description="X 轴范围起点。")] = None,
        x_to: Annotated[float | None, Field(description="X 轴范围终点。")] = None,
        y_from: Annotated[float | None, Field(description="Y 轴范围起点。")] = None,
        y_to: Annotated[float | None, Field(description="Y 轴范围终点。")] = None,
        x_limits: Annotated[list[float] | None, Field(description="X 轴范围 [min, max]（可选第三项为步长）。")] = None,
        y_limits: Annotated[list[float] | None, Field(description="Y 轴范围 [min, max]（可选第三项为步长）。")] = None,
        tick_direction: Annotated[str | None, Field(description="刻度方向：'in'/'out'/'inout'/'none'。")] = None,
        tick_label_size: Annotated[int | None, Field(description="刻度标签字号（pt）。")] = None,
        axis_line_width: Annotated[float | None, Field(description="坐标轴线宽（pt）。")] = None,
        font_family: Annotated[str | None, Field(description="坐标轴/标题英文字体（默认 'Times New Roman'；中文自动用宋体）。")] = None,
        title_font_size: Annotated[int | None, Field(description="轴标题字号（pt）。")] = None,
        color: Annotated[str | list[str] | None, Field(description="曲线颜色快捷参数：单个颜色（如 '#D62728'/'red'）或按曲线顺序的颜色列表。")] = None,
        line_width: Annotated[float | None, Field(description="曲线线宽（pt）快捷参数。")] = None,
        line_style: Annotated[str | None, Field(description="线型快捷参数：'solid'/'dash'/'dot'/'dashdot'。")] = None,
        connection: Annotated[str | None, Field(description="曲线连接方式快捷参数：'line'/'scatter'/'spline'/'step_horz'/'step_vert'/'bspline' 等。")] = None,
        symbol_kind: Annotated[str | int | None, Field(description="符号形状快捷参数：'circle'/'square'/'triangle'/'diamond'/'none' 或数值代码。")] = None,
        symbol_size: Annotated[float | None, Field(description="符号大小（pt）快捷参数。")] = None,
        transparency: Annotated[int | None, Field(description="曲线透明度（0-100）快捷参数。", ge=0, le=100)] = None,
        colormap: Annotated[str | None, Field(description="色图名称快捷参数（如 'Maple.pal'）。")] = None,
        preview: PreviewArg = True,
        preview_width: PreviewWidthArg = 1000,
    ):
        try:
            params = clean_params({
                "graph_name": graph_name or "active",
                "preset": preset,
                "layer": layer,
                "axes": axes,
                "plots": plots,
                "legend": legend,
                "x_title": x_title, "y_title": y_title, "z_title": z_title,
                "x_scale": x_scale, "y_scale": y_scale,
                "x_from": x_from, "x_to": x_to, "y_from": y_from, "y_to": y_to,
                "x_limits": x_limits, "y_limits": y_limits,
                "tick_direction": tick_direction, "tick_label_size": tick_label_size,
                "axis_line_width": axis_line_width, "font_family": font_family, "title_font_size": title_font_size,
                "color": color, "line_width": line_width, "line_style": line_style, "connection": connection,
                "symbol_kind": symbol_kind, "symbol_size": symbol_size, "transparency": transparency,
                "colormap": colormap,
                "preview": preview, "preview_width": preview_width,
            })
            return await bridge_result(get_bridge(), "style.apply", params, timeout=120.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc
