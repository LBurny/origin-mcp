from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

from mcp import Client, StdioServerParameters

from origin_mcp.watchdog import origin_pids

ROOT = Path(__file__).resolve().parent.parent


def _stdio_params() -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "origin_mcp", "--transport", "stdio"],
        cwd=str(ROOT),
    )


def test_stdio_wire_tools_annotations_local_queries_and_clean_shutdown() -> None:
    before_pids = origin_pids()

    async def go():
        async with Client(_stdio_params()) as client:
            tools = await client.list_tools()
            assert len(tools.tools) == 18
            names = {t.name for t in tools.tools}
            assert "origin_plot" in names and "origin_labtalk" in names
            by_name = {t.name: t for t in tools.tools}
            for ro in ("origin_list_windows", "origin_inspect", "origin_search_templates"):
                dumped = by_name[ro].annotations.model_dump(by_alias=True, exclude_none=True)
                assert dumped["readOnlyHint"] is True
            assert by_name["origin_labtalk"].annotations.destructive_hint is True

            # Template search: local file scan, never starts Origin
            r_tpl = await client.call_tool("origin_search_templates", {"query": "contour", "limit": 5})
            assert r_tpl.is_error is False
            assert r_tpl.structured_content["total"] >= 1

            # Plot recipe catalog: local, returns 57 recipes
            r_list = await client.call_tool("origin_plot", {"plot_type": "list"})
            assert r_list.structured_content["count"] == 57
            assert any(r["key"] == "violin" for r in r_list.structured_content["recipes"])

            # Session status spawns the isolated Python child worker, but NOT Origin64.exe
            r_st = await client.call_tool("origin_session", {"action": "status"})
            assert r_st.structured_content["connected"] is False
            assert origin_pids() == before_pids

            # Failing tool returns is_error=True with clean UTF-8 Chinese message
            r_err = await client.call_tool("origin_write_data", {})
            assert r_err.is_error is True
            assert "必须且只能提供" in r_err.content[0].text

            # Resources over wire
            r_cs = await client.read_resource("origin://cheatsheet")
            assert "origin_plot" in r_cs.contents[0].text
            r_rc = await client.read_resource("origin://recipes")
            payload = json.loads(r_rc.contents[0].text)
            assert payload["count"] == 57

    asyncio.run(go())
    assert origin_pids() == before_pids


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_tcp(host: str, port: int, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return
        except OSError as e:
            last_err = e
            time.sleep(0.2)
    raise AssertionError(f"Server on {host}:{port} did not become ready: {last_err}")


def test_streamable_http_wire_serves_tools_without_origin() -> None:
    before_pids = origin_pids()
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "origin_mcp", "--transport", "streamable-http", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_tcp("127.0.0.1", port, timeout=25.0)

        async def go():
            async with Client(f"http://127.0.0.1:{port}/mcp") as client:
                tools = await client.list_tools()
                assert len(tools.tools) == 18
                r = await client.call_tool("origin_plot", {"plot_type": "list", "query": "heatmap"})
                assert r.is_error is False
                assert r.structured_content["count"] >= 2
                r2 = await client.call_tool("origin_search_templates", {"query": "line", "limit": 3})
                assert r2.is_error is False
                assert r2.structured_content["count"] <= 3

        asyncio.run(go())
        assert origin_pids() == before_pids
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
