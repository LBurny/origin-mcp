"""Non-blocking modal dialog watchdog for Origin COM automation.

Origin sometimes raises modal `#32770` message boxes (e.g. "注意!") that block COM
calls forever. While a bridge task is executing, this watchdog runs on a separate
helper thread, records any blocking dialog's text, and dismisses it using ONLY
non-blocking PostMessageW calls (never SendMessageW on a possibly hung thread).

It only watches the target Origin process PID and ONLY while active (context
manager / start-stop around a single task), so user-opened dialogs between tool
calls are never touched.
"""

from __future__ import annotations

import ctypes
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass

_WM_GETTEXT = 0x000D
_BM_CLICK = 0x00F5
_SMTO_ABORTIFHUNG = 0x0002
_GWL_STYLE = -16
_GW_OWNER = 4

_user32 = ctypes.WinDLL("user32", use_last_error=True) if hasattr(ctypes, "windll") else None


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    pid: int
    visible: bool
    class_name: str
    text: str = ""
    child_classes: tuple[str, ...] = ()
    is_modal: bool = False


def select_modal_dialogs(windows: list[WindowInfo], target_pid: int | None) -> list[WindowInfo]:
    if target_pid is None:
        return []
    return [w for w in windows if w.pid == target_pid and w.visible and w.class_name == "#32770"]


def _send_gettext(hwnd: int, timeout_ms: int = 120) -> str:
    if _user32 is None:
        return ""
    buf = ctypes.create_unicode_buffer(1024)
    result = ctypes.c_size_t(0)
    _user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t),
    ]
    _user32.SendMessageTimeoutW.restype = ctypes.c_size_t
    ok = _user32.SendMessageTimeoutW(
        wintypes.HWND(hwnd), _WM_GETTEXT, 1024,
        wintypes.LPARAM(ctypes.addressof(buf)), _SMTO_ABORTIFHUNG, timeout_ms,
        ctypes.byref(result),
    )
    return buf.value if ok else ""


def _get_class_name(hwnd: int) -> str:
    if _user32 is None:
        return ""
    buf = ctypes.create_unicode_buffer(64)
    n = _user32.GetClassNameW(wintypes.HWND(hwnd), buf, 64)
    return buf.value if n > 0 else ""


def _norm_caption(text: str) -> str:
    return " ".join(str(text or "").replace("&", "").split()).casefold()


def _child_inventory(hwnd: int, *, max_children: int = 25) -> tuple[str, list[tuple[int, int, str]], list[str]]:
    """Return (static_texts, push_buttons, all_child_class_names).

    Checkboxes/radio buttons ALSO have Win32 class 'Button' -- excluded via BS_TYPEMASK.
    ``all_child_class_names`` includes ALL child classes (even hidden) so progress bars and
    input/list controls are reliably detected.
    """
    if _user32 is None:
        return "", [], []
    texts: list[str] = []
    buttons: list[tuple[int, int, str]] = []
    classes: list[str] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _cb(chwnd, _lp):
        cls = _get_class_name(chwnd)
        classes.append(cls)
        h = int(chwnd)
        if cls == "Button":
            style = int(_user32.GetWindowLongW(wintypes.HWND(h), _GWL_STYLE)) & 0xF
            # Push button types: BS_PUSHBUTTON=0, BS_DEFPUSHBUTTON=1, BS_OWNERDRAW=11
            if style in (0, 1, 11) and _user32.IsWindowVisible(wintypes.HWND(h)):
                cid = int(_user32.GetDlgCtrlID(wintypes.HWND(h)))
                caption = _send_gettext(h, 80)
                buttons.append((h, cid, caption))
        if cls == "Static" and len(texts) < max_children:
            t = _send_gettext(h, 80).strip()
            if t:
                texts.append(t)
        return True

    _user32.EnumChildWindows(wintypes.HWND(hwnd), _cb, 0)
    return "\n".join(texts), buttons, classes


def _child_texts(hwnd: int, *, max_children: int = 25) -> tuple[str, list[tuple[int, int, str]]]:
    t, b, _c = _child_inventory(hwnd, max_children=max_children)
    return t, b


def _list_top_windows(target_pid: int) -> list[WindowInfo]:
    if _user32 is None:
        return []
    raw: list[tuple[int, int]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lp):
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == target_pid:
            raw.append((int(hwnd), int(pid.value)))
        return True

    _user32.EnumWindows(_cb, 0)
    out: list[WindowInfo] = []
    for hwnd, pid in raw:
        cls = _get_class_name(hwnd)
        if cls != "#32770":
            continue
        visible = bool(_user32.IsWindowVisible(wintypes.HWND(hwnd)))
        if not visible:
            continue
        title = _send_gettext(hwnd, 120)
        body, _, child_classes = _child_inventory(hwnd)
        try:
            owner = int(_user32.GetWindow(wintypes.HWND(hwnd), _GW_OWNER) or 0)
        except Exception:
            owner = 0
        is_modal = bool(owner) and not bool(_user32.IsWindowEnabled(wintypes.HWND(owner)))
        out.append(WindowInfo(
            hwnd=hwnd, pid=pid, visible=visible, class_name=cls,
            text=(title + ("\n" + body if body else "")),
            child_classes=tuple(child_classes), is_modal=is_modal,
        ))
    return out


# Conservative, strictly non-destructive dialog policy:
# - NEVER click '否'/'No'/'不保存' (clicking No on a save prompt DISCARDS unsaved Origin data and closes all windows!).
# - NEVER click '是'/'Yes'/'保存'/'创建' on multi-button prompts.
# - NEVER send WM_CLOSE (closing arbitrary dialogs/progress windows aborts running Origin operations).
# - NEVER touch progress-bar windows, input/list/combo/tree dialogs, or non-modal/tool windows.
_CANCEL_CAPTIONS = frozenset({"取消", "cancel", "取消(c)"})
_DEFER_CAPTIONS = frozenset({"稍后提醒我", "稍后提醒", "remind me later", "以后再说"})
_SINGLE_OK_CAPTIONS = frozenset({"确定", "ok", "好"})
_SKIP_INPUT_CLASSES = frozenset({
    "edit", "combobox", "comboboxex32", "listbox", "syslistview32", "systreeview32",
    "systabcontrol32", "richedit20a", "richedit20w", "richedit50w", "scintilla",
})


def choose_safe_dismiss_action(buttons: list[tuple[int, int, str]]) -> tuple[int | None, str]:
    """Return (button_hwnd_or_None, reason); None means DO NOTHING (never WM_CLOSE).

    Only clicks: explicit Cancel ('取消'/'Cancel'), reminder defer ('稍后提醒我'), or a single OK ('确定'/'OK') button.
    Never matches IDCANCEL by numeric id alone because some Origin save prompts put '不保存' on id=2.
    """
    norm_btns = [(h, cid, _norm_caption(cap)) for h, cid, cap in buttons if h]

    for sset in (_CANCEL_CAPTIONS, _DEFER_CAPTIONS):
        for h, _cid, cap in norm_btns:
            if cap in sset:
                return h, f"安全点击非破坏按钮 '{cap}'"

    if len(norm_btns) == 1:
        h, _cid, cap = norm_btns[0]
        if cap in _SINGLE_OK_CAPTIONS:
            return h, f"单按钮提示框，安全点击 '{cap}'"

    return None, "含保存/不保存/是/否等选择按钮或无明确取消按钮"


def _structural_skip_reason(
    child_classes: list[str] | tuple[str, ...],
    is_modal: bool,
) -> str | None:
    """Window-class/modal guards that do not depend on reading button captions."""
    if not is_modal:
        return "跳过（未干预）：非模态或owner未禁用的窗口"
    lower_classes = {str(c).lower() for c in child_classes if c}
    if "msctls_progress32" in lower_classes:
        return "跳过（未干预）：带进度条的进度窗口（不取消正在执行的任务）"
    if lower_classes & _SKIP_INPUT_CLASSES:
        return "跳过（未干预）：含输入/下拉/列表/树等交互控件的窗口"
    return None


def plan_dismiss_action(
    buttons: list[tuple[int, int, str]],
    child_classes: list[str] | tuple[str, ...],
    is_modal: bool,
) -> tuple[str, int | None, str]:
    """Pure planner returning ('click', hwnd, reason) or ('skip', None, reason)."""
    structural_skip = _structural_skip_reason(child_classes, is_modal)
    if structural_skip is not None:
        return "skip", None, structural_skip

    btn_hwnd, reason = choose_safe_dismiss_action(buttons)
    if btn_hwnd is None:
        return "skip", None, f"跳过（未干预）：{reason}，请手动在 Origin 中处理"
    return "click", btn_hwnd, reason


def _dismiss_nonblocking(
    hwnd: int,
    *,
    is_modal: bool = True,
    child_classes: list[str] | tuple[str, ...] | None = None,
) -> str:
    if _user32 is None:
        return "watchdog unavailable"
    cc: list[str]
    if child_classes is not None:
        cc = list(child_classes)
    else:
        _, _, cc = _child_inventory(hwnd)

    structural_skip = _structural_skip_reason(cc, is_modal)
    if structural_skip is not None:
        return structural_skip

    _, buttons = _child_texts(hwnd)
    action, btn_hwnd, reason = plan_dismiss_action(buttons, cc, is_modal)
    if action == "click" and btn_hwnd:
        _user32.PostMessageW.restype = wintypes.BOOL
        _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        # Post ONE non-blocking click to ONE proven-safe button ONLY. Never any other message.
        _user32.PostMessageW(wintypes.HWND(btn_hwnd), _BM_CLICK, 0, 0)
    return reason


@dataclass
class DialogEvent:
    title_line: str
    full_text: str


class DialogWatchdog:
    def __init__(
        self,
        pid: int | None = None,
        *,
        pid_getter: Callable[[], int | None] | None = None,
        interval: float = 0.08,
        active_event: threading.Event | None = None,
    ) -> None:
        self._pid = pid
        self._pid_getter = pid_getter
        self.interval = max(0.03, float(interval))
        self._active_event = active_event
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._events: list[DialogEvent] = []
        self._lock = threading.Lock()
        # hwnd -> (first_seen_monotonic, handled_flag): avoid acting on brand-new windows and never repeat
        self._recent: dict[int, tuple[float, bool]] = {}

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="origin-dialog-watchdog", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=timeout)
        self._thread = None

    def pop_events(self) -> list[str]:
        with self._lock:
            texts = [e.full_text for e in self._events]
            self._events.clear()
            return texts

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self._active_event is not None and not self._active_event.is_set():
                self._stop.wait(self.interval)
                continue
            pid = self._pid
            if pid is None and self._pid_getter is not None:
                try:
                    pid = self._pid_getter()
                except Exception:  # noqa: BLE001
                    pid = None
            if pid:
                try:
                    wins = _list_top_windows(pid)
                    now = time.monotonic()
                    # Prune old hwnd entries older than 120s (also guards Windows hwnd reuse)
                    for old_hwnd in [k for k, (t0, _d) in self._recent.items() if now - t0 > 120.0]:
                        self._recent.pop(old_hwnd, None)
                    for w in select_modal_dialogs(wins, pid):
                        first_seen, handled = self._recent.get(w.hwnd, (now, False))
                        if w.hwnd not in self._recent:
                            self._recent[w.hwnd] = (now, False)
                        if handled or now - first_seen < 0.4:
                            continue
                        # Mark handled immediately so this hwnd is touched at most once
                        self._recent[w.hwnd] = (first_seen, True)
                        txt = w.text.strip() or "(Origin 弹出了模态对话框)"
                        action_desc = _dismiss_nonblocking(w.hwnd, is_modal=w.is_modal, child_classes=list(w.child_classes))
                        tag = "watchdog 安全处理" if ("安全点击" in action_desc) else "watchdog 记录"
                        full = f"{txt}\n[{tag}: {action_desc}]"
                        with self._lock:
                            self._events.append(DialogEvent(title_line=txt.splitlines()[0][:80], full_text=full[:1100]))
                except Exception:  # noqa: BLE001 - watchdog must never crash
                    pass
            self._stop.wait(self.interval)

    def __enter__(self) -> "DialogWatchdog":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()


_PID_SNAPSHOT_LOCK = threading.Lock()


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def _make_kernel32():
    if _user32 is None:
        return None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.Process32NextW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.CloseHandle.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    return k32


_KERNEL32_PRIVATE = _make_kernel32()


def origin_pids() -> set[int]:
    """Return set of running Origin64.exe process IDs via Toolhelp snapshot (thread-safe)."""
    if _KERNEL32_PRIVATE is None:
        return set()
    k32 = _KERNEL32_PRIVATE
    with _PID_SNAPSHOT_LOCK:
        snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            return set()
        pids: set[int] = set()
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            addr = ctypes.addressof(entry)
            ok = k32.Process32FirstW(snap, addr)
            while ok:
                if entry.szExeFile.lower() == "origin64.exe":
                    pids.add(int(entry.th32ProcessID))
                ok = k32.Process32NextW(snap, addr)
        finally:
            k32.CloseHandle(snap)
        return pids
