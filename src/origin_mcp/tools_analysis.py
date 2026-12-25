"""Curve fitting and data smoothing tools."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp_types import ToolAnnotations
from pydantic import Field

from .errors import as_tool_error
from .tools_common import (
    WRITE_DESTRUCTIVE,
    BridgeGetter,
    BookArg,
    ColumnRefArg,
    PreviewArg,
    PreviewWidthArg,
    SheetArg,
    SheetRefArg,
    bridge_result,
    clean_params,
    register_tool,
)
from .tools_data import compose_sheet_ref


def _merge_bounds(
    bounds: dict[str, Any] | None,
    lower_bounds: dict[str, Any] | None,
    upper_bounds: dict[str, Any] | None,
) -> dict[str, list[Any]] | None:
    out: dict[str, list[Any]] = {}
    for k, v in (bounds or {}).items():
        if isinstance(v, (list, tuple)) and len(v) == 2:
            out[str(k)] = [v[0], v[1]]
    keys = set(lower_bounds or {}) | set(upper_bounds or {})
    for k in keys:
        cur = list(out.get(str(k), [None, None]))
        if lower_bounds and k in lower_bounds and lower_bounds[k] is not None:
            cur[0] = lower_bounds[k]
        if upper_bounds and k in upper_bounds and upper_bounds[k] is not None:
            cur[1] = upper_bounds[k]
        out[str(k)] = cur
    return out or None


def register_analysis_tools(mcp: Any, get_bridge: BridgeGetter) -> None:
    @register_tool(
        mcp,
        name="origin_fit",
        title="曲线拟合（线性/多项式/内置非线性模型）",
        description=(
            "对 Origin 工作表做线性、多项式或非线性拟合，返回参数（值/标准误差）、R²/RMSE 等统计量，并默认画原生数据+拟合曲线图返回 PNG 预览（曲线写入新工作表保留活数据链接，不改原始 Y 列）。\n"
            "- 线性：method='linear'（可 fix_slope/fix_intercept）；多项式：method='polynomial', order=阶数；非线性：method='nonlinear', model='Gauss'/'ExpDec1'/'Lorentz'/'Voigt' 等 FDF 内部名，"
            "配 initial_params={名:初值}、fix={名:固定值}（或参数名列表）、bounds={名:[下,上]}。Gauss 公式中 w=2*sigma，derived_parameters 已换算好 sigma、FWHM、Height。\n"
            "- 查模型：model='list'（可配 query 过滤；需连接 Origin 扫描 FDF 函数库，最多返回 80 条并给 total_matched/has_more）。y 可传列表批量拟合。graph_name/target_graph 可把拟合叠加到已有图，make_report=True 保留报告表。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    )
    async def origin_fit(
        method: Annotated[
            Literal["linear", "polynomial", "nonlinear"] | None,
            Field(description="拟合方法：'linear'（默认）/'polynomial'/'nonlinear'。"),
        ] = None,
        model: Annotated[
            str | None,
            Field(description="非线性 FDF 函数名（如 'Gauss'）；传 'list' 检索模型（配 query，连接 Origin 查询）。"),
        ] = None,
        query: Annotated[str | None, Field(description="model='list' 时的模型名/参数名搜索关键词（如 'gauss'）。")] = None,
        sheet_ref: SheetRefArg = None,
        sheet: SheetArg = None,
        book: BookArg = None,
        x: Annotated[ColumnRefArg, Field(description="X 列引用（省略时自动取 X 角色列）。")] = None,
        y: Annotated[ColumnRefArg, Field(description="Y 列引用（单列，或列列表批量分别拟合；省略时自动取 Y 角色列）。")] = None,
        y_err: Annotated[ColumnRefArg, Field(description="Y 误差列引用（加权拟合可选；yerr 为等价别名）。")] = None,
        yerr: Annotated[ColumnRefArg, Field(description="y_err 的别名。")] = None,
        order: Annotated[int | None, Field(description="多项式拟合阶数（默认 2）。", ge=1, le=10)] = None,
        polyorder: Annotated[int | None, Field(description="order 的别名。")] = None,
        fix_slope: Annotated[float | None, Field(description="线性拟合：固定斜率值。")] = None,
        fix_intercept: Annotated[float | None, Field(description="线性/多项式拟合：固定截距值。")] = None,
        initial_params: Annotated[dict[str, float] | None, Field(description="非线性拟合初值字典（如 {'xc': 5, 'w': 3}）。")] = None,
        fix: Annotated[
            dict[str, float] | list[str] | None,
            Field(description="非线性拟合固定参数：{参数名: 固定值} 或要固定的参数名列表。"),
        ] = None,
        bounds: Annotated[
            dict[str, list[float | None]] | None,
            Field(description="参数边界 {'参数名': [下界, 上界]}（None 表示该侧不限）。"),
        ] = None,
        lower_bounds: Annotated[dict[str, float] | None, Field(description="参数下界字典（与 bounds 合并）。")] = None,
        upper_bounds: Annotated[dict[str, float] | None, Field(description="参数上界字典（与 bounds 合并）。")] = None,
        plot: Annotated[bool, Field(description="是否自动把数据+拟合曲线画成原生图（默认 True）。")] = True,
        graph_name: Annotated[str | None, Field(description="传入已有图名时把拟合曲线叠加到该图；省略时新建拟合图。")] = None,
        target_graph: Annotated[str | None, Field(description="graph_name 的别名。")] = None,
        make_report: Annotated[bool, Field(description="是否保留 Origin 拟合报告工作表（默认 False，自动清理）。")] = False,
        keep_curve: Annotated[bool, Field(description="是否保留拟合曲线数据工作表以便图上是活数据链接（默认 True）。")] = True,
        curve_preview_points: Annotated[int, Field(description="返回 curve_preview 的曲线采样点数（0-500，0 表示默认/关闭）。", ge=0, le=500)] = 0,
        preview: PreviewArg = True,
        preview_width: PreviewWidthArg = 1000,
    ):
        try:
            is_list_query = (model or "").strip().casefold() in ("list", "models") if model else False
            ref = compose_sheet_ref(sheet_ref, book, sheet)
            m = method or ("nonlinear" if (model and not is_list_query) else "linear")
            eff_order = order if order is not None else polyorder
            params = clean_params({
                "action": "list_models" if is_list_query else None,
                "method": m,
                "model": model,
                "query": query,
                "sheet_ref": ref,
                "x": x,
                "y": y,
                "yerr": yerr if yerr is not None else y_err,
                "order": eff_order,
                "fix_slope": fix_slope,
                "fix_intercept": fix_intercept,
                "initial_params": initial_params,
                "fix": fix,
                "bounds": _merge_bounds(bounds, lower_bounds, upper_bounds),
                "plot": plot,
                "graph_name": target_graph or graph_name,
                "make_report": make_report,
                "keep_curve": keep_curve,
                "curve_preview_points": curve_preview_points,
                "preview": preview,
                "preview_width": preview_width,
            })
            return await bridge_result(get_bridge(), "analysis.fit", params, timeout=240.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_smooth",
        title="数据平滑滤波",
        description=(
            "对工作表数值列平滑滤波，默认不改原列（in_place=False 写右侧新 Y 列并设长名，in_place=True 才覆盖原列）。省略 sheet 作用于活动表。\n"
            "method 支持 sg（Savitzky-Golay，默认）/aav/pf/fft/lw/le/bm 及常见英文名（如 'savitzky_golay'）；各方法参数（npts/polyorder/percent/cutoff/span/boundary）见对应参数说明。"
            "plot=True 同时画原始与平滑对比图并返回预览。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    )
    async def origin_smooth(
        sheet_ref: SheetRefArg = None,
        sheet: SheetArg = None,
        book: BookArg = None,
        x: Annotated[ColumnRefArg, Field(description="X 列引用（省略时自动取 X 角色列；若无则第 1 列）。")] = None,
        y: Annotated[ColumnRefArg, Field(description="要平滑的 Y 列引用或列列表（省略时平滑全部 Y 角色列）。")] = None,
        method: Annotated[
            str,
            Field(description="平滑方法：sg（默认）/aav/pf/fft/lw/le/bm。"),
        ] = "sg",
        npts: Annotated[int | None, Field(description="滤波窗口点数（sg 默认 15，aav/bm/pf 默认 11）。")] = None,
        polyorder: Annotated[int | None, Field(description="Savitzky-Golay 多项式阶数（默认 2）。")] = None,
        cutoff: Annotated[float | None, Field(description="FFT 低通截止比例（默认 0.15）。")] = None,
        span: Annotated[float | None, Field(description="Lowess/Loess 平滑跨度比例（默认 0.2）。")] = None,
        boundary: Annotated[str | None, Field(description="边界处理：'none'/'reflect'/'repeat'/'periodic'/'extrap'。")] = None,
        percent: Annotated[float | None, Field(description="百分位滤波的百分位参数（默认 50）。")] = None,
        in_place: Annotated[bool, Field(description="是否覆盖原 Y 列（默认 False：结果写入右侧新增 Y 列，不破坏原始数据）。")] = False,
        plot: Annotated[bool, Field(description="是否同时把原始与平滑曲线画成对比图（默认 False）。")] = False,
        preview: PreviewArg = True,
        preview_width: PreviewWidthArg = 1000,
    ):
        try:
            ref = compose_sheet_ref(sheet_ref, book, sheet)
            params = clean_params({
                "sheet_ref": ref,
                "x": x,
                "y": y,
                "method": method,
                "npts": npts,
                "polyorder": polyorder,
                "cutoff": cutoff,
                "span": span,
                "boundary": boundary,
                "percent": percent,
                "in_place": in_place,
                "plot": plot,
                "preview": preview,
                "preview_width": preview_width,
            })
            return await bridge_result(get_bridge(), "analysis.smooth", params, timeout=180.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc
