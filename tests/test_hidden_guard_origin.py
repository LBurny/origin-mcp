from __future__ import annotations

import asyncio
import ctypes
import time

import pytest

from origin_mcp.bridge import OriginBridge
from origin_mcp.hidden_guard import snapshot_origin_windows
from origin_mcp.watchdog import origin_pids


@pytest.mark.integration
def test_hidden_origin_auto_shows_after_external_window_title_change() -> None:
    """End-to-end guard test: hidden Origin -> external open changes title -> parent shows it."""

    async def scenario() -> None:
        pre_pids = set(origin_pids())
        if pre_pids:
            pytest.skip(f"pre-existing Origin running (PIDs {sorted(pre_pids)}); skipping hidden auto-show test to avoid interfering")
        bridge = OriginBridge()
        await bridge.start()
        owned_pid: int | None = None
        main_hwnd: int | None = None
        try:
            st = await bridge.call(
                "session.action", {"action": "connect", "mode": "new", "visible": False}, timeout=180.0
            )
            owned_pid = st.get("origin_pid")
            assert st.get("connected") is True and st.get("owned") is True
            assert owned_pid and owned_pid not in pre_pids

            deadline = time.monotonic() + 10.0
            snap = snapshot_origin_windows(owned_pid)
            while time.monotonic() < deadline and not (snap.main_found and snap.main_title):
                await asyncio.sleep(0.2)
                snap = snapshot_origin_windows(owned_pid)
            assert snap.main_found and snap.main_title, "hidden Origin main window was not found"
            main_hwnd = snap.main_hwnd
            assert not ctypes.windll.user32.IsWindowVisible(int(main_hwnd))

            # Let the host-side guard capture its baseline while hidden.
            await asyncio.sleep(1.0)

            # Simulate an external .opju open (DDE double-click) changing the hidden frame title.
            new_title = (
                "OriginMCP_external_click.opju - D:\\tmp\\OriginMCP_external_click.opju"
                " - OriginPro 2027 (Administrator)"
            )
            assert ctypes.windll.user32.SetWindowTextW(int(main_hwnd), new_title), (
                "could not simulate external title change"
            )

            shown = False
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if ctypes.windll.user32.IsWindowVisible(int(main_hwnd)):
                    shown = True
                    break
                await asyncio.sleep(0.2)
            assert shown, "hidden Origin was not auto-shown after external project title change"
        finally:
            if owned_pid is not None:
                try:
                    await bridge.call("session.close_owned", {"confirm": True}, timeout=60.0)
                except Exception:
                    pass
                deadline = time.monotonic() + 20.0
                while time.monotonic() < deadline and owned_pid in origin_pids():
                    await asyncio.sleep(0.5)
            await bridge.aclose()

        await asyncio.sleep(2.0)
        leaked = set(origin_pids()) - pre_pids
        assert not leaked, f"Leaked Origin PIDs: {leaked}"

    asyncio.run(scenario())
