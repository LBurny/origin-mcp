"""Entry point for the isolated Origin COM host subprocess.

Usage: python -m origin_mcp.host_worker

Protocol: length-prefixed JSON frames (origin_mcp.protocol) over stdin/stdout.
Writes protocol frames ONLY via os.write on fd 1 and redirects Python-level
sys.stdout to sys.stderr so no library print can corrupt the wire protocol.
"""

from __future__ import annotations

import sys
import threading

from .errors import OriginMcpError
from .protocol import read_frame, write_frame


def main() -> int:
    stdin_stream = sys.stdin.buffer
    out_fd = sys.__stdout__.fileno() if sys.__stdout__ is not None else 1
    # Any Python print() from libraries goes to stderr instead of corrupting frames
    sys.stdout = sys.stderr

    write_lock = threading.Lock()

    def send(msg: dict) -> None:
        raw_frame = msg
        with write_lock:
            # write_frame with int fd uses os.write in a loop
            write_frame(out_fd, raw_frame)

    from .host_handlers import build_dispatcher

    command_busy = threading.Event()
    dispatch, cleanup, set_event_sender = build_dispatcher(busy_event=command_busy)
    set_event_sender(lambda msg: send(msg))

    try:
        while True:
            try:
                req = read_frame(stdin_stream)
            except ValueError:
                # Truncated frame => parent pipe broke mid-write
                break
            if req is None:
                break
            rtype = req.get("type")
            rid = req.get("id")
            if rtype == "shutdown" or req.get("cmd") == "__shutdown__":
                try:
                    cleanup()
                except Exception:
                    pass
                try:
                    send({"type": "resp", "id": rid, "ok": True, "result": {"bye": True}})
                except Exception:
                    pass
                return 0

            cmd = str(req.get("cmd") or "")
            params = req.get("params") or {}
            command_busy.set()
            try:
                result = dispatch(cmd, params)
                # Make sure non-finite floats are JSON-safe
                send({"type": "resp", "id": rid, "ok": True, "result": _sanitize_json(result)})
            except OriginMcpError as exc:
                try:
                    send({"type": "resp", "id": rid, "ok": False, "error": {"name": "OriginMcpError", "message": exc.message, "hint": exc.hint}})
                except Exception:
                    break
            except Exception as exc:  # noqa: BLE001 - forward as tool error text, keep child alive
                import traceback

                sys.stderr.write(traceback.format_exc() + "\n")
                sys.stderr.flush()
                msg = _format_exc_chain(exc)
                try:
                    send({"type": "resp", "id": rid, "ok": False, "error": {"name": type(exc).__name__, "message": msg[:1500], "hint": ""}})
                except Exception:
                    break
            finally:
                command_busy.clear()
    finally:
        try:
            cleanup()
        except Exception:
            pass
    return 0


def _format_exc_chain(exc: BaseException) -> str:
    parts: list[str] = []
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen and len(parts) < 8:
        seen.add(id(cur))
        code = None
        hr = getattr(cur, "hresult", None)
        if hr is not None:
            try:
                code = hex(int(hr) & 0xFFFFFFFF)
            except Exception:
                pass
        if code is None:
            for a in getattr(cur, "args", ()):
                if isinstance(a, int) and not isinstance(a, bool) and (a < -1 or a > 0x7FFFFFFF):
                    code = hex(a & 0xFFFFFFFF)
                    break
        tag = f"{type(cur).__name__}" + (f"(hr={code})" if code else "")
        parts.append(f"{tag}: {str(cur) or repr(cur)}")
        cur = cur.__cause__ if cur.__cause__ is not None else cur.__context__
    return "\n[chain] ".join(parts)


def _sanitize_json(obj):
    import math

    if isinstance(obj, dict):
        return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json(v) for v in obj]
    if isinstance(obj, float):
        if math.isnan(obj):
            return None
        if math.isinf(obj):
            return str(obj)
        return obj
    if isinstance(obj, (int, str, bool)) or obj is None:
        return obj
    try:
        import numpy as np

        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj) if math.isfinite(float(obj)) else None
        if isinstance(obj, np.ndarray):
            return _sanitize_json(obj.tolist())
    except Exception:
        pass
    return str(obj)


if __name__ == "__main__":
    sys.exit(main())
