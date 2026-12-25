"""Command-line entry point for origin-mcp."""
from __future__ import annotations

import argparse
import os
import sys

from . import __version__
from .server import configure_logging, create_server
from .session import env_flag


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="origin-mcp",
        description="Local MCP server for interactive scientific plotting in OriginPro (native editable graphs).",
    )
    p.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="MCP transport (default: stdio; streamable-http serves http://host:port/mcp)",
    )
    p.add_argument("--host", default="127.0.0.1", help="HTTP bind host for streamable-http (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8765, help="HTTP bind port for streamable-http (default: 8765)")
    p.add_argument("--path", default="/mcp", help="HTTP endpoint path for streamable-http (default: /mcp)")
    p.add_argument(
        "--mode",
        choices=("attach", "new"),
        default=None,
        help=(
            "Default Origin connection mode when Origin is first needed: attach (reuse open Origin if present) "
            "or new (dedicated instance). Default: new and hidden unless --visible / ORIGIN_MCP_VISIBLE=1"
        ),
    )
    vis_group = p.add_mutually_exclusive_group()
    vis_group.add_argument(
        "--hidden",
        action="store_true",
        help=(
            "Start Origin hidden for silent background plotting (default; sets initial visible=False and "
            "forces mode='new' for a dedicated hidden instance, overriding --mode/ORIGIN_MCP_MODE). "
            "Equivalent: ORIGIN_MCP_VISIBLE=0"
        ),
    )
    vis_group.add_argument(
        "--visible",
        action="store_true",
        help=(
            "Show the Origin window for interactive work (opt in to visible mode; honors --mode/ORIGIN_MCP_MODE, "
            "default attach). Equivalent: ORIGIN_MCP_VISIBLE=1"
        ),
    )
    p.add_argument(
        "--allow-remote",
        action="store_true",
        help="Allow binding streamable-http to non-loopback addresses (WARNING: exposes LabTalk/script execution; use only on trusted networks)",
    )
    p.add_argument("--log-level", default="INFO", help="Logging level written to stderr (default: INFO)")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def resolve_connection_defaults(args: argparse.Namespace) -> tuple[str, bool]:
    """Resolve (mode, visible) from CLI args and ORIGIN_MCP_MODE / ORIGIN_MCP_VISIBLE.

    Plotting is hidden by default: unless --visible or ORIGIN_MCP_VISIBLE=1 is set,
    Origin starts in silent mode (visible=False, mode='new' dedicated hidden instance),
    even if attach mode is configured. Silently attaching to and hiding the user's
    existing Origin would be surprising and unsafe. --hidden always forces hidden mode.
    Use origin_session(action='connect', mode='attach', visible=False) at runtime if
    attaching to an existing Origin in hidden state is truly intended.
    """
    if bool(getattr(args, "hidden", False)):
        return "new", False
    if bool(getattr(args, "visible", False)):
        visible = True
    else:
        visible = env_flag("ORIGIN_MCP_VISIBLE", False)
    if not visible:
        return "new", False
    env_mode = os.environ.get("ORIGIN_MCP_MODE", "").strip().casefold()
    mode = getattr(args, "mode", None) or env_mode
    if mode not in ("attach", "new"):
        mode = "attach"
    return mode, True


def main(argv: list[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    configure_logging(args.log_level)

    if args.transport == "streamable-http":
        host = str(args.host).strip()
        is_loopback = host in ("127.0.0.1", "localhost", "::1") or host.startswith("127.")
        if not is_loopback and not args.allow_remote:
            print(
                f"拒绝绑定非回环地址 '{host}'：origin_labtalk 等工具可执行脚本，暴露到局域网有安全风险。\n"
                "如确认在可信网络中运行，请显式加 --allow-remote。",
                file=sys.stderr,
            )
            raise SystemExit(2)
        if not (1 <= int(args.port) <= 65535):
            print(f"无效端口: {args.port}", file=sys.stderr)
            raise SystemExit(2)
        if not str(args.path).startswith("/"):
            print("--path 必须以 '/' 开头（例如 /mcp）", file=sys.stderr)
            raise SystemExit(2)

    mode, visible = resolve_connection_defaults(args)
    os.environ["ORIGIN_MCP_MODE"] = mode
    os.environ["ORIGIN_MCP_VISIBLE"] = "1" if visible else "0"

    # Build server BEFORE run; never write to stdout on stdio transport.
    mcp = create_server()
    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(
            transport="streamable-http",
            host=args.host,
            port=int(args.port),
            streamable_http_path=str(args.path),
        )


if __name__ == "__main__":
    main()
