"""Test fixture worker speaking origin_mcp JSON frame protocol."""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2] / "src"))

from origin_mcp.protocol import read_frame, write_frame  # noqa: E402


def main() -> None:
    stdin = sys.stdin.buffer
    fd_out = sys.stdout.fileno()
    sys.stdout = sys.stderr  # redirect any print away from protocol pipe
    counter = 0
    shows = 0
    while True:
        msg = read_frame(stdin)
        if msg is None:
            break
        if msg.get("type") == "shutdown" or msg.get("cmd") == "__shutdown__":
            write_frame(fd_out, {"type": "resp", "id": msg.get("id"), "ok": True, "result": {"bye": True}})
            break
        mid = msg["id"]
        cmd = msg["cmd"]
        params = msg.get("params") or {}
        try:
            if cmd == "pid":
                write_frame(fd_out, {"type": "event", "name": "origin_pid", "pid": params.get("pid", 4321)})
                res = {"pid_reported": True}
            elif cmd == "report_state":
                ev = {"type": "event", "name": "origin_state"}
                ev.update(params)
                write_frame(fd_out, ev)
                res = {"reported": True}
            elif cmd == "hang":
                time.sleep(float(params.get("sec", 30.0)))
                res = {"hung": True, "worker_pid": os.getpid()}
            elif cmd == "slow":
                counter += 1
                my_order = counter
                time.sleep(params.get("sec", 0.2))
                res = {"order": my_order, "worker_pid": os.getpid(), "val": params.get("val")}
            elif cmd == "emit_external_open":
                write_frame(fd_out, {"type": "event", "name": "hidden_external_open", "pid": params.get("pid", 4321), "reason": "main_title_changed"})
                res = {"emitted": True}
            elif cmd == "session.action":
                if params.get("action") == "show":
                    shows += 1
                res = {"visible": params.get("action") == "show", "action": params.get("action")}
            elif cmd == "stats":
                res = {"shows": shows}
            elif cmd == "echo":
                res = {"echo": params, "worker_pid": os.getpid()}
            elif cmd == "noisy":
                print("THIS SHOULD GO TO STDERR NOT STDOUT", flush=True)
                res = {"noisy": True}
            elif cmd == "fail_origin":
                write_frame(fd_out, {
                    "type": "resp", "id": mid, "ok": False,
                    "error": {"name": "OriginMcpError", "message": "bad sheet", "hint": "check name"},
                })
                continue
            elif cmd == "crash":
                os._exit(3)
            else:
                raise ValueError(f"unknown cmd {cmd}")
            write_frame(fd_out, {"type": "resp", "id": mid, "ok": True, "result": res})
        except Exception as exc:
            write_frame(fd_out, {
                "type": "resp", "id": mid, "ok": False,
                "error": {"name": type(exc).__name__, "message": str(exc), "hint": ""},
            })


if __name__ == "__main__":
    main()
