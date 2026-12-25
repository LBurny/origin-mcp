"""Flow E non-destructiveness: MCP server exit must NEVER close the user's running Origin."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from origin_mcp.watchdog import origin_pids

RUN_INTEG = os.environ.get("ORIGIN_MCP_RUN_INTEGRATION") == "1"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not RUN_INTEG, reason="Set ORIGIN_MCP_RUN_INTEGRATION=1 to run real-Origin integration tests"),
]

ROOT = Path(__file__).resolve().parent.parent
HOLDER_SCRIPT = ROOT / "tests" / "_external_origin_holder.py"


def _read_holder_line(proc: subprocess.Popen, timeout: float = 120.0) -> dict:
    import queue
    import threading

    q: queue.Queue = queue.Queue()

    def reader():
        line = proc.stdout.readline()
        q.put(line)

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    try:
        raw = q.get(timeout=timeout)
    except queue.Empty:
        raise AssertionError("Timed out waiting for holder output")
    if not raw:
        err = ""
        try:
            err = proc.stderr.read(3000) if proc.stderr else ""
        except Exception:
            pass
        raise AssertionError(f"Holder closed stdout prematurely. stderr tail: {err}")
    return json.loads(raw)


def test_flow_e_mcp_shutdown_leaves_external_origin_and_graphs_alive(tmp_path: Path) -> None:
    pre_pids = set(origin_pids())

    # 1. Launch external holder with its own Origin Application() instance
    holder = subprocess.Popen(
        [sys.executable, str(HOLDER_SCRIPT), *[str(p) for p in sorted(pre_pids)]],
        cwd=str(ROOT),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    holder_pid = None
    attached_pid = None
    try:
        ready = _read_holder_line(holder, timeout=150.0)
        assert ready.get("type") == "ready", ready
        holder_pid = ready["pid"]
        marker_book = ready["marker_book"]
        assert holder_pid and holder_pid not in pre_pids
        assert marker_book

        # 2. Start a REAL MCP server subprocess (stdio) configured in attach mode
        env = dict(os.environ)
        env["ORIGIN_MCP_MODE"] = "attach"

        async def drive_mcp():
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "origin_mcp", "--transport", "stdio", "--mode", "attach"],
                cwd=str(ROOT),
                env=env,
            )
            async with Client(params) as client:
                r_conn = await client.call_tool("origin_session", {"action": "connect", "mode": "attach", "visible": True})
                st = r_conn.structured_content or {}
                assert st.get("connected") is True, st
                apid = st.get("origin_pid")
                # Cross-check reported origin_pid against an independent in-process Python PID query
                r_pid = await client.call_tool("origin_labtalk", {
                    "script": "double _omcp_check = 1;",
                    "return_vars": ["py.origin_mcp_pid_helper.get_origin_pid()"],
                })
                py_pid = (r_pid.structured_content or {}).get("return_vars", {}).get("py.origin_mcp_pid_helper.get_origin_pid()")
                assert py_pid is not None and int(round(py_pid)) == apid, f"origin_pid {apid} != in-process Python PID {py_pid}"

                # Write data and plot into the attached Origin
                r_w = await client.call_tool("origin_write_data", {
                    "columns": {
                        "T": [0, 1, 2, 3, 4],
                        "V": [0.0, 1.1, 1.9, 3.2, 4.1],
                    }
                })
                sref = r_w.structured_content["sheet_ref"]
                r_p = await client.call_tool("origin_plot", {"plot_type": "line_symbol", "sheet_ref": sref, "x": "A", "y": "B", "title": "FlowE Live Graph"})
                assert r_p.is_error is False
                graph_name = r_p.structured_content["graph_name"]
                assert graph_name
                return graph_name, apid

        graph_name, attached_pid = asyncio.run(drive_mcp())

        # 3. Immediately after MCP stdio server exits, verify the attached Origin is STILL ALIVE with windows intact
        assert attached_pid in origin_pids(), f"Attached Origin pid {attached_pid} exited after MCP server shutdown!"
        assert holder_pid in origin_pids(), "Holder Origin64.exe process exited after MCP server shutdown!"
        if attached_pid == holder_pid:
            holder.stdin.write(json.dumps({"op": "windows"}) + "\n")
            holder.stdin.flush()
            w_before = _read_holder_line(holder, timeout=30.0)
            assert w_before["ok"] is True
            assert marker_book in w_before["books"]
            assert graph_name in w_before["graphs"], f"Graph created via MCP disappeared after MCP exit: {w_before}"

        # Extra settle check 3s later
        time.sleep(3.0)
        assert attached_pid in origin_pids()
        assert holder_pid in origin_pids()
        assert origin_pids() & pre_pids == pre_pids  # No pre-existing Origin closed either
    finally:
        # Cleanly close ONLY holder's own Origin via its own COM handle
        try:
            if holder.poll() is None and holder.stdin:
                holder.stdin.write(json.dumps({"op": "exit"}) + "\n")
                holder.stdin.flush()
                try:
                    holder.stdin.close()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            holder.wait(timeout=40)
        except subprocess.TimeoutExpired:
            if holder_pid and holder_pid not in pre_pids:
                subprocess.run(["taskkill", "/PID", str(holder_pid), "/F"], capture_output=True)
            holder.kill()
            holder.wait(timeout=10)
        # If attach spawned an extra Origin process distinct from holder, clean that exact test PID too
        if attached_pid and attached_pid not in pre_pids and attached_pid != holder_pid and attached_pid in origin_pids():
            subprocess.run(["taskkill", "/PID", str(attached_pid), "/F"], capture_output=True)

    time.sleep(1.5)
    after_pids = set(origin_pids())
    assert after_pids == pre_pids, f"Orphan or missing Origin PIDs at end of Flow E: after={after_pids}, pre={pre_pids}"
