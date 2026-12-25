from __future__ import annotations

import logging
from mcp.server.mcpserver.exceptions import ToolError

logger = logging.getLogger(__name__)


class OriginMcpError(Exception):
    """Anticipated, actionable error surfaced to the LLM via MCP tool results."""

    def __init__(self, message: str, hint: str = "") -> None:
        self.message = message
        self.hint = hint
        super().__init__(self.__str__())

    def __str__(self) -> str:
        if self.hint:
            return f"{self.message}\n解决建议: {self.hint}"
        return self.message


def as_tool_error(exc: BaseException) -> ToolError:
    """Convert internal/COM errors into MCP ToolError with actionable text."""
    if isinstance(exc, ToolError):
        return exc
    if isinstance(exc, OriginMcpError):
        return ToolError(str(exc))
    logger.exception("Unexpected error in origin_mcp tool: %s", exc)
    text = str(exc).strip() or "no details"
    return ToolError(f"{type(exc).__name__}: {text}")
