"""Claude Code 5시간 · 주간 한도 플로팅 미니 위젯 (Windows 11).

Claude Code(데스크톱 앱 또는 CLI)가 켜져 있는 동안만 떠 있고,
Claude Code를 모두 종료하면 위젯도 함께 종료됩니다.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os

import threading
import tkinter as tk
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw

from claude_usage_fetcher import fetch_usage
from quota_fetcher import (
    QuotaBucket,
    QuotaGroup,
    QuotaSnapshot,
    format_countdown,
    format_percent,
    format_reset_local,
)
from tray_icon import WM_SHOW_WIDGET, WinTrayIcon


APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "claude_config.json"
ICON_PATH = APP_DIR / "claude_icon.ico"
MUTEX_NAME = "Local\\ClaudeCodeUsageFloatingWidget_v1"
TRAY_CLASS_NAME = "ClaudeUsageTrayWndClass"
APP_TITLE = "Claude Code 한도 모니터"
# Claude Code가 모두 꺼진 뒤 이 시간(초)이 지나면 위젯 종료 (재시작 등 짧은 공백 허용)
EXIT_GRACE_SEC = 15


def ensure_claude_icon(icon_path: Path) -> Path:
    if icon_path.is_file():
        return icon_path
    size = 128
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((6, 6, size - 6, size - 6), radius=28, fill=(24, 27, 36, 255), outline=(98, 76, 66, 255), width=4)
    draw.arc((24, 24, size - 24, size - 24), start=135, end=405, fill=(72, 55, 48, 255), width=14)
    draw.arc((24, 24, size - 24, size - 24), start=135, end=330, fill=(217, 119, 87, 255), width=14)
    draw.ellipse((50, 50, size - 50, size - 50), fill=(240, 180, 140, 255))
    img.save(icon_path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])
    return icon_path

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
        "accent": "#E8956F",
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
        "accent": "#C2410C",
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
    "show_used": False,
    "exit_with_claude": True,
    "follow_claude_monitor": True,
    "hide_when_inactive": True,
    "ui_scale": 1.0,  # 귀퉁이를 끌어서 조절하는 위젯 크기 배율
}

# 귀퉁이 끌기로 조절할 수 있는 크기 배율 범위
UI_SCALE_MIN = 0.5
UI_SCALE_MAX = 1.6
# 귀퉁이로 인식하는 범위 (화면 배율 100% 기준 픽셀)
RESIZE_GRIP_PX = 14
# 귀퉁이 위치별 크기 조절 커서
RESIZE_CURSORS = {"nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw"}


TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
CLAUDE_EXE_NAMES = {"claude.exe"}
# 데스크톱 앱 소속 claude.exe 경로 표식 (창이 보일 때만 '실행 중'으로 간주)
DESKTOP_PATH_MARKERS = ("\\windowsapps\\", "\\anthropicclaude\\", "\\claude-data\\")
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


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


def _snapshot_claude_pids() -> set[int]:
    if os.name != "nt":
        return set()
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
        return set()

    pids: set[int] = set()
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                if entry.szExeFile.lower() in CLAUDE_EXE_NAMES:
                    pids.add(int(entry.th32ProcessID))
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return pids


def _process_image_path(pid: int) -> str:
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _has_visible_window(pids: set[int]) -> bool:
    u32 = ctypes.windll.user32
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    u32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    u32.IsWindowVisible.restype = wintypes.BOOL
    u32.IsIconic.argtypes = [ctypes.c_void_p]
    u32.IsIconic.restype = wintypes.BOOL
    u32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    u32.GetWindowRect.restype = wintypes.BOOL

    found = [False]
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_ssize_t)

    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        if pid.value in pids and u32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            if u32.IsIconic(ctypes.c_void_p(hwnd)):
                found[0] = True
                return False
            rect = wintypes.RECT()
            if u32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
                if (rect.right - rect.left) >= 200 and (rect.bottom - rect.top) >= 150:
                    found[0] = True
                    return False
        return True

    u32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
    return found[0]


def is_claude_code_running() -> bool:
    """Claude Code가 사용 중인지 판단.

    - CLI(claude.exe, 예: ~/.local/bin): 프로세스가 있으면 실행 중
    - 데스크톱 앱(Claude.exe 및 앱이 띄운 Claude Code 엔진): 앱 창이 열려(또는 최소화돼) 있을 때만
      (창을 닫고 트레이에만 남아 있으면 종료된 것으로 봄)
    """
    if os.name != "nt":
        return True
    pids = _snapshot_claude_pids()
    if not pids:
        return False
    desktop_pids: set[int] = set()
    for pid in pids:
        path = _process_image_path(pid).lower()
        if path and not any(m in path for m in DESKTOP_PATH_MARKERS):
            return True  # 터미널에서 실행한 CLI
        desktop_pids.add(pid)
    return _has_visible_window(desktop_pids)


def classify_claude_pids() -> Tuple[set[int], bool]:
    """(데스크톱 앱 소속 claude.exe PID 집합, 터미널 CLI 실행 여부)."""
    desktop: set[int] = set()
    cli = False
    for pid in _snapshot_claude_pids():
        path = _process_image_path(pid).lower()
        if path and not any(m in path for m in DESKTOP_PATH_MARKERS):
            cli = True
        else:
            desktop.add(pid)
    return desktop, cli


# 터미널에서 CLI(claude)를 쓰는 경우, 이 프로그램들이 맨 앞이면 'Claude 사용 중'으로 봄
TERMINAL_EXE_NAMES = {
    "windowsterminal.exe", "openconsole.exe", "conhost.exe", "powershell.exe", "pwsh.exe",
    "cmd.exe", "wezterm-gui.exe", "alacritty.exe", "code.exe", "cursor.exe",
}
# 작업 표시줄 · 트레이 · Alt+Tab 화면 등: 잠깐 거쳐 가는 창이라 보이기/숨기기를 바꾸지 않음
SHELL_TRANSIENT_CLASSES = {
    "shell_traywnd", "shell_secondarytraywnd", "notifyiconoverflowwindow",
    "toplevelwindowforoverflowxamlisland", "xaml_windowedpopupclass",
    "xamlexplorerhostislandwindow", "multitaskingviewframe", "foregroundstaging",
    "windows.ui.core.corewindow",
}


def get_foreground_info() -> Tuple[Optional[int], int, str]:
    """(맨 앞 창 hwnd, 그 창의 PID, 창 클래스 이름 소문자)."""
    u32 = ctypes.windll.user32
    u32.GetForegroundWindow.restype = ctypes.c_void_p
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    u32.GetClassNameW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR, ctypes.c_int]
    u32.GetClassNameW.restype = ctypes.c_int
    hwnd = u32.GetForegroundWindow()
    if not hwnd:
        return None, 0, ""
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    buf = ctypes.create_unicode_buffer(256)
    u32.GetClassNameW(ctypes.c_void_p(hwnd), buf, 256)
    return int(hwnd), int(pid.value), buf.value.lower()


def win_show_no_activate(hwnd: int, topmost: bool) -> None:
    """포커스를 빼앗지 않고 창을 보이게 함 (Claude에서 입력 중이어도 끊기지 않음)."""
    u32 = ctypes.windll.user32
    u32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, wintypes.UINT]
    SW_SHOWNOACTIVATE = 4
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
    HWND_TOPMOST, HWND_TOP = ctypes.c_void_p(-1), ctypes.c_void_p(0)
    u32.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOWNOACTIVATE)
    u32.SetWindowPos(ctypes.c_void_p(hwnd), HWND_TOPMOST if topmost else HWND_TOP, 0, 0, 0, 0,
                     SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)


def win_hide(hwnd: int) -> None:
    u32 = ctypes.windll.user32
    u32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u32.ShowWindow(ctypes.c_void_p(hwnd), 0)  # SW_HIDE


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


Rect = Tuple[int, int, int, int]  # (left, top, right, bottom)

MONITOR_DEFAULTTONULL = 0
MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _user32():
    u32 = ctypes.windll.user32
    u32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    u32.MonitorFromPoint.restype = ctypes.c_void_p
    u32.MonitorFromWindow.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    u32.MonitorFromWindow.restype = ctypes.c_void_p
    u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
    u32.GetMonitorInfoW.restype = wintypes.BOOL
    return u32


def _monitor_work_rect(hmon: Optional[int]) -> Optional[Rect]:
    if not hmon:
        return None
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not _user32().GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(info)):
        return None
    r = info.rcWork
    return r.left, r.top, r.right, r.bottom


def get_work_area(x: Optional[int] = None, y: Optional[int] = None) -> Rect:
    """(x, y)가 속한(없으면 가장 가까운) 모니터의 작업 영역. 좌표가 없으면 주 모니터."""
    if os.name == "nt":
        try:
            if x is None or y is None:
                hmon = _user32().MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
            else:
                hmon = _user32().MonitorFromPoint(wintypes.POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST)
            rect = _monitor_work_rect(hmon)
            if rect:
                return rect
        except Exception:
            pass
    return 0, 0, 1920, 1040


def is_point_on_any_monitor(x: int, y: int) -> bool:
    if os.name != "nt":
        return True
    try:
        return bool(_user32().MonitorFromPoint(wintypes.POINT(int(x), int(y)), MONITOR_DEFAULTTONULL))
    except Exception:
        return True


def find_claude_window() -> Optional[int]:
    """화면에 펼쳐진(최소화 아님) Claude 데스크톱 앱 창 중 가장 위에 있는 창."""
    if os.name != "nt":
        return None
    pids = _snapshot_claude_pids()
    if not pids:
        return None
    u32 = ctypes.windll.user32
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    u32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    u32.IsWindowVisible.restype = wintypes.BOOL
    u32.IsIconic.argtypes = [ctypes.c_void_p]
    u32.IsIconic.restype = wintypes.BOOL
    u32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    u32.GetWindowRect.restype = wintypes.BOOL

    found: List[int] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_ssize_t)

    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        if pid.value in pids and u32.IsWindowVisible(ctypes.c_void_p(hwnd)) and not u32.IsIconic(ctypes.c_void_p(hwnd)):
            rect = wintypes.RECT()
            if u32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
                if (rect.right - rect.left) >= 400 and (rect.bottom - rect.top) >= 300:
                    found.append(hwnd)
                    return False  # EnumWindows는 위쪽 창부터 순회
        return True

    u32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
    return found[0] if found else None


def work_area_of_window(hwnd: int) -> Optional[Rect]:
    try:
        return _monitor_work_rect(_user32().MonitorFromWindow(ctypes.c_void_p(hwnd), MONITOR_DEFAULTTONEAREST))
    except Exception:
        return None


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


def wake_existing_instance() -> None:
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.PostMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.PostMessageW.restype = wintypes.BOOL
        hwnd = user32.FindWindowW(TRAY_CLASS_NAME, None)
        if hwnd:
            user32.PostMessageW(hwnd, WM_SHOW_WIDGET, 0, 0)
    except Exception:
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
    def __init__(self, root: tk.Tk) -> None:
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
        self._manual_hidden = False  # – 버튼/트레이로 직접 숨김
        self._focus_hidden = False  # Claude가 맨 앞 창이 아니라서 자동 숨김
        self._last_fg_hwnd: Optional[int] = None
        self._own_pid = os.getpid()
        self._claude_desktop_pids: set[int] = set()
        self._claude_cli_running = False
        self._quitting = False
        now_ts = datetime.now(timezone.utc).timestamp()
        self._last_proc_check_ts: float = now_ts
        # 마지막으로 Claude Code가 실행 중인 것을 확인한 시각 (시작 직후엔 유예)
        self._last_seen_claude_ts: float = now_ts
        self._spin_idx = 0
        self._spinner_frames = ["◐", "◓", "◑", "◒"]

        # Font family selection & DPI scale factor
        self.font_ui = "Malgun Gothic"
        self.font_num = "Segoe UI"
        try:
            self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        except Exception:
            self.scale = 1.0
        try:
            self._px_per_pt = self.root.winfo_fpixels("1p")
        except Exception:
            self._px_per_pt = 96.0 / 72.0
        try:
            ui_scale = float(self.config_data.get("ui_scale", 1.0))
        except (TypeError, ValueError):
            ui_scale = 1.0
        self.ui_scale = max(UI_SCALE_MIN, min(UI_SCALE_MAX, ui_scale))
        # 귀퉁이 끌기 상태: (고정되는 반대쪽 귀퉁이, 고정점 x, y, 시작 배율, 시작 폭)
        self._resize: Optional[Tuple[str, int, int, float, int]] = None
        self._resize_target: Optional[float] = None
        self._resize_job: Optional[str] = None
        self._cursor_corner: Optional[str] = None

        self._setup_window()
        self._build_context_menu()
        self._render_layout()
        self._restore_position()

        # Start Windows system tray icon
        self.tray = WinTrayIcon(
            icon_path=ICON_PATH,
            tooltip=f"{APP_TITLE} (불러오는 중...)",
            on_left_click=lambda: self.root.after(0, self.toggle_visibility),
            menu_provider=self._tray_menu_items,
            on_wake=lambda: self.root.after(0, lambda: self.show_window(manual=True)),
            class_name=TRAY_CLASS_NAME,
        )
        self.tray.start()

        self._refresh_claude_pids()
        self.trigger_refresh(manual=True)
        self._tick_ui()
        self.root.after(300, self._focus_loop)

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
        self.root.title(APP_TITLE)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", bool(self.config_data.get("topmost", True)))
        self.root.attributes("-alpha", float(self.config_data.get("opacity", 0.94)))
        self.root.configure(bg=self.palette["border"])
        try:
            ensure_claude_icon(ICON_PATH)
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
        saved_ok = x is not None and y is not None and is_point_on_any_monitor(int(x) + w // 2, int(y) + h // 2)

        claude_area = None
        if self.config_data.get("follow_claude_monitor", True):
            hwnd = find_claude_window()
            claude_area = work_area_of_window(hwnd) if hwnd else None

        if saved_ok:
            x, y = int(x), int(y)
            # 저장 위치가 Claude 창과 다른 모니터면 Claude 쪽 모니터로 옮김
            if claude_area and get_work_area(x + w // 2, y + h // 2) != claude_area:
                x, y = self._translate_to_area(x, y, w, h, claude_area)
        else:
            # 기본: Claude 창이 있는 모니터(없으면 주 모니터)의 오른쪽 아래
            left, top, right, bottom = claude_area or get_work_area()
            x = right - w - 18
            y = bottom - h - 18

        x, y = self._clamp_to_area(x, y, w, h, get_work_area(x + w // 2, y + h // 2))
        self.root.geometry(f"+{x}+{y}")
        apply_win11_rounded_corners(self.root)

    @staticmethod
    def _clamp_to_area(x: int, y: int, w: int, h: int, area: Tuple[int, int, int, int]) -> Tuple[int, int]:
        left, top, right, bottom = area
        x = max(left + 6, min(x, right - w - 6))
        y = max(top + 6, min(y, bottom - h - 6))
        return x, y

    def _translate_to_area(self, x: int, y: int, w: int, h: int, new_area: Tuple[int, int, int, int]) -> Tuple[int, int]:
        """현재 모니터의 오른쪽 아래 모서리 기준 간격을 유지한 채 다른 모니터로 옮긴 좌표."""
        _, _, o_right, o_bottom = get_work_area(x + w // 2, y + h // 2)
        dx, dy = o_right - x, o_bottom - y
        _, _, n_right, n_bottom = new_area
        return self._clamp_to_area(n_right - dx, n_bottom - dy, w, h, new_area)

    def _follow_claude_monitor(self) -> None:
        """Claude 창이 다른 모니터로 가면 위젯도 그 모니터로 따라감."""
        if self._hidden or self._drag_origin or self._resize or not self.config_data.get("follow_claude_monitor", True):
            return
        hwnd = find_claude_window()
        if not hwnd:
            return
        claude_area = work_area_of_window(hwnd)
        self.root.update_idletasks()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        x, y = self.root.winfo_x(), self.root.winfo_y()
        if not claude_area or get_work_area(x + w // 2, y + h // 2) == claude_area:
            return
        nx, ny = self._translate_to_area(x, y, w, h, claude_area)
        self.root.geometry(f"+{nx}+{ny}")
        self.config_data["x"], self.config_data["y"] = nx, ny
        self._save_config()

    def _keep_in_bounds_after_resize(self) -> None:
        if self._resize:  # 귀퉁이를 끄는 중에는 고정점 기준으로만 배치
            self._place_at_anchor()
            return
        self.root.update_idletasks()
        w = self.root.winfo_reqwidth()
        h = self.root.winfo_reqheight()
        cur_x = self.root.winfo_x()
        cur_y = self.root.winfo_y()
        # 위젯이 지금 놓인 모니터 기준으로만 화면 밖으로 나가지 않게 보정
        left, top, right, bottom = get_work_area(cur_x + w // 2, cur_y + h // 2)

        new_x = cur_x
        new_y = cur_y
        if cur_x + w > right - 6:
            new_x = max(left + 6, right - w - 12)
        if cur_y + h > bottom - 6:
            new_y = max(top + 6, bottom - h - 12)
        if new_x != cur_x or new_y != cur_y:
            self.root.geometry(f"+{new_x}+{new_y}")
        apply_win11_rounded_corners(self.root)

    def _bind_drag(self, widget: tk.Widget, allow_dblclick_toggle: bool = True) -> None:
        widget.bind("<ButtonPress-1>", self._on_drag_start, add="+")
        widget.bind("<B1-Motion>", self._on_drag_move, add="+")
        widget.bind("<ButtonRelease-1>", self._on_drag_end, add="+")
        widget.bind("<Button-3>", self._show_tk_menu, add="+")
        widget.bind("<Motion>", self._on_pointer_motion, add="+")
        widget.bind("<Leave>", self._on_pointer_leave, add="+")
        if allow_dblclick_toggle:
            widget.bind("<Double-Button-1>", lambda _e: self.toggle_expanded(), add="+")

    # ---- 귀퉁이 끌어서 크기 조절 ----

    def _corner_at(self, x_root: int, y_root: int) -> Optional[str]:
        """마우스가 위젯 네 귀퉁이 중 하나 위에 있으면 'nw'/'ne'/'sw'/'se', 아니면 None."""
        left, top = self.root.winfo_rootx(), self.root.winfo_rooty()
        right, bottom = left + self.root.winfo_width(), top + self.root.winfo_height()
        grip = max(8, int(round(RESIZE_GRIP_PX * self.scale)))
        vert = "n" if y_root - top < grip else ("s" if bottom - y_root < grip else "")
        horiz = "w" if x_root - left < grip else ("e" if right - x_root < grip else "")
        return vert + horiz if vert and horiz else None

    def _set_cursor_corner(self, corner: Optional[str]) -> None:
        if corner == self._cursor_corner:
            return
        self._cursor_corner = corner
        try:
            self.root.configure(cursor=RESIZE_CURSORS.get(corner, "") if corner else "")
        except tk.TclError:
            pass

    def _on_pointer_motion(self, event: tk.Event) -> None:
        if self._resize or self._drag_origin:
            return
        self._set_cursor_corner(self._corner_at(event.x_root, event.y_root))

    def _on_pointer_leave(self, _event: tk.Event) -> None:
        if not self._resize:
            self._set_cursor_corner(None)

    @staticmethod
    def _left_button_down() -> bool:
        """실제 마우스 왼쪽 버튼이 눌려 있는지 (좌우 버튼을 바꾼 설정도 반영)."""
        u32 = ctypes.windll.user32
        vk = 0x02 if u32.GetSystemMetrics(23) else 0x01  # SM_SWAPBUTTON → VK_RBUTTON / VK_LBUTTON
        return bool(u32.GetAsyncKeyState(vk) & 0x8000)

    def _start_resize(self, corner: str) -> None:
        left, top = self.root.winfo_rootx(), self.root.winfo_rooty()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        # 끄는 귀퉁이의 반대쪽 귀퉁이를 고정점으로 둠
        ax = left + w if "w" in corner else left
        ay = top + h if "n" in corner else top
        self._resize = (corner, ax, ay, self.ui_scale, max(1, w))
        self._set_cursor_corner(corner)
        self._resize_poll()

    def _resize_poll(self) -> None:
        """마우스 위치를 직접 읽어 크기를 바꿈 (다시 그릴 때 위젯이 새로 만들어져도 끊기지 않음)."""
        if not self._resize or self._quitting:
            return
        corner, ax, ay, s0, w0 = self._resize
        if not self._left_button_down():
            self._finish_resize()
            return
        px, _py = self.root.winfo_pointerxy()
        new_w = (ax - px) if "w" in corner else (px - ax)
        target = s0 * new_w / w0
        target = round(max(UI_SCALE_MIN, min(UI_SCALE_MAX, target)) / 0.02) * 0.02
        if abs(target - self.ui_scale) >= 0.015:
            self._apply_ui_scale(target)
        self._resize_job = self.root.after(30, self._resize_poll)

    def _apply_ui_scale(self, scale: float) -> None:
        self.ui_scale = scale
        self._render_layout()
        self._place_at_anchor()

    def _place_at_anchor(self) -> None:
        """크기가 바뀐 뒤에도 반대쪽 귀퉁이가 제자리에 있도록 위치를 맞춤."""
        if not self._resize:
            return
        corner, ax, ay, _s0, _w0 = self._resize
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        x = ax - w if "w" in corner else ax
        y = ay - h if "n" in corner else ay
        self.root.geometry(f"+{x}+{y}")

    def _finish_resize(self) -> None:
        self._resize_job = None
        self._resize = None
        self._set_cursor_corner(None)
        self.config_data["ui_scale"] = round(self.ui_scale, 2)
        self.config_data["x"] = self.root.winfo_x()
        self.config_data["y"] = self.root.winfo_y()
        self._save_config()
        self._keep_in_bounds_after_resize()

    def _on_drag_start(self, event: tk.Event) -> None:
        if self._resize:
            return
        corner = self._corner_at(event.x_root, event.y_root)
        if corner:
            self._drag_origin = None
            self._start_resize(corner)
            return
        self._drag_origin = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_drag_move(self, event: tk.Event) -> None:
        if not self._drag_origin or self._resize:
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

        # Interval submenu (조회가 너무 잦으면 서버가 거절하므로 최소 1분)
        int_menu = tk.Menu(m, tearoff=0)
        cur_int = int(self.config_data.get("interval_sec", 120))
        for sec, label in [(60, "1분마다"), (120, "2분마다 (추천)"), (300, "5분마다"), (0, "수동 갱신만")]:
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
        used_var = tk.BooleanVar(value=bool(self.config_data.get("show_used", False)))
        m.add_checkbutton(label="사용량(%)으로 표시 (끄면 남은 양)", variable=used_var, command=self.toggle_show_used)

        exit_var = tk.BooleanVar(value=bool(self.config_data.get("exit_with_claude", True)))
        m.add_checkbutton(label="Claude Code 종료 시 함께 종료", variable=exit_var, command=self.toggle_exit_with_claude)

        inact_var = tk.BooleanVar(value=bool(self.config_data.get("hide_when_inactive", True)))
        m.add_checkbutton(label="Claude 창이 아닐 때 숨기기", variable=inact_var, command=self.toggle_hide_when_inactive)

        mon_var = tk.BooleanVar(value=bool(self.config_data.get("follow_claude_monitor", True)))
        m.add_checkbutton(label="Claude 창이 있는 모니터 따라가기", variable=mon_var, command=self.toggle_follow_monitor)

        top_var = tk.BooleanVar(value=bool(self.config_data.get("topmost", True)))
        m.add_checkbutton(label="항상 위 (Always on Top)", variable=top_var, command=self.toggle_topmost)

        m.add_separator()
        m.add_command(label="트레이로 숨기기", command=self.hide_window)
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
        vis_label = "위젯 보이기" if self._hidden else "위젯 숨기기"
        mode_label = "미니 모드로 전환" if self.config_data.get("expanded") else "상세 모드로 전환"
        return [
            (vis_label, lambda: self.root.after(0, self.toggle_visibility), False),
            (mode_label, lambda: self.root.after(0, self.toggle_expanded), False),
            ("지금 새로고침", lambda: self.root.after(0, lambda: self.trigger_refresh(manual=True)), False),
            ("---", None, False),
            ("사용량(%)으로 표시", lambda: self.root.after(0, self.toggle_show_used), bool(self.config_data.get("show_used", False))),
            ("Claude Code 종료 시 함께 종료", lambda: self.root.after(0, self.toggle_exit_with_claude), bool(self.config_data.get("exit_with_claude", True))),
            ("Claude 창이 아닐 때 숨기기", lambda: self.root.after(0, self.toggle_hide_when_inactive), bool(self.config_data.get("hide_when_inactive", True))),
            ("Claude 창이 있는 모니터 따라가기", lambda: self.root.after(0, self.toggle_follow_monitor), bool(self.config_data.get("follow_claude_monitor", True))),
            ("항상 위 (Always on Top)", lambda: self.root.after(0, self.toggle_topmost), bool(self.config_data.get("topmost", True))),
            ("---", None, False),
            ("종료", lambda: self.root.after(0, self.quit_app), False),
        ]

    # ---- Settings Actions ----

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
        self.root.attributes("-topmost", val)
        self._save_config()

    def toggle_show_used(self) -> None:
        self.config_data["show_used"] = not bool(self.config_data.get("show_used", False))
        self._save_config()
        self._render_layout()
        self._update_tray_tooltip()

    def toggle_follow_monitor(self) -> None:
        self.config_data["follow_claude_monitor"] = not bool(self.config_data.get("follow_claude_monitor", True))
        self._save_config()
        self._follow_claude_monitor()

    def toggle_exit_with_claude(self) -> None:
        self.config_data["exit_with_claude"] = not bool(self.config_data.get("exit_with_claude", True))
        self._last_seen_claude_ts = datetime.now(timezone.utc).timestamp()
        self._save_config()

    def _px(self, n: int) -> int:
        """여백·크기(픽셀)에 위젯 크기 배율을 곱한 값. 0은 0으로 둠."""
        if n <= 0:
            return 0
        return max(1, int(round(n * self.ui_scale)))

    def _font(self, family: str, pt: int, *style: str) -> tuple:
        """포인트 크기에 위젯 크기 배율을 곱한 글꼴 (픽셀 단위라 배율이 촘촘하게 반영됨)."""
        px = max(7, int(round(pt * self._px_per_pt * self.ui_scale)))
        return (family, -px, *style)

    def pct_text(self, bucket: Optional[QuotaBucket]) -> str:
        """남은 양(기본) 또는 사용량 % 문자열."""
        if bucket is None:
            return "--"
        if self.config_data.get("show_used", False):
            return format_percent(1.0 - bucket.remaining_fraction)
        return format_percent(bucket.remaining_fraction)

    def toggle_expanded(self) -> None:
        self.config_data["expanded"] = not bool(self.config_data.get("expanded", False))
        self._save_config()
        self._render_layout()
        self._keep_in_bounds_after_resize()

    def _wrapper_hwnd(self) -> int:
        return int(ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id())

    def _apply_visibility(self) -> None:
        """사용자가 직접 숨겼거나(–) Claude가 맨 앞 창이 아니면 숨기고, 아니면 보임."""
        want_hidden = self._manual_hidden or self._focus_hidden
        if want_hidden == self._hidden:
            return
        self._hidden = want_hidden
        hwnd = self._wrapper_hwnd()
        if want_hidden:
            win_hide(hwnd)
        else:
            win_show_no_activate(hwnd, bool(self.config_data.get("topmost", True)))
            apply_win11_rounded_corners(self.root)
            self._follow_claude_monitor()
            self._update_dynamic_texts()
        self._update_tray_tooltip()

    def hide_window(self, manual: bool = True) -> None:
        self._manual_hidden = True
        self._apply_visibility()

    def show_window(self, manual: bool = True) -> None:
        # 트레이 등에서 직접 보이게 한 경우: 다음 창 전환 전까지는 자동 숨김 보류
        self._manual_hidden = False
        self._focus_hidden = False
        self._apply_visibility()
        now = datetime.now(timezone.utc)
        if not self.snapshot or (now - self.snapshot.fetched_at).total_seconds() >= 60:
            self.trigger_refresh(manual=manual)

    def toggle_visibility(self) -> None:
        if self._hidden:
            self.show_window()
        else:
            self.hide_window()

    def toggle_hide_when_inactive(self) -> None:
        self.config_data["hide_when_inactive"] = not bool(self.config_data.get("hide_when_inactive", True))
        self._save_config()
        self._last_fg_hwnd = None  # 다음 확인 때 현재 창 기준으로 다시 판단
        if not self.config_data["hide_when_inactive"]:
            self._focus_hidden = False
            self._apply_visibility()

    def _refresh_claude_pids(self) -> None:
        try:
            self._claude_desktop_pids, self._claude_cli_running = classify_claude_pids()
        except Exception:
            pass

    def _is_claude_foreground(self, pid: int) -> bool:
        if pid in self._claude_desktop_pids:
            return True
        if self._claude_cli_running:
            name = os.path.basename(_process_image_path(pid)).lower()
            return name in TERMINAL_EXE_NAMES or name == "claude.exe"
        return False

    def _focus_loop(self) -> None:
        """맨 앞 창이 바뀔 때만 판단: Claude면 보이기, 다른 프로그램이면 숨기기."""
        if self._quitting:
            return
        try:
            if self.config_data.get("hide_when_inactive", True) and os.name == "nt":
                hwnd, pid, cls = get_foreground_info()
                if hwnd and hwnd != self._last_fg_hwnd:
                    self._last_fg_hwnd = hwnd
                    if pid == self._own_pid or cls in SHELL_TRANSIENT_CLASSES:
                        pass  # 위젯 자신/메뉴, 작업 표시줄·트레이: 상태 유지
                    else:
                        if pid not in self._claude_desktop_pids:
                            self._refresh_claude_pids()  # 방금 새로 뜬 Claude 창일 수 있음
                        self._focus_hidden = not self._is_claude_foreground(pid)
                        self._apply_visibility()
        except Exception:
            pass
        self.root.after(250, self._focus_loop)

    def quit_app(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._save_config()
        try:
            self.tray.stop()
        except Exception:
            pass
        self.root.quit()
        self.root.destroy()

    # ---- Fetching ----

    def trigger_refresh(self, manual: bool = False) -> None:
        with self._fetch_lock:
            if self._fetching:
                return
            self._fetching = True

        self._update_dynamic_texts()

        def _worker() -> None:
            snap = fetch_usage(timeout=20)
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
        return self.snapshot.groups[0]

    def _update_tray_tooltip(self) -> None:
        if not self.snapshot or not self.snapshot.groups:
            msg = f"Claude 한도 | {self.last_error or '불러오는 중'}"
            self.tray.update_tooltip(msg)
            return
        g = self._get_primary_group()
        if not g:
            return
        kind = "사용" if self.config_data.get("show_used", False) else "남음"
        p5 = self.pct_text(g.five_hour)
        pw = self.pct_text(g.weekly)
        self.tray.update_tooltip(f"{g.name} | 5시간 {p5} · 주간 {pw} {kind}")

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
            font=self._font(self.font_num, font_size),
            fg=p["subtext"],
            bg=parent.cget("bg"),
            padx=self._px(padx),
            pady=self._px(pady),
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
        container = tk.Frame(self.body, bg=p["bg"], padx=self._px(10), pady=self._px(7))
        container.pack(fill="both", expand=True)
        self._bind_drag(container)

        # Top row: status dot + group badge + action buttons
        top = tk.Frame(container, bg=p["bg"])
        top.pack(fill="x")
        self._bind_drag(top)

        self._status_dot = tk.Label(
            top,
            text="●",
            font=self._font(self.font_num, 8),
            fg=p["ok"],
            bg=p["bg"],
        )
        self._status_dot.pack(side="left", padx=(self._px(0), self._px(4)))
        self._bind_drag(self._status_dot)

        group = self._get_primary_group()
        grp_title = group.name if group else "Claude"
        kind = "사용" if self.config_data.get("show_used", False) else "남음"
        grp_lbl = tk.Label(
            top,
            text=f"{grp_title}  ·  {kind}",
            font=self._font(self.font_num, 9, "bold"),
            fg=p["text"],
            bg=p["bg"],
        )
        grp_lbl.pack(side="left")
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

        hide_btn = self._make_icon_btn(ctrl, "–", self.hide_window, font_size=10, padx=4)
        hide_btn.pack(side="left")

        # Metrics row: 5-hour | Weekly side-by-side
        metrics = tk.Frame(container, bg=p["bg"], pady=self._px(4))
        metrics.pack(fill="x")
        self._bind_drag(metrics)

        if group is None:
            msg = self.last_error if self.last_error else "한도 불러오는 중..."
            lbl = tk.Label(
                metrics,
                text=msg,
                font=self._font(self.font_ui, 8),
                fg=p["danger"] if self.last_error else p["subtext"],
                bg=p["bg"],
            )
            lbl.pack(anchor="w")
            self._bind_drag(lbl)
            return

        self._render_compact_slot(metrics, "5시간", group.five_hour, side="left", padx=(self._px(0), self._px(10)))
        sep = tk.Frame(metrics, bg=p["divider"], width=1, height=self._px(30))
        sep.pack(side="left", fill="y", padx=(self._px(0), self._px(10)), pady=self._px(2))
        self._bind_drag(sep)
        self._render_compact_slot(metrics, "주간", group.weekly, side="left", padx=(self._px(0), self._px(0)))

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

        t_lbl = tk.Label(hdr, text=title, font=self._font(self.font_ui, 8), fg=p["subtext"], bg=p["bg"])
        t_lbl.pack(side="left")
        self._bind_drag(t_lbl)

        frac = bucket.remaining_fraction if bucket else 0.0
        pct_text = self.pct_text(bucket)
        col = quota_color(frac, p) if bucket else p["muted"]

        pct_lbl = tk.Label(hdr, text=pct_text, font=self._font(self.font_num, 10, "bold"), fg=col, bg=p["bg"])
        pct_lbl.pack(side="left", padx=(self._px(5), self._px(6)))
        self._bind_drag(pct_lbl)

        cd_lbl = tk.Label(
            hdr,
            text=format_countdown(bucket.reset_time, compact=True) if bucket else "",
            font=self._font(self.font_num, 8),
            fg=p["muted"],
            bg=p["bg"],
        )
        cd_lbl.pack(side="right")
        self._bind_drag(cd_lbl)
        self._dynamic_labels.append(("compact", cd_lbl, bucket))

        bar_w = int(round(136 * self.scale * self.ui_scale))
        bar_h = max(3, int(round(6 * self.scale * self.ui_scale)))
        bar = tk.Canvas(slot, width=bar_w, height=bar_h, highlightthickness=0, bd=0, bg=p["bg"])
        bar.pack(fill="x", pady=(self._px(3), self._px(0)))
        draw_rounded_bar(bar, bar_w, bar_h, self.bar_fraction(bucket), p["track"], col, p["bg"])
        self._bind_drag(bar)

    def bar_fraction(self, bucket: Optional[QuotaBucket]) -> float:
        if bucket is None:
            return 0.0
        if self.config_data.get("show_used", False):
            return 1.0 - bucket.remaining_fraction
        return bucket.remaining_fraction

    def _render_expanded(self) -> None:
        p = self.palette
        wrap = tk.Frame(self.body, bg=p["bg"], padx=self._px(13), pady=self._px(11))
        wrap.pack(fill="both", expand=True)
        self._bind_drag(wrap, allow_dblclick_toggle=False)

        # Header
        header = tk.Frame(wrap, bg=p["bg"])
        header.pack(fill="x", pady=(self._px(0), self._px(8)))
        self._bind_drag(header)

        self._status_dot = tk.Label(header, text="●", font=self._font(self.font_num, 9), fg=p["ok"], bg=p["bg"])
        self._status_dot.pack(side="left", padx=(self._px(0), self._px(6)))
        self._bind_drag(self._status_dot)

        title = tk.Label(
            header,
            text="Claude Code 한도량",
            font=self._font(self.font_ui, 10, "bold"),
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

        hide_btn = self._make_icon_btn(ctrl, "–", self.hide_window, font_size=11, padx=5)
        hide_btn.pack(side="left")

        # Content cards
        if not self.snapshot or not self.snapshot.groups:
            card = tk.Frame(wrap, bg=p["card"], padx=self._px(12), pady=self._px(14), highlightbackground=p["border"], highlightthickness=1)
            card.pack(fill="x", pady=(self._px(0), self._px(8)))
            msg = self.last_error if self.last_error else "실시간 한도 정보를 불러오는 중..."
            tk.Label(
                card,
                text=msg,
                font=self._font(self.font_ui, 9),
                fg=p["danger"] if self.last_error else p["subtext"],
                bg=p["card"],
                wraplength=self._px(280),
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
                font=self._font(self.font_ui, 8),
                fg=p["warn"],
                bg=p["bg"],
                wraplength=self._px(296),
                justify="left",
            )
            err_lbl.pack(fill="x", pady=(self._px(0), self._px(4)))

        # Footer
        footer = tk.Frame(wrap, bg=p["bg"])
        footer.pack(fill="x", pady=(self._px(2), self._px(0)))
        self._bind_drag(footer)

        self._footer_status = tk.Label(
            footer,
            text="",
            font=self._font(self.font_ui, 8),
            fg=p["muted"],
            bg=p["bg"],
        )
        self._footer_status.pack(side="left")
        self._bind_drag(self._footer_status)

        hint = tk.Label(
            footer,
            text="우클릭: 설정",
            font=self._font(self.font_ui, 8),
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
            padx=self._px(11),
            pady=self._px(9),
            highlightbackground=p["divider"],
            highlightthickness=1,
        )
        card.pack(fill="x", pady=(self._px(0), self._px(bottom_pad)))
        self._bind_drag(card, allow_dblclick_toggle=False)

        # Group title row
        g_hdr = tk.Frame(card, bg=p["card"])
        g_hdr.pack(fill="x")
        self._bind_drag(g_hdr, allow_dblclick_toggle=False)

        name_lbl = tk.Label(
            g_hdr,
            text=group.name,
            font=self._font(self.font_num, 9, "bold"),
            fg=p["text"],
            bg=p["card"],
        )
        name_lbl.pack(side="left")
        self._bind_drag(name_lbl, allow_dblclick_toggle=False)

        kind = "사용량 기준" if self.config_data.get("show_used", False) else "남은 양 기준"
        tk.Label(g_hdr, text=kind, font=self._font(self.font_ui, 7), fg=p["accent"], bg=p["btn_bg"], padx=self._px(5), pady=self._px(1)).pack(side="right")
        tk.Frame(card, bg=p["card"], height=self._px(6)).pack(fill="x")

        # Render 5h first, then weekly
        ordered: List[Tuple[str, QuotaBucket]] = []
        if group.five_hour:
            ordered.append(("5시간 한도", group.five_hour))
        if group.weekly:
            ordered.append(("주간 한도 (전체 모델)", group.weekly))
        for b in group.buckets:
            if b is not group.five_hour and b is not group.weekly:
                ordered.append((b.name, b))

        for i, (label_ko, bucket) in enumerate(ordered):
            self._render_bucket_row(card, label_ko, bucket, top_pad=(0 if i == 0 else 8))

    def _render_bucket_row(self, parent: tk.Widget, label_ko: str, bucket: QuotaBucket, top_pad: int) -> None:
        p = self.palette
        row = tk.Frame(parent, bg=p["card"])
        row.pack(fill="x", pady=(self._px(top_pad), self._px(0)))
        self._bind_drag(row, allow_dblclick_toggle=False)

        top_line = tk.Frame(row, bg=p["card"])
        top_line.pack(fill="x")
        self._bind_drag(top_line, allow_dblclick_toggle=False)

        tk.Label(top_line, text=label_ko, font=self._font(self.font_ui, 8, "bold"), fg=p["subtext"], bg=p["card"]).pack(side="left")

        col = quota_color(bucket.remaining_fraction, p)
        tk.Label(
            top_line,
            text=self.pct_text(bucket),
            font=self._font(self.font_num, 10, "bold"),
            fg=col,
            bg=p["card"],
        ).pack(side="right")

        bar_w = int(round(286 * self.scale * self.ui_scale))
        bar_h = max(4, int(round(8 * self.scale * self.ui_scale)))
        bar = tk.Canvas(row, width=bar_w, height=bar_h, highlightthickness=0, bd=0, bg=p["card"])
        bar.pack(fill="x", pady=(self._px(4), self._px(3)))
        draw_rounded_bar(bar, bar_w, bar_h, self.bar_fraction(bucket), p["track"], col, p["card"])
        self._bind_drag(bar, allow_dblclick_toggle=False)

        sub = tk.Frame(row, bg=p["card"])
        sub.pack(fill="x")
        self._bind_drag(sub, allow_dblclick_toggle=False)

        cd_lbl = tk.Label(
            sub,
            text=format_countdown(bucket.reset_time, compact=False),
            font=self._font(self.font_ui, 8),
            fg=p["subtext"],
            bg=p["card"],
        )
        cd_lbl.pack(side="left")
        self._dynamic_labels.append(("full", cd_lbl, bucket))

        tk.Label(
            sub,
            text=format_reset_local(bucket.reset_time),
            font=self._font(self.font_ui, 8),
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

    def _check_claude_running(self, now_ts: float) -> None:
        """Claude Code가 꺼진 채 EXIT_GRACE_SEC 초가 지나면 위젯을 종료."""
        if not bool(self.config_data.get("exit_with_claude", True)):
            return
        try:
            running = is_claude_code_running()
        except Exception:
            running = True  # 판별 실패 시 안전하게 유지
        if running:
            self._last_seen_claude_ts = now_ts
        elif now_ts - self._last_seen_claude_ts >= EXIT_GRACE_SEC:
            self.quit_app()

    def _tick_ui(self) -> None:
        now_ts = datetime.now(timezone.utc).timestamp()

        # Claude Code 실행 여부를 3초마다 확인 (Win32 프로세스 스냅샷, 가벼움)
        if now_ts - self._last_proc_check_ts >= 3.0:
            self._last_proc_check_ts = now_ts
            self._check_claude_running(now_ts)
            if self._quitting:
                return
            self._refresh_claude_pids()
            self._follow_claude_monitor()

        interval = int(self.config_data.get("interval_sec", 120))
        if interval > 0 and self._next_poll_at > 0 and now_ts >= self._next_poll_at and not self._fetching:
            self.trigger_refresh(manual=False)

        if not self._hidden:
            self._update_dynamic_texts()

        self.root.after(1000 if not self._fetching else 250, self._tick_ui)


def main() -> None:
    mutex = acquire_single_instance_mutex()
    if not mutex:
        wake_existing_instance()
        return

    enable_dpi_awareness()
    root = tk.Tk()
    QuotaWidgetApp(root)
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
