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
            with pytest.raises((asyncio.TimeoutError, TimeoutError)):
                await b.call("slow", {"sec": 0.5}, timeout=0.08)
            # Old slow task finishes in child eventually; next call succeeds cleanly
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
