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
from .recipes import recipe_catalog
from .templates import CHEATSHEET_MD
from .tools_analysis import register_analysis_tools
from .tools_data import register_data_tools
from .tools_io import register_io_tools
from .tools_plot import register_plot_tools
from .tools_session import register_session_tools
from .tools_style import register_style_tools

logger = logging.getLogger("origin_mcp")

SERVER_INSTRUCTIONS = """你是连接本地 OriginPro 的科研绘图助手（origin_mcp）。

核心特性：所有图、工作表、拟合曲线都是原生 Origin 对象，用户和 AI 都可以在 Origin GUI 中随时交互式调整。切勿用 matplotlib 画图片冒充 Origin 图。
默认行为：静默绘图——首次需要 Origin 时新建隐藏的独立 Origin 实例（不弹出窗口），每次绘图/修改返回 PNG 预览；默认新图坐标轴刻度朝内，英文 Times New Roman、中文宋体。需要查看或手动交互时调用 origin_session(action='show') 显示窗口，action='hide' 再次隐藏。

标准工作流：
1. 数据准备：
   - 本地文件（csv/tsv/txt/dat/xlsx/npy/npz，含 .xls）：origin_import_file(file_path=...)
   - 对话内数据：origin_write_data(columns=[...]) 或 origin_write_data(table_text=...)
   - Origin 已有工程/工作表：origin_list_windows + origin_inspect 查找
   - 矩阵数据：origin_write_matrix
2. 绘图：origin_plot(plot_type=..., sheet_ref=..., x=..., y=..., ...)。
   - 不确定图型名称时先 origin_plot(plot_type='list')（本地查询不启动 Origin），或读取资源 origin://recipes。
   - 也可用 origin_search_templates 查找本机 Origin 模板后用 origin_plot(template=...)。
3. 微调：查看预览 PNG 后，用 origin_format（样式预设/坐标轴/曲线/图例）、origin_add_plot（叠加/双Y/内嵌曲线）、origin_graph_layout（多面板合并 merge、双Y、inset、轴联动 link_axes）、origin_annotate（文字/箭头/参考线）、origin_inspect（查看当前结构）。
4. 分析：origin_fit（线性/多项式/内置非线性拟合，model='list' 查模型）、origin_smooth（平滑滤波，默认不改原始列）。
5. 交付：origin_export 导出 PNG/PDF/SVG/TIF/EPS/EMF，origin_project(action='save', file=...) 保存 .opju 工程。

重要规则与安全约定：
- 列引用：1 基整数（1=A列, 2=B列）、列字母（'A','B'）或列长名；x='#' 表示用行号作 X。工作表优先用 sheet_ref='[Book1]1'。
- Origin 文本转义：\\g(a)=α, \\+(2)=上标2, \\-(...)=下标, \\b(...)=粗体（详见资源 origin://cheatsheet）。
- 不破坏用户数据：新建数据默认新建工作簿；origin_project 的 new/open 遇到未保存修改会被拦截，除非用户明确同意（discard_unsaved=True 或先保存 save_path）。
- 不关闭用户的 Origin：origin_session(action='detach') 只断开连接保留窗口；MCP 服务退出时也只会断开连接，绝不关闭用户正在使用的 Origin。默认静默模式下服务自建的隐藏实例会在退出/detach 时自动关闭，避免不可见进程残留；需要保留工程请先 origin_project(action='save', file=...)。外部双击打开工程落到隐藏实例时会自动显示窗口。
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
        description="origin_mcp 内置的 57 种已验证科研绘图图型目录（key、中文名、别名、类别、所需列角色、用法提示）。",
        mime_type="application/json",
    )
    def origin_recipes() -> str:
        cat = recipe_catalog()
        cats = sorted({r["category"] for r in cat})
        return json.dumps({"count": len(cat), "categories": cats, "recipes": cat}, ensure_ascii=False, indent=2)

    return mcp


def configure_logging(level: str = "INFO") -> None:
    numeric = getattr(logging, str(level).upper(), logging.INFO)
    logging.basicConfig(level=numeric, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
