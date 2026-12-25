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
            "修改 Origin 图坐标轴、曲线、图例样式（原生属性，GUI 中仍可继续编辑），返回图层状态与 PNG 预览。\n"
            "preset 预设：'origin_default'（左下轴内刻度、Times New Roman）、'clean'（四边框内刻度无框图例）、'nature'（Nature 风左下轴）、'acs'（ACS 风四边框内刻度）。"
            "不传 font_family/tick_direction 时保留默认的刻度朝内与中西文字体（中文自动宋体）。\n"
            "样式通过 axes / plots / legend 三个字典传入（子键见各参数说明），layer 默认 'all' 作用于全部图层，也可传单个图层号或列表；常用项也支持顶层快捷参数（如 x_title、y_scale、line_color、line_width、x_from/y_to）。\n"
            "多图层图（merge/双Y/inset）应用预设时自动保留已排好的图层位置，不会把图层压回页边距框；仅显式传 axes.margins 才调整图层边距。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False),
    )
    async def origin_format(
        graph_name: Annotated[str, Field(description="目标图窗口名（默认 'active' 当前激活图）。")] = "active",
        preset: Annotated[str | None, Field(description="样式预设：'origin_default'、'clean'、'nature'、'acs'。")] = None,
        layer: Annotated[int | str | list[int], Field(description="作用图层：'all'（默认全部图层）、单个 1 基图层号或图层号列表。")] = "all",
        axes: Annotated[
            dict[str, Any] | None,
            Field(description="坐标轴样式字典：x_title/y_title/z_title、x_scale/y_scale、x_from/x_to/y_from/y_to 或 x_limits/y_limits、x_step/y_step、frame、tick_direction、tick_label_size、title_font_size、axis_line_width、minor_ticks、grid、font_family、margins、rescale。"),
        ] = None,
        plots: Annotated[
            dict[str, Any] | None,
            Field(description="曲线样式字典：color（单色/列表）、line_width、line_style、connection、symbol_kind、symbol_size、symbol_interior、transparency、colormap、fill_color、fill_area、bar_gap、data_labels、plot_index。"),
        ] = None,
        legend: Annotated[
            dict[str, Any] | None,
            Field(description="图例样式字典：show、frame、font_size、color、font_family、position（如 'top_right'）、xy=[x,y] 数据坐标。"),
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
