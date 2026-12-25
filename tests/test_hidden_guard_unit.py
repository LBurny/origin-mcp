from __future__ import annotations

import threading
import time

import pytest

from origin_mcp import hidden_guard
from origin_mcp.hidden_guard import (
    HiddenOriginGuard,
    OriginWindowSnapshot,
    snapshot_origin_windows,
)


def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_snapshot_selects_origin_frame_and_dialogs(monkeypatch: pytest.MonkeyPatch) -> None:
    windows = [
        (10, "#32770", "Save changes?"),
        (11, "GDI+ Hook Window Class", "GDI+ Window (Origin64.exe)"),
        (12, "Afx:00007FF7:8:0001", "OriginPro 2027 (Administrator)"),
        (13, "Afx:00007FF7:8:0001", "OriginMCP_test.opju - D:\\data\\OriginMCP_test.opju - OriginPro 2027 (Administrator)"),
        (14, "Chrome_WidgetWin_1", "some browser"),
    ]
    monkeypatch.setattr(hidden_guard, "_enumerate_windows_for_pid", lambda pid: windows if pid == 28044 else [])
    snap = snapshot_origin_windows(28044)
    assert snap.main_hwnd == 13
    assert "OriginMCP_test.opju" in snap.main_title
    assert snap.dialog_hwnds == frozenset({10})
    assert snapshot_origin_windows(99999).main_found is False


def test_snapshot_external_change_reason() -> None:
    base = OriginWindowSnapshot(main_hwnd=1, main_title="UNTITLED - OriginPro 2027", dialog_hwnds=frozenset({5}))
    assert base.external_change_reason(base) is None
    assert OriginWindowSnapshot(main_hwnd=1, main_title="A.opju - OriginPro 2027", dialog_hwnds=frozenset({5})).external_change_reason(base) == "main_title_changed"
    assert OriginWindowSnapshot(main_hwnd=1, main_title=base.main_title, dialog_hwnds=frozenset({5, 6})).external_change_reason(base) == "new_dialog"
    assert OriginWindowSnapshot().external_change_reason(base) is None


def test_hidden_origin_guard_detects_title_change_and_ignores_busy_commands() -> None:
    snapshots = [OriginWindowSnapshot(main_hwnd=7, main_title="UNTITLED - OriginPro 2027")]
    monkeypatch_snapshot = lambda _pid: snapshots[0]
    active = threading.Event()
    active.set()
    busy = threading.Event()
    events: list[dict[str, object]] = []
    guard = HiddenOriginGuard(
        pid_getter=lambda: 28044,
        active_getter=active.is_set,
        busy_event=busy,
        on_external_open=events.append,
        snapshot_fn=monkeypatch_snapshot,
        interval=0.01,
    )
    guard.start()
    try:
        time.sleep(0.05)
        assert events == []

        # A title change produced by an MCP command (busy=True) must not auto-show.
        busy.set()
        snapshots[0] = OriginWindowSnapshot(main_hwnd=7, main_title="MCP_OPENED.opju - OriginPro 2027")
        time.sleep(0.05)
        busy.clear()
        time.sleep(0.05)
        assert events == []

        # An external project open while idle changes the title -> request auto-show.
        snapshots[0] = OriginWindowSnapshot(main_hwnd=7, main_title="DOUBLE_CLICKED.opju - OriginPro 2027")
        assert _wait_until(lambda: len(events) == 1)
        assert events[0]["reason"] == "main_title_changed"
        assert events[0]["pid"] == 28044
        assert "DOUBLE_CLICKED.opju" in str(events[0]["title"])

        # A new modal dialog (e.g. save prompt from the external open) also triggers it.
        snapshots[0] = OriginWindowSnapshot(
            main_hwnd=7,
            main_title="DOUBLE_CLICKED.opju - OriginPro 2027",
            dialog_hwnds=frozenset({99}),
        )
        assert _wait_until(lambda: len(events) == 2)
        assert events[1]["reason"] == "new_dialog"
    finally:
        guard.stop()
        guard.join(timeout=2.0)
    assert not guard.is_alive()


def test_hidden_origin_guard_inactive_when_visible() -> None:
    events: list[dict[str, object]] = []
    active = threading.Event()
    snapshots = [OriginWindowSnapshot(main_hwnd=7, main_title="A.opju - OriginPro 2027")]
    guard = HiddenOriginGuard(
        pid_getter=lambda: 28044,
        active_getter=active.is_set,
        busy_event=threading.Event(),
        on_external_open=events.append,
        snapshot_fn=lambda _pid: snapshots[0],
        interval=0.01,
    )
    guard.start()
    try:
        snapshots[0] = OriginWindowSnapshot(main_hwnd=7, main_title="B.opju - OriginPro 2027")
        time.sleep(0.05)
        assert events == []
    finally:
        guard.stop()
        guard.join(timeout=2.0)
