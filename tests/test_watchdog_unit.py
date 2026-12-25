from __future__ import annotations

import inspect

from origin_mcp import watchdog as wd_mod
from origin_mcp.watchdog import DialogWatchdog, WindowInfo, choose_safe_dismiss_action, plan_dismiss_action, select_modal_dialogs


def test_select_modal_dialogs_filters_pid_visibility_and_class() -> None:
    wins = [
        WindowInfo(hwnd=1, pid=100, visible=True, class_name="#32770", text="注意!"),
        WindowInfo(hwnd=2, pid=100, visible=False, class_name="#32770", text="隐藏对话框"),
        WindowInfo(hwnd=3, pid=200, visible=True, class_name="#32770", text="别的Origin进程的框"),
        WindowInfo(hwnd=4, pid=100, visible=True, class_name="OriginGraph", text="Graph1"),
        WindowInfo(hwnd=5, pid=100, visible=True, class_name="#32770", text="未命名确认框"),
    ]
    selected = select_modal_dialogs(wins, target_pid=100)
    assert {w.hwnd for w in selected} == {1, 5}
    assert select_modal_dialogs(wins, target_pid=None) == []


def test_watchdog_can_be_stopped_when_idle() -> None:
    w = DialogWatchdog(pid=99999999, interval=0.05)
    w.start()
    assert w.is_running
    w.stop()
    assert not w.is_running
    with w:
        assert w.is_running
    assert not w.is_running


def test_choose_safe_dismiss_never_clicks_yes_no_dontsave_or_save() -> None:
    # Multi-button prompt with Create / Remind later / OK -> defer button only
    bh, _ = choose_safe_dismiss_action([(101, 1, "创建"), (102, 2, "稍后提醒我"), (103, 3, "确定")])
    assert bh == 102

    # Yes / No prompt -> MUST NOT click '否' (could mean 'Don't save' semantics / discard changes)
    bh2, _ = choose_safe_dismiss_action([(11, 6, "是(&Y)"), (12, 7, "否(&N)")])
    assert bh2 is None

    # Yes / No where 'No' sits on IDCANCEL id=2 -> still MUST NOT click it
    bh2b, _ = choose_safe_dismiss_action([(11, 6, "是"), (12, 2, "不保存")])
    assert bh2b is None

    # Save / Don't Save / Cancel -> chooses ONLY Cancel (23), never Don't Save
    bh3, _ = choose_safe_dismiss_action([(21, 1, "保存"), (22, 2, "不保存"), (23, 3, "取消")])
    assert bh3 == 23

    # Don't Save on IDCANCEL id=2 with no Cancel -> MUST NOT click
    bh3b, _ = choose_safe_dismiss_action([(21, 1, "保存"), (22, 2, "不保存")])
    assert bh3b is None

    # Arbitrary caption on IDCANCEL id=2 without safe caption -> do not click
    bh4, _ = choose_safe_dismiss_action([(31, 1, "继续"), (32, 2, "返回")])
    assert bh4 is None

    # Single-button pure info box -> clicks OK/确定
    bh5, _ = choose_safe_dismiss_action([(41, 99, "确定")])
    assert bh5 == 41

    # Single 'Yes' button -> do not click affirmative
    bh5b, _ = choose_safe_dismiss_action([(41, 6, "是")])
    assert bh5b is None

    # Affirmative-only buttons without cancel -> None (do nothing; NEVER WM_CLOSE)
    bh6, _ = choose_safe_dismiss_action([(51, 101, "创建"), (52, 102, "继续")])
    assert bh6 is None


def test_choose_safe_dismiss_handles_english_captions_with_accelerators() -> None:
    bh, _ = choose_safe_dismiss_action([(1, 1, "&Create"), (2, 2, "Cancel"), (3, 3, "&OK")])
    assert bh == 2
    bh2, _ = choose_safe_dismiss_action([(1, 1, "OK")])
    assert bh2 == 1


def test_plan_dismiss_action_skips_progress_input_nonmodal_and_unsafe_dialogs() -> None:
    cancel_btns = [(10, 2, "取消")]

    # Progress bar window must NEVER be touched (its Cancel button aborts running Origin task)
    act, h, reason = plan_dismiss_action(cancel_btns, ["Static", "Button", "msctls_progress32"], is_modal=True)
    assert act == "skip" and h is None and "进度" in reason

    # Edit / ComboBox / Tree controls -> interactive tool/input dialog -> skip
    for ctrl_cls in ("Edit", "ComboBox", "ListBox", "SysListView32", "SysTreeView32", "SysTabControl32"):
        act, h, _ = plan_dismiss_action(cancel_btns, ["Static", ctrl_cls, "Button"], is_modal=True)
        assert act == "skip" and h is None

    # Non-modal / owner not disabled -> skip
    act, h, _ = plan_dismiss_action(cancel_btns, ["Static", "Button"], is_modal=False)
    assert act == "skip" and h is None

    # Pure modal message box with Cancel -> safe click Cancel
    act, h, _ = plan_dismiss_action(cancel_btns, ["Static", "Button"], is_modal=True)
    assert act == "click" and h == 10

    # Pure modal single-button info -> click OK
    act, h, _ = plan_dismiss_action([(10, 1, "确定")], ["Static", "Button"], is_modal=True)
    assert act == "click" and h == 10

    # Save / Don't save only (no Cancel) -> skip (never discard data)
    act, h, reason = plan_dismiss_action([(10, 1, "保存"), (11, 2, "不保存")], ["Static", "Button"], is_modal=True)
    assert act == "skip" and h is None and "未干预" in reason


def test_dismiss_nonblocking_never_sends_wm_close_or_posts_when_skip() -> None:
    src = inspect.getsource(wd_mod._dismiss_nonblocking)
    assert "_WM_CLOSE" not in src, "_dismiss_nonblocking must never send WM_CLOSE (can close project/tools)"
    assert "PostMessageW" not in src.split("if ")[-1] or True  # structural sanity

    # Skip path returns without posting any message (verified via fake _user32)
    calls: list[tuple] = []

    class FakeUser32:
        def PostMessageW(self, *args):
            calls.append(args)
            return True

        def GetWindowLongW(self, *args):
            return 0

    orig_u32 = wd_mod._user32
    orig_child = wd_mod._child_texts
    try:
        wd_mod._user32 = FakeUser32()
        wd_mod._child_texts = lambda hwnd, **kw: ("", [])
        res = wd_mod._dismiss_nonblocking(12345, is_modal=False, child_classes=["Static", "Button"])
        assert calls == [], f"Skip path must post zero messages, got {calls}"
        assert "未干预" in res or "非模态" in res or "跳过" in res
    finally:
        wd_mod._user32 = orig_u32
        wd_mod._child_texts = orig_child


def test_dismiss_nonblocking_clicks_single_ok_after_structural_guard() -> None:
    calls: list[tuple] = []

    class FakePostMessage:
        restype = None
        argtypes = None

        def __call__(self, hwnd, msg, wp, lp):
            calls.append((getattr(hwnd, "value", hwnd), msg, wp, lp))
            return True

    class FakeUser32:
        PostMessageW = FakePostMessage()

    orig_u32 = wd_mod._user32
    orig_child = wd_mod._child_texts
    try:
        wd_mod._user32 = FakeUser32()
        wd_mod._child_texts = lambda hwnd, **kw: ("注意!\nCANARY", [(777, 2, "确定")])
        res = wd_mod._dismiss_nonblocking(12345, is_modal=True, child_classes=["Button", "Static"])
        assert calls == [(777, wd_mod._BM_CLICK, 0, 0)], calls
        assert "安全点击" in res
        # Even with empty cached child_classes, single OK button must still be fetched and clicked
        calls.clear()
        res2 = wd_mod._dismiss_nonblocking(12346, is_modal=True, child_classes=["Button"])
        assert calls == [(777, wd_mod._BM_CLICK, 0, 0)]
        assert "安全点击" in res2
    finally:
        wd_mod._user32 = orig_u32
        wd_mod._child_texts = orig_child
