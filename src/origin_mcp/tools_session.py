"""Session, project, window, inspect, and template search tools."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp_types import ToolAnnotations
from pydantic import Field

from .errors import as_tool_error
from .templates import default_template_dirs, scan_template_files, search_templates
from .tools_common import (
    READ_ONLY,
    BridgeGetter,
    bridge_result,
    clean_params,
    ok_result,
    register_tool,
)

_TEMPLATE_INDEX_CACHE: dict[str, Any] = {}


def _get_template_index(refresh: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    if refresh or "items" not in _TEMPLATE_INDEX_CACHE:
        dirs = default_template_dirs()
        _TEMPLATE_INDEX_CACHE["items"] = scan_template_files(dirs)
        _TEMPLATE_INDEX_CACHE["dirs"] = [str(d) for d in dirs]
    return _TEMPLATE_INDEX_CACHE["items"], _TEMPLATE_INDEX_CACHE.get("dirs", [])


def clear_template_cache() -> None:
    _TEMPLATE_INDEX_CACHE.clear()


def register_session_tools(mcp: Any, get_bridge: BridgeGetter) -> None:
    @register_tool(
        mcp,
        name="origin_session",
        title="Origin 会话状态与连接管理",
        description=(
            "查看 Origin 连接状态，或连接（attach 优先附加到已打开的 Origin，new 新建独立实例）、显示、隐藏、断开 Origin。\n"
            "注意：默认静默绘图——首次调用绘图/数据/分析工具时自动新建隐藏的独立 Origin 实例（mode=new，visible=False），不弹出窗口；"
            "需要查看或交互时调用 action='show' 显示窗口，action='hide' 再次隐藏。detach 仅释放 COM 连接，绝不关闭用户的 Origin 窗口或工程"
            "（本服务新建的隐藏实例会在 detach/服务退出时关闭，避免不可见进程残留；需要保留工程请先 origin_project(action='save')）。"
            "外部双击打开 .opju（DDE 落到隐藏实例）会自动显示 Origin 窗口。若启动时传 --visible 或 ORIGIN_MCP_VISIBLE=1，则改为可见模式，默认 attach 优先复用已打开的 Origin。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    )
    async def origin_session(
        action: Annotated[
            Literal["status", "connect", "show", "hide", "detach"],
            Field(description="操作：status 查看状态；connect 连接；show/hide 显示/隐藏 Origin 窗口；detach 仅断开 COM，不关闭用户 Origin（隐藏的自有实例会被关闭）。"),
        ] = "status",
        mode: Annotated[
            Literal["attach", "new"] | None,
            Field(description="connect 时的连接模式：attach 优先附加已打开的 Origin；new 新建本服务专用的独立 Origin 实例；None 使用服务启动配置（默认隐藏模式强制 new 隐藏实例；传 --visible/ORIGIN_MCP_VISIBLE=1 时默认 attach）。"),
        ] = None,
        visible: Annotated[bool | None, Field(description="connect 后是否显示 Origin 主窗口（None 使用服务启动配置/保持当前设置；默认隐藏模式为 False，可传 True 临时显示）。")] = None,
    ):
        try:
            b = get_bridge()
            if action == "status":
                params: dict[str, Any] = {"action": "status"}
            elif action == "connect":
                params = clean_params({"action": "connect", "mode": mode, "visible": visible})
            else:
                params = {"action": action}
            return await bridge_result(b, "session.action", params, timeout=120.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_project",
        title="Origin 工程管理（打开/保存/新建）",
        description=(
            "管理 Origin 工程（.opju/.opj）：status（当前工程路径与修改状态）、new（新建空工程）、open（打开工程文件）、save / save_as（保存工程）。\n"
            "安全保护：若当前工程有未保存修改，new/open 默认报错阻止覆盖，除非你传 save_path（先自动保存当前修改）或显式 discard_unsaved=True。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    )
    async def origin_project(
        action: Annotated[
            Literal["status", "new", "open", "save", "save_as"],
            Field(description="工程操作：status 当前工程信息；new 新建；open 打开 .opju/.opj；save/save_as 保存工程。"),
        ] = "status",
        file: Annotated[str | None, Field(description="工程文件路径（open/save/save_as 使用，.opju/.opj；save 未给后缀时自动补 .opju）。")] = None,
        path: Annotated[str | None, Field(description="file 的别名（与 file 等价）。")] = None,
        save_path: Annotated[str | None, Field(description="new/open 前若当前工程有未保存修改，先自动保存到该路径。")] = None,
        discard_unsaved: Annotated[bool, Field(description="new/open 时是否明确放弃当前未保存修改（默认 False：有修改时拦截）。")] = False,
        overwrite: Annotated[bool, Field(description="save/save_as 目标文件已存在时是否覆盖（默认 True；False 则报错）。")] = True,
    ):
        try:
            b = get_bridge()
            params = clean_params({
                "action": action,
                "file": file or path,
                "save_path": save_path,
                "discard_unsaved": discard_unsaved,
                "overwrite": overwrite,
            })
            return await bridge_result(b, "project.op", params, timeout=180.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_list_windows",
        title="列出 Origin 窗口",
        description="列出当前 Origin 工程中的图窗口（graph）、工作簿（workbook）、矩阵簿（matrix）的名称、长名和图层/工作表数量。用于查找已有对象名称。",
        annotations=READ_ONLY,
    )
    async def origin_list_windows(
        kind: Annotated[
            Literal["all", "graph", "workbook", "matrix"],
            Field(description="窗口类型筛选：all（全部）、graph（图窗口）、workbook（工作簿）、matrix（矩阵簿）。"),
        ] = "all",
        limit: Annotated[int, Field(description="每页返回数量（1-200，默认 50）。", ge=1, le=200)] = 50,
        offset: Annotated[int, Field(description="分页偏移（从 0 开始）。", ge=0)] = 0,
    ):
        try:
            b = get_bridge()
            params = {"kind": kind, "limit": max(1, min(int(limit), 200)), "offset": max(0, int(offset))}
            return await bridge_result(b, "windows.list", params, timeout=60.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_inspect",
        title="检查图/工作表/矩阵详情",
        description=(
            "查看指定图窗口（各图层曲线 plot_index、颜色、数据范围、坐标轴范围与刻度）、工作表（列名、长名、单位、designations 与前 sample_rows 行数据）或矩阵的详细结构。\n"
            "对图可传 preview=True 同时返回 PNG 预览图片。默认 target='graph', name='active' 查看当前激活图。"
        ),
        annotations=READ_ONLY,
    )
    async def origin_inspect(
        target: Annotated[
            Literal["graph", "worksheet", "matrix"],
            Field(description="检查对象类型：graph（图窗口）、worksheet（工作表）、matrix（矩阵）。"),
        ] = "graph",
        name: Annotated[
            str,
            Field(description="对象名：图名/工作簿或工作表引用（如 '[Book1]1'）/矩阵引用；空字符串表示当前活动对象。"),
        ] = "",
        layer: Annotated[int | None, Field(description="仅检查指定 1 基图层（默认检查全部图层）。", ge=1)] = None,
        sample_rows: Annotated[int, Field(description="worksheet 模式返回的前若干行数据（0-200，默认 5）。", ge=0, le=200)] = 5,
        max_items: Annotated[int, Field(description="最多返回的列/曲线条目数（1-1000，默认 100）。", ge=1, le=1000)] = 100,
        preview: Annotated[bool, Field(description="graph 模式是否同时导出并返回当前图 PNG 预览（默认 False）。")] = False,
        preview_width: Annotated[int, Field(description="预览 PNG 像素宽度（200-4000，默认 1000）。", ge=200, le=4000)] = 1000,
    ):
        try:
            b = get_bridge()
            params = clean_params({
                "target": target,
                "name": name or None,
                "sheet": name or None,
                "layer": layer,
                "sample_rows": max(0, min(int(sample_rows), 200)),
                "max_items": max(1, min(int(max_items), 1000)),
                "preview": preview if target == "graph" else False,
                "preview_width": preview_width,
            })
            return await bridge_result(b, "inspect.target", params, timeout=90.0)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_search_templates",
        title="搜索 Origin 内置绘图模板",
        description=(
            "在本机文件系统中搜索 Origin 自带模板（.otp/.otpu，如 scatter、column、contour、ternary 等），返回模板名称、类别和适用数据角色提示。\n"
            "纯本地只读搜索，不会启动或连接 Origin。搜到模板名后可用 origin_plot(template='模板名', ...) 或 origin_plot(plot_type='custom', template='...') 绘图。\n"
            "提示：内置 57 种已验证科研绘图配方请用 origin_plot(plot_type='list') 查看（覆盖绝大多数科研图型，优先于裸模板名）。"
        ),
        annotations=READ_ONLY,
    )
    async def origin_search_templates(
        query: Annotated[str, Field(description="搜索关键词（匹配模板名/描述/角色提示；空字符串返回全部）。")] = "",
        category: Annotated[str, Field(description="模板类别筛选（如 'basic'、'bar_column'、'polar_ternary'；'all' 不过滤）。")] = "all",
        limit: Annotated[int, Field(description="每页返回数量（1-100，默认 30）。", ge=1, le=100)] = 30,
        offset: Annotated[int, Field(description="分页偏移（从 0 开始）。", ge=0)] = 0,
        include_internal: Annotated[bool, Field(description="是否包含 Origin 内部辅助模板（如 report/preview 类，默认 False）。")] = False,
        refresh: Annotated[bool, Field(description="是否忽略缓存重新扫描本机模板目录（默认 False）。")] = False,
    ):
        try:
            items, dirs = _get_template_index(refresh=refresh)
            cats = sorted({str(t.get("category") or "other") for t in items})
            res = search_templates(
                items,
                query=query,
                category=category,
                limit=max(1, min(int(limit), 100)),
                offset=max(0, int(offset)),
                include_internal=include_internal,
            )
            res["available_categories"] = cats
            res["template_dirs"] = dirs
            if not items:
                res["hint"] = "未在本机找到 .otp/.otpu 模板文件；请确认 OriginPro 已安装，或用 origin_plot(plot_type='list') 使用内置配方"
            return ok_result(res)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc
