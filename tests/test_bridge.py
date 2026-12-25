from __future__ import annotations

import asyncio
import io
import json
import struct
from pathlib import Path

import pytest

from origin_mcp.bridge import OriginBridge
from origin_mcp.errors import OriginMcpError
from origin_mcp.protocol import pack_frame, read_frame

FIXTURE_WORKER = Path(__file__).parent / "fixtures" / "echo_worker.py"


def test_protocol_frame_roundtrip_and_truncation() -> None:
    payload = {"hello": "世界", "n": 42, "arr": [1, 2, None]}
    raw = pack_frame(payload)
    length = struct.unpack(">I", raw[:4])[0]
    assert length == len(raw) - 4
    stream = io.BytesIO(raw + raw)
    assert read_frame(stream) == payload
    assert read_frame(stream) == payload
    assert read_frame(stream) is None
    # Truncated frame raises ValueError
    with pytest.raises(ValueError):
        read_frame(io.BytesIO(raw[:6]))


def test_bridge_out_of_process_serial_fifo_and_pid_isolation() -> None:
    async def scenario() -> None:
        b = OriginBridge(worker_script=FIXTURE_WORKER)
        await b.start()
        try:
            r1, r2, r3 = await asyncio.gather(
                b.call("slow", {"sec": 0.15, "val": 1}, timeout=5.0),
                b.call("slow", {"sec": 0.01, "val": 2}, timeout=5.0),
                b.call("echo", {"k": "v"}, timeout=5.0),
            )
            # FIFO: submitted sequentially r1 -> r2 even though r1 sleeps longer
            assert r1["order"] == 1 and r2["order"] == 2
            assert r1["worker_pid"] == r2["worker_pid"] == r3["worker_pid"]
            assert r3["echo"] == {"k": "v"}
            assert b.is_alive
        finally:
            await b.aclose()
        assert not b.is_alive

    asyncio.run(scenario())


def test_bridge_error_propagation_and_stderr_isolation() -> None:
    async def scenario() -> None:
        b = OriginBridge(worker_script=FIXTURE_WORKER)
        await b.start()
        try:
            assert await b.call("noisy", {}, timeout=5.0) == {"noisy": True}
            with pytest.raises(OriginMcpError) as ei:
                await b.call("fail_origin", {}, timeout=5.0)
            assert "bad sheet" in str(ei.value)
            assert "check name" in str(ei.value)
            with pytest.raises(OriginMcpError):
                await b.call("unknown_cmd_xyz", {}, timeout=5.0)
            # Bridge still healthy after errors
            assert (await b.call("echo", {"ok": 1}, timeout=5.0))["echo"] == {"ok": 1}
        finally:
            await b.aclose()

    asyncio.run(scenario())


def test_bridge_timeout_and_crash_recovery_respawns_child() -> None:
    async def scenario() -> None:
        b = OriginBridge(worker_script=FIXTURE_WORKER)
        await b.start()
        try:
            with pytest.raises(OriginMcpError) as e_timeout:
                await b.call("slow", {"sec": 0.5}, timeout=0.08)
            assert e_timeout.value.hint  # timeouts carry actionable hints
            # Old slow task finishes in child within grace window; next call succeeds cleanly
            r = await b.call("echo", {"after": "timeout"}, timeout=3.0)
            assert r["echo"] == {"after": "timeout"}
            pid_before_crash = r["worker_pid"]

            with pytest.raises(OriginMcpError) as ei:
                await b.call("crash", {}, timeout=5.0)
            assert "退出" in str(ei.value) or "exit" in str(ei.value).lower() or "中断" in str(ei.value)
            # Next call auto-respawns a fresh child process
            r2 = await b.call("echo", {"after": "crash"}, timeout=8.0)
            assert r2["echo"] == {"after": "crash"}
            assert r2["worker_pid"] != pid_before_crash
        finally:
            await b.aclose()
        assert not b.is_alive

    asyncio.run(scenario())


def test_bridge_auto_shows_hidden_origin_on_external_open_event() -> None:
    async def scenario() -> None:
        b = OriginBridge(worker_script=FIXTURE_WORKER)
        await b.start()
        try:
            await b.call("emit_external_open", {"pid": 4321}, timeout=5.0)
            deadline = asyncio.get_running_loop().time() + 3.0
            stats: dict = {}
            while asyncio.get_running_loop().time() < deadline:
                stats = await b.call("stats", {}, timeout=5.0)
                if stats.get("shows"):
                    break
                await asyncio.sleep(0.05)
            assert stats.get("shows") == 1
        finally:
            await b.aclose()

    asyncio.run(scenario())


def test_bridge_origin_pid_event_and_watchdog_active_only_while_inflight() -> None:
    async def scenario() -> None:
        b = OriginBridge(worker_script=FIXTURE_WORKER)
        await b.start()
        try:
            assert not b.watchdog_active.is_set()
            await b.call("pid", {"pid": 54321}, timeout=5.0)
            assert b.origin_pid == 54321
            task = asyncio.create_task(b.call("slow", {"sec": 0.4}, timeout=3.0))
            await asyncio.sleep(0.15)
            assert b.watchdog_active.is_set()
            await task
            await asyncio.sleep(0.05)
            assert not b.watchdog_active.is_set()
        finally:
            await b.aclose()

    asyncio.run(scenario())


def test_bridge_overdue_failfast_watchdog_stays_active_and_self_heals(monkeypatch) -> None:
    import time

    monkeypatch.setenv("ORIGIN_MCP_BUSY_GRACE", "0.25")

    async def scenario() -> None:
        b = OriginBridge(worker_script=FIXTURE_WORKER)
        await b.start()
        try:
            with pytest.raises(OriginMcpError) as ei:
                await b.call("hang", {"sec": 1.6}, timeout=0.1)
            assert "超时" in str(ei.value) and ei.value.hint
            # Host child still executing the timed-out command -> watchdog must remain active
            assert b.watchdog_active.is_set() is True

            t0 = time.monotonic()
            with pytest.raises(OriginMcpError) as ei2:
                await b.call("echo", {"queued_behind_hang": True}, timeout=5.0)
            dt = time.monotonic() - t0
            assert dt < 1.2, f"overdue busy check took too long: {dt:.2f}s"
            assert "仍在执行" in str(ei2.value) or "未完成" in str(ei2.value)
            assert ei2.value.hint

            # b.process_pid is the outer uv launcher PID; worker_pid is inner Python os.getpid()
            pid_before = b.process_pid
            await asyncio.sleep(1.25)
            assert not b.watchdog_active.is_set()
            assert b.process_pid == pid_before
            r = await b.call("echo", {"self_healed": True}, timeout=3.0)
            assert r["echo"] == {"self_healed": True}
            # self-healed without restarting child (same inner worker process)
            r_again = await b.call("echo", {"again": True}, timeout=3.0)
            assert r_again["worker_pid"] == r["worker_pid"]
        finally:
            await b.aclose()

    asyncio.run(scenario())


def test_bridge_restart_host_on_stuck_child_kills_only_python_worker() -> None:
    async def scenario() -> None:
        b = OriginBridge(worker_script=FIXTURE_WORKER)
        await b.start()
        try:
            await b.call("report_state", {"pid": 88888888, "owned": False, "visible": True}, timeout=5.0)
            assert b._owned_state["owned"] is False
            worker_pid_1 = (await b.call("echo", {}, timeout=5.0))["worker_pid"]
            outer_pid_1 = b.process_pid
            assert worker_pid_1 is not None

            t = asyncio.create_task(b.call("hang", {"sec": 30}, timeout=30.0))
            await asyncio.sleep(0.25)
            res = await b.restart_host(graceful_timeout=0.3)
            assert res["restarted"] is True and res["old_host_killed"] is True
            assert res["closed_owned_hidden_origin"] is False  # attached/not-owned Origin never closed
            with pytest.raises(OriginMcpError):
                await asyncio.wait_for(t, timeout=2.0)

            r = await b.call("echo", {"after": "restart"}, timeout=8.0)
            assert r["echo"] == {"after": "restart"}
            assert r["worker_pid"] != worker_pid_1
            assert b.process_pid != outer_pid_1
            # Old inner Python worker must also be terminated (no orphan behind uv launcher)
            import ctypes

            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(worker_pid_1))  # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                code = ctypes.c_ulong()
                ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
                ctypes.windll.kernel32.CloseHandle(h)
                assert code.value != 259, f"old inner worker {worker_pid_1} still running after restart_host"
        finally:
            await b.aclose()

    asyncio.run(scenario())


def test_bridge_restart_host_on_idle_child_graceful() -> None:
    async def scenario() -> None:
        b = OriginBridge(worker_script=FIXTURE_WORKER)
        await b.start()
        try:
            r0 = await b.call("echo", {"x": 1}, timeout=5.0)
            pid0 = r0["worker_pid"]
            res = await b.restart_host(graceful_timeout=3.0)
            assert res["restarted"] is True and res["old_host_killed"] is False
            r1 = await b.call("echo", {"x": 2}, timeout=5.0)
            assert r1["worker_pid"] != pid0
        finally:
            await b.aclose()

    asyncio.run(scenario())


def test_bridge_restart_host_safe_cleanup_of_owned_hidden_origin(monkeypatch) -> None:
    import concurrent.futures  # noqa: F401
    import ctypes

    from origin_mcp import bridge as bridge_mod

    # Case 1: not owned -> never post WM_CLOSE
    posted: list[int] = []
    shown: list[int] = []
    fake_user32 = type("U32", (), {
        "PostMessageW": staticmethod(lambda hwnd, msg, w, l: posted.append(int(hwnd)) or 1),
        "ShowWindow": staticmethod(lambda hwnd, cmd: shown.append(int(hwnd)) or 1),
    })()
    monkeypatch.setattr(ctypes, "windll", type("W", (), {"user32": fake_user32})(), raising=False)
    fake_snap = type("Snap", (), {"main_hwnd": 7001, "main_title": "UNTITLED", "dialog_hwnds": frozenset()})

    b = OriginBridge()
    monkeypatch.setattr(bridge_mod, "origin_pids", lambda: [111, 222])
    monkeypatch.setattr(bridge_mod, "origin_window_visible", lambda pid: True)
    monkeypatch.setattr(bridge_mod, "snapshot_origin_windows", lambda pid: fake_snap())

    closed, kept = b._cleanup_orphaned_hidden_origin(111, {"owned": False, "visible": True}, close_wait=0.2)
    assert posted == [] and closed is False

    # Case 2: owned + actually hidden, closes cleanly on WM_CLOSE (process exits immediately)
    monkeypatch.setattr(bridge_mod, "origin_window_visible", lambda pid: False)
    alive = {222}
    monkeypatch.setattr(bridge_mod, "origin_pids", lambda: list(alive))

    def post_and_close(hwnd, msg, w, l):
        posted.append(int(hwnd))
        alive.discard(222)
        return 1

    fake_user32.PostMessageW = staticmethod(post_and_close)
    closed2, kept2 = b._cleanup_orphaned_hidden_origin(222, {"owned": True, "visible": False}, close_wait=0.2)
    assert closed2 is True and kept2 is None and posted == [7001]

    # Case 3: modal save dialog appears on close -> never click Save/Yes, reveal window to user instead
    posted.clear()
    shown.clear()
    alive.add(222)
    monkeypatch.setattr(bridge_mod, "origin_pids", lambda: list(alive))
    fake_dialog_snap = type("Snap", (), {"main_hwnd": 7001, "main_title": "UNTITLED - Modified", "dialog_hwnds": frozenset({9999})})
    monkeypatch.setattr(bridge_mod, "snapshot_origin_windows", lambda pid: fake_dialog_snap())
    fake_user32.PostMessageW = staticmethod(lambda hwnd, msg, w, l: posted.append(int(hwnd)) or 1)

    closed3, kept3 = b._cleanup_orphaned_hidden_origin(222, {"owned": True, "visible": False}, close_wait=0.2)
    assert closed3 is False and kept3 == 222
    assert shown == [7001]  # SW_SHOW revealed to user so unsaved work is never discarded


def test_bridge_fail_all_pending_does_not_leak_stderr_paths_or_stale_active_reqs() -> None:
    import concurrent.futures

    b = OriginBridge()

    class FakeProc:
        def poll(self) -> int:
            return 3

    fp = FakeProc()
    b._proc = fp
    fut = concurrent.futures.Future()
    b._pending[99] = fut
    b._active_reqs[99] = ("labtalk.exec", 1.0)
    b._stderr_tail.extend([
        "Traceback (most recent call last):",
        r'  File "E:\secret\origin_mcp\host_worker.py", line 65, in main',
        "RuntimeError: boom",
    ])
    b._fail_all_pending(fp)
    exc = fut.exception()
    assert isinstance(exc, OriginMcpError)
    text = str(exc)
    assert "secret" not in text and "Traceback" not in text
    assert "退出" in text or "中断" in text
    assert b._active_reqs == {}


def test_bridge_frame_too_large_error_not_misreported_as_dialog(monkeypatch) -> None:
    async def scenario() -> None:
        b = OriginBridge(worker_script=FIXTURE_WORKER)
        await b.start()
        try:
            def _raise_too_big(proc, frame):
                raise ValueError("frame too large: 200000000 bytes (max 134217728)")

            monkeypatch.setattr(b, "_send_bytes", _raise_too_big)
            with pytest.raises(OriginMcpError) as ei:
                await b.call("echo", {"big": True}, timeout=5.0)
            assert "200000000" in str(ei.value) or "过大" in str(ei.value)
            assert "分批" in ei.value.hint or "native" in ei.value.hint or "数据" in ei.value.hint
        finally:
            monkeypatch.undo()
            await b.aclose()

    asyncio.run(scenario())
