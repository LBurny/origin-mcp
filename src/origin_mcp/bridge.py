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
import ctypes
import itertools
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .errors import OriginMcpError
from .hidden_guard import origin_window_visible, snapshot_origin_windows
from .protocol import read_frame, write_frame
from .watchdog import DialogWatchdog, origin_pids

logger = logging.getLogger(__name__)


def build_remote_error(err: dict[str, Any], dlg_texts: list[str]) -> OriginMcpError:
    """Build a user-facing OriginMcpError from a host error payload plus dialog records."""
    message = str(err.get("message") or "Origin 操作失败")
    hint = str(err.get("hint") or "")
    if dlg_texts:
        joined = "\n---\n".join(t for t in dlg_texts[:4] if t)
        message += f"\n\n[Origin 弹窗记录（watchdog 仅对纯提示框安全取消，其余只记录不干预）]:\n{joined}"
    if not hint and any(tok in message for tok in ("hr=", "0x800", "COMError", "COMException", "_OriginExt")):
        hint = (
            "先用 origin_list_windows / origin_inspect 核对目标窗口、工作表或列引用是否存在；"
            "若 Origin 有未关闭的弹窗，请用 origin_session(action='show') 显示窗口并处理后再重试。"
        )
    return OriginMcpError(message, hint=hint)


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
        self._active_reqs: dict[int, tuple[str, float]] = {}
        self._overdue: set[int] = set()
        self._pending_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._start_lock: asyncio.Lock | None = None
        self._start_lock_loop: asyncio.AbstractEventLoop | None = None
        self._call_lock: asyncio.Lock | None = None
        self._call_lock_loop: asyncio.AbstractEventLoop | None = None
        self._restart_lock: asyncio.Lock | None = None
        self._restart_lock_loop: asyncio.AbstractEventLoop | None = None
        self._req_ids = itertools.count(1)
        self._stderr_tail: collections.deque[str] = collections.deque(maxlen=40)
        self._closing = False
        self._owned_state: dict[str, Any] = {}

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

    def _get_loop_lock(self, attr: str, loop_attr: str) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = getattr(self, attr)
        if lock is None or getattr(self, loop_attr) is not loop:
            lock = asyncio.Lock()
            setattr(self, attr, lock)
            setattr(self, loop_attr, loop)
        return lock

    def _refresh_busy_flags_locked(self) -> None:
        if self._inflight > 0 or self._active_reqs:
            self.watchdog_active.set()
        else:
            self.watchdog_active.clear()

    def _mark_inflight(self, delta: int) -> None:
        with self._pending_lock:
            self._inflight = max(0, self._inflight + delta)
            self._refresh_busy_flags_locked()

    async def start(self) -> None:
        async with self._get_loop_lock("_start_lock", "_start_lock_loop"):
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
                busy = self._inflight > 0 or bool(self._active_reqs)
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
        with self._pending_lock:
            self.origin_pid = None
            self._owned_state = {}
            self._active_reqs.clear()
            self._overdue.clear()
            self._refresh_busy_flags_locked()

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
                    elif msg.get("name") == "origin_state":
                        with self._pending_lock:
                            self._owned_state = {
                                "pid": msg.get("pid"),
                                "owned": bool(msg.get("owned")),
                                "visible": bool(msg.get("visible")),
                                "dde_shield_pid": msg.get("dde_shield_pid"),
                            }
                            try:
                                if msg.get("pid") is not None:
                                    self.origin_pid = int(msg["pid"])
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
                        self._active_reqs.pop(rid, None)
                        self._overdue.discard(rid)
                        self._refresh_busy_flags_locked()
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
            self._proc = None
            pending = list(self._pending.values())
            self._pending.clear()
            self._active_reqs.clear()
            self._overdue.clear()
            self._inflight = 0
            self._owned_state = {}
            self.watchdog_active.clear()
        rc = proc.poll()
        tail = "\n".join(list(self._stderr_tail)[-12:])
        if tail:
            logger.warning("Origin host process exited (rc=%s); recent host stderr:\n%s", rc, tail)
        err = OriginMcpError(
            f"Origin 宿主进程连接中断或意外退出（exit code={rc}）。",
            hint=(
                "Origin 本身未被关闭；下次调用工具时会自动重新启动宿主 Python 进程。"
                "若多次中断或怀疑 Origin 卡住，可先 origin_session(action='show') 查看 Origin 窗口状态。"
            ),
        )
        for fut in pending:
            if not fut.done():
                fut.set_exception(err)

    def _busy_grace_seconds(self, timeout: float) -> float:
        raw = os.environ.get("ORIGIN_MCP_BUSY_GRACE")
        try:
            base = float(raw) if raw is not None else 5.0
        except ValueError:
            base = 5.0
        return max(0.0, min(base, max(0.0, float(timeout)) * 0.25, 10.0))

    async def call(
        self,
        cmd: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 180.0,
        _skip_busy_check: bool = False,
    ) -> Any:
        if _skip_busy_check:
            return await self._call_once(cmd, params, timeout=timeout, skip_busy_check=True)
        lock = self._get_loop_lock("_call_lock", "_call_lock_loop")
        async with lock:
            return await self._call_once(cmd, params, timeout=timeout, skip_busy_check=False)

    async def _call_once(
        self,
        cmd: str,
        params: dict[str, Any] | None,
        *,
        timeout: float,
        skip_busy_check: bool,
    ) -> Any:
        await self.start()
        if not self.is_alive:
            async with self._get_loop_lock("_start_lock", "_start_lock_loop"):
                if not self.is_alive:
                    self._spawn_process()
        proc = self._proc
        assert proc is not None and proc.stdin is not None

        if not skip_busy_check and cmd != "__shutdown__":
            grace = self._busy_grace_seconds(timeout)
            deadline = time.monotonic() + grace
            while True:
                with self._pending_lock:
                    overdue_items = [
                        f"{c}（已运行 {time.monotonic() - t:.0f}s）"
                        for rid, (c, t) in self._active_reqs.items()
                        if rid in self._overdue
                    ][:3]
                if not overdue_items:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise OriginMcpError(
                        f"宿主进程仍在执行先前超时未完成的 Origin 命令（{', '.join(overdue_items)}），"
                        f"宽限期（{grace:.1f}s）内仍未结束；为避免指令堆积，本次请求未发送。",
                        hint=(
                            "请先 origin_session(action='show') 显示 Origin 窗口并处理未关闭的弹窗（弹窗关闭后命令完成会自动恢复）；"
                            "若 Origin 已卡死，可调用 origin_session(action='restart_host') 重启宿主 Python 进程（不会关闭用户的 Origin）。"
                        ),
                    )
                await asyncio.sleep(min(0.05, remaining))

        req_id = next(self._req_ids)
        fut: concurrent.futures.Future = concurrent.futures.Future()
        with self._pending_lock:
            self._pending[req_id] = fut
            self._active_reqs[req_id] = (str(cmd), time.monotonic())
            self._inflight += 1
            self._refresh_busy_flags_locked()

        frame = {"type": "req", "id": req_id, "cmd": cmd, "params": params or {}}
        dlg_texts: list[str] = []
        try:
            await asyncio.to_thread(self._send_bytes, proc, frame)
            resp = await asyncio.wait_for(asyncio.wrap_future(fut), timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            if self._wd is not None:
                dlg_texts = self._wd.pop_events()
            hint_extra = (
                "\n\n[Origin 期间弹出窗口记录（watchdog 仅对纯提示框安全取消，其余只记录不干预）：]\n"
                + "\n---\n".join(t for t in dlg_texts[:4] if t)
                if dlg_texts else ""
            )
            if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
                msg = f"Origin 调用超时（>{timeout}s，命令 {cmd}）：等待宿主响应超时" + hint_extra
                raise OriginMcpError(
                    msg,
                    hint=(
                        "宿主进程仍在后台执行该命令，弹窗看门狗保持工作；若只是弹窗阻塞，处理后会自动恢复。"
                        "请先 origin_session(action='show') 查看是否有未关闭的弹窗；若 Origin 已卡死，"
                        "可调用 origin_session(action='restart_host') 重启宿主 Python 进程（不会关闭用户的 Origin）。"
                    ),
                ) from exc
            if isinstance(exc, ValueError):
                raise OriginMcpError(
                    f"发送给 Origin 宿主的数据帧过大或格式异常：{exc}",
                    hint=(
                        "单次请求数据量超过 IPC 上限（128MB）或无法编码。请减小单次 origin_write_data / origin_write_matrix 的数据量"
                        "分批写入，或对本地大文件改用 origin_import_file(native=True) 让 Origin 直接读取文件。"
                    ),
                ) from exc
            if isinstance(exc, OriginMcpError):
                raise OriginMcpError(exc.message + hint_extra, hint=exc.hint) from exc
            raise OriginMcpError(
                f"调用 Origin 宿主通信异常（{type(exc).__name__}）：{exc}{hint_extra}",
                hint=(
                    "若存在 Origin 弹窗阻塞，请先在 Origin 窗口手动处理该弹窗后重试；"
                    "若长时间无响应可调用 origin_session(action='restart_host') 恢复宿主进程。"
                ),
            ) from exc
        finally:
            with self._pending_lock:
                self._pending.pop(req_id, None)
                if req_id in self._active_reqs:
                    # Host has not replied yet -> command is still running in the child; keep it tracked
                    # so the watchdog stays active and new calls can apply grace / fail-fast protection.
                    self._overdue.add(req_id)
                self._inflight = max(0, self._inflight - 1)
                self._refresh_busy_flags_locked()

        # Collect any modal dialogs that watchdog handled or observed during this request
        if self._wd is not None:
            dlg_texts = self._wd.pop_events()

        if not resp.get("ok", False):
            raise build_remote_error(resp.get("error") or {}, dlg_texts)
        result = resp.get("result")
        if dlg_texts and isinstance(result, dict):
            result = {**result, "origin_dialogs": dlg_texts[:4]}
        return result

    def _send_bytes(self, proc: subprocess.Popen[bytes], frame: dict[str, Any]) -> None:
        raw_target = proc.stdin
        assert raw_target is not None
        with self._write_lock:
            write_frame(raw_target.fileno(), frame)

    def _cleanup_single_hidden_pid(self, pid: int, close_wait: float) -> tuple[bool, int | None]:
        """Send WM_CLOSE to one verified hidden owned Origin PID with strict non-data-loss fallback.

        Never clicks Save/Yes or kills Origin64.exe: if a modal dialog (e.g. unsaved-changes
        prompt) appears or close takes too long, reveals the main window to the user instead.
        """
        if os.name != "nt":
            return False, None
        try:
            if int(pid) not in set(origin_pids()):
                return False, None
            if origin_window_visible(int(pid)):
                return False, None
            snap = snapshot_origin_windows(int(pid))
            hwnd = snap.main_hwnd
            if not hwnd:
                return False, None
            try:
                ctypes.windll.user32.PostMessageW(int(hwnd), 0x0010, 0, 0)  # WM_CLOSE
            except Exception:
                pass
            deadline = time.time() + close_wait
            while time.time() < deadline:
                if int(pid) not in set(origin_pids()):
                    return True, None
                try:
                    snap_now = snapshot_origin_windows(int(pid))
                    if snap_now.dialog_hwnds:
                        break  # modal prompt (e.g. save changes?) -> reveal, never auto-click
                except Exception:
                    pass
                time.sleep(0.05)
        except Exception:
            return False, int(pid)
        try:
            ctypes.windll.user32.ShowWindow(int(hwnd), 5)  # SW_SHOW: let user decide on their data
        except Exception:
            pass
        return False, int(pid)

    def _cleanup_orphaned_hidden_origin(
        self,
        old_pid: int | None,
        state: dict[str, Any],
        close_wait: float = 3.0,
    ) -> tuple[bool, int | None]:
        """Clean up ONLY hidden Origins this child owned (main hidden instance + hidden DDE shield).

        Attached Origins (owned=False) and visible windows are never touched.
        Returns (closed_main_hidden_origin, kept_open_revealed_origin_pid).
        """
        closed_main = False
        kept_pid: int | None = None
        main_pid = old_pid if state.get("owned") and old_pid else None
        if main_pid:
            closed_main, kept_pid = self._cleanup_single_hidden_pid(int(main_pid), close_wait)
        shield_pid = state.get("dde_shield_pid")
        if shield_pid and int(shield_pid) != (int(main_pid) if main_pid else None):
            try:
                _, s_kept = self._cleanup_single_hidden_pid(int(shield_pid), close_wait)
                if kept_pid is None and s_kept is not None:
                    kept_pid = s_kept
            except Exception:
                pass
        return closed_main, kept_pid

    async def restart_host(self, graceful_timeout: float = 3.0) -> dict[str, Any]:
        """Restart ONLY our Python host subprocess, never killing Origin64.exe.

        Sequence: graceful __shutdown__ (runs child cleanup) -> kill Python worker only if stuck
        -> fail stale pending callers -> safely close orphaned *owned hidden* Origin(s) (revealing
        instead if unsaved-work prompt appears) -> next tool call lazily spawns a fresh worker.
        """
        rlock = self._get_loop_lock("_restart_lock", "_restart_lock_loop")
        async with rlock:
            old_proc = self._proc
            was_alive = old_proc is not None and old_proc.poll() is None
            worker_pid_before = self.process_pid
            old_origin_pid = self.origin_pid
            with self._pending_lock:
                state = dict(self._owned_state)
            if state.get("pid") is None and old_origin_pid is not None:
                state["pid"] = old_origin_pid

            if old_proc is not None and old_proc.poll() is None:
                try:
                    await self.call("__shutdown__", {}, timeout=max(0.5, float(graceful_timeout)), _skip_busy_check=True)
                except Exception:
                    pass
                try:
                    await asyncio.to_thread(old_proc.wait, max(0.5, min(float(graceful_timeout), 3.0)))
                except Exception:
                    pass

            old_host_killed = False
            if old_proc is not None and old_proc.poll() is None:
                try:
                    old_proc.kill()  # Python host_worker subprocess ONLY; never Origin64.exe
                    old_host_killed = True
                except Exception:
                    pass
                try:
                    await asyncio.to_thread(old_proc.wait, 5.0)
                except Exception:
                    pass

            with self._pending_lock:
                stale_futs = list(self._pending.values())
                self._pending.clear()
                self._active_reqs.clear()
                self._overdue.clear()
                self._inflight = 0
                self._owned_state = {}
                self.origin_pid = None
                self.watchdog_active.clear()
            self._proc = None
            self._external_open_event.clear()

            for pipe_name in ("stdin", "stdout", "stderr"):
                pipe = getattr(old_proc, pipe_name, None) if old_proc is not None else None
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass

            stale_err = OriginMcpError(
                "Origin 宿主 Python 进程已重启，先前未完成的请求已中断",
                hint="Origin 窗口本身未被关闭；请直接重试该工具调用，新宿主进程会自动连接。",
            )
            for fut in stale_futs:
                if not fut.done():
                    try:
                        fut.set_exception(stale_err)
                    except Exception:
                        pass

            closed_owned, kept_pid = await asyncio.to_thread(
                self._cleanup_orphaned_hidden_origin, old_origin_pid, state
            )
            return {
                "restarted": True,
                "old_host_running_before": bool(was_alive),
                "old_host_killed": old_host_killed,
                "worker_pid_before": worker_pid_before,
                "closed_owned_hidden_origin": bool(closed_owned),
                "kept_open_origin_pid": kept_pid,
                "message": (
                    "宿主 Python 进程已重启；用户自己的或可见的 Origin 实例不会被关闭。"
                    "下次调用工具时会自动启动新宿主进程并重新连接。"
                ),
            }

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
                await self.call("__shutdown__", {}, timeout=8.0, _skip_busy_check=True)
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
            self._active_reqs.clear()
            self._overdue.clear()
            self._owned_state = {}
            self.watchdog_active.clear()
