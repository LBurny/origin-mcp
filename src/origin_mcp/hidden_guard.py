"""Detect external project opens on a hidden Origin window and request an auto-show.

Origin registers as the DDE server for .opju files. While silent mode owns a hidden
Origin instance, double-clicking an .opju hands the open request to that hidden instance,
which loads the project but leaves its window hidden. This guard watches the hidden
instance's top-level window titles (and new modal dialogs) from a background thread and
emits an event when they change while no MCP command is in flight. The parent bridge then
calls `session.action show`, revealing the project to the user.

Win32-only and COM-free: it never touches Origin objects, so it is safe to run in a
thread alongside the COM host loop.
"""
from __future__ import annotations

import ctypes
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class OriginWindowSnapshot:
    main_hwnd: int | None = None
    main_title: str = ""
    dialog_hwnds: frozenset[int] = frozenset()

    @property
    def main_found(self) -> bool:
        return self.main_hwnd is not None

    def external_change_reason(self, baseline: OriginWindowSnapshot) -> str | None:
        if self.main_found and baseline.main_found and self.main_title != baseline.main_title:
            return "main_title_changed"
        new_dialogs = self.dialog_hwnds - baseline.dialog_hwnds
        if new_dialogs:
            return "new_dialog"
        return None


def _enumerate_windows_for_pid(pid: int) -> list[tuple[int, str, str]]:
    if os.name != "nt" or not pid:
        return []
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    results: list[tuple[int, str, str]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lp):  # type: ignore[no-untyped-def]
        wpid = wintypes.DWORD(0)
        if not hwnd:
            return True
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value != pid:
            return True
        cls_buf = ctypes.create_unicode_buffer(256)
        title_buf = ctypes.create_unicode_buffer(1024)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        user32.GetWindowTextW(hwnd, title_buf, 1024)
        results.append((int(hwnd), cls_buf.value, title_buf.value))
        return True

    try:
        user32.EnumWindows(_cb, 0)
    except Exception:
        return []
    return results


def snapshot_origin_windows(pid: int) -> OriginWindowSnapshot:
    """Return the hidden/visible main frame title and modal dialog hwnds for an Origin PID."""
    windows = _enumerate_windows_for_pid(pid)
    main_candidates: list[tuple[int, str]] = []
    dialogs: set[int] = set()
    for hwnd, cls_name, title in windows:
        if cls_name == "#32770":
            dialogs.add(hwnd)
        elif cls_name.startswith("Afx:") and "Origin" in title:
            main_candidates.append((hwnd, title))
    main_hwnd: int | None = None
    main_title = ""
    if main_candidates:
        main_candidates.sort(key=lambda item: ("OriginPro" in item[1], len(item[1])), reverse=True)
        main_hwnd, main_title = main_candidates[0]
    return OriginWindowSnapshot(main_hwnd=main_hwnd, main_title=main_title, dialog_hwnds=frozenset(dialogs))


def origin_window_visible(pid: int) -> bool:
    """Return whether the Origin main frame for `pid` is currently visible."""
    snap = snapshot_origin_windows(pid)
    if not snap.main_hwnd or os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.user32.IsWindowVisible(int(snap.main_hwnd)))
    except Exception:
        return False


def foreground_window() -> int:
    """Return the current foreground window handle (0 when unavailable)."""
    if os.name != "nt":
        return 0
    try:
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def restore_foreground_window(previous_hwnd: int, owner_pid: int) -> bool:
    """Return focus to `previous_hwnd` if hidden Origin `owner_pid` currently holds it."""
    if os.name != "nt" or not previous_hwnd or not owner_pid:
        return False
    try:
        user32 = ctypes.windll.user32
        current = int(user32.GetForegroundWindow() or 0)
        if not current:
            return False
        current_pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(current, ctypes.byref(current_pid))
        if int(current_pid.value) != int(owner_pid):
            return False
        if not user32.IsWindow(int(previous_hwnd)):
            return False
        user32.SetForegroundWindow(int(previous_hwnd))
        return True
    except Exception:
        return False


class ForegroundRestoreGuard(threading.Thread):
    """Undo focus stealing while a hidden Origin starts up.

    Origin's normally launched instance activates its hidden main frame during startup,
    taking foreground from the user's active window. Watch briefly and restore the
    previous foreground window whenever the launched hidden Origin holds focus.
    """

    def __init__(
        self,
        *,
        pid_getter: Callable[[], int | None],
        previous_hwnd: int,
        interval: float = 0.02,
    ) -> None:
        super().__init__(name="origin-foreground-guard", daemon=True)
        self._pid_getter = pid_getter
        self._previous_hwnd = int(previous_hwnd or 0)
        self._interval = interval
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                pid = self._pid_getter()
                if pid and self._previous_hwnd:
                    restore_foreground_window(self._previous_hwnd, int(pid))
            except Exception:
                pass
            self._stop_event.wait(self._interval)


class HiddenOriginGuard(threading.Thread):
    """Background watcher for a hidden owned Origin instance.

    `active_getter` should be true only while the session owns a connected hidden Origin.
    `busy_event` is set by the host worker while it dispatches an MCP command; the guard
    pauses then and re-baselines afterwards so MCP's own open/save operations never trigger
    an auto-show.
    """

    def __init__(
        self,
        *,
        pid_getter: Callable[[], int | None],
        active_getter: Callable[[], bool],
        busy_event: threading.Event,
        on_external_open: Callable[[dict[str, object]], None],
        snapshot_fn: Callable[[int], OriginWindowSnapshot] = snapshot_origin_windows,
        interval: float = 0.35,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(name="origin-hidden-open-guard", daemon=True)
        self._pid_getter = pid_getter
        self._active_getter = active_getter
        self._busy_event = busy_event
        self._on_external_open = on_external_open
        self._snapshot_fn = snapshot_fn
        self._interval = interval
        self._clock = clock
        self._stop_event = threading.Event()
        self._baseline: OriginWindowSnapshot | None = None
        self._paused = False
        self._last_emit = -1e9

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                active = bool(self._active_getter())
                pid = self._pid_getter() if active else None
            except Exception:
                active = False
                pid = None
            if not active or not pid:
                self._baseline = None
                self._paused = False
                self._stop_event.wait(self._interval)
                continue
            if self._busy_event.is_set():
                # An MCP command may legitimately change the title (project open/save):
                # drop the baseline and re-snapshot once the command finishes.
                self._baseline = None
                self._paused = True
                self._stop_event.wait(min(self._interval, 0.1))
                continue
            if self._paused:
                self._baseline = None
                self._paused = False
            try:
                snap = self._snapshot_fn(int(pid))
            except Exception:
                self._stop_event.wait(self._interval)
                continue
            if not snap.main_found:
                self._baseline = None
                self._stop_event.wait(self._interval)
                continue
            if self._baseline is None or not self._baseline.main_found:
                self._baseline = snap
            else:
                reason = snap.external_change_reason(self._baseline)
                if reason is not None:
                    now = self._clock()
                    if now - self._last_emit >= 1.0:
                        self._last_emit = now
                        try:
                            self._on_external_open({
                                "pid": int(pid),
                                "reason": reason,
                                "title": snap.main_title,
                            })
                        except Exception:
                            pass
                        self._baseline = snap
            self._stop_event.wait(self._interval)
