"""Session, project, window, inspect, and template search tools."""
from __future__ import annotations

import asyncio
from typing import Annotated, Any, Literal

from mcp_types import ToolAnnotations
from pydantic import Field

from .errors import OriginMcpError, as_tool_error
from .templates import default_template_dirs, scan_template_files, search_templates
from .tools_common import (
    READ_ONLY,
    BridgeGetter,
    PreviewWidthArg,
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
            "查看 Origin 连接状态，或连接、显示、隐藏、断开、恢复宿主进程。\n"
            "默认首次需要 Origin 时自动新建隐藏独立实例（mode='new'，不弹窗）；action='show' 显示窗口，action='hide' 再次隐藏，detach 断开 COM（不关闭用户可见 Origin；本服务自建且仍隐藏的实例会被关闭以免残留不可见进程）。\n"
            "action='restart_host' 用于先前 Origin 命令超时卡死时：重启服务自己的 Python 宿主进程（绝不关闭用户 Origin 或可见窗口；无窗口且已失去响应的自有隐藏实例尝试安全关闭，若有未保存数据会改为显示出来交由用户处理）。\n"
            "connect 可传 mode='attach'|'new' 与 visible=True|False（--visible/ORIGIN_MCP_VISIBLE=1 时默认 attach 可见）。外部双击打开 .opju 落到隐藏实例会自动显示。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    )
    async def origin_session(
        action: Annotated[
            Literal["status", "connect", "show", "hide", "detach", "restart_host"],
            Field(description="操作：status 状态；connect 连接；show/hide 显隐窗口；detach 断开 COM；restart_host 宿主卡死时重启宿主 Python 进程。"),
        ] = "status",
        mode: Annotated[
            Literal["attach", "new"] | None,
            Field(description="connect 连接模式：attach 附加已打开的 Origin；new 新建专用实例；None 用服务配置（默认隐藏模式强制 new）。"),
        ] = None,
        visible: Annotated[bool | None, Field(description="connect 后是否显示 Origin 主窗口（None 用服务配置，默认隐藏）。")] = None,
    ):
        try:
            b = get_bridge()
            if action == "restart_host":
                fn = getattr(b, "restart_host", None)
                if fn is None:
                    raise OriginMcpError("当前 bridge 不支持 restart_host", hint="请通过正常 MCP 服务进程调用 origin_session")
                return ok_result(await fn())
            if action == "connect":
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
            "查看图窗口（各图层 plot_index、data_range 源数据引用、颜色、轴范围与刻度）、工作表（列属性、同簿 sheet_names、前 sample_rows 行预览）或矩阵详情。"
            "工作表预览行最多含前 20 列且列信息受 max_items 限制（超限时给 has_more_cols），读指定列/后续行请用 origin_sheet_ops(action='read', cols=..., start_row=...)。\n"
            "默认 target='graph' 查看当前活动图；name 留空表示当前活动对象，图可传 preview=True 附 PNG。"
        ),
        annotations=READ_ONLY,
    )
    async def origin_inspect(
        target: Annotated[
            Literal["graph", "worksheet", "matrix"],
            Field(description="检查对象类型：graph、worksheet、matrix。"),
        ] = "graph",
        name: Annotated[
            str,
            Field(description="对象名：图名/工作表引用（如 '[Book1]1'）/矩阵引用；空串表示当前活动对象。"),
        ] = "",
        layer: Annotated[int | None, Field(description="仅检查指定 1 基图层（默认全部图层）。", ge=1)] = None,
        sample_rows: Annotated[int, Field(description="worksheet 预览返回的行数（默认 5）。", ge=0, le=200)] = 5,
        max_items: Annotated[int, Field(description="最多返回的列/曲线条目数（默认 100）。", ge=1, le=1000)] = 100,
        preview: Annotated[bool, Field(description="graph 模式是否同时导出并返回当前图 PNG 预览。")] = False,
        preview_width: PreviewWidthArg = 1000,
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
            "在本机搜索 Origin 模板（.otp/.otpu），返回名称、类别和角色提示（纯本地只读，不启动 Origin）。搜到模板名后传给 origin_plot(template=...) 使用。\n"
            "提示：57 种已验证内置绘图配方优先用 origin_plot(plot_type='list') 查询（覆盖常用科研图型）。"
        ),
        annotations=READ_ONLY,
    )
    async def origin_search_templates(
        query: Annotated[str, Field(description="搜索关键词（匹配模板名/描述/角色；空串返回全部）。")] = "",
        category: Annotated[str, Field(description="模板类别筛选（'all' 不过滤）。")] = "all",
        limit: Annotated[int, Field(description="每页返回数量（默认 30）。", ge=1, le=100)] = 30,
        offset: Annotated[int, Field(description="分页偏移（从 0 开始）。", ge=0)] = 0,
        include_internal: Annotated[bool, Field(description="是否包含 Origin 内部辅助模板（默认 False）。")] = False,
        refresh: Annotated[bool, Field(description="是否忽略缓存重新扫描模板目录。")] = False,
    ):
        try:
            def _do_search() -> dict[str, Any]:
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
                return res

            res = await asyncio.to_thread(_do_search)
            return ok_result(res)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc
