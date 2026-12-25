"""Command handlers executed inside the Origin host child process.

Imports of domain operation modules and originpro are lazy so child startup is
fast and read-only/local commands do not launch Origin.
"""

from __future__ import annotations

import math
import os
import threading
from collections.abc import Callable
from typing import Any

from .errors import OriginMcpError
from .hidden_guard import HiddenOriginGuard
from .session import OriginSession, env_flag


def _origin_state_event(session: OriginSession) -> dict[str, Any]:
    return {
        "type": "event",
        "name": "origin_state",
        "pid": session.origin_pid,
        "owned": bool(session.owned),
        "visible": bool(session._last_visible),
        "dde_shield_pid": session._dde_shield_pid,
    }


def run_labtalk(session: OriginSession, params: dict[str, Any]) -> dict[str, Any]:
    """Execute a LabTalk script and surface failed executions as tool errors."""
    script = params.get("script") or ""
    if not isinstance(script, str) or not script.strip():
        raise OriginMcpError("LabTalk script 不能为空")
    if len(script) > 50000:
        raise OriginMcpError("LabTalk 脚本过长（超过 50000 字符）", hint="拆分脚本分步执行")
    session.ensure_connected()
    op = session._op()
    po = session._po()
    ret = op.lt_exec(script)
    ok = bool(ret) if ret is not None else True
    return_vars: dict[str, Any] = {}
    for v in params.get("return_vars") or []:
        name = str(v).strip()
        try:
            if name.endswith("$") or name.startswith("%"):
                val = op.get_lt_str(name)
                try:
                    f = float(val)
                    if math.isfinite(f) and name.startswith("%"):
                        return_vars[name] = f
                        continue
                except (TypeError, ValueError):
                    pass
                return_vars[name] = val
            else:
                val = po.LT_evaluate(name)
                if isinstance(val, (int, float)):
                    return_vars[name] = None if (math.isnan(val) or abs(val) > 1e290) else float(val)
                else:
                    return_vars[name] = str(val)
        except Exception as exc:  # noqa: BLE001
            return_vars[name] = {"error": str(exc)[:120]}
    if not ok:
        raise OriginMcpError(
            "LabTalk 脚本执行失败（Origin 返回失败状态，部分语句可能已执行）",
            hint=(
                f"检查脚本语法或 X-Function 参数名（可查阅 Origin 的 .OXF 规范）；脚本开头: {script.strip()[:120]!r}。"
                "若脚本修改过工程且中途失败，请先用 origin_inspect / origin_list_windows 核对已产生的改动；"
                "也可用 origin_session(action='show') 显示 Origin 窗口查看是否留下报错弹窗。"
            ),
        )
    warnings: list[str] = []
    for k, v in return_vars.items():
        if isinstance(v, dict) and "error" in v:
            warnings.append(f"return_vars 取回 {k} 失败: {v['error']}")
    out: dict[str, Any] = {"executed": True, "return_vars": return_vars}
    if warnings:
        out["warnings"] = warnings
    return out


def build_dispatcher(busy_event: threading.Event | None = None) -> tuple[
    Callable[[str, dict[str, Any]], Any],
    Callable[[], None],
    Callable[[Callable[[dict[str, Any]], None]], None],
]:
    handlers: dict[str, Callable[[dict[str, Any]], Any]] = {}
    event_sender: list[Callable[[dict[str, Any]], None]] = [lambda _msg: None]
    command_busy = busy_event if busy_event is not None else threading.Event()

    def emit_state() -> None:
        try:
            event_sender[0](_origin_state_event(session))
        except Exception:
            pass

    def on_pid_change(pid: int | None) -> None:
        try:
            event_sender[0]({"type": "event", "name": "origin_pid", "pid": pid})
        except Exception:
            pass
        emit_state()

    default_visible = env_flag("ORIGIN_MCP_VISIBLE", False)
    if not default_visible:
        # Hidden/silent mode always uses a dedicated hidden Origin rather than hiding the user's instance
        default_mode = "new"
    else:
        default_mode = os.environ.get("ORIGIN_MCP_MODE", "").strip().casefold()
        if default_mode not in ("attach", "new"):
            default_mode = "attach"
    session = OriginSession(
        default_mode=default_mode,
        on_pid_change=on_pid_change,
        default_visible=default_visible,
    )
    # When silent mode owns a hidden Origin, Origin's DDE file association hands external
    # double-click opens to that hidden window. Watch its title/dialogs and ask the parent
    # to show it so the opened project is visible to the user.
    open_guard = HiddenOriginGuard(
        pid_getter=lambda: session.origin_pid,
        active_getter=lambda: bool(session.owned and not session._last_visible and session.origin_pid is not None),
        busy_event=command_busy,
        on_external_open=lambda info: event_sender[0]({
            "type": "event",
            "name": "hidden_external_open",
            **info,
        }),
    )
    guard_state = {"started": False}

    # Lazy command table: command name -> (module_name, function_name)
    # Each module function signature: fn(session, params: dict) -> dict | Any
    LAZY_COMMANDS: dict[str, tuple[str, str]] = {
        # Session / project
        "project.op": ("origin_mcp.session_ops", "project_op"),
        "windows.list": ("origin_mcp.session_ops", "list_windows"),
        "inspect.target": ("origin_mcp.session_ops", "inspect_target"),
        # Data
        "data.import_file": ("origin_mcp.data_ops", "import_file"),
        "data.write_columns": ("origin_mcp.data_ops", "write_columns"),
        "data.write_matrix": ("origin_mcp.data_ops", "write_matrix"),
        "data.sheet_ops": ("origin_mcp.data_ops", "sheet_ops"),
        # Plotting / layout / annotation
        "plot.create": ("origin_mcp.plotting", "create_plot"),
        "plot.add": ("origin_mcp.plotting", "add_plot_to_graph"),
        "plot.layout": ("origin_mcp.plotting", "graph_layout"),
        "plot.annotate": ("origin_mcp.plotting", "annotate_graph"),
        # Styling
        "style.apply": ("origin_mcp.styling", "apply_format"),
        # Analysis
        "analysis.fit": ("origin_mcp.analysis_ops", "run_fit"),
        "analysis.smooth": ("origin_mcp.analysis_ops", "run_smooth"),
        # Export
        "io.export": ("origin_mcp.io_ops", "export_graphs"),
    }
    # Resolved handlers cached once imported
    lazy_cache: dict[str, Callable[[dict[str, Any]], Any]] = {}

    def labtalk_exec(params: dict[str, Any]) -> dict[str, Any]:
        return run_labtalk(session, params)

    def session_action(params: dict[str, Any]) -> dict[str, Any]:
        action = str(params.get("action") or "status").casefold()
        if action == "status":
            out = session.status()
        elif action == "connect":
            out = session.connect(mode=params.get("mode"), visible=params.get("visible"))
        elif action == "show":
            out = session.set_visible(True)
        elif action == "hide":
            out = session.set_visible(False)
        elif action == "detach":
            out = session.detach()
        elif action == "close_owned":
            out = session.close_owned(confirm=bool(params.get("confirm", False)))
        else:
            raise OriginMcpError(f"未知的 session action: '{action}'", hint="可选: status, connect, show, hide, detach, close_owned")
        emit_state()
        return out

    handlers["session.action"] = session_action

    def session_begin(_params: dict[str, Any]) -> dict[str, Any]:
        session.ensure_connected()
        r = session._app.BeginSession()
        return {"begun": True, "ret": str(r)}

    def session_end(_params: dict[str, Any]) -> dict[str, Any]:
        if session._app is None:
            return {"ended": False}
        r = session._app.EndSession()
        return {"ended": True, "ret": str(r)}

    handlers["session.begin"] = session_begin
    handlers["session.end"] = session_end
    # Convenience aliases used in tests/tools
    handlers["session.connect"] = lambda p: session.connect(mode=p.get("mode"), visible=p.get("visible"))
    handlers["session.close_owned"] = lambda p: session.close_owned(confirm=bool(p.get("confirm", False)))
    handlers["labtalk.exec"] = labtalk_exec

    handlers["ping"] = lambda _p: {"pong": True}

    def dispatch(cmd: str, params: dict[str, Any]) -> Any:
        if cmd in handlers:
            return handlers[cmd](params)
        if cmd in lazy_cache:
            return lazy_cache[cmd](params)
        if cmd in LAZY_COMMANDS:
            import importlib

            mod_name, fn_name = LAZY_COMMANDS[cmd]
            try:
                mod = importlib.import_module(mod_name)
            except ModuleNotFoundError as exc:
                raise OriginMcpError(f"内部功能模块尚未就绪 ({mod_name})", hint="确认已安装最新代码并重启 MCP 服务") from exc
            fn = getattr(mod, fn_name)
            wrapped = lambda p, _fn=fn: _fn(session, p)  # noqa: E731
            lazy_cache[cmd] = wrapped
            return wrapped(params)
        raise OriginMcpError(f"宿主进程收到未知命令 '{cmd}'", hint="调用方与宿主进程版本不一致时重启 MCP 服务")

    def cleanup() -> None:
        open_guard.stop()
        if open_guard.is_alive():
            open_guard.join(timeout=1.5)
        session.shutdown_cleanup()

    def set_event_sender(sender: Callable[[dict[str, Any]], None]) -> None:
        event_sender[0] = sender
        if os.name == "nt" and not guard_state["started"]:
            guard_state["started"] = True
            open_guard.start()

    return dispatch, cleanup, set_event_sender
