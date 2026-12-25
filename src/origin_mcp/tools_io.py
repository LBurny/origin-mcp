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
            "导出图窗口为 PNG/JPG/TIF/BMP/GIF/PDF/EPS/SVG/EMF/PSD。graph_name 传图名，graph_names 传列表或 'all'，默认当前激活图。\n"
            "位置：file 指定单文件路径，output_dir/path 指定目录；都不传时按 ORIGIN_MCP_EXPORT_DIR → 工程目录/origin_exports → 未保存工程 ~/Documents/origin_exports 选择。\n"
            "光栅尺寸用 width（像素）或 dpi（二选一，width 优先）；矢量格式原生输出。overwrite 默认 'replace' 会覆盖同名文件（可选 'rename'/'skip'）。\n"
            "默认在 PNG 导出成功后附带预览图（超大图自动附缩略预览，非 PNG 格式不附图；批量导出传 preview=False 关闭）。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    )
    async def origin_export(
        format: Annotated[
            Literal["png", "jpg", "jpeg", "tif", "tiff", "bmp", "gif", "pdf", "eps", "svg", "emf", "psd"],
            Field(description="导出格式（扩展名见 inputSchema；file 带扩展名时以扩展名为准）。"),
        ] = "png",
        graph_name: Annotated[str | None, Field(description="要导出的图窗口名（默认 'active' 当前激活图；'all' 表示全部图）。")] = None,
        graph_names: Annotated[list[str] | str | None, Field(description="批量导出的图名列表，或 'all'（全部图窗口）。")] = None,
        graph: Annotated[str | None, Field(description="graph_name 的别名。")] = None,
        graphs: Annotated[list[str] | None, Field(description="graph_names 的别名（列表形式）。")] = None,
        file: Annotated[str | None, Field(description="单图精确输出文件路径（扩展名可指定格式，优先于 format）。")] = None,
        path: Annotated[str | None, Field(description="输出目录或带扩展名的单文件路径。")] = None,
        output_dir: Annotated[str | None, Field(description="批量导出输出目录（默认规则见工具说明）。")] = None,
        width: Annotated[int | None, Field(description="光栅导出的像素宽度（如 2000；优先于 dpi）。", ge=16, le=20000)] = None,
        dpi: Annotated[float | None, Field(description="光栅导出 DPI（按图页宽度自动换算像素宽度，如 600）。", gt=0)] = None,
        overwrite: Annotated[Literal["replace", "rename", "skip"], Field(description="目标已存在时：'replace' 覆盖（默认）/'rename' 加后缀/'skip' 跳过。")] = "replace",
        ratio: Annotated[float | None, Field(description="矢量格式（EMF/SVG）输出缩放比例（%）。")] = None,
        preview: Annotated[bool, Field(description="PNG 导出后是否附带预览图（默认 True；纯批量导出可传 False）。")] = True,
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
                "preview": preview,
            })
            data = await get_bridge().call("io.export", params, timeout=180.0)
            imgs: list[str] = []
            resolved_fmt = str(data.get("format") if isinstance(data, dict) else "") or fmt_norm
            if preview and resolved_fmt == "png" and isinstance(data, dict):
                for e in data.get("exported") or []:
                    if not isinstance(e, dict) or not e.get("ok") or e.get("skipped"):
                        continue
                    p = e.get("preview_png")
                    if not p:
                        cand = e.get("path")
                        if cand and str(cand).lower().endswith(".png"):
                            p = cand
                    if p and p not in imgs:
                        imgs.append(str(p))
            return ok_result(data if isinstance(data, dict) else {"result": data}, image_path=imgs[:6] or None)
        except Exception as exc:  # noqa: BLE001
            raise as_tool_error(exc) from exc

    @register_tool(
        mcp,
        name="origin_labtalk",
        title="执行 LabTalk 脚本（万能兜底接口）",
        description=(
            "在已连接的 Origin 中执行原生 LabTalk 脚本或 X-Function 命令（内置工具未覆盖的专属功能兜底；多行用换行或分号分隔，最长 50000 字符）。\n"
            "return_vars 传要取回的变量名：数值变量/表达式（如 'layer.x.from'）或字符串变量（'page.name$'、'%Z'），结果在 return_vars 返回。\n"
            "安全说明：直接改动当前工程；LabTalk 返回失败时本工具以 isError=True 报错。弹窗看门狗只安全取消纯提示框、把观察到的弹窗记入 origin_dialogs，绝不代替用户点击保存/是/否。"
        ),
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    )
    async def origin_labtalk(
        script: Annotated[str, Field(description="LabTalk 脚本或 X-Function 命令（多行用换行或分号分隔）。")],
        return_vars: Annotated[
            list[str] | None,
            Field(description="要取回的变量名列表：数值变量/表达式或字符串变量（带 $ 或 % 开头）。"),
        ] = None,
        timeout: Annotated[float, Field(description="执行超时秒数（默认 60）。", ge=5, le=600)] = 60.0,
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
