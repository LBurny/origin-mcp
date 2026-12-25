"""OriginSession: COM session lifecycle and object resolution.

Lives and runs ONLY inside the Origin host child process (`host_worker`).
Every operation re-resolves worksheets/graphs by name on demand and never caches
long-lived COM page wrappers across commands.
"""

from __future__ import annotations

import logging
import math
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .errors import OriginMcpError
from .formatting import page_slice
from .hidden_guard import (
    ForegroundRestoreGuard,
    HiddenOriginGuard,
    foreground_window,
    origin_window_visible,
    snapshot_origin_windows,
)
from .parsers import column_letter, normalize_designation
from .watchdog import origin_pids

logger = logging.getLogger(__name__)

# Verified against Origin 2027 official _OriginExt COLTYPE_DESIGN_* / COLTYPE_* constants:
# COLTYPE_DESIGN_Y=0, NONE=1, YERR=2, X=3, L(Label)=4, Z=5, XERR=6, GROUP=7
TYPE_CODE_TO_DESIGNATION = {
    0: "Y",
    1: "None",
    2: "YErr",
    3: "X",
    4: "Label",
    5: "Z",
    6: "XErr",
    7: "Group",
}
DESIGNATION_TO_TYPE_CODE = {v: k for k, v in TYPE_CODE_TO_DESIGNATION.items()}

SCALE_NAME_TO_CODE = {
    "linear": 1,
    "log10": 2,
    "probability": 3,
    "probit": 4,
    "reciprocal": 5,
    "offset_reciprocal": 6,
    "logit": 7,
    "ln": 8,
    "log2": 9,
}
SCALE_CODE_TO_NAME = {v: k for k, v in SCALE_NAME_TO_CODE.items()}


def env_flag(name: str, default: bool = True) -> bool:
    """Parse a boolean environment variable (0/false/no/off => False, 1/true/yes/on => True)."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    val = raw.strip().casefold()
    if val in ("0", "false", "no", "off"):
        return False
    if val in ("1", "true", "yes", "on"):
        return True
    return default


def find_origin_executable() -> Path | None:
    """Locate Origin64.exe without launching Origin or touching COM."""
    import winreg  # noqa: PLC0415

    candidates: list[Path] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\OriginLab") as root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                if not sub.lower().startswith("origin "):
                    continue
                for hive_sub in (f"{sub}\\International", sub):
                    try:
                        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"SOFTWARE\OriginLab\{hive_sub}") as k:
                            for value_name in ("Executable Path", "Path"):
                                try:
                                    val, _ = winreg.QueryValueEx(k, value_name)
                                except OSError:
                                    continue
                                if val and str(val).lower().endswith(("origin64.exe", ".exe")):
                                    candidates.append(Path(str(val)))
                                elif val:
                                    candidates.append(Path(str(val)) / "Origin64.exe")
                    except OSError:
                        pass
    except OSError:
        pass
    candidates.extend(sorted(Path(r"C:\Program Files\OriginLab").glob("Origin*/Origin64.exe"), reverse=True))
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _origin_version_registry_key(exe: Path | None) -> str | None:
    """Return the HKCU\\SOFTWARE\\OriginLab\\Origin <ver> subkey for `exe`."""
    import winreg  # noqa: PLC0415

    exe_dir = ""
    if exe is not None:
        try:
            exe_dir = str(Path(exe).parent).rstrip("\\/").casefold()
        except Exception:
            exe_dir = ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\OriginLab") as root:
            fallback: str | None = None
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                if not sub.lower().startswith("origin "):
                    continue
                if fallback is None:
                    fallback = sub
                for hive_sub in (f"{sub}\\International", sub):
                    try:
                        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"SOFTWARE\OriginLab\{hive_sub}") as k:
                            val, _ = winreg.QueryValueEx(k, "Executable Path")
                    except OSError:
                        continue
                    path_str = str(val or "").rstrip("\\/").casefold()
                    if path_str and exe_dir and (
                        path_str == exe_dir or exe_dir.startswith(path_str + "\\") or path_str.startswith(exe_dir + "\\")
                    ):
                        return sub
            return fallback
    except OSError:
        return None


def _begin_no_splash(exe: Path | None) -> tuple[str, str, Any, int] | None:
    """Temporarily set Origin's NoSplash registry value; return state to restore later.

    Normal Origin64.exe launches briefly show a splash dialog on the desktop even with
    STARTUPINFO wShowWindow=SW_HIDE. Origin suppresses it when
    HKCU\\SOFTWARE\\OriginLab\\Origin <ver>\\NoSplash=1; enable that only for our hidden
    launch and restore the previous value once startup finishes.
    """
    import winreg  # noqa: PLC0415

    version_key = _origin_version_registry_key(exe)
    if not version_key:
        return None
    base = rf"SOFTWARE\OriginLab\{version_key}"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as k:
            try:
                old, old_type = winreg.QueryValueEx(k, "NoSplash")
                state: tuple[str, str, Any, int] = ("restore", base, old, old_type)
            except FileNotFoundError:
                state = ("delete", base, None, None)
        if state[0] == "restore" and state[2] == 1 and state[3] == winreg.REG_DWORD:
            return ("noop", base, 1, winreg.REG_DWORD)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as k:
            winreg.SetValueEx(k, "NoSplash", 0, winreg.REG_DWORD, 1)
        return state
    except OSError as exc:
        logger.debug("Cannot disable Origin splash via registry: %s", exc)
        return None


def _end_no_splash(state: tuple[str, str, Any, int] | None) -> None:
    if not state or state[0] == "noop":
        return
    import winreg  # noqa: PLC0415

    kind, base, old, old_type = state
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base, 0, winreg.KEY_SET_VALUE) as k:
            if kind == "restore":
                winreg.SetValueEx(k, "NoSplash", 0, old_type, old)
            elif kind == "delete":
                winreg.DeleteValue(k, "NoSplash")
    except OSError as exc:
        logger.debug("Cannot restore Origin NoSplash setting: %s", exc)


def col_letter(index0: int) -> str:
    return column_letter(index0)


def clean_value(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v) or abs(v) > 1e290:
            return None
        return v
    if isinstance(v, (int, str, bool)):
        return v
    try:
        f = float(v)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except Exception:
        return str(v)


class OriginSession:
    def __init__(
        self,
        default_mode: str = "attach",
        on_pid_change: Callable[[int | None], None] | None = None,
        default_visible: bool = False,
    ) -> None:
        self.mode = default_mode if default_mode in ("attach", "new") else "attach"
        self.owned = False
        self.origin_pid: int | None = None
        self._app: Any = None
        self._last_visible = bool(default_visible)
        self._on_pid_change = on_pid_change
        self._dde_shield_pid: int | None = None
        self._dde_shield_initial_title: str = ""
        self._dde_shield_guard: HiddenOriginGuard | None = None

    # Lazy import helpers so importing this module never touches COM
    def _op(self):
        import originpro as op  # noqa: PLC0415

        return op

    def _po(self):
        from originpro.config import po  # noqa: PLC0415

        return po

    def _emit_pid(self, pid: int | None) -> None:
        self.origin_pid = pid
        if self._on_pid_change is not None:
            try:
                self._on_pid_change(pid)
            except Exception:
                pass

    def _is_connected(self) -> bool:
        # Check our own COM reference directly (never call po.LT_evaluate when po._app may be None,
        # because originpro's APP.__getattr__ silently launches a NEW Origin process in that case).
        app = self._app
        if app is None:
            return False
        # Process-liveness ground truth: if we know the exact Origin PID and it is no longer in the
        # process table, the Origin process has genuinely exited.
        if self.origin_pid is not None:
            try:
                if self.origin_pid not in origin_pids():
                    return False
            except Exception:
                pass
        # Origin is an STA COM server: heavy operations (plotting, merge_graph, rendering) can cause
        # transient RPC_E_CALL_REJECTED / busy errors on COM calls. Retry with short backoff so a single
        # transient hiccup never gets misclassified as 'disconnected' (which used to spawn a new Origin).
        for attempt in range(5):
            try:
                v = app.LT_evaluate("@V")
                if v and float(v) > 8:
                    return True
            except Exception:
                pass
            if attempt < 4:
                time.sleep(0.3)
        return False

    def _disconnect_local(self) -> None:
        try:
            po = self._po()
            if getattr(po, "_app", None) is not None:
                po._app = None
        except Exception:
            pass
        self._app = None

    @staticmethod
    def _exact_pid_via_lt_python(app: Any) -> int | None:
        """Return exact PID of the Origin process owning `app` via Origin's official
        embedded Python bridge (`py.<module>.<func>()` in User Files).

        Runs synchronously (~2ms) inside the target Origin process (`os.getpid()`), so it is
        exact even when multiple Origin processes are running simultaneously. Returns None
        if embedded Python is unavailable (caller falls back to process diff heuristics).
        """
        try:
            uff_raw = app.Path(app.APPPATH_USER)
            if uff_raw:
                uff = Path(str(uff_raw))
                uff.mkdir(parents=True, exist_ok=True)
                helper = uff / "origin_mcp_pid_helper.py"
                code = (
                    '"""Helper for origin-mcp to query exact PID of its attached Origin instance."""\n'
                    "def get_origin_pid()->int:\n"
                    "    import os\n"
                    "    return os.getpid()\n"
                )
                need_write = True
                if helper.exists():
                    try:
                        need_write = helper.read_text(encoding="utf-8", errors="ignore") != code
                    except OSError:
                        need_write = True
                if need_write:
                    tmp = helper.with_name(f"{helper.stem}.{os.getpid()}.tmp")
                    tmp.write_text(code, encoding="utf-8")
                    os.replace(tmp, helper)
            val = app.LT_evaluate("py.origin_mcp_pid_helper.get_origin_pid()")
            if val is not None:
                f = float(val)
                if math.isfinite(f) and f > 0:
                    pid = int(round(f))
                    if pid in origin_pids():
                        return pid
        except Exception:
            return None
        return None

    @staticmethod
    def _wait_ready(app: Any, timeout_sec: float = 90.0) -> None:
        deadline = time.time() + timeout_sec
        last_err: Exception | None = None
        while time.time() < deadline:
            try:
                app.LT_execute("sec -poc")
                v = app.LT_evaluate("@V")
                if v and v > 8:
                    return
            except Exception as exc:  # noqa: BLE001
                last_err = exc
            time.sleep(0.4)
        raise OriginMcpError(
            f"Origin COM 启动/响应超时（{timeout_sec:.0f}s 未就绪）：{last_err}",
            hint="请检查是否有 Origin 启动许可/首次运行弹窗未确认；可先手动启动一次 OriginPro 完成初始化，再试 mode='attach'",
        )

    @staticmethod
    def _close_spawned_origin_window(pid: int) -> None:
        """Best-effort graceful close of an unmodified Origin instance we just launched."""
        try:
            import ctypes  # noqa: PLC0415

            snap = snapshot_origin_windows(pid)
            if snap.main_hwnd:
                ctypes.windll.user32.PostMessageW(int(snap.main_hwnd), 0x0010, 0, 0)  # WM_CLOSE
        except Exception:
            pass

    def _launch_normal_origin_and_attach(self, OriginExt: Any, *, hidden: bool = False) -> tuple[Any, int]:
        """Launch Origin64.exe without `-Embedding` and attach COM to that exact process.

        COM activation (`OriginExt.Application()` / ApplicationSI when none running) starts
        Origin with `-Embedding`; such embedded instances consume the shell's `.opju` DDE
        open requests and silently ignore them, so double-clicking a project appears to do
        nothing. A normally launched Origin responds to DDE opens correctly.
        """
        exe = find_origin_executable()
        if exe is None:
            raise OriginMcpError(
                "找不到 Origin64.exe，无法启动独立 Origin 实例",
                hint="确认 OriginPro 已安装且注册表包含 Executable Path；也可手动启动 Origin 后用 attach 模式",
            )
        startupinfo = None
        splash_state = None
        previous_fg = 0
        if hidden:
            # Avoid a visible window flash when silent mode launches Origin from scratch.
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0  # SW_HIDE
            # SW_HIDE does not suppress Origin's startup splash dialog; NoSplash=1 does.
            splash_state = _begin_no_splash(exe)
            previous_fg = foreground_window()
        try:
            proc = subprocess.Popen(
                [str(exe)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                startupinfo=startupinfo,
            )
        except Exception as exc:  # noqa: BLE001
            _end_no_splash(splash_state)
            raise OriginMcpError(
                f"启动 Origin 失败: {exc}",
                hint="确认 OriginPro 可正常运行；首次启动可能需要确认许可弹窗",
            ) from exc
        pid = int(proc.pid)
        fg_guard = (
            ForegroundRestoreGuard(pid_getter=lambda: pid, previous_hwnd=previous_fg)
            if hidden and previous_fg
            else None
        )
        if fg_guard is not None:
            fg_guard.start()
        deadline = time.time() + 60.0
        try:
            ready = False
            while time.time() < deadline:
                if proc.poll() is not None:
                    raise OriginMcpError(
                        f"Origin 启动后提前退出（exit code={proc.returncode}）",
                        hint="可先手动启动一次 OriginPro 完成初始化/许可确认",
                    )
                snap = snapshot_origin_windows(pid)
                if snap.main_found and " - " in snap.main_title:
                    ready = True
                    _end_no_splash(splash_state)
                    splash_state = None
                    break
                time.sleep(0.25)
            if not ready:
                raise OriginMcpError("Origin 启动超时（60s 内主窗口未就绪）", hint="请检查 Origin 是否弹出许可/恢复提示")
            app = None
            last_err: Exception | str | None = None
            while time.time() < deadline:
                if proc.poll() is not None:
                    raise OriginMcpError(f"Origin 启动后提前退出（exit code={proc.returncode}）")
                try:
                    candidate = OriginExt.ApplicationSI()
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    time.sleep(0.3)
                    continue
                exact = None
                for _ in range(25):
                    exact = self._exact_pid_via_lt_python(candidate)
                    if exact is not None:
                        break
                    time.sleep(0.2)
                if exact is None:
                    # Fallback if the embedded-Python PID probe is unavailable: no Origin was
                    # running before and only our new process is present.
                    if origin_pids() == {pid}:
                        exact = pid
                if exact == pid:
                    app = candidate
                    break
                try:
                    candidate.Exit(True)
                except Exception:
                    pass
                last_err = f"附加到其他 Origin 实例（PID {exact}）"
                time.sleep(0.3)
            if app is None:
                raise OriginMcpError(
                    f"无法附加到新启动的 Origin 实例（PID {pid}）: {last_err}",
                    hint="请关闭多余 Origin 实例后重试",
                )
            return app, pid
        except Exception:
            self._close_spawned_origin_window(pid)
            raise
        finally:
            if fg_guard is not None:
                fg_guard.stop()
                if fg_guard.is_alive():
                    fg_guard.join(timeout=1.0)
            _end_no_splash(splash_state)
            try:
                proc.close()
            except Exception:
                pass

    @staticmethod
    def _show_origin_window(pid: int) -> None:
        try:
            import ctypes  # noqa: PLC0415

            snap = snapshot_origin_windows(pid)
            if snap.main_hwnd:
                hwnd = int(snap.main_hwnd)
                user32 = ctypes.windll.user32
                user32.ShowWindow(hwnd, 5)  # SW_SHOW
                user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def _spawn_hidden_dde_shield(self) -> None:
        """Start a normally-launched hidden Origin after a COM `-Embedding` instance.

        Embedded COM instances silently swallow shell `.opju` DDE opens. A normally launched
        Origin started afterwards becomes the DDE target and reveals projects opened from
        Explorer. It is started with SW_HIDE so no window flashes, and a small guard reveals
        it only when an external project open changes its title.
        """
        exe = find_origin_executable()
        if exe is None:
            logger.warning("Cannot start DDE companion Origin: Origin64.exe not found")
            return
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0  # SW_HIDE: no startup flash in silent/existing sessions
        splash_state = _begin_no_splash(exe)
        previous_fg = foreground_window()
        try:
            proc = subprocess.Popen(
                [str(exe)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                startupinfo=startupinfo,
            )
        except Exception as exc:  # noqa: BLE001
            _end_no_splash(splash_state)
            logger.warning("Cannot start DDE companion Origin: %s", exc)
            return
        pid = int(proc.pid)
        fg_guard = (
            ForegroundRestoreGuard(pid_getter=lambda: pid, previous_hwnd=previous_fg)
            if previous_fg
            else None
        )
        if fg_guard is not None:
            fg_guard.start()
        initial_title = ""
        deadline = time.time() + 30.0
        try:
            while time.time() < deadline:
                if proc.poll() is not None:
                    logger.warning("DDE companion Origin exited early (code=%s)", proc.returncode)
                    return
                snap = snapshot_origin_windows(pid)
                if snap.main_found and " - " in snap.main_title:
                    initial_title = snap.main_title
                    _end_no_splash(splash_state)
                    splash_state = None
                    break
                time.sleep(0.25)
            else:
                self._close_spawned_origin_window(pid)
                logger.warning("DDE companion Origin did not become ready in time")
                return
        finally:
            if fg_guard is not None:
                fg_guard.stop()
                if fg_guard.is_alive():
                    fg_guard.join(timeout=1.0)
            _end_no_splash(splash_state)
            try:
                proc.close()
            except Exception:
                pass
        self._dde_shield_pid = pid
        self._dde_shield_initial_title = initial_title
        guard = HiddenOriginGuard(
            pid_getter=lambda: self._dde_shield_pid,
            active_getter=lambda p=pid: bool(
                self._dde_shield_pid == p and p in origin_pids() and not origin_window_visible(p)
            ),
            busy_event=threading.Event(),
            on_external_open=lambda _info, p=pid: self._show_origin_window(p),
            interval=0.3,
        )
        self._dde_shield_guard = guard
        guard.start()

    def _cleanup_dde_shield(self) -> None:
        guard = getattr(self, "_dde_shield_guard", None)
        if guard is not None:
            guard.stop()
            if guard.is_alive():
                guard.join(timeout=1.5)
            self._dde_shield_guard = None
        pid = getattr(self, "_dde_shield_pid", None)
        initial_title = getattr(self, "_dde_shield_initial_title", "")
        self._dde_shield_pid = None
        self._dde_shield_initial_title = ""
        if not pid or pid not in origin_pids():
            return
        snap = snapshot_origin_windows(pid)
        if not snap.main_hwnd:
            return
        if origin_window_visible(pid):
            # A project was opened here by the user; leave this Origin running.
            logger.info("Leaving visible companion Origin PID %s running", pid)
            return
        if snap.main_title != initial_title and "UNTITLED" not in snap.main_title.upper():
            # Project loaded while still hidden: reveal it rather than discarding work.
            self._show_origin_window(pid)
            logger.info("Showing companion Origin PID %s with an opened project", pid)
            return
        try:
            import ctypes  # noqa: PLC0415

            ctypes.windll.user32.PostMessageW(int(snap.main_hwnd), 0x0010, 0, 0)  # WM_CLOSE
        except Exception:
            return
        deadline = time.time() + 2.0
        while time.time() < deadline and pid in origin_pids():
            time.sleep(0.1)

    def connect(self, mode: str | None = None, visible: bool | None = None) -> dict[str, Any]:
        target_mode = mode or self.mode
        if target_mode not in ("attach", "new"):
            raise OriginMcpError(f"未知连接模式 '{target_mode}'", hint="mode 只能是 'attach'（优先附加已开 Origin）或 'new'（新建独立实例）")
        vis = self._last_visible if visible is None else bool(visible)
        self._last_visible = vis

        if self._is_connected():
            if target_mode == self.mode:
                try:
                    self._apply_visible(vis)
                except Exception:
                    pass
                return self.status()
            self.detach()
        elif self._app is not None:
            # Stale/unresponsive COM handle from an earlier session: release our proxy only
            # (bReleaseOnly=True -> never closes the Origin GUI process).
            old_app = self._app
            self._disconnect_local()
            try:
                old_app.Exit(True)
            except Exception:
                pass

        import OriginExt  # noqa: PLC0415

        before = origin_pids()
        launched_normal = False
        used_com_embedding = False
        launched_pid: int | None = None
        try:
            if target_mode == "attach" and before:
                app = OriginExt.ApplicationSI()
            elif target_mode == "attach" or not before:
                # No Origin is running (or we need a dedicated new one while none exists):
                # launch Origin64.exe normally instead of letting COM activation start it with
                # `-Embedding`. Embedded instances swallow shell .opju DDE opens (double-click)
                # while running, so a normally-launched instance keeps double-click working.
                app, launched_pid = self._launch_normal_origin_and_attach(OriginExt, hidden=not vis)
                launched_normal = True
            else:
                # mode='new' while another Origin is already running: COM activation is the only
                # way to create a dedicated instance that does not attach to the user's Origin.
                app = OriginExt.Application()
                used_com_embedding = True
        except OriginMcpError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise OriginMcpError(
                f"创建 Origin COM 对象失败: {exc}",
                hint="确认本机已安装 OriginPro 且 COM 注册正常（Origin 2021 及以上）",
            ) from exc

        try:
            self._wait_ready(app)
        except Exception:
            try:
                app.Exit(False if (target_mode == "new" or launched_normal) else True)
            except Exception:
                pass
            raise

        after = origin_pids()
        new_pids = sorted(after - before)
        exact_pid = self._exact_pid_via_lt_python(app)
        if launched_normal and launched_pid is not None:
            if exact_pid is not None and exact_pid != launched_pid:
                try:
                    app.Exit(True)
                except Exception:
                    pass
                raise OriginMcpError(
                    f"附加到意外的 Origin 实例（PID {exact_pid}，期望 {launched_pid}）",
                    hint="已有其他 Origin 实例干扰单实例附加；请关闭多余 Origin 后重试",
                )
            if exact_pid is None and launched_pid in new_pids:
                exact_pid = launched_pid
        pid = exact_pid if exact_pid is not None else self._pick_origin_pid(after, new_pids)

        from originpro.config import po  # noqa: PLC0415

        po._app = app
        self._app = app
        self.mode = target_mode
        self.owned = (target_mode == "new") or launched_normal
        self._emit_pid(pid)

        try:
            self._apply_visible(vis)
        except Exception:
            pass

        if used_com_embedding:
            # COM `-Embedding` swallows shell DDE opens; launch a normal companion Origin
            # afterwards so double-clicking .opju still reveals the project.
            self._spawn_hidden_dde_shield()

        return self.status()

    @staticmethod
    def _pick_origin_pid(after_pids: set[int], new_pids: list[int]) -> int | None:
        if new_pids:
            return new_pids[0]
        if len(after_pids) == 1:
            return next(iter(after_pids))
        # Multiple pre-existing Origin processes: pick the one owning a foreground/titled main window
        import ctypes

        user32 = ctypes.windll.user32
        candidates: list[int] = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in after_pids:
                buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                if "Origin" in buf.value and "201" not in buf.value[:3]:
                    candidates.append(int(pid.value))
            return True

        try:
            user32.EnumWindows(_cb, 0)
            fg = user32.GetForegroundWindow()
            if fg:
                fg_pid = ctypes.c_ulong(0)
                user32.GetWindowThreadProcessId(fg, ctypes.byref(fg_pid))
                if fg_pid.value in candidates:
                    return int(fg_pid.value)
        except Exception:
            pass
        if candidates:
            return candidates[0]
        return sorted(after_pids)[0] if after_pids else None

    def _apply_visible(self, visible: bool) -> None:
        """Apply visibility to the current COM app without re-checking/connecting."""
        op = self._op()
        op.set_show(bool(visible))
        self._last_visible = bool(visible)
        # Bring main window to front when showing for interactive work
        if visible and self._app is not None:
            try:
                self._app.Visible = 1
            except Exception:
                pass

    def set_visible(self, visible: bool) -> dict[str, Any]:
        self.ensure_connected()
        self._apply_visible(bool(visible))
        return {"connected": True, "visible": self._op().get_show()}

    def ensure_connected(self) -> None:
        if self._ensure_fn_override():
            return
        if self._is_connected():
            return
        # Never silently switch to a brand-new Origin instance while the session's Origin process is
        # still alive: doing so abandons the user's current project/graphs and leaks Origin processes.
        # Only auto-reconnect when the original Origin process has genuinely exited (or PID unknown).
        if self.origin_pid is not None:
            try:
                alive = origin_pids()
            except Exception:
                alive = set()
            if self.origin_pid in alive:
                raise OriginMcpError(
                    f"Origin 进程（PID {self.origin_pid}）仍在运行，但 COM 暂时无响应或正忙；为保护当前工程，未重连或新建 Origin 实例。",
                    hint="请检查该 Origin 窗口是否有弹窗或正在执行耗时操作，稍后重试工具调用，或用 origin_session(action='attach') 手动重新附加。",
                )
        self.connect(mode=self.mode, visible=self._last_visible)

    def _ensure_fn_override(self) -> bool:
        fn = getattr(self, "_ensure_fn", None)
        if callable(fn):
            fn()
            return True
        return False

    def _owned_window_actually_hidden(self) -> bool:
        """True if our owned Origin process has no visible main window.

        Protects against closing an Origin whose window was revealed by an external `.opju`
        DDE open before session visibility state caught up.
        """
        pid = self.origin_pid
        if not pid:
            return True
        try:
            if pid not in origin_pids():
                return True
            return not origin_window_visible(pid)
        except Exception:
            return True

    def detach(self) -> dict[str, Any]:
        # An owned hidden instance has no visible window the user could inspect or close;
        # detaching it would only leak an invisible Origin process, so close it cleanly.
        if self.owned and not self._last_visible and self._app is not None and self._owned_window_actually_hidden():
            try:
                self.close_owned(confirm=True)
                return {
                    "connected": False,
                    "origin_closed": True,
                    "closed_owned_origin": True,
                    "message": "已断开连接并关闭本服务创建的隐藏 Origin 实例；用户自己的 Origin 不受影响。",
                }
            except Exception:
                pass
        try:
            po = self._po()
            if getattr(po, "_app", None) is not None:
                po.Exit(True)  # releaseonly=True: detach COM without closing Origin
        except Exception:
            pass
        self._app = None
        self._cleanup_dde_shield()
        self._emit_pid(None)
        return {"connected": False, "origin_closed": False, "message": "已断开与 Origin 的连接；Origin 窗口和其中的图保持原样。"}

    def close_owned(self, confirm: bool = False) -> dict[str, Any]:
        if not confirm:
            raise OriginMcpError("close_owned 需要显式传 confirm=True 确认", hint="只有确实要关闭本服务自己启动的 Origin 实例时才传 confirm=True")
        if not self.owned or self._app is None:
            raise OriginMcpError(
                "拒绝关闭：当前连接的 Origin 不是由本服务创建的独立实例",
                hint="如需断开连接请用 origin_session(action='detach')，它会释放连接但保留你的 Origin 和所有图",
            )
        app = self._app
        self._disconnect_local()
        self.owned = False
        try:
            # This is an explicit caller-confirmed close of our OWN dedicated instance:
            # suppress any 'save changes?' modal prompt so closing never hangs.
            try:
                app.PutIsModified(False)
            except Exception:
                pass
            try:
                app.PutCanClose(True)
            except Exception:
                pass
            app.Exit(False)
        except Exception:
            pass
        finally:
            self._cleanup_dde_shield()
        self._emit_pid(None)
        time.sleep(1.0)
        return {"connected": False, "closed_owned_origin": True}

    def shutdown_cleanup(self) -> None:
        """Called on child process shutdown.

        Attached or visible Origin windows are detached and left untouched (never close the
        user's Origin). An owned hidden instance (silent mode) has no visible window for the
        user to inspect or close, so close it cleanly to avoid leaving an invisible orphan.
        """
        self._cleanup_dde_shield()
        if self.owned and not self._last_visible and self._app is not None and self._owned_window_actually_hidden():
            try:
                self.close_owned(confirm=True)
                return
            except Exception:
                pass
        try:
            self.detach()
        except Exception:
            pass

    def status(self) -> dict[str, Any]:
        connected = self._is_connected()
        out: dict[str, Any] = {
            "connected": connected,
            "mode": self.mode,
            "owned": self.owned,
            "origin_pid": self.origin_pid if connected else None,
        }
        if not connected:
            return out
        op = self._op()
        po = self._po()
        out.update(
            {
                "visible": bool(op.get_show()),
                "origin_version": float(op.lt_float("@V")),
                "user_files_dir": op.path("u"),
                "exe_dir": op.path("e"),
            }
        )
        try:
            out["is_modified"] = bool(self._app.GetIsModified()) if self._app is not None else bool(po.IsModified)
        except Exception:
            try:
                out["is_modified"] = bool(op.lt_int("page.modified"))
            except Exception:
                out["is_modified"] = None
        try:
            out["project_name"] = self._app.GetProjectName() if self._app is not None else ""
        except Exception:
            out["project_name"] = ""
        try:
            out["project_dir"] = op.path("p")
        except Exception:
            out["project_dir"] = ""
        try:
            out["window_counts"] = {
                "workbooks": self.collection_count(po.GetWorksheetPages()),
                "matrices": self.collection_count(po.GetMatrixPages()),
                "graphs": self.collection_count(po.GetGraphPages()),
            }
        except Exception:
            out["window_counts"] = {}
        return out

    # ----- Object resolution helpers -----

    @staticmethod
    def collection_count(col: Any) -> int:
        """Collection size via GetCount() (never COM IEnumVARIANT iteration)."""
        try:
            return max(0, int(col.GetCount()))
        except Exception:
            pass
        try:
            return max(0, int(col.Count))
        except Exception:
            return 0

    @classmethod
    def collection_items(cls, col: Any) -> list[Any]:
        """Direct-index collection items via GetCount() + col[i].

        Origin's IEnumVARIANT-based iterators (for x in col, op.pages(), plot_list())
        crash intermittently inside ok.dll CCOMCollectionBaseEnum::Next when re-entered
        during Origin's OnIdle message pump. Indexed access never touches IEnumVARIANT.
        """
        n = cls.collection_count(col)
        out: list[Any] = []
        for i in range(n):
            try:
                item = col[i]
            except Exception:
                continue
            if item is not None:
                out.append(item)
        return out

    @staticmethod
    def indexed_layers(gp: Any) -> list[Any]:
        n = OriginSession.layer_count(gp)
        out = []
        for i in range(n):
            try:
                out.append(gp[i])
            except Exception:
                pass
        return out

    @staticmethod
    def indexed_plots(gl: Any) -> list[Any]:
        """Direct-index DataPlots list (replaces GLayer.plot_list which iterates via IEnumVARIANT)."""
        from originpro.graph import Plot  # noqa: PLC0415

        col = gl.obj.DataPlots
        n = int(col.GetCount())
        out = []
        for i in range(n):
            try:
                dp = col[i]
            except Exception:
                continue
            if dp is not None:
                out.append(Plot(dp, gl.obj))
        return out

    @staticmethod
    def layer_count(gp: Any) -> int:
        # Official GPage.__len__ uses obj.Layers.GetCount(); int(COM Layers collection) can return 0.
        try:
            return max(0, int(gp.obj.Layers.GetCount()))
        except Exception:
            pass
        try:
            return max(0, int(len(gp)))
        except Exception:
            pass
        return 1

    def _open_names_summary(self) -> str:
        po = self._po()
        graphs = [p.GetName() for p in self.collection_items(po.GetGraphPages())][:15]
        books = [p.GetName() for p in self.collection_items(po.GetWorksheetPages())][:10]
        return f"当前打开的图: {graphs or '无'}；工作簿: {books or '无'}"

    def _find_sheet_in_book(self, op: Any, book_name: str, part: str):
        """Resolve sheet inside a workbook by short name first, then by 1-based sheet index.

        Note: WSheet.lt_range(False) returns '[Book]{GetIndex()+1}' (1-based position, NOT short name),
        while po.FindWorksheet treats 'part' after ']' primarily as sheet short name.
        """
        part_clean = part.strip().rstrip("!").strip()
        book_clean = book_name.strip().strip("[]")
        if not book_clean:
            return op.find_sheet("w", part_clean) if part_clean else None
        wks = op.find_sheet("w", f"[{book_clean}]{part_clean}") if part_clean else None
        if wks is None and part_clean and not part_clean.isdigit():
            # Try Book!part form
            wks = op.find_sheet("w", f"{book_clean}!{part_clean}")
        if wks is None and part_clean.isdigit():
            wb = op.find_book("w", book_clean)
            if wb is not None:
                idx1 = int(part_clean)
                try:
                    n_sheets = int(wb.obj.Layers.GetCount())
                except Exception:
                    n_sheets = 0
                if 1 <= idx1 <= n_sheets:
                    try:
                        return wb[idx1 - 1]
                    except Exception:
                        return None
        return wks

    def resolve_sheet(self, ref: str | None = None, sheet: str | int | None = None):
        self.ensure_connected()
        op = self._op()
        wks = None
        if ref is None and sheet is None:
            wks = op.find_sheet("w")
            if wks is None:
                raise OriginMcpError(
                    "当前没有活动的工作表",
                    hint="先调用 origin_import_file 或 origin_write_data 导入数据，或显式传 sheet='[Book1]1'",
                )
        elif ref is not None and sheet is not None:
            ref_s = str(ref).strip()
            if ref_s.startswith("[") and "]" in ref_s:
                book_ref = ref_s[1:ref_s.index("]")]
            elif "!" in ref_s:
                book_ref = ref_s.split("!")[0]
            else:
                book_ref = ref_s.strip("[]")
            sheet_part = f"{int(sheet)}" if isinstance(sheet, int) and not isinstance(sheet, bool) else str(sheet).strip()
            wks = self._find_sheet_in_book(op, book_ref, sheet_part)
        else:
            key = str(ref if ref is not None else sheet).strip()
            if key.startswith("[") and "]" in key:
                b_part = key[1:key.index("]")]
                s_part = key[key.index("]") + 1:].rstrip("!").strip()
                wks = op.find_sheet("w", key)
                if wks is None and s_part:
                    wks = self._find_sheet_in_book(op, b_part, s_part)
            elif "!" in key:
                b_part, s_part = key.split("!", 1)
                wks = self._find_sheet_in_book(op, b_part, s_part)
            else:
                wks = op.find_sheet("w", key)
                if wks is None:
                    # Maybe a bare book short/long name: return its active sheet via find_book
                    wb = op.find_book("w", key)
                    if wb is not None:
                        try:
                            wks = wb[0]
                        except Exception:
                            wks = None

        if wks is None:
            raise OriginMcpError(
                f"找不到工作表 '{ref or sheet}'。{self._open_names_summary()}",
                hint="可用 origin_list_windows(kind='workbook') 列出工作簿，或 origin_inspect 确认 sheet_ref（形如 '[Book1]1'）",
            )
        return wks

    def resolve_matrix(self, ref: str | None = None):
        self.ensure_connected()
        op = self._op()
        ms = op.find_sheet("m") if not ref else op.find_sheet("m", str(ref))
        if ms is None:
            po = self._po()
            mats = [p.GetName() for p in self.collection_items(po.GetMatrixPages())][:15]
            raise OriginMcpError(
                f"找不到矩阵工作表 '{ref or 'active'}'（当前矩阵簿: {mats or '无'}）",
                hint="先用 origin_write_matrix 写入矩阵数据，或用 origin_list_windows(kind='matrix') 查看矩阵簿名称",
            )
        return ms

    def resolve_graph(self, name: str | None = "active"):
        self.ensure_connected()
        op = self._op()
        gp = op.find_graph("") if (name is None or str(name).casefold() in ("active", "")) else op.find_graph(str(name))
        if gp is None:
            po = self._po()
            graphs = [p.GetName() for p in self.collection_items(po.GetGraphPages())][:20]
            raise OriginMcpError(
                f"找不到图窗口 '{name or 'active'}'。当前打开的图: {graphs or '无'}",
                hint="可传 graph_name='active' 使用当前活动图，或用 origin_list_windows(kind='graph') 查看图名",
            )
        return gp

    def resolve_layer(self, gp: Any, layer: int | str = 1):
        n = self.layer_count(gp)
        if isinstance(layer, str) and layer.casefold() == "active":
            idx0 = 0
        else:
            try:
                li = int(layer)
            except (TypeError, ValueError) as exc:
                raise OriginMcpError(f"无效的图层编号: {layer}", hint="layer 传 1 基整数（第 1 层为 1）") from exc
            if li < 1 or li > n:
                raise OriginMcpError(
                    f"图层 {li} 不存在：图 '{gp.name}' 当前共有 {n} 个图层",
                    hint="用 origin_inspect(target='graph', name=...) 查看图层编号",
                )
            idx0 = li - 1
        return gp[idx0]

    def designation_of(self, wks: Any, col0: int) -> str:
        try:
            code = int(wks.obj[col0].GetType())
        except Exception:
            code = -1
        return TYPE_CODE_TO_DESIGNATION.get(code, f"Type{code}")

    def set_col_designation(self, wks: Any, col0: int, designation: str) -> None:
        norm = normalize_designation(designation)
        code = DESIGNATION_TO_TYPE_CODE[norm]
        wks.obj[col0].PutType(code)

    def resolve_col(self, wks: Any, ref: int | str, *, allow_row_number: bool = False) -> int | str:
        ncols = int(wks.cols)
        if isinstance(ref, bool):
            raise OriginMcpError("列引用不能是布尔值", hint="整数列号从 1 开始（1=A列），或用列名 'A'/'Intensity'")
        if isinstance(ref, int):
            if ref < 1 or ref > ncols:
                raise OriginMcpError(
                    f"列号 {ref} 超出范围（当前工作表 {self._safe_sheet_ref(wks)} 有 {ncols} 列，列号从 1 开始）",
                    hint="整数 1 表示 A 列、2 表示 B 列；也可用列字母如 'A'、'B' 或长名。可先用 origin_inspect 查看列",
                )
            return ref - 1
        if not isinstance(ref, str):
            raise OriginMcpError(f"列引用类型无效: {type(ref).__name__}", hint="传整数列号（1基）或列名/字母字符串")
        s = ref.strip()
        if not s:
            raise OriginMcpError("列引用为空字符串", hint="传列字母（如 'B'）或 1 基列号")
        if s == "#":
            if allow_row_number:
                return "#"
            raise OriginMcpError("此处不支持 '#' 行号引用", hint="只有 x 映射支持 '#' 表示行号")
        idx = wks._col_index(s)
        if idx is not None and int(idx) >= 0:
            return int(idx)
        if s.isdigit():
            return self.resolve_col(wks, int(s), allow_row_number=False)
        avail = ", ".join(f"{column_letter(i)}({wks.get_label(i, 'L') or '-'})" for i in range(min(ncols, 40)))
        raise OriginMcpError(
            f"列 '{s}' 在工作表 {self._safe_sheet_ref(wks)} 中不存在（共 {ncols} 列）。部分可用列: {avail}",
            hint="确认列字母/短名/长名拼写，或用 origin_inspect(target='worksheet', name=...) 查看全部列",
        )

    @staticmethod
    def _safe_sheet_ref(wks: Any) -> str:
        try:
            return wks.lt_range(False)
        except Exception:
            return str(wks)

    def resolve_opt_col(self, wks: Any, ref: int | str | None, *, allow_row_number: bool = False) -> int | str:
        if ref is None or ref == "":
            return -1
        return self.resolve_col(wks, ref, allow_row_number=allow_row_number)

    def resolve_y_list(self, wks: Any, y_spec: Any) -> list[int | str]:
        if y_spec is None:
            ys = [i for i in range(int(wks.cols)) if self.designation_of(wks, i) == "Y"]
            if not ys:
                ys = [i for i in range(int(wks.cols)) if self.designation_of(wks, i) not in ("X", "YErr", "XErr", "Label", "Group")]
            if not ys and int(wks.cols) > 0:
                ys = [0]
            return ys
        if isinstance(y_spec, (list, tuple)):
            if not y_spec:
                raise OriginMcpError("y 列列表为空", hint="提供至少一个 Y 列引用，如 ['B','C']")
            return [self.resolve_col(wks, v) for v in y_spec]
        return [self.resolve_col(wks, y_spec)]

    def col_summary(self, wks: Any, max_cols: int = 60, cols0: list[int] | None = None) -> list[dict[str, Any]]:
        ncols_total = int(wks.cols)
        if cols0 is not None:
            indices = [int(i) for i in cols0 if 0 <= int(i) < ncols_total][: max(1, max_cols)]
        else:
            indices = list(range(min(ncols_total, max(1, max_cols))))
        items: list[dict[str, Any]] = []
        for i in indices:
            try:
                lname = wks.get_label(i, "L") or ""
            except Exception:
                lname = ""
            try:
                units = wks.get_label(i, "U") or ""
            except Exception:
                units = ""
            try:
                comments = wks.get_label(i, "C") or ""
            except Exception:
                comments = ""
            try:
                type_code = int(wks.obj[i].GetType())
            except Exception:
                type_code = -1
            items.append(
                {
                    "col_index": i,
                    "col_num": i + 1,
                    "col": column_letter(i),
                    "long_name": str(lname),
                    "units": str(units),
                    "comments": str(comments),
                    "designation": self.designation_of(wks, i),
                    "type_code": type_code,
                }
            )
        return items

    def _sheet_names_for_book_obj(self, wb: Any) -> list[str]:
        """Return short names of all worksheets in a WBook via indexed Layers (never IEnumVARIANT)."""
        try:
            layers = wb.obj.Layers
            n = OriginSession.collection_count(layers)
            names: list[str] = []
            for i in range(n):
                item = layers[i]
                if item is None:
                    continue
                nm = item.GetName() if hasattr(item, "GetName") else getattr(item, "Name", None)
                if nm:
                    names.append(str(nm))
            if names:
                return names
        except Exception:
            pass
        out: list[str] = []
        try:
            cnt = self._page_layers_len(wb.obj)
            for i in range(cnt):
                try:
                    out.append(str(wb[i].name))
                except Exception:
                    continue
        except Exception:
            pass
        return out

    def list_windows(self, kind: str = "all", limit: int = 50, offset: int = 0) -> dict[str, Any]:
        self.ensure_connected()
        from originpro.graph import GPage  # noqa: PLC0415
        from originpro.matrix import MBook  # noqa: PLC0415
        from originpro.worksheet import WBook  # noqa: PLC0415

        po = self._po()
        items: list[dict[str, Any]] = []
        k = (kind or "all").casefold()

        if k in ("all", "workbook", "w", "graph", "g", "matrix", "m"):
            pass
        if k in ("all", "workbook", "w"):
            for p in self.collection_items(po.GetWorksheetPages()):
                wb = WBook(p)
                try:
                    snames = self._sheet_names_for_book_obj(wb)
                except Exception:
                    snames = []
                items.append({
                    "type": "workbook",
                    "name": p.GetName(),
                    "long_name": wb.lname or "",
                    "sheets": self._page_layers_len(p),
                    "sheet_names": snames,
                })
        if k in ("all", "matrix", "m"):
            for p in self.collection_items(po.GetMatrixPages()):
                mb = MBook(p)
                items.append({"type": "matrix", "name": p.GetName(), "long_name": mb.lname or "", "sheets": self._page_layers_len(p)})
        if k in ("all", "graph", "g"):
            for p in self.collection_items(po.GetGraphPages()):
                gp = GPage(p)
                items.append({"type": "graph", "name": p.GetName(), "long_name": gp.lname or "", "layers": self.layer_count(gp)})
        return page_slice(items, offset=offset, limit=limit, key="items")

    @staticmethod
    def _page_layers_len(page_obj: Any) -> int:
        try:
            col = page_obj.Layers
            if isinstance(col, int):
                return col
            return max(1, OriginSession.collection_count(col))
        except Exception:
            return 1

    def inspect_target(
        self,
        target: str = "graph",
        name: str = "",
        layer: int | None = None,
        sample_rows: int = 5,
        max_items: int = 200,
    ) -> dict[str, Any]:
        self.ensure_connected()
        t = (target or "graph").casefold()
        sample_rows = max(0, min(int(sample_rows), 200))
        max_items = max(1, min(int(max_items), 1000))

        if t == "worksheet":
            wks = self.resolve_sheet(name or None)
            return self._inspect_worksheet(wks, sample_rows, max_items)
        if t == "matrix":
            ms = self.resolve_matrix(name or None)
            return self._inspect_matrix(ms)
        if t == "graph":
            gp = self.resolve_graph(name or "active")
            return self._inspect_graph(gp, layer, max_items)
        raise OriginMcpError(f"inspect target 无效: '{target}'", hint="target 只能是 'graph'、'worksheet' 或 'matrix'")

    def _inspect_worksheet(self, wks: Any, sample_rows: int, max_items: int) -> dict[str, Any]:
        ncols = int(wks.cols)
        nrows = int(wks.rows)
        cols = self.col_summary(wks, max_cols=min(ncols, max_items))
        preview = []
        col_lists = {}
        shown_cols = min(ncols, 20)
        k = min(sample_rows, nrows)
        for i in range(shown_cols):
            try:
                col_lists[i] = wks.to_list(i)
            except Exception:
                col_lists[i] = []
        for r in range(k):
            row_d: dict[str, Any] = {}
            for i in range(shown_cols):
                vals = col_lists.get(i, [])
                row_d[column_letter(i)] = clean_value(vals[r]) if r < len(vals) else None
            preview.append(row_d)
        col_lists.clear()
        try:
            sheet_names = self._sheet_names_for_book_obj(wks.get_book())
        except Exception:
            sheet_names = []
        ref = self._safe_sheet_ref(wks)
        notes: list[str] = []
        if ncols > len(cols):
            notes.append(f"columns 仅列出前 {len(cols)}/{ncols} 列（调大 max_items 或分批查看）")
        if ncols > shown_cols:
            notes.append(f"preview 每行仅含前 {shown_cols}/{ncols} 列")
        if nrows > k:
            notes.append(f"preview 仅显示前 {k}/{nrows} 行")
        out: dict[str, Any] = {
            "sheet_ref": ref,
            "book_name": wks.get_book().name,
            "sheet_name": wks.name,
            "n_cols": ncols,
            "n_rows": nrows,
            "columns": cols,
            "columns_shown": len(cols),
            "has_more_columns": ncols > len(cols),
            "preview_cols_shown": shown_cols,
            "has_more_cols": ncols > shown_cols,
            "sheet_names": sheet_names,
            "preview": preview,
        }
        if notes:
            out["note"] = "；".join(notes) + "。读取指定列/后续行请用 origin_sheet_ops(action='read', sheet_ref=..., cols=[列字母...], start_row=..., max_rows=...)"
        return out

    def _inspect_matrix(self, ms: Any) -> dict[str, Any]:
        import numpy as np  # noqa: PLC0415

        shape = list(ms.shape)
        zmin = zmax = None
        try:
            arr = np.asarray(ms.to_np2d(), dtype=float)
            finite = arr[np.isfinite(arr)]
            if finite.size:
                zmin, zmax = float(finite.min()), float(finite.max())
        except Exception:
            pass
        try:
            xy = [float(v) for v in ms.xymap]
        except Exception:
            xy = []
        return {
            "matrix_ref": self._safe_sheet_ref(ms),
            "book_name": ms.get_book().name,
            "sheet_name": ms.name,
            "shape": shape,
            "xymap": xy,
            "z_min": zmin,
            "z_max": zmax,
        }

    def _resolve_source_range_from_dataset(self, dsname: str) -> str | None:
        """Resolve a DataPlot dataset name (e.g. 'SpecBook_B') to a worksheet source range.

        Uses indexed COM collection access only (never IEnumVARIANT) and returns a
        canonical worksheet column range string like '[SpecBook]1!(A,B)' or
        '[SpecBook]1!B' so callers can trace curve -> source worksheet column.
        Returns None when the dataset does not map to a worksheet column.
        """
        if not dsname or "_" not in dsname:
            return None
        op = self._op()
        po = self._po()
        try:
            pages = po.GetWorksheetPages()
            n_pages = OriginSession.collection_count(pages)
        except Exception:
            return None
        for pi in range(n_pages):
            try:
                page = pages[pi]
                bname = str(page.GetName() if hasattr(page, "GetName") else page.Name)
            except Exception:
                continue
            if not bname or not dsname.startswith(bname + "_"):
                continue
            try:
                wb = op.find_book("w", bname)
            except Exception:
                wb = None
            if wb is None:
                continue
            try:
                n_sheets = OriginSession.collection_count(wb.obj.Layers)
            except Exception:
                try:
                    n_sheets = int(wb.obj.Layers.GetCount())
                except Exception:
                    n_sheets = 0
            for si in range(n_sheets):
                try:
                    wks = wb[si]
                    ncols = int(wks.cols)
                except Exception:
                    continue
                for ci in range(ncols):
                    try:
                        if str(wks.obj[ci].GetDatasetName() or "") != dsname:
                            continue
                    except Exception:
                        continue
                    yletter = column_letter(ci)
                    sref = OriginSession._safe_sheet_ref(wks)
                    xletter = None
                    for xi in range(ci - 1, -1, -1):
                        if OriginSession.designation_of(self, wks, xi) == "X":
                            xletter = column_letter(xi)
                            break
                    if xletter is None:
                        for xi in range(ncols):
                            if xi != ci and OriginSession.designation_of(self, wks, xi) == "X":
                                xletter = column_letter(xi)
                                break
                    if xletter and xletter != yletter:
                        return f"{sref}!({xletter},{yletter})"
                    return f"{sref}!{yletter}"
        return None

    def _plot_source_data_range(self, p: Any, cache: dict[str, str | None] | None = None) -> str:
        """Return a curve's source worksheet range (data_range), falling back to GetRange()."""
        dsname = ""
        try:
            dsname = str(p.obj.GetDatasetName() or "")
        except Exception:
            dsname = ""
        if dsname:
            if cache is not None and dsname in cache:
                cached = cache[dsname]
                if cached is not None:
                    return cached
            else:
                try:
                    resolved = OriginSession._resolve_source_range_from_dataset(self, dsname)
                except Exception:
                    resolved = None
                if cache is not None:
                    cache[dsname] = resolved
                if resolved:
                    return resolved
        try:
            return str(p.obj.GetRange() or "")
        except Exception:
            return ""

    def _inspect_graph(self, gp: Any, layer_filter: int | None, max_items: int) -> dict[str, Any]:
        nl = self.layer_count(gp)
        indices = [layer_filter] if layer_filter is not None else list(range(1, nl + 1))
        layers_out: list[dict[str, Any]] = []
        ds_range_cache: dict[str, str | None] = {}
        for li in indices:
            if li < 1 or li > nl:
                continue
            gl = gp[li - 1]
            linfo: dict[str, Any] = {"layer": li, "name": gl.name}
            for ax_name in ("x", "y"):
                try:
                    ax = gl.axis(ax_name)
                    sc = ax.scale
                    linfo[f"{ax_name}_limits"] = [clean_value(v) for v in ax.limits]
                    linfo[f"{ax_name}_scale"] = SCALE_CODE_TO_NAME.get(sc, sc)
                except Exception:
                    pass
            for lbl_name, key in (("xb", "x_title"), ("yl", "y_title")):
                try:
                    lb = gl.label(lbl_name)
                    linfo[key] = lb.text if lb is not None else ""
                except Exception:
                    linfo[key] = ""
            try:
                pls = self.indexed_plots(gl)
                linfo["n_plots"] = len(pls)
                plot_items: list[dict[str, Any]] = []
                for idx, p in enumerate(pls[:max_items]):
                    data_range = OriginSession._plot_source_data_range(self, p, ds_range_cache)
                    try:
                        rgb_raw = p.color
                        color_val: Any = (
                            [int(v) for v in rgb_raw[:3]]
                            if isinstance(rgb_raw, (tuple, list)) and len(rgb_raw) >= 3
                            else clean_value(rgb_raw)
                        )
                    except Exception:
                        color_val = None
                    plot_items.append({
                        "plot_index": idx,
                        "range": p.lt_range(),
                        "data_range": data_range,
                        "color_rgb": color_val,
                    })
                pls = None  # drop Plot/DataPlot wrappers promptly before any preview export
                ds_range_cache.clear()
                linfo["plots"] = plot_items
                linfo["plots_shown"] = len(plot_items)
                linfo["has_more_plots"] = linfo["n_plots"] > len(plot_items)
            except Exception as exc:
                linfo["n_plots"] = 0
                linfo["plots_error"] = str(exc)[:120]
            layers_out.append(linfo)
        try:
            lname = gp.lname
        except Exception:
            lname = ""
        return {
            "graph_name": gp.name,
            "long_name": lname or "",
            "n_layers": nl,
            "layers": layers_out,
        }
