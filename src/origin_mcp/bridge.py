"""Parent-side bridge to an isolated Origin COM host subprocess.

Why a subprocess instead of an in-process thread?
`OriginExt` (SWIG) holds the Python GIL during blocking COM calls, which starves any
in-process watchdog thread when a modal dialog appears. Running COM in a child
process keeps the parent process responsive and allows the parent-process
`DialogWatchdog` to dismiss modal dialogs on behalf of the child.
"""

from __future__ import annotations

import asyncio
import collections
import concurrent.futures
import itertools
import logging
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from .errors import OriginMcpError
from .protocol import read_frame, write_frame
from .watchdog import DialogWatchdog

logger = logging.getLogger(__name__)


class OriginBridge:
    def __init__(
        self,
        worker_script: str | Path | None = None,
        worker_cmd: list[str] | None = None,
    ) -> None:
        if worker_script is not None:
            self._worker_cmd = [sys.executable, "-u", str(worker_script)]
        elif worker_cmd is not None:
            self._worker_cmd = list(worker_cmd)
        else:
            self._worker_cmd = [sys.executable, "-u", "-m", "origin_mcp.host_worker"]

        self._proc: subprocess.Popen[bytes] | None = None
        self._pending: dict[int, concurrent.futures.Future] = {}
        self._pending_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._start_lock: asyncio.Lock | None = None
        self._req_ids = itertools.count(1)
        self._stderr_tail: collections.deque[str] = collections.deque(maxlen=40)
        self._closing = False

        self.origin_pid: int | None = None
        self.watchdog_active = threading.Event()
        self._inflight = 0
        self._wd: DialogWatchdog | None = None
        self._external_open_event = threading.Event()
        self._watch_task: asyncio.Task | None = None

    @property
    def is_alive(self) -> bool:
        p = self._proc
        return p is not None and p.poll() is None

    @property
    def process_pid(self) -> int | None:
        p = self._proc
        return p.pid if p is not None and p.poll() is None else None

    def _mark_inflight(self, delta: int) -> None:
        with self._pending_lock:
            self._inflight = max(0, self._inflight + delta)
            if self._inflight > 0:
                self.watchdog_active.set()
            else:
                self.watchdog_active.clear()

    async def start(self) -> None:
        if self._start_lock is None:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            if self.is_alive:
                self._ensure_watch_task()
                return
            self._closing = False
            self._spawn_process()
            self._ensure_watch_task()

    def _ensure_watch_task(self) -> None:
        if self._closing:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = self._watch_task
        if task is not None and not task.done() and task.get_loop() is loop:
            return
        self._watch_task = loop.create_task(self._watch_external_opens())

    async def _watch_external_opens(self) -> None:
        """Reveal a hidden Origin when its window changes due to an external project open.

        The host-side guard emits `hidden_external_open` when a double-clicked .opju arrives
        through Origin's DDE handler while a silent-mode Origin is hidden; we respond by
        calling `session.action show` so the project becomes visible to the user.
        """
        while not self._closing:
            await asyncio.sleep(0.15)
            if not self._external_open_event.is_set():
                continue
            self._external_open_event.clear()
            with self._pending_lock:
                busy = self._inflight > 0
            if busy:
                self._external_open_event.set()
                await asyncio.sleep(0.1)
                continue
            for attempt in range(3):
                if self._closing:
                    return
                try:
                    res = await self.call("session.action", {"action": "show"}, timeout=30.0)
                    logger.info(
                        "Hidden Origin auto-shown after external project open (visible=%s)",
                        res.get("visible") if isinstance(res, dict) else "?",
                    )
                    break
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Hidden Origin auto-show failed (attempt %d/3): %s", attempt + 1, exc)
                    await asyncio.sleep(0.5)

    def _spawn_process(self) -> None:
        logger.info("Spawning Origin host process: %s", " ".join(self._worker_cmd))
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            self._worker_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            creationflags=creationflags,
        )
        self._proc = proc
        self._stderr_tail.clear()
        self._external_open_event.clear()

        t_out = threading.Thread(target=self._reader_loop, args=(proc,), name="origin-bridge-reader", daemon=True)
        t_err = threading.Thread(target=self._stderr_loop, args=(proc,), name="origin-bridge-stderr", daemon=True)
        t_out.start()
        t_err.start()

        if self._wd is None:
            self._wd = DialogWatchdog(
                pid_getter=lambda: self.origin_pid,
                interval=0.08,
                active_event=self.watchdog_active,
            )
        self._wd.start()

    def _stderr_loop(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            stream = proc.stderr
            if stream is None:
                return
            while True:
                line = stream.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                if text:
                    self._stderr_tail.append(text)
                    logger.info("[origin-host] %s", text)
        except Exception:
            pass

    def _reader_loop(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            stream = proc.stdout
            if stream is None:
                return
            while True:
                msg = read_frame(stream)
                if msg is None:
                    break
                mtype = msg.get("type")
                if mtype == "event":
                    if msg.get("name") == "origin_pid":
                        try:
                            self.origin_pid = int(msg["pid"]) if msg.get("pid") is not None else None
                        except (TypeError, ValueError):
                            pass
                    elif msg.get("name") == "hidden_external_open":
                        self._external_open_event.set()
                    continue
                if mtype == "resp":
                    rid = msg.get("id")
                    fut = None
                    with self._pending_lock:
                        fut = self._pending.pop(rid, None)
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Origin bridge reader stopped: %s", exc)
        finally:
            self._fail_all_pending(proc)

    def _fail_all_pending(self, proc: subprocess.Popen[bytes]) -> None:
        with self._pending_lock:
            if self._proc is not proc:
                return
            if self._closing:
                self._proc = None
            else:
                self._proc = None
            pending = list(self._pending.values())
            self._pending.clear()
            if self._inflight:
                self._inflight = 0
            self.watchdog_active.clear()
        rc = proc.poll()
        tail = "\n".join(list(self._stderr_tail)[-8:])
        msg = (
            f"Origin 宿主进程连接中断或意外退出（exit code={rc}）。"
            + (f"\n宿主日志末尾:\n{tail}" if tail else "")
        )
        err = OriginMcpError(
            msg,
            hint="Origin 本身未被关闭；下次调用工具时会自动重新启动宿主进程。若多次发生，请检查 Origin 是否卡住。",
        )
        for fut in pending:
            if not fut.done():
                fut.set_exception(err)

    async def call(self, cmd: str, params: dict[str, Any] | None = None, *, timeout: float = 180.0) -> Any:
        await self.start()
        if not self.is_alive:
            if self._start_lock is None:
                self._start_lock = asyncio.Lock()
            async with self._start_lock:
                if not self.is_alive:
                    self._spawn_process()
        proc = self._proc
        assert proc is not None and proc.stdin is not None

        req_id = next(self._req_ids)
        fut: concurrent.futures.Future = concurrent.futures.Future()
        with self._pending_lock:
            self._pending[req_id] = fut
        self._mark_inflight(1)

        frame = {"type": "req", "id": req_id, "cmd": cmd, "params": params or {}}
        dlg_texts: list[str] = []
        try:
            await asyncio.to_thread(self._send_bytes, proc, frame)
            resp = await asyncio.wait_for(asyncio.wrap_future(fut), timeout=timeout)
        except Exception as exc:
            if self._wd is not None:
                dlg_texts = self._wd.pop_events()
            hint_extra = (
                "\n\n[Origin 期间弹出窗口记录（watchdog 仅对纯提示框安全取消，其余只记录不干预）：]\n"
                + "\n---\n".join(t for t in dlg_texts[:4] if t)
                if dlg_texts else ""
            )
            if isinstance(exc, OriginMcpError):
                raise OriginMcpError(exc.message + hint_extra, hint=exc.hint) from exc
            if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
                msg = (str(exc) or f"Origin 调用超时（>{timeout}s）") + hint_extra
                raise TimeoutError(msg) from exc
            raise OriginMcpError(
                f"调用 Origin 宿主超时或通信异常（{type(exc).__name__}）{hint_extra}",
                hint="若存在 Origin 弹窗阻塞，请先在 Origin 窗口手动处理该弹窗后重试。",
            ) from exc
        finally:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            self._mark_inflight(-1)

        # Collect any modal dialogs that watchdog handled or observed during this request
        if self._wd is not None:
            dlg_texts = self._wd.pop_events()

        if not resp.get("ok", False):
            err = resp.get("error") or {}
            message = str(err.get("message") or "Origin 操作失败")
            hint = str(err.get("hint") or "")
            if dlg_texts:
                joined = "\n---\n".join(t for t in dlg_texts[:4] if t)
                message += f"\n\n[Origin 弹窗记录（watchdog 仅对纯提示框安全取消，其余只记录不干预）]:\n{joined}"
            raise OriginMcpError(message, hint=hint)
        result = resp.get("result")
        if dlg_texts and isinstance(result, dict):
            result = {**result, "origin_dialogs": dlg_texts[:4]}
        return result

    def _send_bytes(self, proc: subprocess.Popen[bytes], frame: dict[str, Any]) -> None:
        raw_target = proc.stdin
        assert raw_target is not None
        with self._write_lock:
            write_frame(raw_target.fileno(), frame)

    async def aclose(self) -> None:
        self._closing = True
        watch_task = self._watch_task
        self._watch_task = None
        if watch_task is not None and not watch_task.done() and watch_task is not asyncio.current_task():
            watch_task.cancel()
            try:
                await watch_task
            except (asyncio.CancelledError, Exception):
                pass
        proc = self._proc
        if proc is not None and proc.poll() is None:
            # Ask child to clean up (detach user Origin; close owned hidden Origin) and exit
            try:
                await self.call("__shutdown__", {}, timeout=8.0)
            except Exception:
                pass
            try:
                await asyncio.to_thread(proc.wait, 6.0)
            except subprocess.TimeoutExpired:
                logger.warning("Origin host did not exit in time; killing child Python process only")
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    await asyncio.to_thread(proc.wait, 5.0)
                except Exception:
                    pass
        # Close pipes to release reader threads
        for pipe_name in ("stdin", "stdout", "stderr"):
            pipe = getattr(proc, pipe_name, None) if proc is not None else None
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        if self._wd is not None:
            await asyncio.to_thread(self._wd.stop, 2.0)
        self._proc = None
        with self._pending_lock:
            self._inflight = 0
            self.watchdog_active.clear()
