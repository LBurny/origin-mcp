"""Shared helpers for MCP tool wrappers (parent process, protocol-facing only)."""
from __future__ import annotations

import asyncio
import json
from typing import Annotated, Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.utilities.func_metadata import UntitledJsonSchema
from mcp_types import CallToolResult, ToolAnnotations
from pydantic import ConfigDict, Field

from .errors import OriginMcpError, as_tool_error
from .formatting import ok_result

BridgeGetter = Callable[[], Any]

# Shared Annotated parameter types so the generated JSON inputSchema carries per-parameter
# descriptions/constraints (mcp-builder checklist) without repeating verbose Field metadata.
SheetRefArg = Annotated[
    str | None,
    Field(description="工作表完整引用，如 '[Book1]1'（优先于 book/sheet）。"),
]
SheetArg = Annotated[
    str | int | None,
    Field(description="工作表名或 1 基序号（配合 book 使用）。"),
]
BookArg = Annotated[str | None, Field(description="工作簿名，如 'Book1'。")]
ColumnRefArg = Annotated[
    str | int | list[Any] | None,
    Field(description="列引用：列字母 'A'、1 基列号或列长名。"),
]
PreviewArg = Annotated[bool, Field(description="是否返回 PNG 预览（默认 True）。")]
PreviewWidthArg = Annotated[
    int,
    Field(description="预览 PNG 宽度（像素）。", ge=200, le=4000),
]

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
SESSION_LOCAL = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
WRITE_DATA = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
WRITE_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)
PLOT_CREATE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)

CURVE_TYPE_ALIASES: dict[str, Any] = {
    "l": "l", "line": "l",
    "s": "s", "scatter": "s",
    "y": "y", "line_symbol": "y", "linesymbol": "y", "line_symbols": "y", "symbol_line": "y",
    "c": "c", "column": "c", "bar": "c",
    "?": "?", "auto": "?",
}


def normalize_curve_type(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    s = str(raw).strip()
    if s.isdigit():
        return int(s)
    key = s.casefold().replace("-", "_").replace(" ", "_")
    return CURVE_TYPE_ALIASES.get(key, raw)


def clean_params(d: dict[str, Any]) -> dict[str, Any]:
    """Drop keys whose value is None so downstream defaults apply cleanly."""
    return {k: v for k, v in d.items() if v is not None}


def strip_null_defaults(schema: Any) -> Any:
    """Return a copy of a JSON schema without redundant ``"default": None`` entries.

    JSON Schema ``default`` is informational only (required parameters are listed in
    ``required``); dropping ``"default": null`` trims thousands of characters of repeated
    tokens from ``tools/list`` without changing any parameter type shape or validation.
    """
    if isinstance(schema, list):
        return [strip_null_defaults(v) for v in schema]
    if isinstance(schema, dict):
        return {k: strip_null_defaults(v) for k, v in schema.items() if not (k == "default" and v is None)}
    return schema


def finalize_tool_schemas(mcp: MCPServer) -> None:
    """Publish strict ``additionalProperties: false`` schemas and enforce them on validation.

    Rejects misspelled parameter names with a validation ``ToolError`` instead of letting
    Pydantic silently drop them and falling back to defaults like ``graph_name='active'``.
    All declared parameters and their descriptions are unchanged.
    """
    for t in mcp._tool_manager.list_tools():
        orig_am = t.fn_metadata.arg_model
        strict_am = type(f"{orig_am.__name__}Strict", (orig_am,), {"model_config": ConfigDict(extra="forbid")})
        t.fn_metadata.arg_model = strict_am
        params = strict_am.model_json_schema(by_alias=True, schema_generator=UntitledJsonSchema)
        params.pop("title", None)
        t.parameters = strip_null_defaults(params)


def require_choice(val: Any, allowed: tuple[str, ...], field: str) -> str:
    s = str(val or "").strip().casefold()
    if s not in allowed:
        raise OriginMcpError(f"{field} 取值无效: '{val}'", hint=f"可选值: {', '.join(allowed)}")
    return s


def extract_preview_images(data: Any, extra_paths: list[str] | None = None) -> list[str]:
    images: list[str] = []
    if isinstance(data, dict):
        png = data.get("preview_png")
        if isinstance(png, str) and png:
            images.append(png)
        many = data.get("preview_images")
        if isinstance(many, list):
            images.extend(p for p in many if isinstance(p, str) and p)
        results = data.get("results")
        if isinstance(results, list):
            for r in results:
                if isinstance(r, dict):
                    rp = r.get("preview_png")
                    if isinstance(rp, str) and rp:
                        images.append(rp)
    if extra_paths:
        images.extend(p for p in extra_paths if isinstance(p, str) and p)
    deduped: list[str] = []
    for p in images:
        if p not in deduped:
            deduped.append(p)
    return deduped[:6]


async def bridge_result(
    bridge: Any,
    cmd: str,
    params: dict[str, Any],
    *,
    timeout: float = 180.0,
    extra_images: list[str] | None = None,
) -> CallToolResult:
    data = await bridge.call(cmd, params, timeout=timeout)
    if isinstance(data, dict) and extra_images:
        merged_imgs = list(data.get("preview_images") or [])
        for p in extra_images:
            if p not in merged_imgs:
                merged_imgs.append(p)
        data["preview_images"] = merged_imgs[:6]
    images = extract_preview_images(data, extra_images)
    payload = data if isinstance(data, dict) else {"result": data}
    return await asyncio.to_thread(ok_result, payload, image_path=images or None)


def register_tool(
    mcp: MCPServer,
    *,
    name: str,
    title: str,
    description: str,
    annotations: ToolAnnotations,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    return mcp.tool(
        name=name,
        title=title,
        description=description,
        annotations=annotations,
        structured_output=False,
    )


__all__ = [
    "BridgeGetter",
    "READ_ONLY",
    "SESSION_LOCAL",
    "WRITE_DATA",
    "WRITE_DESTRUCTIVE",
    "PLOT_CREATE",
    "OriginMcpError",
    "as_tool_error",
    "ok_result",
    "clean_params",
    "require_choice",
    "normalize_curve_type",
    "bridge_result",
    "register_tool",
    "extract_preview_images",
    "strip_null_defaults",
    "finalize_tool_schemas",
]
