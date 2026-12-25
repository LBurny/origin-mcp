from __future__ import annotations

import asyncio
import time

import pytest

from origin_mcp.bridge import OriginBridge
from origin_mcp.watchdog import origin_pids


@pytest.mark.integration
def test_out_of_process_bridge_watchdog_dismisses_real_origin_modal() -> None:
    async def scenario() -> None:
        pre_pids = origin_pids()
        bridge = OriginBridge()
        await bridge.start()
        owned_pid = None
        try:
            conn = await bridge.call(
                "session.connect", {"mode": "new", "visible": False}, timeout=120.0
            )
            assert conn["connected"] is True
            owned_pid = conn["origin_pid"]
            assert owned_pid and owned_pid not in pre_pids
            # Bridge learns origin_pid via child event (or fallback from response)
            assert bridge.origin_pid is not None or owned_pid is not None

            t0 = time.monotonic()
            res = await bridge.call(
                "labtalk.exec",
                {"script": 'type -b "MCP_WATCHDOG_CHILD_CANARY_9876";'},
                timeout=25.0,
            )
            elapsed = time.monotonic() - t0
            assert elapsed < 12.0, f"modal call took too long: {elapsed:.2f}s"
            dialogs = res.get("origin_dialogs") or []
            assert any("MCP_WATCHDOG_CHILD_CANARY_9876" in d for d in dialogs), f"dialogs captured: {dialogs}"

            # Subsequent COM calls in child must remain healthy
            res2 = await bridge.call(
                "labtalk.exec",
                {"script": "mc_test_val = 6 * 7;", "return_vars": ["mc_test_val"]},
                timeout=20.0,
            )
            assert res2["executed"] is True
            assert res2["return_vars"]["mc_test_val"] == 42.0
        finally:
            try:
                await bridge.call("session.close_owned", {"confirm": True}, timeout=30.0)
            except Exception:
                pass
            await bridge.aclose()
            await asyncio.to_thread(time.sleep, 2.0)
            leaked = origin_pids() - pre_pids
            if leaked:
                import subprocess

                for lp in leaked:
                    subprocess.run(["powershell.exe", "-NoProfile", "-Command", f"Stop-Process -Id {lp} -Force"], check=False)
            assert not leaked, f"leaked Origin PIDs: {leaked}"

    asyncio.run(scenario())
