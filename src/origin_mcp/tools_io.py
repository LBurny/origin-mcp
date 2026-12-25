"""Export and universal LabTalk escape-hatch tools."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp_types import ToolAnnotations
from pydantic import Field

from .errors import OriginMcpError, as_tool_error
from .tools_common import BridgeGetter, bridge_result, clean_params, ok_result, register_tool


def register_io_tools(mcp: Any, get_bridge: BridgeGetter) -> None:
    @register_tool(
        mcp,
        name="origin_export",
        title="导出图为出版级文件（PNG/PDF/SVG/TIF 等）",
        description=(
            "把一个或多个 Origin 图窗口导出为 PNG、JPG、TIF、BMP、GIF、PDF、EPS、SVG、EMF、PSD 文件。\n"
            "- graph_name 传单个图名，或 graph_names 传图名列表 / 'all'（全部图窗口）；默认导出当前激活图（'active'）。\n"
            "- 输出位置：file 指定精确文件路径（单图），或 output_dir / path 指定输出目录（多图批量按图名命名）。默认导出到工程目录下 origin_exports/。\n"
            "- 光栅格式分辨率：传 width（像素宽度，如 2000）或 dpi（如 600，按图页宽度自动换算像素）。矢量格式 PDF/EPS/SVG/EMF 为矢量原生输出。\n"
            "- overwrite：'replace'（覆盖，默认）、'rename'（自动加 _1 后缀保留旧文件）、'skip'（已存在则跳过）。\n"
            "- PNG 格式导出成功后会直接把导出的 PNG 图片也附在结果中返回（最多 6 张），方便立即查看。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False),
    )
    async def origin_export(
        format: Annotated[
            Literal["png", "jpg", "jpeg", "tif", "tiff", "bmp", "gif", "pdf", "eps", "svg", "emf", "psd"],
            Field(description="导出格式（光栅：png/jpg/tif/bmp/gif；矢量：pdf/eps/svg/emf；psd）。"),
        ] = "png",
        graph_name: Annotated[str | None, Field(description="要导出的图窗口名（默认 'active' 当前激活图；'all' 表示全部图）。")] = None,
        graph_names: Annotated[list[str] | str | None, Field(description="批量导出的图名列表，或 'all'（全部图窗口）。")] = None,
        graph: Annotated[str | None, Field(description="graph_name 的别名。")] = None,
        graphs: Annotated[list[str] | None, Field(description="graph_names 的别名（列表形式）。")] = None,
        file: Annotated[str | None, Field(description="单图精确输出文件路径（扩展名可指定格式，优先于 format）。")] = None,
        path: Annotated[str | None, Field(description="输出目录或带扩展名的单文件路径。")] = None,
        output_dir: Annotated[str | None, Field(description="批量导出输出目录（默认工程目录下 origin_exports/）。")] = None,
        width: Annotated[int | None, Field(description="光栅导出的像素宽度（如 2000；优先于 dpi）。", ge=16, le=20000)] = None,
        dpi: Annotated[float | None, Field(description="光栅导出 DPI（按图页宽度自动换算像素宽度，如 600）。", gt=0)] = None,
        overwrite: Annotated[Literal["replace", "rename", "skip"], Field(description="目标文件已存在时：'replace' 覆盖（默认）、'rename' 自动加后缀、'skip' 跳过。")] = "replace",
        ratio: Annotated[float | None, Field(description="矢量格式（EMF/SVG）输出缩放比例（%）。")] = None,
    ):
        try:
            names = graph_names if graph_names is not None else (graphs if graphs is not None else (graph_name or graph))
            fmt_norm = str(format).casefold()
            fmt_norm = {"jpeg": "jpg", "tiff": "tif"}.get(fmt_norm, fmt_norm)
            params = clean_params({
                "format": fmt_norm,
                "graph_names": names if names is not None else "active",
                "file": file,
                "path": path,
                "output_dir": output_dir,
                "width": width,
                "dpi": dpi,
                "overwrite": overwrite,
                "ratio": ratio,
            })
            data = await get_bridge().call("io.export", params, timeout=180.0)
            imgs: list[str] = []
            if fmt_norm == "png" and isinstance(data, dict):
                for e in data.get("exported") or []:
                    p = e.get("path")
                    if e.get("ok") and p and str(p).lower().endswith(".png"):
                        imgs.append(str(p))
            return ok_result(data if isinstance(data, dict) else {"result": data}, image_path=imgs[:6] or None)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_labtalk",
        title="执行 LabTalk 脚本（万能兜底接口）",
        description=(
            "在已连接的 Origin 中执行原生 LabTalk 脚本或 X-Function 命令（多行用换行或分号分隔）。\n"
            "当内置工具尚未覆盖某个 Origin 专属功能（如特殊坐标变换、特殊对象属性、批处理等）时使用此兜底接口。\n"
            "return_vars 可传要取回的变量名列表：数值变量或表达式（如 'layer.x.from'）和字符串变量（带 $ 如 'page.name$' 或字符串寄存器 '%Z'），结果放在 return_vars 字段返回。\n"
            "安全说明：该操作会直接改动 Origin 当前工程状态；若弹出模态对话框，服务的看门狗会自动确认/关闭以解除阻塞，并在 origin_dialogs 字段告知。脚本最长 50000 字符。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    )
    async def origin_labtalk(
        script: Annotated[str, Field(description="要执行的 LabTalk 脚本或 X-Function 命令（多行用换行或分号分隔，最长 50000 字符）。")],
        return_vars: Annotated[
            list[str] | None,
            Field(description="要取回的变量名列表：数值变量/表达式（如 'layer.x.from'）或字符串变量（如 'page.name$'、'%Z'）。"),
        ] = None,
        timeout: Annotated[float, Field(description="执行超时秒数（5-600，默认 60）。")] = 60.0,
    ):
        try:
            if not script or not str(script).strip():
                raise OriginMcpError("origin_labtalk 需要非空 script 参数")
            if len(script) > 50000:
                raise OriginMcpError("LabTalk 脚本过长（超过 50000 字符）", hint="拆分为多个步骤执行")
            params = {"script": script, "return_vars": return_vars or []}
            t = max(5.0, min(float(timeout), 600.0))
            return await bridge_result(get_bridge(), "labtalk.exec", params, timeout=t)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc
