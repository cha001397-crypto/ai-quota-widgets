"""Antigravity Real-Time Quota Floating Mini Widget for Windows 11."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import sys
import threading
import tkinter as tk
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from quota_fetcher import (
    QuotaBucket,
    QuotaGroup,
    QuotaSnapshot,
    fetch_quota,
    format_countdown,
    format_percent,
    format_reset_local,
    short_model_summary,
)
from tray_icon import WM_SHOW_WIDGET, WinTrayIcon, ensure_app_icon


APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"
ICON_PATH = APP_DIR / "app_icon.ico"
MUTEX_NAME = "Local\\AntigravityQuotaFloatingWidget_v1"
STARTUP_VBS_NAME = "AntigravityQuotaWidget.vbs"
SIDECAR_ID = "antigravity-quota-widget"

THEMES: Dict[str, Dict[str, str]] = {
    "dark": {
        "bg": "#16181F",
        "card": "#1E212B",
        "card_hover": "#252936",
        "border": "#2D3242",
        "divider": "#262A36",
        "text": "#F3F4F6",
        "subtext": "#9CA3AF",
        "muted": "#6B7280",
        "track": "#2B3040",
        "accent": "#60A5FA",
        "btn_bg": "#232734",
        "btn_hover": "#2F3547",
        "ok": "#34D399",
        "warn": "#FBBF24",
        "danger": "#F87171",
    },
    "light": {
        "bg": "#F8FAFC",
        "card": "#FFFFFF",
        "card_hover": "#F1F5F9",
        "border": "#CBD5E1",
        "divider": "#E2E8F0",
        "text": "#0F172A",
        "subtext": "#475569",
        "muted": "#94A3B8",
        "track": "#E2E8F0",
        "accent": "#2563EB",
        "btn_bg": "#EFF3F8",
        "btn_hover": "#E2E8F0",
        "ok": "#10B981",
        "warn": "#D97706",
        "danger": "#EF4444",
    },
}

DEFAULT_CONFIG = {
    "x": None,
    "y": None,
    "expanded": False,
    "interval_sec": 120,
    "opacity": 0.94,
    "topmost": True,
    "theme": "dark",
    "primary_group": "Gemini Models",
    "follow_antigravity": True,
    "exit_with_antigravity": True,
    "only_when_antigravity_focused": True,
}


TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WAIT_OBJECT_0 = 0x00000000
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2
ANTIGRAVITY_EXE_NAMES = {"antigravity.exe"}
HOST_EXE_NAMES = {"language_server.exe", "antigravity.exe"}


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _snapshot_processes() -> Dict[int, Tuple[int, str]]:
    if os.name != "nt":
        return {}
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = wintypes.BOOL

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return {}

    procs: Dict[int, Tuple[int, str]] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                procs[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), entry.szExeFile.lower())
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return procs


def _get_antigravity_pids() -> set[int]:
    return {pid for pid, (_ppid, name) in _snapshot_processes().items() if name in ANTIGRAVITY_EXE_NAMES}


def _find_antigravity_host_pid() -> Optional[int]:
    """Walk parent PIDs to find the Antigravity host (`language_server.exe` or `antigravity.exe`)."""
    if os.name != "nt":
        return None
    procs = _snapshot_processes()
    cur = os.getpid()
    seen: set[int] = set()
    for _ in range(6):
        if cur in seen or cur not in procs:
            break
        seen.add(cur)
        ppid, _name = procs[cur]
        if ppid in procs and procs[ppid][1] in HOST_EXE_NAMES:
            return ppid
        cur = ppid
    return None


def _is_pid_alive(pid: int) -> bool:
    if os.name != "nt":
        return True
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return pid in _snapshot_processes()
    try:
        return kernel32.WaitForSingleObject(handle, 0) != WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


def is_antigravity_active() -> bool:
    """Return True if Antigravity.exe is running with an open (or minimized) window."""
    if os.name != "nt":
        return True
    pids = _get_antigravity_pids()
    if not pids:
        return False

    u32 = ctypes.windll.user32
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    u32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    u32.IsWindowVisible.restype = wintypes.BOOL
    u32.IsIconic.argtypes = [ctypes.c_void_p]
    u32.IsIconic.restype = wintypes.BOOL
    u32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    u32.GetWindowRect.restype = wintypes.BOOL

    total_windows = [0]
    found_visible = [False]
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_ssize_t)

    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        total_windows[0] += 1
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        if pid.value in pids and u32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            if u32.IsIconic(ctypes.c_void_p(hwnd)):
                found_visible[0] = True
                return False
            rect = wintypes.RECT()
            if u32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
                if (rect.right - rect.left) >= 200 and (rect.bottom - rect.top) >= 150:
                    found_visible[0] = True
                    return False
        return True

    u32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
    if total_windows[0] > 0:
        return found_visible[0]
    return True


def get_foreground_process_info() -> Tuple[Optional[int], Optional[int], str, bool]:
    """Return (hwnd, pid, exe_name_lower, is_iconic) for the current foreground window."""
    if os.name != "nt":
        return None, None, "", False
    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    u32.GetForegroundWindow.argtypes = []
    u32.GetForegroundWindow.restype = ctypes.c_void_p
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    u32.IsIconic.argtypes = [ctypes.c_void_p]
    u32.IsIconic.restype = wintypes.BOOL
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = wintypes.BOOL

    hwnd = u32.GetForegroundWindow()
    if not hwnd:
        return None, None, "", False

    pid_val = wintypes.DWORD()
    u32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid_val))
    pid = int(pid_val.value)
    iconic = bool(u32.IsIconic(ctypes.c_void_p(hwnd)))
    exe_name = ""
    if pid:
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            try:
                buf_len = wintypes.DWORD(512)
                buf = ctypes.create_unicode_buffer(512)
                if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                    exe_name = Path(buf.value).name.lower()
            finally:
                k32.CloseHandle(handle)
    return int(hwnd), pid, exe_name, iconic


def enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


def apply_win11_rounded_corners(root: tk.Tk) -> None:
    if os.name != "nt":
        return
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
        DWMWCP_ROUND = 2
        pref = ctypes.c_int(DWMWCP_ROUND)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(DWMWA_WINDOW_CORNER_PREFERENCE),
            ctypes.byref(pref),
            ctypes.sizeof(pref),
        )
    except Exception:
        pass


def get_work_area(x: Optional[int] = None, y: Optional[int] = None) -> Tuple[int, int, int, int]:
    """Return work area (left, top, right, bottom) of the monitor containing (x, y), or primary monitor."""
    if os.name == "nt":
        try:
            u32 = ctypes.windll.user32
            u32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            u32.MonitorFromPoint.restype = ctypes.c_void_p
            u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
            u32.GetMonitorInfoW.restype = wintypes.BOOL
            if x is None or y is None:
                hmon = u32.MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
            else:
                hmon = u32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST)
            if hmon:
                info = MONITORINFO()
                info.cbSize = ctypes.sizeof(MONITORINFO)
                if u32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(info)):
                    r = info.rcWork
                    return r.left, r.top, r.right, r.bottom
        except Exception:
            pass
        try:
            rect = wintypes.RECT()
            SPI_GETWORKAREA = 0x0030
            if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
                return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            pass
    return 0, 0, 1920, 1040


def acquire_single_instance_mutex() -> Optional[int]:
    if os.name != "nt":
        return 1
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    ERROR_ALREADY_EXISTS = 183
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return None
    return handle


def startup_vbs_path() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / STARTUP_VBS_NAME


def is_startup_enabled() -> bool:
    p = startup_vbs_path()
    if not p.is_file():
        return False
    for enc in ("utf-16", "utf-8"):
        try:
            text = p.read_text(encoding=enc)
            if "antigravity_quota_widget.pyw" in text.lower():
                return True
        except Exception:
            continue
    return False


def wake_existing_instance() -> None:
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.PostMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.PostMessageW.restype = wintypes.BOOL
        hwnd = user32.FindWindowW("AntigravityQuotaTrayWndClass", None)
        if hwnd:
            user32.PostMessageW(hwnd, WM_SHOW_WIDGET, 0, 0)
    except Exception:
        pass


def _resolve_pythonw_executable() -> Path:
    pyw = Path(sys.executable)
    if pyw.name.lower() == "python.exe":
        candidate = pyw.with_name("pythonw.exe")
        if candidate.is_file():
            return candidate
    return pyw


def set_startup_enabled(enable: bool) -> None:
    target = startup_vbs_path()
    if enable:
        pyw = _resolve_pythonw_executable()
        script = APP_DIR / "antigravity_quota_widget.pyw"
        vbs = (
            'Set WshShell = CreateObject("WScript.Shell")\n'
            f'WshShell.CurrentDirectory = "{APP_DIR}"\n'
            f'WshShell.Run """{pyw}"" ""{script}""", 0, False\n'
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        # UTF-16 with BOM is required by wscript.exe for non-ASCII (Korean) paths
        target.write_text(vbs, encoding="utf-16")
    else:
        if target.exists():
            try:
                target.unlink()
            except OSError:
                pass


def sidecar_dir() -> Path:
    return Path.home() / ".gemini" / "config" / "sidecars" / SIDECAR_ID


def sidecar_json_path() -> Path:
    return sidecar_dir() / "sidecar.json"


def antigravity_config_path() -> Path:
    return Path.home() / ".gemini" / "config" / "config.json"


def is_sidecar_enabled() -> bool:
    if not sidecar_json_path().is_file():
        return False
    cfg_path = antigravity_config_path()
    if not cfg_path.is_file():
        return False
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return bool(
            isinstance(data, dict)
            and isinstance(data.get("sidecars"), dict)
            and isinstance(data["sidecars"].get(SIDECAR_ID), dict)
            and data["sidecars"][SIDECAR_ID].get("enabled") is True
        )
    except Exception:
        return False


def set_sidecar_enabled(enable: bool) -> None:
    s_dir = sidecar_dir()
    s_json = sidecar_json_path()
    cfg_path = antigravity_config_path()

    data: dict = {}
    if cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}

    sidecars = data.get("sidecars")
    if not isinstance(sidecars, dict):
        sidecars = {}
        data["sidecars"] = sidecars

    if enable:
        pyw = _resolve_pythonw_executable()
        script = APP_DIR / "antigravity_quota_widget.pyw"
        spec = {
            "display_name": "Antigravity 한도 위젯",
            "description": "Antigravity 실행 시 백그라운드 상주 없이 실시간 한도 플로팅 위젯을 자동 실행합니다.",
            "command": str(pyw),
            "args": [str(script), "--sidecar"],
            "restart_policy": "never",
        }
        s_dir.mkdir(parents=True, exist_ok=True)
        s_json.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        entry = sidecars.get(SIDECAR_ID)
        if not isinstance(entry, dict):
            entry = {}
        entry["enabled"] = True
        sidecars[SIDECAR_ID] = entry

        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        # Disable legacy boot-time tray residency when enabling on-demand Sidecar launch
        if is_startup_enabled():
            set_startup_enabled(False)
    else:
        if SIDECAR_ID in sidecars:
            sidecars.pop(SIDECAR_ID, None)
            if cfg_path.is_file():
                try:
                    cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                except OSError:
                    pass
        if s_json.exists():
            try:
                s_json.unlink()
            except OSError:
                pass
        if s_dir.is_dir():
            try:
                s_dir.rmdir()
            except OSError:
                pass


def quota_color(fraction: float, palette: Dict[str, str]) -> str:
    pct = fraction * 100.0
    if pct >= 50.0:
        return palette["ok"]
    if pct >= 20.0:
        return palette["warn"]
    return palette["danger"]


def draw_rounded_bar(
    canvas: tk.Canvas,
    width: int,
    height: int,
    fraction: float,
    track_color: str,
    fill_color: str,
    bg_color: str,
) -> None:
    canvas.delete("all")
    canvas.configure(bg=bg_color, width=width, height=height)
    r = max(2, height // 2)

    def _pill(x1: float, y1: float, x2: float, y2: float, color: str) -> None:
        if x2 - x1 <= 0.5:
            return
        if x2 - x1 < height:
            # Small fill: draw circle/oval clamped inside track
            canvas.create_oval(x1, y1, max(x2, x1 + height * 0.6), y2, fill=color, outline="")
            return
        canvas.create_oval(x1, y1, x1 + height, y2, fill=color, outline="")
        canvas.create_oval(x2 - height, y1, x2, y2, fill=color, outline="")
        canvas.create_rectangle(x1 + r, y1, x2 - r, y2, fill=color, outline="")

    _pill(0, 0, width, height, track_color)
    clamped = max(0.0, min(1.0, fraction))
    if clamped > 0.0:
        fill_w = max(height * 0.8, width * clamped)
        _pill(0, 0, min(width, fill_w), height, fill_color)


class QuotaWidgetApp:
    def __init__(self, root: tk.Tk, sidecar_mode: bool = False) -> None:
        self.root = root
        self.config_data = self._load_config()
        self.snapshot: Optional[QuotaSnapshot] = None
        self.last_error: Optional[str] = None
        self._fetching = False
        self._fetch_lock = threading.Lock()
        self._next_poll_at: float = 0.0
        self._reset_triggered_ids: set[str] = set()
        self._drag_origin: Optional[Tuple[int, int]] = None
        self._hidden = False
        self._hidden_by_focus = False
        self._quitting = False
        self._sidecar_mode = sidecar_mode
        self._host_pid: Optional[int] = _find_antigravity_host_pid() if sidecar_mode else None
        self._antigravity_active: bool = is_antigravity_active()
        self._saw_antigravity_active: bool = self._antigravity_active
        self._antigravity_closed_since: Optional[float] = None
        self._manual_hide_while_running = False
        self._manual_show_while_closed = False
        self._manual_show_while_unfocused = False
        self._null_fg_ticks = 0
        now_ts = datetime.now(timezone.utc).timestamp()
        self._last_agy_check_ts: float = now_ts
        self._startup_grace_until: float = now_ts + (25.0 if sidecar_mode else 5.0)
        self._focus_grace_until: float = now_ts + (4.0 if sidecar_mode else 0.0)
        self._spin_idx = 0
        self._spinner_frames = ["◐", "◓", "◑", "◒"]

        # Font family selection & DPI scale factor
        self.font_ui = "Malgun Gothic"
        self.font_num = "Segoe UI"
        try:
            self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        except Exception:
            self.scale = 1.0

        self._setup_window()
        self._build_context_menu()
        self._render_layout()
        self._restore_position()

        # Clean up disabled/stale startup stub when running in Sidecar mode
        if sidecar_mode and startup_vbs_path().is_file() and not is_startup_enabled():
            set_startup_enabled(False)

        # Startup visibility:
        # - Sidecar mode: stay visible right away while Antigravity finishes opening
        # - Auto-exit (non-resident) manual launch while closed: show immediately so user sees quota
        # - Legacy tray-resident mode (exit_with_antigravity=False): start hidden in tray until Antigravity opens
        follow = bool(self.config_data.get("follow_antigravity", True))
        exit_on_close = bool(self.config_data.get("exit_with_antigravity", True))
        if follow and not self._antigravity_active:
            if sidecar_mode:
                self._hidden = False
            elif exit_on_close:
                self._hidden = False
                self._manual_show_while_closed = True
            else:
                self._hidden = True
                self.root.withdraw()

        initial_tip = (
            "Antigravity 한도 모니터 (Antigravity 실행 대기 중)"
            if self._hidden
            else "Antigravity 한도 모니터 (불러오는 중...)"
        )

        # Start Windows system tray icon
        self.tray = WinTrayIcon(
            icon_path=ICON_PATH,
            tooltip=initial_tip,
            on_left_click=lambda: self.root.after(0, self.toggle_visibility),
            menu_provider=self._tray_menu_items,
            on_wake=lambda: self.root.after(0, lambda: self.show_window(manual=True)),
        )
        self.tray.start()

        # Only fetch right away if visible (or sync disabled); otherwise wait until Antigravity opens
        if not self._hidden:
            self.trigger_refresh(manual=True)
        self._tick_ui()
        self._tick_focus()

    def _load_config(self) -> dict:
        cfg = dict(DEFAULT_CONFIG)
        if CONFIG_PATH.is_file():
            try:
                loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg.update(loaded)
            except Exception:
                pass
        return cfg

    def _save_config(self) -> None:
        try:
            CONFIG_PATH.write_text(
                json.dumps(self.config_data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    @property
    def palette(self) -> Dict[str, str]:
        return THEMES.get(self.config_data.get("theme", "dark"), THEMES["dark"])

    def _setup_window(self) -> None:
        self.root.title("Antigravity 한도 모니터")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", bool(self.config_data.get("topmost", True)))
        self.root.attributes("-alpha", float(self.config_data.get("opacity", 0.94)))
        self.root.configure(bg=self.palette["border"])
        try:
            ensure_app_icon(ICON_PATH)
            self.root.iconbitmap(default=str(ICON_PATH))
        except Exception:
            pass

        # Outer 1px border container
        self.outer = tk.Frame(self.root, bg=self.palette["border"], padx=1, pady=1)
        self.outer.pack(fill="both", expand=True)
        self.body = tk.Frame(self.outer, bg=self.palette["bg"])
        self.body.pack(fill="both", expand=True)

        apply_win11_rounded_corners(self.root)

    def _restore_position(self) -> None:
        self.root.update_idletasks()
        w = self.root.winfo_reqwidth()
        h = self.root.winfo_reqheight()

        x = self.config_data.get("x")
        y = self.config_data.get("y")
        if x is None or y is None:
            left, top, right, bottom = get_work_area()
            # Default: bottom-right corner above taskbar with comfortable margin
            x = right - w - 18
            y = bottom - h - 18
        else:
            left, top, right, bottom = get_work_area(int(x) + w // 2, int(y) + h // 2)
            x = max(left - w + 60, min(int(x), right - 60))
            y = max(top, min(int(y), bottom - 40))

        self.root.geometry(f"+{x}+{y}")
        apply_win11_rounded_corners(self.root)

    def _keep_in_bounds_after_resize(self) -> None:
        self.root.update_idletasks()
        w = self.root.winfo_reqwidth()
        h = self.root.winfo_reqheight()
        cur_x = self.root.winfo_x()
        cur_y = self.root.winfo_y()
        left, top, right, bottom = get_work_area(cur_x + w // 2, cur_y + h // 2)

        new_x = cur_x
        new_y = cur_y
        if cur_x + w > right - 6:
            new_x = max(left + 6, right - w - 12)
        if cur_y + h > bottom - 6:
            new_y = max(top + 6, bottom - h - 12)
        if new_x != cur_x or new_y != cur_y:
            self.root.geometry(f"+{new_x}+{new_y}")
        if not self._is_effectively_hidden():
            apply_win11_rounded_corners(self.root)

    def _bind_drag(self, widget: tk.Widget, allow_dblclick_toggle: bool = True) -> None:
        widget.bind("<ButtonPress-1>", self._on_drag_start, add="+")
        widget.bind("<B1-Motion>", self._on_drag_move, add="+")
        widget.bind("<ButtonRelease-1>", self._on_drag_end, add="+")
        widget.bind("<Button-3>", self._show_tk_menu, add="+")
        if allow_dblclick_toggle:
            widget.bind("<Double-Button-1>", lambda _e: self.toggle_expanded(), add="+")

    def _on_drag_start(self, event: tk.Event) -> None:
        self._drag_origin = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_drag_move(self, event: tk.Event) -> None:
        if not self._drag_origin:
            return
        nx = event.x_root - self._drag_origin[0]
        ny = event.y_root - self._drag_origin[1]
        self.root.geometry(f"+{nx}+{ny}")

    def _on_drag_end(self, _event: tk.Event) -> None:
        if not self._drag_origin:
            return
        self._drag_origin = None
        self.config_data["x"] = self.root.winfo_x()
        self.config_data["y"] = self.root.winfo_y()
        self._save_config()

    def _build_context_menu(self) -> None:
        self.ctx_menu = tk.Menu(self.root, tearoff=0)

    def _rebuild_context_menu(self) -> None:
        m = self.ctx_menu
        m.delete(0, "end")

        m.add_command(label="↻  지금 새로고침", command=lambda: self.trigger_refresh(manual=True))
        mode_lbl = "미니 모드로 접기" if self.config_data.get("expanded") else "상세 모드로 펼치기"
        m.add_command(label=mode_lbl, command=self.toggle_expanded)
        m.add_separator()

        # Primary group selector (for compact bar)
        if self.snapshot and len(self.snapshot.groups) > 1:
            grp_menu = tk.Menu(m, tearoff=0)
            cur_grp = self.config_data.get("primary_group", "Gemini Models")
            for g in self.snapshot.groups:
                var = tk.BooleanVar(value=(g.name == cur_grp))
                grp_menu.add_checkbutton(
                    label=g.name,
                    variable=var,
                    command=lambda name=g.name: self._set_primary_group(name),
                )
            m.add_cascade(label="미니 바 표시 모델", menu=grp_menu)

        # Interval submenu
        int_menu = tk.Menu(m, tearoff=0)
        cur_int = int(self.config_data.get("interval_sec", 120))
        for sec, label in [(30, "30초마다"), (60, "1분마다"), (120, "2분마다 (추천)"), (300, "5분마다"), (0, "수동 갱신만")]:
            var = tk.BooleanVar(value=(cur_int == sec))
            int_menu.add_checkbutton(label=label, variable=var, command=lambda s=sec: self._set_interval(s))
        m.add_cascade(label="자동 갱신 주기", menu=int_menu)

        # Opacity submenu
        op_menu = tk.Menu(m, tearoff=0)
        cur_op = round(float(self.config_data.get("opacity", 0.94)), 2)
        for val, label in [(1.0, "100% (불투명)"), (0.94, "94% (기본)"), (0.85, "85%"), (0.75, "75%")]:
            var = tk.BooleanVar(value=(abs(cur_op - val) < 0.02))
            op_menu.add_checkbutton(label=label, variable=var, command=lambda v=val: self._set_opacity(v))
        m.add_cascade(label="투명도", menu=op_menu)

        # Theme submenu
        th_menu = tk.Menu(m, tearoff=0)
        cur_th = self.config_data.get("theme", "dark")
        for key, label in [("dark", "다크 모드"), ("light", "라이트 모드")]:
            var = tk.BooleanVar(value=(cur_th == key))
            th_menu.add_checkbutton(label=label, variable=var, command=lambda k=key: self._set_theme(k))
        m.add_cascade(label="테마", menu=th_menu)

        m.add_separator()
        focus_var = tk.BooleanVar(value=bool(self.config_data.get("only_when_antigravity_focused", True)))
        m.add_checkbutton(
            label="Antigravity 화면 볼 때만 표시",
            variable=focus_var,
            command=self.toggle_only_when_focused,
        )

        sidecar_var = tk.BooleanVar(value=is_sidecar_enabled())
        m.add_checkbutton(
            label="Antigravity 실행 시 자동 시작 (상주 안 함)",
            variable=sidecar_var,
            command=self.toggle_sidecar,
        )

        exit_var = tk.BooleanVar(value=bool(self.config_data.get("exit_with_antigravity", True)))
        m.add_checkbutton(
            label="Antigravity 종료 시 위젯도 완전 종료",
            variable=exit_var,
            command=self.toggle_exit_with_antigravity,
        )

        follow_var = tk.BooleanVar(value=bool(self.config_data.get("follow_antigravity", True)))
        m.add_checkbutton(
            label="Antigravity 실행 연동",
            variable=follow_var,
            command=self.toggle_follow_antigravity,
        )

        top_var = tk.BooleanVar(value=bool(self.config_data.get("topmost", True)))
        m.add_checkbutton(label="항상 위 (Always on Top)", variable=top_var, command=self.toggle_topmost)

        start_var = tk.BooleanVar(value=is_startup_enabled())
        m.add_checkbutton(label="Windows 시작 시 자동 실행 (트레이 상주)", variable=start_var, command=self.toggle_startup)

        m.add_separator()
        m.add_command(label="트레이로 숨기기", command=lambda: self.hide_window(manual=True))
        m.add_command(label="종료", command=self.quit_app)

    def _show_tk_menu(self, event: tk.Event) -> None:
        self._rebuild_context_menu()
        try:
            self.ctx_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.ctx_menu.grab_release()

    def _show_menu_from_button(self, widget: tk.Widget) -> None:
        self._rebuild_context_menu()
        x = widget.winfo_rootx()
        y = widget.winfo_rooty() + widget.winfo_height() + 2
        try:
            self.ctx_menu.tk_popup(x, y)
        finally:
            self.ctx_menu.grab_release()

    def _tray_menu_items(self) -> List[Tuple[str, Optional[Callable[[], None]], bool]]:
        vis_label = "위젯 보이기" if self._is_effectively_hidden() else "위젯 숨기기"
        mode_label = "미니 모드로 전환" if self.config_data.get("expanded") else "상세 모드로 전환"
        return [
            (vis_label, lambda: self.root.after(0, self.toggle_visibility), False),
            (mode_label, lambda: self.root.after(0, self.toggle_expanded), False),
            ("지금 새로고침", lambda: self.root.after(0, lambda: self.trigger_refresh(manual=True)), False),
            ("---", None, False),
            (
                "Antigravity 화면 볼 때만 표시",
                lambda: self.root.after(0, self.toggle_only_when_focused),
                bool(self.config_data.get("only_when_antigravity_focused", True)),
            ),
            (
                "Antigravity 실행 시 자동 시작 (상주 안 함)",
                lambda: self.root.after(0, self.toggle_sidecar),
                is_sidecar_enabled(),
            ),
            (
                "Antigravity 종료 시 위젯도 완전 종료",
                lambda: self.root.after(0, self.toggle_exit_with_antigravity),
                bool(self.config_data.get("exit_with_antigravity", True)),
            ),
            (
                "Antigravity 실행 연동",
                lambda: self.root.after(0, self.toggle_follow_antigravity),
                bool(self.config_data.get("follow_antigravity", True)),
            ),
            ("항상 위 (Always on Top)", lambda: self.root.after(0, self.toggle_topmost), bool(self.config_data.get("topmost", True))),
            ("Windows 시작 시 자동 실행 (트레이 상주)", lambda: self.root.after(0, self.toggle_startup), is_startup_enabled()),
            ("---", None, False),
            ("종료", lambda: self.root.after(0, self.quit_app), False),
        ]

    # ---- Settings Actions ----

    def _set_primary_group(self, name: str) -> None:
        self.config_data["primary_group"] = name
        self._save_config()
        self._render_layout()

    def _cycle_primary_group(self) -> None:
        if not self.snapshot or len(self.snapshot.groups) < 2:
            return
        names = [g.name for g in self.snapshot.groups]
        cur = self.config_data.get("primary_group", names[0])
        idx = (names.index(cur) + 1) % len(names) if cur in names else 0
        self._set_primary_group(names[idx])

    def _set_interval(self, sec: int) -> None:
        self.config_data["interval_sec"] = sec
        self._save_config()
        if sec > 0:
            self._next_poll_at = datetime.now(timezone.utc).timestamp() + sec
        else:
            self._next_poll_at = 0.0
        self._update_dynamic_texts()

    def _set_opacity(self, val: float) -> None:
        self.config_data["opacity"] = val
        self.root.attributes("-alpha", val)
        self._save_config()

    def _set_theme(self, theme: str) -> None:
        self.config_data["theme"] = theme
        self._save_config()
        self.root.configure(bg=self.palette["border"])
        self.outer.configure(bg=self.palette["border"])
        self.body.configure(bg=self.palette["bg"])
        self._render_layout()

    def toggle_topmost(self) -> None:
        val = not bool(self.config_data.get("topmost", True))
        self.config_data["topmost"] = val
        if not self._is_effectively_hidden():
            self.root.attributes("-topmost", val)
        self._save_config()

    def toggle_startup(self) -> None:
        set_startup_enabled(not is_startup_enabled())

    def toggle_sidecar(self) -> None:
        set_sidecar_enabled(not is_sidecar_enabled())

    def toggle_only_when_focused(self) -> None:
        val = not bool(self.config_data.get("only_when_antigravity_focused", True))
        self.config_data["only_when_antigravity_focused"] = val
        self._manual_show_while_unfocused = False
        self._focus_grace_until = 0.0
        self._save_config()
        if not val:
            if self._hidden_by_focus:
                self._show_from_focus()
        else:
            self._sync_focus_visibility()

    def toggle_exit_with_antigravity(self) -> None:
        val = not bool(self.config_data.get("exit_with_antigravity", True))
        self.config_data["exit_with_antigravity"] = val
        self._antigravity_closed_since = None
        self._save_config()

    def toggle_follow_antigravity(self) -> None:
        val = not bool(self.config_data.get("follow_antigravity", True))
        self.config_data["follow_antigravity"] = val
        self._save_config()
        self._manual_hide_while_running = False
        self._manual_show_while_closed = False
        self._antigravity_closed_since = None
        self._antigravity_active = is_antigravity_active()
        if val:
            if self._antigravity_active:
                self._saw_antigravity_active = True
                self.show_window(manual=False)
            elif bool(self.config_data.get("exit_with_antigravity", True)):
                self._manual_show_while_closed = True
            else:
                self.hide_window(manual=False)
        else:
            self.show_window(manual=False)
        self._update_tray_tooltip()

    def toggle_expanded(self) -> None:
        self.config_data["expanded"] = not bool(self.config_data.get("expanded", False))
        self._save_config()
        self._render_layout()
        self._keep_in_bounds_after_resize()

    def _is_effectively_hidden(self) -> bool:
        return self._hidden or self._hidden_by_focus

    def _get_hwnd(self) -> Optional[int]:
        if os.name != "nt":
            return None
        try:
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            return int(hwnd) if hwnd else None
        except Exception:
            return None

    def _hide_for_focus(self) -> None:
        if self._hidden or self._hidden_by_focus:
            return
        self._hidden_by_focus = True
        hwnd = self._get_hwnd()
        if os.name == "nt" and hwnd:
            u32 = ctypes.windll.user32
            u32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            u32.ShowWindow(ctypes.c_void_p(hwnd), SW_HIDE)
        else:
            self.root.withdraw()

    def _show_from_focus(self) -> None:
        if not self._hidden_by_focus:
            return
        self._hidden_by_focus = False
        if self._hidden:
            return
        hwnd = self._get_hwnd()
        if os.name == "nt" and hwnd:
            if self.root.state() == "withdrawn":
                self.root.deiconify()
            u32 = ctypes.windll.user32
            u32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            u32.SetWindowPos.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            u32.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOWNOACTIVATE)
            z_order = HWND_TOPMOST if bool(self.config_data.get("topmost", True)) else HWND_NOTOPMOST
            u32.SetWindowPos(
                ctypes.c_void_p(hwnd), z_order, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            )
            apply_win11_rounded_corners(self.root)
        else:
            self.root.deiconify()
        self._update_dynamic_texts()

    def hide_window(self, manual: bool = False) -> None:
        if manual:
            if self._antigravity_active:
                self._manual_hide_while_running = True
            self._manual_show_while_closed = False
            self._manual_show_while_unfocused = False
        self._hidden = True
        self._hidden_by_focus = False
        self.root.withdraw()
        self._update_tray_tooltip()

    def show_window(self, manual: bool = False) -> None:
        if manual:
            self._manual_hide_while_running = False
            if not self._antigravity_active:
                self._manual_show_while_closed = True
            elif bool(self.config_data.get("only_when_antigravity_focused", True)):
                _fg_hwnd, fg_pid, fg_exe, fg_iconic = get_foreground_process_info()
                if not ((fg_exe in ANTIGRAVITY_EXE_NAMES and not fg_iconic) or fg_pid == os.getpid()):
                    self._manual_show_while_unfocused = True
        self._hidden = False
        self._hidden_by_focus = False
        if manual or os.name != "nt":
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", bool(self.config_data.get("topmost", True)))
            apply_win11_rounded_corners(self.root)
        else:
            hwnd = self._get_hwnd()
            if hwnd:
                if self.root.state() == "withdrawn":
                    self.root.deiconify()
                u32 = ctypes.windll.user32
                u32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
                u32.SetWindowPos.argtypes = [
                    ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
                ]
                u32.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOWNOACTIVATE)
                z_order = HWND_TOPMOST if bool(self.config_data.get("topmost", True)) else HWND_NOTOPMOST
                u32.SetWindowPos(
                    ctypes.c_void_p(hwnd), z_order, 0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                )
                apply_win11_rounded_corners(self.root)
            else:
                self.root.deiconify()
        # Refresh if no data yet or data is older than 30 seconds
        now = datetime.now(timezone.utc)
        if not self.snapshot or (now - self.snapshot.fetched_at).total_seconds() >= 30:
            self.trigger_refresh(manual=manual)
        self._update_tray_tooltip()

    def toggle_visibility(self) -> None:
        if self._is_effectively_hidden():
            self.show_window(manual=True)
        else:
            self.hide_window(manual=True)

    def quit_app(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._save_config()
        try:
            self.tray.stop()
        except Exception:
            pass
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass

    # ---- Fetching ----

    def trigger_refresh(self, manual: bool = False) -> None:
        with self._fetch_lock:
            if self._fetching:
                return
            self._fetching = True

        self._update_dynamic_texts()

        def _worker() -> None:
            snap = fetch_quota(timeout=30)
            self.root.after(0, lambda: self._on_fetch_complete(snap))

        threading.Thread(target=_worker, name="QuotaFetchThread", daemon=True).start()

    def _on_fetch_complete(self, snap: QuotaSnapshot) -> None:
        with self._fetch_lock:
            self._fetching = False

        interval = int(self.config_data.get("interval_sec", 120))
        if interval > 0:
            self._next_poll_at = datetime.now(timezone.utc).timestamp() + interval
        else:
            self._next_poll_at = 0.0

        if snap.groups:
            self.snapshot = snap
            self.last_error = None
            self._reset_triggered_ids.clear()
        else:
            self.last_error = snap.raw_error or "한도 정보를 불러오지 못했습니다."

        self._render_layout()
        self._keep_in_bounds_after_resize()
        self._update_tray_tooltip()

    def _get_primary_group(self) -> Optional[QuotaGroup]:
        if not self.snapshot or not self.snapshot.groups:
            return None
        target = self.config_data.get("primary_group", "Gemini Models")
        for g in self.snapshot.groups:
            if g.name == target:
                return g
        return self.snapshot.groups[0]

    def _update_tray_tooltip(self) -> None:
        if bool(self.config_data.get("follow_antigravity", True)) and not self._antigravity_active and self._hidden:
            self.tray.update_tooltip("Antigravity 한도 모니터 (Antigravity 실행 대기 중)")
            return
        if not self.snapshot or not self.snapshot.groups:
            msg = f"Antigravity 한도 | 오류: {self.last_error or '불러오는 중'}"
            self.tray.update_tooltip(msg)
            return
        g = self._get_primary_group()
        if not g:
            return
        p5 = format_percent(g.five_hour.remaining_fraction) if g.five_hour else "--"
        pw = format_percent(g.weekly.remaining_fraction) if g.weekly else "--"
        self.tray.update_tooltip(f"Antigravity ({g.short_name}) | 5h: {p5} · 주간: {pw}")

    # ---- UI Rendering ----

    def _make_icon_btn(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        font_size: int = 10,
        padx: int = 5,
        pady: int = 1,
    ) -> tk.Label:
        p = self.palette
        lbl = tk.Label(
            parent,
            text=text,
            font=(self.font_num, font_size),
            fg=p["subtext"],
            bg=parent.cget("bg"),
            padx=padx,
            pady=pady,
            cursor="hand2",
        )
        lbl.bind("<Enter>", lambda _e: lbl.configure(fg=p["text"], bg=p["btn_hover"]))
        lbl.bind("<Leave>", lambda _e: lbl.configure(fg=p["subtext"], bg=parent.cget("bg")))
        lbl.bind("<Button-1>", lambda _e: command())
        lbl.bind("<Button-3>", self._show_tk_menu)
        return lbl

    def _render_layout(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()

        self._dynamic_labels: List[Tuple[str, tk.Label, Optional[QuotaBucket]]] = []
        self._status_dot: Optional[tk.Label] = None
        self._refresh_btn: Optional[tk.Label] = None
        self._footer_status: Optional[tk.Label] = None

        if self.config_data.get("expanded", False):
            self._render_expanded()
        else:
            self._render_compact()

        self._update_dynamic_texts()

    def _render_compact(self) -> None:
        p = self.palette
        container = tk.Frame(self.body, bg=p["bg"], padx=10, pady=7)
        container.pack(fill="both", expand=True)
        self._bind_drag(container)

        # Top row: status dot + group badge + action buttons
        top = tk.Frame(container, bg=p["bg"])
        top.pack(fill="x")
        self._bind_drag(top)

        self._status_dot = tk.Label(
            top,
            text="●",
            font=(self.font_num, 8),
            fg=p["ok"],
            bg=p["bg"],
        )
        self._status_dot.pack(side="left", padx=(0, 4))
        self._bind_drag(self._status_dot)

        group = self._get_primary_group()
        grp_title = group.short_name if group else "Antigravity"
        grp_lbl = tk.Label(
            top,
            text=grp_title,
            font=(self.font_num, 9, "bold"),
            fg=p["text"],
            bg=p["bg"],
            cursor="hand2" if (self.snapshot and len(self.snapshot.groups) > 1) else "arrow",
        )
        grp_lbl.pack(side="left")
        if self.snapshot and len(self.snapshot.groups) > 1:
            grp_lbl.bind("<Button-1>", lambda _e: self._cycle_primary_group())
            grp_lbl.bind("<Button-3>", self._show_tk_menu)
        else:
            self._bind_drag(grp_lbl)

        # Right-side mini controls
        ctrl = tk.Frame(top, bg=p["bg"])
        ctrl.pack(side="right")

        self._refresh_btn = self._make_icon_btn(ctrl, "↻", lambda: self.trigger_refresh(manual=True), font_size=10, padx=4)
        self._refresh_btn.pack(side="left")

        exp_btn = self._make_icon_btn(ctrl, "▾", self.toggle_expanded, font_size=10, padx=4)
        exp_btn.pack(side="left")

        menu_btn = self._make_icon_btn(ctrl, "⋮", lambda: None, font_size=10, padx=3)
        menu_btn.bind("<Button-1>", lambda _e, w=menu_btn: self._show_menu_from_button(w))
        menu_btn.pack(side="left")

        hide_btn = self._make_icon_btn(ctrl, "–", lambda: self.hide_window(manual=True), font_size=10, padx=4)
        hide_btn.pack(side="left")

        # Metrics row: 5-hour | Weekly side-by-side
        metrics = tk.Frame(container, bg=p["bg"], pady=4)
        metrics.pack(fill="x")
        self._bind_drag(metrics)

        if group is None:
            msg = self.last_error if self.last_error else "한도 불러오는 중..."
            lbl = tk.Label(
                metrics,
                text=msg,
                font=(self.font_ui, 8),
                fg=p["danger"] if self.last_error else p["subtext"],
                bg=p["bg"],
            )
            lbl.pack(anchor="w")
            self._bind_drag(lbl)
            return

        self._render_compact_slot(metrics, "5시간", group.five_hour, side="left", padx=(0, 10))
        sep = tk.Frame(metrics, bg=p["divider"], width=1, height=30)
        sep.pack(side="left", fill="y", padx=(0, 10), pady=2)
        self._bind_drag(sep)
        self._render_compact_slot(metrics, "주간", group.weekly, side="left", padx=(0, 0))

    def _render_compact_slot(
        self,
        parent: tk.Widget,
        title: str,
        bucket: Optional[QuotaBucket],
        side: str,
        padx: Tuple[int, int],
    ) -> None:
        p = self.palette
        slot = tk.Frame(parent, bg=p["bg"])
        slot.pack(side=side, padx=padx)
        self._bind_drag(slot)

        hdr = tk.Frame(slot, bg=p["bg"])
        hdr.pack(fill="x")
        self._bind_drag(hdr)

        t_lbl = tk.Label(hdr, text=title, font=(self.font_ui, 8), fg=p["subtext"], bg=p["bg"])
        t_lbl.pack(side="left")
        self._bind_drag(t_lbl)

        frac = bucket.remaining_fraction if bucket else 0.0
        pct_text = format_percent(frac) if bucket else "--"
        col = quota_color(frac, p) if bucket else p["muted"]

        pct_lbl = tk.Label(hdr, text=pct_text, font=(self.font_num, 10, "bold"), fg=col, bg=p["bg"])
        pct_lbl.pack(side="left", padx=(5, 6))
        self._bind_drag(pct_lbl)

        cd_lbl = tk.Label(
            hdr,
            text=format_countdown(bucket.reset_time, compact=True) if bucket else "",
            font=(self.font_num, 8),
            fg=p["muted"],
            bg=p["bg"],
        )
        cd_lbl.pack(side="right")
        self._bind_drag(cd_lbl)
        self._dynamic_labels.append(("compact", cd_lbl, bucket))

        bar_w = int(round(136 * self.scale))
        bar_h = max(6, int(round(6 * self.scale)))
        bar = tk.Canvas(slot, width=bar_w, height=bar_h, highlightthickness=0, bd=0, bg=p["bg"])
        bar.pack(fill="x", pady=(3, 0))
        draw_rounded_bar(bar, bar_w, bar_h, frac if bucket else 0.0, p["track"], col, p["bg"])
        self._bind_drag(bar)

    def _render_expanded(self) -> None:
        p = self.palette
        wrap = tk.Frame(self.body, bg=p["bg"], padx=13, pady=11)
        wrap.pack(fill="both", expand=True)
        self._bind_drag(wrap, allow_dblclick_toggle=False)

        # Header
        header = tk.Frame(wrap, bg=p["bg"])
        header.pack(fill="x", pady=(0, 8))
        self._bind_drag(header)

        self._status_dot = tk.Label(header, text="●", font=(self.font_num, 9), fg=p["ok"], bg=p["bg"])
        self._status_dot.pack(side="left", padx=(0, 6))
        self._bind_drag(self._status_dot)

        title = tk.Label(
            header,
            text="Antigravity 한도량",
            font=(self.font_ui, 10, "bold"),
            fg=p["text"],
            bg=p["bg"],
        )
        title.pack(side="left")
        self._bind_drag(title)

        ctrl = tk.Frame(header, bg=p["bg"])
        ctrl.pack(side="right")

        self._refresh_btn = self._make_icon_btn(ctrl, "↻", lambda: self.trigger_refresh(manual=True), font_size=11, padx=5)
        self._refresh_btn.pack(side="left")

        col_btn = self._make_icon_btn(ctrl, "▴", self.toggle_expanded, font_size=11, padx=5)
        col_btn.pack(side="left")

        menu_btn = self._make_icon_btn(ctrl, "⚙", lambda: None, font_size=10, padx=5)
        menu_btn.bind("<Button-1>", lambda _e, w=menu_btn: self._show_menu_from_button(w))
        menu_btn.pack(side="left")

        hide_btn = self._make_icon_btn(ctrl, "–", lambda: self.hide_window(manual=True), font_size=11, padx=5)
        hide_btn.pack(side="left")

        # Content cards
        if not self.snapshot or not self.snapshot.groups:
            card = tk.Frame(wrap, bg=p["card"], padx=12, pady=14, highlightbackground=p["border"], highlightthickness=1)
            card.pack(fill="x", pady=(0, 8))
            msg = self.last_error if self.last_error else "실시간 한도 정보를 불러오는 중..."
            tk.Label(
                card,
                text=msg,
                font=(self.font_ui, 9),
                fg=p["danger"] if self.last_error else p["subtext"],
                bg=p["card"],
                wraplength=280,
                justify="left",
            ).pack(anchor="w")
        else:
            for idx, group in enumerate(self.snapshot.groups):
                self._render_group_card(wrap, group, bottom_pad=(8 if idx < len(self.snapshot.groups) - 1 else 6))

        # Error banner (if stale data + latest fetch failed)
        if self.last_error and self.snapshot and self.snapshot.groups:
            err_lbl = tk.Label(
                wrap,
                text=f"⚠ 최근 갱신 실패: {self.last_error}",
                font=(self.font_ui, 8),
                fg=p["warn"],
                bg=p["bg"],
                wraplength=296,
                justify="left",
            )
            err_lbl.pack(fill="x", pady=(0, 4))

        # Footer
        footer = tk.Frame(wrap, bg=p["bg"])
        footer.pack(fill="x", pady=(2, 0))
        self._bind_drag(footer)

        self._footer_status = tk.Label(
            footer,
            text="",
            font=(self.font_ui, 8),
            fg=p["muted"],
            bg=p["bg"],
        )
        self._footer_status.pack(side="left")
        self._bind_drag(self._footer_status)

        hint = tk.Label(
            footer,
            text="우클릭: 설정",
            font=(self.font_ui, 8),
            fg=p["muted"],
            bg=p["bg"],
        )
        hint.pack(side="right")
        self._bind_drag(hint)

    def _render_group_card(self, parent: tk.Widget, group: QuotaGroup, bottom_pad: int) -> None:
        p = self.palette
        card = tk.Frame(
            parent,
            bg=p["card"],
            padx=11,
            pady=9,
            highlightbackground=p["divider"],
            highlightthickness=1,
        )
        card.pack(fill="x", pady=(0, bottom_pad))
        self._bind_drag(card, allow_dblclick_toggle=False)

        # Group title row
        g_hdr = tk.Frame(card, bg=p["card"])
        g_hdr.pack(fill="x")
        self._bind_drag(g_hdr, allow_dblclick_toggle=False)

        is_primary = (group.name == self.config_data.get("primary_group", "Gemini Models"))
        name_lbl = tk.Label(
            g_hdr,
            text=group.name,
            font=(self.font_num, 9, "bold"),
            fg=p["text"],
            bg=p["card"],
        )
        name_lbl.pack(side="left")
        self._bind_drag(name_lbl, allow_dblclick_toggle=False)

        if is_primary:
            badge = tk.Label(
                g_hdr,
                text="미니 표시",
                font=(self.font_ui, 7),
                fg=p["accent"],
                bg=p["btn_bg"],
                padx=5,
                pady=1,
            )
            badge.pack(side="right")
        else:
            pin_btn = tk.Label(
                g_hdr,
                text="미니 고정",
                font=(self.font_ui, 7),
                fg=p["muted"],
                bg=p["card"],
                cursor="hand2",
                padx=4,
            )
            pin_btn.pack(side="right")
            pin_btn.bind("<Enter>", lambda _e, w=pin_btn: w.configure(fg=p["text"]))
            pin_btn.bind("<Leave>", lambda _e, w=pin_btn: w.configure(fg=p["muted"]))
            pin_btn.bind("<Button-1>", lambda _e, n=group.name: self._set_primary_group(n))

        summary = short_model_summary(group.description)
        if summary:
            s_lbl = tk.Label(
                card,
                text=summary,
                font=(self.font_num, 7),
                fg=p["muted"],
                bg=p["card"],
                anchor="w",
                wraplength=286,
                justify="left",
            )
            s_lbl.pack(fill="x", pady=(1, 6))
            self._bind_drag(s_lbl, allow_dblclick_toggle=False)

        # Render 5h first, then weekly
        ordered: List[Tuple[str, QuotaBucket]] = []
        if group.five_hour:
            ordered.append(("5시간 한도", group.five_hour))
        if group.weekly:
            ordered.append(("주간 한도", group.weekly))
        for b in group.buckets:
            if b is not group.five_hour and b is not group.weekly:
                ordered.append((b.name, b))

        for i, (label_ko, bucket) in enumerate(ordered):
            self._render_bucket_row(card, label_ko, bucket, top_pad=(0 if i == 0 else 8))

    def _render_bucket_row(self, parent: tk.Widget, label_ko: str, bucket: QuotaBucket, top_pad: int) -> None:
        p = self.palette
        row = tk.Frame(parent, bg=p["card"])
        row.pack(fill="x", pady=(top_pad, 0))
        self._bind_drag(row, allow_dblclick_toggle=False)

        top_line = tk.Frame(row, bg=p["card"])
        top_line.pack(fill="x")
        self._bind_drag(top_line, allow_dblclick_toggle=False)

        tk.Label(top_line, text=label_ko, font=(self.font_ui, 8, "bold"), fg=p["subtext"], bg=p["card"]).pack(side="left")

        col = quota_color(bucket.remaining_fraction, p)
        tk.Label(
            top_line,
            text=format_percent(bucket.remaining_fraction),
            font=(self.font_num, 10, "bold"),
            fg=col,
            bg=p["card"],
        ).pack(side="right")

        bar_w = int(round(286 * self.scale))
        bar_h = max(8, int(round(8 * self.scale)))
        bar = tk.Canvas(row, width=bar_w, height=bar_h, highlightthickness=0, bd=0, bg=p["card"])
        bar.pack(fill="x", pady=(4, 3))
        draw_rounded_bar(bar, bar_w, bar_h, bucket.remaining_fraction, p["track"], col, p["card"])
        self._bind_drag(bar, allow_dblclick_toggle=False)

        sub = tk.Frame(row, bg=p["card"])
        sub.pack(fill="x")
        self._bind_drag(sub, allow_dblclick_toggle=False)

        cd_lbl = tk.Label(
            sub,
            text=format_countdown(bucket.reset_time, compact=False),
            font=(self.font_ui, 8),
            fg=p["subtext"],
            bg=p["card"],
        )
        cd_lbl.pack(side="left")
        self._dynamic_labels.append(("full", cd_lbl, bucket))

        tk.Label(
            sub,
            text=format_reset_local(bucket.reset_time),
            font=(self.font_ui, 8),
            fg=p["muted"],
            bg=p["card"],
        ).pack(side="right")

    # ---- Live 1-Second Ticker ----

    def _update_dynamic_texts(self) -> None:
        p = self.palette
        now = datetime.now(timezone.utc)

        if self._status_dot:
            if self._fetching:
                self._status_dot.configure(fg=p["accent"])
            elif self.last_error:
                self._status_dot.configure(fg=p["warn"])
            else:
                grp = self._get_primary_group()
                worst = 1.0
                if grp:
                    for b in (grp.five_hour, grp.weekly):
                        if b is not None:
                            worst = min(worst, b.remaining_fraction)
                self._status_dot.configure(fg=quota_color(worst, p))

        if self._refresh_btn:
            if self._fetching:
                self._spin_idx = (self._spin_idx + 1) % len(self._spinner_frames)
                self._refresh_btn.configure(text=self._spinner_frames[self._spin_idx], fg=p["accent"])
            else:
                self._refresh_btn.configure(text="↻", fg=p["subtext"])

        need_reset_refresh = False
        for mode, lbl, bucket in list(self._dynamic_labels):
            if not lbl.winfo_exists() or bucket is None:
                continue
            lbl.configure(text=format_countdown(bucket.reset_time, now=now, compact=(mode == "compact")))
            if bucket.reset_time is not None and (bucket.reset_time - now).total_seconds() <= 0:
                if bucket.id not in self._reset_triggered_ids:
                    self._reset_triggered_ids.add(bucket.id)
                    need_reset_refresh = True

        if self._footer_status and self._footer_status.winfo_exists():
            interval = int(self.config_data.get("interval_sec", 120))
            if self._fetching:
                self._footer_status.configure(text="갱신 중...")
            elif self.snapshot:
                age = max(0, int((now - self.snapshot.fetched_at).total_seconds()))
                if age < 5:
                    age_txt = "방금 갱신"
                elif age < 60:
                    age_txt = f"{age}초 전 갱신"
                else:
                    age_txt = f"{age // 60}분 전 갱신"
                int_txt = f"{interval // 60}분마다 자동" if interval >= 60 else (f"{interval}초마다 자동" if interval > 0 else "수동 모드")
                self._footer_status.configure(text=f"{age_txt} · {int_txt}")
            else:
                self._footer_status.configure(text="대기 중...")

        if need_reset_refresh and not self._fetching:
            self.trigger_refresh(manual=False)

    def _sync_antigravity_state(self) -> None:
        if self._quitting:
            return

        now_ts = datetime.now(timezone.utc).timestamp()

        # If launched as an Antigravity sidecar and our host process died, exit cleanly immediately
        if self._sidecar_mode and self._host_pid is not None and not _is_pid_alive(self._host_pid):
            self.quit_app()
            return

        pids = _get_antigravity_pids()
        active = is_antigravity_active() if pids else False
        prev = self._antigravity_active
        self._antigravity_active = active
        if active:
            self._saw_antigravity_active = True
            self._antigravity_closed_since = None

        follow = bool(self.config_data.get("follow_antigravity", True))
        exit_on_close = bool(self.config_data.get("exit_with_antigravity", True))
        if not follow:
            return

        if active and not prev:
            # Antigravity just opened -> reset manual overrides & show widget
            self._manual_hide_while_running = False
            self._manual_show_while_closed = False
            if self._hidden:
                self.show_window(manual=False)
            return

        if active:
            if self._hidden and not self._manual_hide_while_running:
                self.show_window(manual=False)
            return

        # Antigravity is not active
        if exit_on_close:
            if now_ts < self._startup_grace_until or self._manual_show_while_closed:
                return
            if not self._saw_antigravity_active and not self._sidecar_mode:
                return
            if not pids:
                self.quit_app()
                return
            if self._antigravity_closed_since is None:
                self._antigravity_closed_since = now_ts
            elif now_ts - self._antigravity_closed_since >= 6.0:
                self.quit_app()
            return

        # Legacy tray-resident behavior (exit_with_antigravity=False)
        if prev:
            self._manual_hide_while_running = False
            self._manual_show_while_closed = False
            if not self._hidden:
                self.hide_window(manual=False)
        elif not self._hidden and not self._manual_show_while_closed:
            self.hide_window(manual=False)

    def _sync_focus_visibility(self) -> None:
        if self._quitting or self._hidden or self._drag_origin is not None:
            return

        if not bool(self.config_data.get("only_when_antigravity_focused", True)):
            if self._hidden_by_focus:
                self._show_from_focus()
            return

        if self._manual_show_while_closed:
            return

        fg_hwnd, fg_pid, fg_exe, fg_iconic = get_foreground_process_info()
        now_ts = datetime.now(timezone.utc).timestamp()

        if fg_hwnd is None:
            # Ignore a single transient null foreground window during focus transitions
            self._null_fg_ticks += 1
            if self._null_fg_ticks >= 2 and now_ts >= self._focus_grace_until and not self._manual_show_while_unfocused:
                self._hide_for_focus()
            return

        self._null_fg_ticks = 0

        # Foreground is Antigravity (and not minimized) -> show widget without stealing focus
        if fg_exe in ANTIGRAVITY_EXE_NAMES and not fg_iconic:
            self._focus_grace_until = 0.0
            self._manual_show_while_unfocused = False
            if self._hidden_by_focus:
                self._show_from_focus()
            return

        # Foreground is our own widget (clicking, dragging, or opening its settings menu)
        if fg_pid == os.getpid():
            return

        # Foreground switched to another application / screen
        if now_ts < self._focus_grace_until or self._manual_show_while_unfocused:
            return

        self._hide_for_focus()

    def _tick_focus(self) -> None:
        if self._quitting:
            return
        self._sync_focus_visibility()
        if not self._quitting:
            self.root.after(200, self._tick_focus)

    def _tick_ui(self) -> None:
        if self._quitting:
            return

        now_ts = datetime.now(timezone.utc).timestamp()

        # Check Antigravity running state every 2 seconds (fast in-memory Win32 check)
        if now_ts - self._last_agy_check_ts >= 2.0:
            self._last_agy_check_ts = now_ts
            self._sync_antigravity_state()
            if self._quitting:
                return

        # Pause background `agy` polling while hidden & waiting for Antigravity to open
        waiting_closed = (
            bool(self.config_data.get("follow_antigravity", True))
            and not self._antigravity_active
            and self._hidden
        )

        interval = int(self.config_data.get("interval_sec", 120))
        if not waiting_closed and interval > 0 and self._next_poll_at > 0 and now_ts >= self._next_poll_at and not self._fetching:
            self.trigger_refresh(manual=False)

        if not self._is_effectively_hidden():
            self._update_dynamic_texts()

        self.root.after(1000 if not self._fetching else 250, self._tick_ui)


def main() -> None:
    args = set(sys.argv[1:])
    if "--enable-sidecar" in args:
        set_sidecar_enabled(True)
        return
    if "--disable-sidecar" in args:
        set_sidecar_enabled(False)
        return

    sidecar_mode = "--sidecar" in args

    mutex = acquire_single_instance_mutex()
    if not mutex:
        wake_existing_instance()
        return

    enable_dpi_awareness()
    root = tk.Tk()
    QuotaWidgetApp(root, sidecar_mode=sidecar_mode)
    try:
        root.mainloop()
    finally:
        if os.name == "nt" and mutex:
            try:
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(mutex))
            except Exception:
                pass


if __name__ == "__main__":
    main()
