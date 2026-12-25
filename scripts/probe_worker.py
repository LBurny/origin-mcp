"""Child worker for probe scripts: executes eval snippets with Origin COM out of process.

Speaks length-prefixed JSON frames (origin_mcp.protocol) on stdin/stdout fd 1.
Parent OriginBridge supplies DialogWatchdog protection for every eval call.
"""
from __future__ import annotations

import os
import sys
import threading
import traceback
from pathlib import Path

from origin_mcp.host_worker import _sanitize_json
from origin_mcp.protocol import read_frame, write_frame
from origin_mcp.session import OriginSession


def main() -> int:
    stdin_stream = sys.stdin.buffer
    out_fd = sys.__stdout__.fileno() if sys.__stdout__ is not None else 1
    sys.stdout = sys.stderr
    write_lock = threading.Lock()

    def send(msg: dict) -> None:
        with write_lock:
            write_frame(out_fd, msg)

    session = OriginSession(default_mode="attach", on_pid_change=lambda pid: send({"type": "event", "name": "origin_pid", "pid": pid}))
    NS: dict = {"session": session, "__name__": "probe_child"}
    # Preload pure helper definitions (imports originpro wrapper, never launches Origin)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from probe2_steps_a import steps_a  # noqa: PLC0415

        exec(steps_a()[0][1], NS)  # noqa: S102 - setup_env snippet
    except Exception:
        traceback.print_exc(file=sys.stderr)

    while True:
        try:
            req = read_frame(stdin_stream)
        except ValueError:
            break
        if req is None:
            break
        if req.get("type") == "shutdown" or req.get("cmd") == "__shutdown__":
            try:
                session.shutdown_cleanup()
            except Exception:
                pass
            try:
                send({"type": "resp", "id": req.get("id"), "ok": True, "result": {"bye": True}})
            except Exception:
                pass
            return 0

        cmd = str(req.get("cmd") or "")
        params = req.get("params") or {}
        rid = req.get("id")
        try:
            if cmd == "connect":
                res = session.connect(mode=params.get("mode"), visible=params.get("visible"))
            elif cmd == "eval":
                code = str(params.get("code") or "")
                NS.pop("RET", None)
                exec(code, NS)  # noqa: S102 - trusted local probe snippets
                res = {"ret": _sanitize_json(NS.pop("RET", None))}
            else:
                raise ValueError(f"Unknown probe cmd: {cmd}")
            send({"type": "resp", "id": rid, "ok": True, "result": _sanitize_json(res)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
            send({
                "type": "resp",
                "id": rid,
                "ok": False,
                "error": {
                    "name": type(exc).__name__,
                    "message": str(exc) or repr(exc),
                    "hint": traceback.format_exc(limit=5)[-1500:],
                },
            })
    try:
        session.shutdown_cleanup()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
