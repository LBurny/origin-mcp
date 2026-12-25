"""OriginPro local MCP server definition (mcp >= 2.4 MCPServer API)."""
from __future__ import annotations

import json
import logging
import sys
from contextlib import asynccontextmanager
from typing import Any

from mcp.server import MCPServer

from . import __version__
from .errors import OriginMcpError
from .prompts import register_prompts
from .recipes import recipe_catalog
from .templates import CHEATSHEET_MD
from .tools_analysis import register_analysis_tools
from .tools_common import finalize_tool_schemas
from .tools_data import register_data_tools
from .tools_io import register_io_tools
from .tools_plot import register_plot_tools
from .tools_session import register_session_tools
from .tools_style import register_style_tools

logger = logging.getLogger("origin_mcp")

SERVER_INSTRUCTIONS = """你是连接本地 OriginPro 的科研绘图助手（origin_mcp）。

核心原则：所有图、工作表、拟合曲线都是原生 Origin 对象（可交互编辑），切勿用 matplotlib 画图片冒充 Origin 图。
默认行为：静默绘图——首次需要 Origin 时新建隐藏独立实例（不弹窗），绘图/修改返回紧凑 JSON 和 PNG 预览；新图刻度朝内，英文 Times New Roman、中文宋体。查看窗口用 origin_session(action='show')，再次隐藏用 action='hide'。

标准工作流：
1. 数据：本地文件用 origin_import_file(file_path=...)；对话数据用 origin_write_data(columns=[...] 或 table_text=...)；矩阵用 origin_write_matrix；已有工程用 origin_list_windows（含工作簿 sheet_names）+ origin_inspect 查找。读表内指定行/列数据用 origin_sheet_ops(action='read', cols=..., start_row=..., max_rows=...)，注意结果中的 has_more / next_start_row / cols_truncated。
2. 绘图：origin_plot(plot_type=..., sheet_ref=..., x=..., y=..., ...)。不确定图型时先 origin_plot(plot_type='list', query='关键词') 查配方（默认精简字段，verbose=True 查完整字段；纯本地不启动 Origin），或读 origin://recipes。Origin 自定义模板用 origin_search_templates 查名后 origin_plot(template=...)。
3. 微调与排版：看预览 PNG 后用 origin_format（预设/坐标轴/曲线/图例）、origin_add_plot（叠加/双Y/内嵌）、origin_graph_layout（merge/双Y/inset/轴联动）、origin_annotate（文字/箭头/参考线）；不确定结构用 origin_inspect。
4. 分析：origin_fit（线性/多项式/非线性拟合；model='list' 检索内置函数）、origin_smooth（默认不改原列，in_place=True 才覆盖）。
5. 交付：origin_export 导出 PNG/PDF/SVG/TIF/EPS/EMF（overwrite 默认 replace，批量不需要看图可传 preview=False），origin_project(action='save', file=...) 保存 .opju。

重要规则与安全约定：
- 参数名必须严格按 inputSchema 拼写，未声明的顶层参数会被拒绝（origin_plot 特殊图型的额外透传参数放 extra_options 字典）。
- 列引用：1 基整数（1=A, 2=B）、列字母（'A','B'）或列长名；x='#' 表示行号作 X。工作表优先用 sheet_ref='[Book1]1'。
- Origin 富文本转义：\\g(a)=α, \\+(2)=上标2, \\-(...)=下标（详见 origin://cheatsheet）。
- 不破坏用户数据：新建数据默认新建工作簿；origin_project 的 new/open 遇到未保存修改会被拦截，除非传 save_path 先保存或明确 discard_unsaved=True。
- 不关闭用户 Origin：origin_session(action='detach') 只断开连接；默认静默模式下本服务自建的隐藏实例在退出/detach 时自动关闭（保留工程请先 save）。若之前超时的 Origin 命令一直未完成，先 action='show' 处理弹窗，卡死时用 origin_session(action='restart_host') 重启宿主 Python 进程（不会关闭用户的 Origin）。外部双击打开 .opju 落到隐藏实例时会自动显示窗口。
- 内置 4 个工作流 Prompts（MCP clients 可作为斜杠命令调用）：origin-quick-plot、origin-fit-curves、origin-multi-panel-figure、origin-open-existing-project。更多细节读 origin://cheatsheet。
"""


def create_server(bridge: Any | None = None) -> MCPServer:
    """Create the origin_mcp MCPServer.

    If `bridge` is passed, tools use it directly (useful for tests or custom embedding).
    Otherwise a child-process `OriginBridge` is created lazily in the server lifespan and
    closed when the server shuts down (attached/visible Origins are detached and left running;
    an owned hidden Origin created in silent mode is closed cleanly).
    """
    holder: dict[str, Any] = {"bridge": bridge, "external": bridge is not None}

    @asynccontextmanager
    async def lifespan(_server: MCPServer):
        created_here = False
        if holder["bridge"] is None:
            from .bridge import OriginBridge

            holder["bridge"] = OriginBridge()
            created_here = True
            logger.info("OriginBridge created (child COM host starts lazily on first Origin command)")
        try:
            yield {"bridge": holder["bridge"]}
        finally:
            if created_here and holder["bridge"] is not None:
                b = holder["bridge"]
                holder["bridge"] = None
                try:
                    await b.aclose()
                    logger.info("OriginBridge closed cleanly (host child exited; attached/visible Origin left running)")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Error while closing OriginBridge: %s", exc)

    mcp = MCPServer(
        name="origin_mcp",
        title="OriginPro 交互式科研绘图 MCP",
        description="Native interactive scientific plotting, fitting, smoothing, layout and export in OriginPro via official originpro package.",
        version=__version__,
        instructions=SERVER_INSTRUCTIONS,
        lifespan=lifespan,
        log_level="INFO",
    )

    def get_bridge() -> Any:
        b = holder["bridge"]
        if b is None:
            raise OriginMcpError(
                "OriginBridge 尚未初始化（MCP lifespan 未启动）。",
                hint="通过 MCP 客户端正常调用（lifespan 会自动创建 bridge）；进程内单元测试请用 create_server(bridge=FakeBridge())。",
            )
        return b

    register_session_tools(mcp, get_bridge)
    register_data_tools(mcp, get_bridge)
    register_plot_tools(mcp, get_bridge)
    register_style_tools(mcp, get_bridge)
    register_analysis_tools(mcp, get_bridge)
    register_io_tools(mcp, get_bridge)
    finalize_tool_schemas(mcp)
    register_prompts(mcp)

    @mcp.resource(
        "origin://cheatsheet",
        name="origin-cheatsheet",
        title="Origin 绘图与参数速查手册",
        description="origin_mcp 标准工作流、列引用规则、角色参数速查、Origin 富文本转义（希腊字母/上下标）与调用示例。",
        mime_type="text/markdown",
    )
    def origin_cheatsheet() -> str:
        return CHEATSHEET_MD

    @mcp.resource(
        "origin://recipes",
        name="origin-recipes",
        title="57 种内置科研绘图配方目录",
        description="origin_mcp 内置的 57 种已验证科研绘图图型完整目录（key、中文名、别名、类别、所需列角色、用法提示）。只需少量字段时建议改用 origin_plot(plot_type='list', query=...) 本地过滤查询。",
        mime_type="application/json",
    )
    def origin_recipes() -> str:
        cat = recipe_catalog()
        cats = sorted({r["category"] for r in cat})
        return json.dumps({"count": len(cat), "categories": cats, "recipes": cat}, ensure_ascii=False, separators=(",", ":"))

    return mcp


def configure_logging(level: str = "INFO") -> None:
    numeric = getattr(logging, str(level).upper(), logging.INFO)
    logging.basicConfig(level=numeric, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
