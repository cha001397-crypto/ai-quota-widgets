"""Pure-Python Windows System Tray icon (Win32 Shell_NotifyIconW) with Pillow icon."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PIL import Image, ImageDraw


# 64-bit safe Win32 scalar types
LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
HWND = ctypes.c_void_p
HINSTANCE = ctypes.c_void_p
HICON = ctypes.c_void_p
HCURSOR = ctypes.c_void_p
HBRUSH = ctypes.c_void_p
HMENU = ctypes.c_void_p
HANDLE = ctypes.c_void_p

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HWND, wintypes.UINT, WPARAM, LPARAM)

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_SHOW_WIDGET = WM_USER + 21
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

MF_STRING = 0x00000000
MF_CHECKED = 0x00000008
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_BOTTOMALIGN = 0x0020


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", HINSTANCE),
        ("hIcon", HICON),
        ("hCursor", HCURSOR),
        ("hbrBackground", HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", HICON),
    ]


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", HICON),
    ]


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32

kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = HINSTANCE

user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.ATOM

user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, HINSTANCE]
user32.UnregisterClassW.restype = wintypes.BOOL

user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    HWND, HMENU, HINSTANCE, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = HWND

user32.DefWindowProcW.argtypes = [HWND, wintypes.UINT, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT

user32.DestroyWindow.argtypes = [HWND]
user32.DestroyWindow.restype = wintypes.BOOL

user32.PostMessageW.argtypes = [HWND, wintypes.UINT, WPARAM, LPARAM]
user32.PostMessageW.restype = wintypes.BOOL

user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostQuitMessage.restype = None

user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL

user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.TranslateMessage.restype = wintypes.BOOL

user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT

user32.LoadImageW.argtypes = [HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.LoadImageW.restype = HANDLE

user32.DestroyIcon.argtypes = [HICON]
user32.DestroyIcon.restype = wintypes.BOOL

user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = HMENU

user32.AppendMenuW.argtypes = [HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.AppendMenuW.restype = wintypes.BOOL

user32.DestroyMenu.argtypes = [HMENU]
user32.DestroyMenu.restype = wintypes.BOOL

user32.TrackPopupMenu.argtypes = [HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, HWND, ctypes.c_void_p]
user32.TrackPopupMenu.restype = wintypes.BOOL

user32.SetForegroundWindow.argtypes = [HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL

user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL

shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def ensure_app_icon(icon_path: Path) -> Path:
    """Create a crisp Antigravity Quota Monitor .ico file using Pillow."""
    if icon_path.is_file():
        return icon_path

    size = 128
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Dark rounded tile
    draw.rounded_rectangle((6, 6, size - 6, size - 6), radius=28, fill=(24, 27, 36, 255), outline=(66, 76, 98, 255), width=4)

    # Background gauge track ring
    draw.arc((24, 24, size - 24, size - 24), start=135, end=405, fill=(48, 55, 72, 255), width=14)
    # Active emerald/cyan gauge arc
    draw.arc((24, 24, size - 24, size - 24), start=135, end=350, fill=(52, 211, 153, 255), width=14)
    # Inner blue accent dot
    draw.ellipse((50, 50, size - 50, size - 50), fill=(96, 165, 250, 255))

    icon_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(icon_path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])
    return icon_path


class WinTrayIcon:
    """Runs a native Windows tray icon on a background message-loop thread."""

    def __init__(
        self,
        icon_path: Path,
        tooltip: str,
        on_left_click: Callable[[], None],
        menu_provider: Callable[[], List[Tuple[str, Optional[Callable[[], None]], bool]]],
        on_wake: Optional[Callable[[], None]] = None,
        class_name: str = "AntigravityQuotaTrayWndClass",
    ) -> None:
        self.icon_path = ensure_app_icon(icon_path)
        self._tooltip = tooltip[:127]
        self._on_left_click = on_left_click
        self._on_wake = on_wake or on_left_click
        self._menu_provider = menu_provider
        self._hwnd: Optional[int] = None
        self._hicon: Optional[int] = None
        self._hinstance = kernel32.GetModuleHandleW(None)
        self._class_name = class_name
        self._wndproc_ref = WNDPROC(self._wnd_proc)
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._menu_callbacks: dict[int, Callable[[], None]] = {}
        self._lock = threading.Lock()
        self._stopped = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_loop, name="TrayIconThread", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def update_tooltip(self, text: str) -> None:
        with self._lock:
            self._tooltip = text[:127]
            if not self._hwnd or self._stopped:
                return
            nid = self._make_nid(NIF_TIP)
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def stop(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            hwnd = self._hwnd
        if hwnd:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    def _make_nid(self, flags: int) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon
        nid.szTip = self._tooltip[:127]
        return nid

    def _run_loop(self) -> None:
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = self._hinstance
        wc.lpszClassName = self._class_name
        user32.RegisterClassExW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            0, self._class_name, "AntigravityQuotaTray", 0,
            0, 0, 0, 0,
            None, None, self._hinstance, None,
        )
        if not hwnd:
            self._ready.set()
            return

        hicon = user32.LoadImageW(
            None, str(self.icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE
        )

        with self._lock:
            self._hwnd = hwnd
            self._hicon = hicon
            nid = self._make_nid(NIF_MESSAGE | NIF_ICON | NIF_TIP)
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        with self._lock:
            if self._hwnd:
                nid = self._make_nid(0)
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                self._hwnd = None
            if self._hicon:
                user32.DestroyIcon(self._hicon)
                self._hicon = None
        user32.UnregisterClassW(self._class_name, self._hinstance)

    def _show_context_menu(self, hwnd: int) -> None:
        items = self._menu_provider()
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return

        self._menu_callbacks.clear()
        cmd_id = 1001
        for label, cb, checked in items:
            if label == "---":
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            else:
                flags = MF_STRING | (MF_CHECKED if checked else 0)
                user32.AppendMenuW(hmenu, flags, cmd_id, label)
                if cb is not None:
                    self._menu_callbacks[cmd_id] = cb
                cmd_id += 1

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(hmenu, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN, pt.x, pt.y, 0, hwnd, None)
        user32.PostMessageW(hwnd, 0, 0, 0)
        user32.DestroyMenu(hmenu)

    def _wnd_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_TRAYICON:
            event = lparam & 0xFFFF
            if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                try:
                    self._on_left_click()
                except Exception:
                    pass
                return 0
            if event == WM_RBUTTONUP:
                try:
                    self._show_context_menu(hwnd)
                except Exception:
                    pass
                return 0
        elif msg == WM_SHOW_WIDGET:
            try:
                self._on_wake()
            except Exception:
                pass
            return 0
        elif msg == WM_COMMAND:
            cmd_id = wparam & 0xFFFF
            cb = self._menu_callbacks.get(cmd_id)
            if cb:
                try:
                    cb()
                except Exception:
                    pass
            return 0
        elif msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        elif msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0

        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
