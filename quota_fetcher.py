"""Antigravity CLI (`/usage`) quota fetcher and parser."""

from __future__ import annotations

import atexit
import ctypes
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


CREATE_NO_WINDOW = 0x08000000
HIDDEN_DESKTOP_NAME = "AntigravityQuotaHiddenDesktop"
DIAG_LOG_PATH = Path(__file__).resolve().parent / "fetch_diag.json"
_HIDDEN_DESKTOP_LOCK = threading.Lock()
_HIDDEN_DESKTOP_HANDLE: Optional[int] = None
_HIDDEN_DESKTOP_ATEXIT_REGISTERED = False


if os.name == "nt":
    from ctypes import wintypes

    _GENERIC_READ = 0x80000000
    _GENERIC_ALL = 0x10000000
    _DESKTOP_MIN_ACCESS = 0x01C2  # CREATEWINDOW | READOBJECTS | WRITEOBJECTS | SWITCHDESKTOP
    _FILE_SHARE_READ_WRITE = 0x00000003
    _OPEN_EXISTING = 3
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    _HANDLE_FLAG_INHERIT = 0x00000001
    _STARTF_USESHOWWINDOW = 0x00000001
    _STARTF_USESTDHANDLES = 0x00000100
    _SW_HIDE = 0
    _WAIT_TIMEOUT = 0x00000102
    _EXTENDED_STARTUPINFO_PRESENT = 0x00080000
    _PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    class _SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    class _STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", ctypes.c_void_p),
            ("hStdOutput", ctypes.c_void_p),
            ("hStdError", ctypes.c_void_p),
        ]

    class _STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [
            ("StartupInfo", _STARTUPINFOW),
            ("lpAttributeList", ctypes.c_void_p),
        ]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", ctypes.c_void_p),
            ("hThread", ctypes.c_void_p),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _u32 = ctypes.WinDLL("user32", use_last_error=True)

    _u32.CreateDesktopW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    ]
    _u32.CreateDesktopW.restype = ctypes.c_void_p
    _u32.OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _u32.OpenDesktopW.restype = ctypes.c_void_p
    _u32.CloseDesktop.argtypes = [ctypes.c_void_p]
    _u32.CloseDesktop.restype = wintypes.BOOL
    _u32.GetThreadDesktop.argtypes = [wintypes.DWORD]
    _u32.GetThreadDesktop.restype = ctypes.c_void_p
    _u32.SetThreadDesktop.argtypes = [ctypes.c_void_p]
    _u32.SetThreadDesktop.restype = wintypes.BOOL
    _u32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    _u32.IsWindowVisible.restype = wintypes.BOOL
    _u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    _u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _u32.GetClassNameW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR, ctypes.c_int]
    _u32.GetClassNameW.restype = ctypes.c_int
    _u32.GetWindowTextW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR, ctypes.c_int]
    _u32.GetWindowTextW.restype = ctypes.c_int
    _u32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    _u32.GetWindowRect.restype = wintypes.BOOL

    _k32.GetCurrentThreadId.argtypes = []
    _k32.GetCurrentThreadId.restype = wintypes.DWORD
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = ctypes.c_void_p
    _k32.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    _k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _k32.CreatePipe.argtypes = [
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(_SECURITY_ATTRIBUTES), wintypes.DWORD,
    ]
    _k32.CreatePipe.restype = wintypes.BOOL
    _k32.SetHandleInformation.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
    _k32.SetHandleInformation.restype = wintypes.BOOL
    _k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(_SECURITY_ATTRIBUTES), wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    ]
    _k32.CreateFileW.restype = ctypes.c_void_p
    _k32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
        ctypes.c_void_p, ctypes.POINTER(_PROCESS_INFORMATION),
    ]
    _k32.CreateProcessW.restype = wintypes.BOOL
    _k32.ReadFile.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    _k32.ReadFile.restype = wintypes.BOOL
    _k32.CancelIoEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _k32.CancelIoEx.restype = wintypes.BOOL
    _k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    _k32.GetExitCodeProcess.restype = wintypes.BOOL
    _k32.TerminateProcess.argtypes = [ctypes.c_void_p, wintypes.UINT]
    _k32.TerminateProcess.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]
    _k32.CloseHandle.restype = wintypes.BOOL

    _create_pseudo_console = getattr(_k32, "CreatePseudoConsole", None)
    _close_pseudo_console = getattr(_k32, "ClosePseudoConsole", None)
    _init_attr_list = getattr(_k32, "InitializeProcThreadAttributeList", None)
    _update_attr_list = getattr(_k32, "UpdateProcThreadAttribute", None)
    _delete_attr_list = getattr(_k32, "DeleteProcThreadAttributeList", None)

    _CONPTY_AVAILABLE = all(
        fn is not None
        for fn in (
            _create_pseudo_console,
            _close_pseudo_console,
            _init_attr_list,
            _update_attr_list,
            _delete_attr_list,
        )
    )
    if _CONPTY_AVAILABLE:
        _create_pseudo_console.argtypes = [
            wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
        ]
        _create_pseudo_console.restype = ctypes.c_long
        _close_pseudo_console.argtypes = [ctypes.c_void_p]
        _close_pseudo_console.restype = None
        _init_attr_list.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t),
        ]
        _init_attr_list.restype = wintypes.BOOL
        _update_attr_list.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t,
            ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
        ]
        _update_attr_list.restype = wintypes.BOOL
        _delete_attr_list.argtypes = [ctypes.c_void_p]
        _delete_attr_list.restype = None
else:
    _CONPTY_AVAILABLE = False


def _read_terminal_delegation() -> Dict[str, Any]:
    info: Dict[str, Any] = {}
    if os.name != "nt":
        return info
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Console\%%Startup") as key:
            for name in ("DelegationConsole", "DelegationTerminal"):
                try:
                    val, _ = winreg.QueryValueEx(key, name)
                    info[name] = str(val)
                except OSError:
                    info[name] = None
    except OSError as exc:
        info["key_missing_or_error"] = str(exc)
    return info


def _list_visible_windows() -> Dict[int, Dict[str, Any]]:
    if os.name != "nt":
        return {}
    result: Dict[int, Dict[str, Any]] = {}
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_ssize_t)

    def _cb(hwnd: int, _lp: int) -> bool:
        if not _u32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            return True
        pid = wintypes.DWORD()
        _u32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        cls = ctypes.create_unicode_buffer(128)
        title = ctypes.create_unicode_buffer(256)
        _u32.GetClassNameW(ctypes.c_void_p(hwnd), cls, 128)
        _u32.GetWindowTextW(ctypes.c_void_p(hwnd), title, 256)
        rect = wintypes.RECT()
        _u32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect))
        exe = ""
        if pid.value:
            h = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if h:
                try:
                    blen = wintypes.DWORD(512)
                    pbuf = ctypes.create_unicode_buffer(512)
                    if _k32.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(blen)):
                        exe = Path(pbuf.value).name
                finally:
                    _k32.CloseHandle(h)
        result[int(hwnd)] = {
            "pid": int(pid.value),
            "exe": exe,
            "class": cls.value,
            "title": title.value[:120],
            "size": f"{rect.right - rect.left}x{rect.bottom - rect.top}",
        }
        return True

    try:
        _u32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return result


def _write_diag(diag: Dict[str, Any]) -> None:
    try:
        DIAG_LOG_PATH.write_text(json.dumps(diag, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def _close_hidden_desktop() -> None:
    global _HIDDEN_DESKTOP_HANDLE
    if os.name != "nt":
        return
    with _HIDDEN_DESKTOP_LOCK:
        h = _HIDDEN_DESKTOP_HANDLE
        _HIDDEN_DESKTOP_HANDLE = None
        if h:
            try:
                _u32.CloseDesktop(ctypes.c_void_p(h))
            except Exception:
                pass


def _ensure_hidden_desktop() -> Optional[str]:
    """Create or open a non-visible Win32 desktop so child/grandchild consoles never flash."""
    global _HIDDEN_DESKTOP_HANDLE, _HIDDEN_DESKTOP_ATEXIT_REGISTERED
    if os.name != "nt":
        return None
    with _HIDDEN_DESKTOP_LOCK:
        if _HIDDEN_DESKTOP_HANDLE:
            return HIDDEN_DESKTOP_NAME
        hdesk = _u32.CreateDesktopW(HIDDEN_DESKTOP_NAME, None, None, 0, _GENERIC_ALL, None)
        if not hdesk:
            hdesk = _u32.CreateDesktopW(HIDDEN_DESKTOP_NAME, None, None, 0, _DESKTOP_MIN_ACCESS, None)
        if not hdesk:
            hdesk = _u32.OpenDesktopW(HIDDEN_DESKTOP_NAME, 0, False, _DESKTOP_MIN_ACCESS)
        if not hdesk:
            return None
        _HIDDEN_DESKTOP_HANDLE = int(hdesk)
        if not _HIDDEN_DESKTOP_ATEXIT_REGISTERED:
            atexit.register(_close_hidden_desktop)
            _HIDDEN_DESKTOP_ATEXIT_REGISTERED = True
        return HIDDEN_DESKTOP_NAME


def _run_in_conpty_impl(
    cmd: List[str],
    timeout: int,
    cwd: Optional[str],
    use_hidden_desktop: bool,
    diag_notes: List[str],
) -> Optional[Tuple[int, str, str]]:
    if os.name != "nt" or not _CONPTY_AVAILABLE:
        diag_notes.append("conpty: unavailable")
        return None

    desktop_name: Optional[str] = None
    switched_desktop = False
    orig_desktop: Optional[int] = None
    if use_hidden_desktop:
        desktop_name = _ensure_hidden_desktop()
        if desktop_name and _HIDDEN_DESKTOP_HANDLE:
            orig_desktop = _u32.GetThreadDesktop(_k32.GetCurrentThreadId())
            if _u32.SetThreadDesktop(ctypes.c_void_p(_HIDDEN_DESKTOP_HANDLE)):
                switched_desktop = True
            else:
                diag_notes.append(f"conpty: SetThreadDesktop failed err={ctypes.get_last_error()}")
        else:
            diag_notes.append(f"conpty: hidden desktop unavailable err={ctypes.get_last_error()}")

    try:
        pty_sa = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), None, False)
        pty_in_r, pty_in_w = ctypes.c_void_p(), ctypes.c_void_p()
        pty_out_r, pty_out_w = ctypes.c_void_p(), ctypes.c_void_p()

        if not _k32.CreatePipe(ctypes.byref(pty_in_r), ctypes.byref(pty_in_w), ctypes.byref(pty_sa), 0):
            diag_notes.append(f"conpty: CreatePipe(in) failed err={ctypes.get_last_error()}")
            return None
        if not _k32.CreatePipe(ctypes.byref(pty_out_r), ctypes.byref(pty_out_w), ctypes.byref(pty_sa), 0):
            _k32.CloseHandle(pty_in_r)
            _k32.CloseHandle(pty_in_w)
            diag_notes.append(f"conpty: CreatePipe(out) failed err={ctypes.get_last_error()}")
            return None

        hpc = ctypes.c_void_p()
        coord_dword = wintypes.DWORD((30 << 16) | 120)
        hr = _create_pseudo_console(coord_dword, pty_in_r, pty_out_w, 0, ctypes.byref(hpc))
        _k32.CloseHandle(pty_in_r)
        _k32.CloseHandle(pty_out_w)
        if hr != 0 or not hpc.value:
            _k32.CloseHandle(pty_in_w)
            _k32.CloseHandle(pty_out_r)
            diag_notes.append(f"conpty: CreatePseudoConsole failed hr=0x{hr & 0xFFFFFFFF:08X}")
            return None

        def _drain_discard(handle: ctypes.c_void_p) -> None:
            buf = ctypes.create_string_buffer(4096)
            n = wintypes.DWORD()
            while _k32.ReadFile(handle, buf, 4096, ctypes.byref(n), None) and n.value > 0:
                pass

        t_pty = threading.Thread(target=_drain_discard, args=(pty_out_r,), daemon=True)
        t_pty.start()

        def _cleanup_pty() -> None:
            _close_pseudo_console(hpc)
            t_pty.join(timeout=1.0)
            if t_pty.is_alive():
                _k32.CancelIoEx(pty_out_r, None)
                t_pty.join(timeout=0.5)
            _k32.CloseHandle(pty_in_w)
            _k32.CloseHandle(pty_out_r)

        attr_size = ctypes.c_size_t(0)
        _init_attr_list(None, 1, 0, ctypes.byref(attr_size))
        if attr_size.value == 0:
            _cleanup_pty()
            diag_notes.append(f"conpty: InitAttrList(size) failed err={ctypes.get_last_error()}")
            return None

        attr_buf = ctypes.create_string_buffer(attr_size.value)
        attr_ptr = ctypes.cast(attr_buf, ctypes.c_void_p)
        if not _init_attr_list(attr_ptr, 1, 0, ctypes.byref(attr_size)):
            _cleanup_pty()
            diag_notes.append(f"conpty: InitAttrList failed err={ctypes.get_last_error()}")
            return None

        if not _update_attr_list(
            attr_ptr,
            0,
            _PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
            hpc,
            ctypes.sizeof(ctypes.c_void_p),
            None,
            None,
        ):
            _delete_attr_list(attr_ptr)
            _cleanup_pty()
            diag_notes.append(f"conpty: UpdateProcThreadAttribute failed err={ctypes.get_last_error()}")
            return None

        io_sa = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), None, True)
        out_r, out_w = ctypes.c_void_p(), ctypes.c_void_p()
        err_r, err_w = ctypes.c_void_p(), ctypes.c_void_p()

        if not _k32.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), ctypes.byref(io_sa), 0):
            _delete_attr_list(attr_ptr)
            _cleanup_pty()
            diag_notes.append(f"conpty: CreatePipe(stdout) failed err={ctypes.get_last_error()}")
            return None
        if not _k32.CreatePipe(ctypes.byref(err_r), ctypes.byref(err_w), ctypes.byref(io_sa), 0):
            _k32.CloseHandle(out_r)
            _k32.CloseHandle(out_w)
            _delete_attr_list(attr_ptr)
            _cleanup_pty()
            diag_notes.append(f"conpty: CreatePipe(stderr) failed err={ctypes.get_last_error()}")
            return None

        _k32.SetHandleInformation(out_r, _HANDLE_FLAG_INHERIT, 0)
        _k32.SetHandleInformation(err_r, _HANDLE_FLAG_INHERIT, 0)

        nul = _k32.CreateFileW(
            "NUL", _GENERIC_READ, _FILE_SHARE_READ_WRITE,
            ctypes.byref(io_sa), _OPEN_EXISTING, 0, None,
        )
        if nul == _INVALID_HANDLE_VALUE:
            nul = None

        si_ex = _STARTUPINFOEXW()
        si_ex.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
        if use_hidden_desktop and desktop_name:
            si_ex.StartupInfo.lpDesktop = desktop_name
        si_ex.StartupInfo.dwFlags = _STARTF_USESTDHANDLES | _STARTF_USESHOWWINDOW
        si_ex.StartupInfo.wShowWindow = _SW_HIDE
        si_ex.StartupInfo.hStdInput = nul
        si_ex.StartupInfo.hStdOutput = out_w
        si_ex.StartupInfo.hStdError = err_w
        si_ex.lpAttributeList = attr_ptr
        pi = _PROCESS_INFORMATION()

        cmd_buf = ctypes.create_unicode_buffer(subprocess.list2cmdline(cmd))
        ok = _k32.CreateProcessW(
            None, cmd_buf, None, None, True, _EXTENDED_STARTUPINFO_PRESENT,
            None, cwd, ctypes.byref(si_ex), ctypes.byref(pi),
        )
        create_err = ctypes.get_last_error()

        _k32.CloseHandle(out_w)
        _k32.CloseHandle(err_w)
        if nul:
            _k32.CloseHandle(nul)

        if not ok:
            _k32.CloseHandle(out_r)
            _k32.CloseHandle(err_r)
            _delete_attr_list(attr_ptr)
            _cleanup_pty()
            diag_notes.append(
                f"conpty(hidden={use_hidden_desktop},switched={switched_desktop}): CreateProcessW failed err={create_err}"
            )
            return None

        def _drain(handle: ctypes.c_void_p, chunks: List[bytes]) -> None:
            buf = ctypes.create_string_buffer(8192)
            n = wintypes.DWORD()
            while _k32.ReadFile(handle, buf, 8192, ctypes.byref(n), None) and n.value > 0:
                chunks.append(buf.raw[: n.value])

        out_chunks: List[bytes] = []
        err_chunks: List[bytes] = []
        t_out = threading.Thread(target=_drain, args=(out_r, out_chunks), daemon=True)
        t_err = threading.Thread(target=_drain, args=(err_r, err_chunks), daemon=True)
        t_out.start()
        t_err.start()

        try:
            wait_ms = max(1000, int(timeout * 1000))
            wait_res = _k32.WaitForSingleObject(pi.hProcess, wait_ms)
            if wait_res == _WAIT_TIMEOUT:
                _k32.TerminateProcess(pi.hProcess, 1)
                _k32.WaitForSingleObject(pi.hProcess, 2000)
                _k32.CancelIoEx(out_r, None)
                _k32.CancelIoEx(err_r, None)
                t_out.join(timeout=1.0)
                t_err.join(timeout=1.0)
                raise subprocess.TimeoutExpired(cmd, timeout)

            rc = wintypes.DWORD()
            _k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(rc))

            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)
            if t_out.is_alive():
                _k32.CancelIoEx(out_r, None)
                t_out.join(timeout=1.0)
            if t_err.is_alive():
                _k32.CancelIoEx(err_r, None)
                t_err.join(timeout=1.0)

            stdout_text = b"".join(out_chunks).decode("utf-8", errors="replace")
            stderr_text = b"".join(err_chunks).decode("utf-8", errors="replace")
            diag_notes.append(
                f"conpty(hidden={use_hidden_desktop},switched={switched_desktop}): ok rc={rc.value}"
            )
            return int(rc.value), stdout_text, stderr_text
        finally:
            _k32.CloseHandle(pi.hThread)
            _k32.CloseHandle(pi.hProcess)
            _cleanup_pty()
            _k32.CloseHandle(out_r)
            _k32.CloseHandle(err_r)
            _delete_attr_list(attr_ptr)
    finally:
        if switched_desktop and orig_desktop:
            try:
                _u32.SetThreadDesktop(ctypes.c_void_p(orig_desktop))
            except Exception:
                pass


def _run_in_conpty(
    cmd: List[str],
    timeout: int,
    cwd: Optional[str] = None,
    use_hidden_desktop: bool = True,
    diag_notes: Optional[List[str]] = None,
) -> Optional[Tuple[int, str, str]]:
    """Run `_run_in_conpty_impl` on a clean thread so `SetThreadDesktop` never affects caller."""
    notes = diag_notes if diag_notes is not None else []
    box: Dict[str, Any] = {"result": None, "exc": None}

    def _target() -> None:
        try:
            box["result"] = _run_in_conpty_impl(cmd, timeout, cwd, use_hidden_desktop, notes)
        except BaseException as exc:
            box["exc"] = exc

    t = threading.Thread(target=_target, name="ConptyWorkerThread", daemon=True)
    t.start()
    t.join()
    if box["exc"] is not None:
        raise box["exc"]
    return box["result"]


def _run_on_hidden_desktop(
    cmd: List[str],
    timeout: int,
    cwd: Optional[str] = None,
) -> Optional[Tuple[int, str, str]]:
    """Run `cmd` inside a hidden Win32 desktop; returns None if hidden desktop is unavailable."""
    desktop_name = _ensure_hidden_desktop()
    if not desktop_name:
        return None

    sa = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), None, True)
    out_r, out_w = ctypes.c_void_p(), ctypes.c_void_p()
    err_r, err_w = ctypes.c_void_p(), ctypes.c_void_p()

    if not _k32.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), ctypes.byref(sa), 0):
        raise OSError(ctypes.get_last_error(), "CreatePipe(stdout) failed")
    if not _k32.CreatePipe(ctypes.byref(err_r), ctypes.byref(err_w), ctypes.byref(sa), 0):
        _k32.CloseHandle(out_r)
        _k32.CloseHandle(out_w)
        raise OSError(ctypes.get_last_error(), "CreatePipe(stderr) failed")

    _k32.SetHandleInformation(out_r, _HANDLE_FLAG_INHERIT, 0)
    _k32.SetHandleInformation(err_r, _HANDLE_FLAG_INHERIT, 0)

    nul = _k32.CreateFileW(
        "NUL", _GENERIC_READ, _FILE_SHARE_READ_WRITE,
        ctypes.byref(sa), _OPEN_EXISTING, 0, None,
    )
    if nul == _INVALID_HANDLE_VALUE:
        nul = None

    si = _STARTUPINFOW()
    si.cb = ctypes.sizeof(_STARTUPINFOW)
    si.lpDesktop = desktop_name
    si.dwFlags = _STARTF_USESTDHANDLES | _STARTF_USESHOWWINDOW
    si.wShowWindow = _SW_HIDE
    si.hStdInput = nul
    si.hStdOutput = out_w
    si.hStdError = err_w
    pi = _PROCESS_INFORMATION()

    cmd_buf = ctypes.create_unicode_buffer(subprocess.list2cmdline(cmd))
    ok = _k32.CreateProcessW(
        None, cmd_buf, None, None, True, CREATE_NO_WINDOW,
        None, cwd, ctypes.byref(si), ctypes.byref(pi),
    )
    create_err = ctypes.get_last_error()

    # Close child-side handles in parent immediately so ReadFile observes EOF
    _k32.CloseHandle(out_w)
    _k32.CloseHandle(err_w)
    if nul:
        _k32.CloseHandle(nul)

    if not ok:
        _k32.CloseHandle(out_r)
        _k32.CloseHandle(err_r)
        raise OSError(create_err, f"CreateProcessW failed (err={create_err})")

    def _drain(handle: ctypes.c_void_p, chunks: List[bytes]) -> None:
        buf = ctypes.create_string_buffer(8192)
        n = wintypes.DWORD()
        while _k32.ReadFile(handle, buf, 8192, ctypes.byref(n), None) and n.value > 0:
            chunks.append(buf.raw[: n.value])

    out_chunks: List[bytes] = []
    err_chunks: List[bytes] = []
    t_out = threading.Thread(target=_drain, args=(out_r, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(err_r, err_chunks), daemon=True)
    t_out.start()
    t_err.start()

    try:
        wait_ms = max(1000, int(timeout * 1000))
        wait_res = _k32.WaitForSingleObject(pi.hProcess, wait_ms)
        if wait_res == _WAIT_TIMEOUT:
            _k32.TerminateProcess(pi.hProcess, 1)
            _k32.WaitForSingleObject(pi.hProcess, 2000)
            _k32.CancelIoEx(out_r, None)
            _k32.CancelIoEx(err_r, None)
            t_out.join(timeout=1.0)
            t_err.join(timeout=1.0)
            raise subprocess.TimeoutExpired(cmd, timeout)

        rc = wintypes.DWORD()
        _k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(rc))

        # Drain remaining buffered stdout/stderr; cancel if a detached grandchild kept a pipe open
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        if t_out.is_alive():
            _k32.CancelIoEx(out_r, None)
            t_out.join(timeout=1.0)
        if t_err.is_alive():
            _k32.CancelIoEx(err_r, None)
            t_err.join(timeout=1.0)

        stdout_text = b"".join(out_chunks).decode("utf-8", errors="replace")
        stderr_text = b"".join(err_chunks).decode("utf-8", errors="replace")
        return int(rc.value), stdout_text, stderr_text
    finally:
        _k32.CloseHandle(out_r)
        _k32.CloseHandle(err_r)
        _k32.CloseHandle(pi.hThread)
        _k32.CloseHandle(pi.hProcess)


@dataclass
class QuotaBucket:
    id: str
    name: str
    window: str  # "5h", "weekly", or raw label
    remaining_fraction: float  # 0.0 ~ 1.0
    reset_time: Optional[datetime]  # timezone-aware UTC datetime, or None if unused
    description: str = ""

    @property
    def percent(self) -> float:
        return max(0.0, min(100.0, self.remaining_fraction * 100.0))

    @property
    def is_5h(self) -> bool:
        w = self.window.lower()
        return w in ("5h", "5hour", "five_hour") or "five hour" in self.name.lower() or "5h" in self.id.lower()

    @property
    def is_weekly(self) -> bool:
        w = self.window.lower()
        return w in ("weekly", "7d", "week") or "weekly" in self.name.lower() or "weekly" in self.id.lower()


@dataclass
class QuotaGroup:
    name: str
    description: str = ""
    buckets: List[QuotaBucket] = field(default_factory=list)

    @property
    def short_name(self) -> str:
        low = self.name.lower()
        if "gemini" in low:
            return "Gemini"
        if "claude" in low or "gpt" in low:
            return "Claude·GPT"
        return self.name[:14]

    @property
    def five_hour(self) -> Optional[QuotaBucket]:
        for b in self.buckets:
            if b.is_5h:
                return b
        return None

    @property
    def weekly(self) -> Optional[QuotaBucket]:
        for b in self.buckets:
            if b.is_weekly:
                return b
        return None


@dataclass
class QuotaSnapshot:
    groups: List[QuotaGroup]
    fetched_at: datetime
    description: str = ""
    raw_error: Optional[str] = None


def find_agy_binary() -> Optional[str]:
    """Locate the official Antigravity CLI (`agy.exe`) reliably."""
    candidates: List[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "agy" / "bin" / "agy.exe")
    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        candidates.append(Path(user_profile) / "AppData" / "Local" / "agy" / "bin" / "agy.exe")
        candidates.append(Path(user_profile) / ".local" / "bin" / "agy.exe")

    for path in candidates:
        if path.is_file():
            return str(path)

    which = shutil.which("agy")
    if which:
        return which
    return None


def parse_iso_utc(ts: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 UTC timestamp; treat Unix epoch (<= 1971) as None (unused)."""
    if not ts or not isinstance(ts, str):
        return None
    ts = ts.strip()
    if not ts:
        return None
    try:
        if ts.endswith("Z"):
            dt = datetime.fromisoformat(ts[:-1] + "+00:00")
        else:
            dt = datetime.fromisoformat(ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        if dt.year <= 1971:
            return None
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_tsv_fallback(text: str) -> List[QuotaGroup]:
    """Fallback parser for tab-separated text output from `agy -p /usage`."""
    groups_map: dict[str, QuotaGroup] = {}
    for line in text.splitlines():
        parts = [p.strip() for p in line.split("\t")]
        if len(parts) < 3:
            continue
        group_name, label, pct_str = parts[0], parts[1], parts[2]
        reset_str = parts[3] if len(parts) >= 4 else ""
        m = re.search(r"(\d+(?:\.\d+)?)\s*%", pct_str)
        if not m:
            continue
        frac = float(m.group(1)) / 100.0
        low_label = label.lower()
        window = "5h" if ("five hour" in low_label or "5h" in low_label or "5-hour" in low_label) else (
            "weekly" if "weekly" in low_label else label
        )
        bucket = QuotaBucket(
            id=f"{group_name.lower().replace(' ', '-')}-{window}",
            name=label,
            window=window,
            remaining_fraction=frac,
            reset_time=parse_iso_utc(reset_str),
        )
        if group_name not in groups_map:
            groups_map[group_name] = QuotaGroup(name=group_name)
        groups_map[group_name].buckets.append(bucket)
    return list(groups_map.values())


def parse_usage_json(raw_stdout: str, fetched_at: Optional[datetime] = None) -> QuotaSnapshot:
    """Parse stdout from `agy -p "/usage" --output-format json`."""
    now = fetched_at or datetime.now(timezone.utc)
    payload = json.loads(raw_stdout)

    status = str(payload.get("status", "")).upper()
    if status and status != "SUCCESS":
        err = payload.get("error") or f"agy returned status={status}"
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=str(err))

    command = payload.get("command") or {}
    data = command.get("data") or {}
    raw_groups = data.get("groups") or []

    groups: List[QuotaGroup] = []
    for g in raw_groups:
        buckets: List[QuotaBucket] = []
        for b in g.get("buckets") or []:
            frac_val = b.get("remaining_fraction")
            if frac_val is None:
                continue
            try:
                frac = float(frac_val)
            except (TypeError, ValueError):
                continue
            buckets.append(
                QuotaBucket(
                    id=str(b.get("id", "")),
                    name=str(b.get("name", "")),
                    window=str(b.get("window", "")),
                    remaining_fraction=frac,
                    reset_time=parse_iso_utc(b.get("reset_time")),
                    description=str(b.get("description", "")),
                )
            )
        groups.append(
            QuotaGroup(
                name=str(g.get("name", "Unknown")),
                description=str(g.get("description", "")),
                buckets=buckets,
            )
        )

    if not groups and payload.get("response"):
        groups = _parse_tsv_fallback(str(payload["response"]))

    return QuotaSnapshot(
        groups=groups,
        fetched_at=now,
        description=str(data.get("description", "")),
    )


def fetch_quota(timeout: int = 30) -> QuotaSnapshot:
    """Run `agy -p "/usage" --output-format json` without flashing a console window."""
    agy_bin = find_agy_binary()
    now = datetime.now(timezone.utc)
    if not agy_bin:
        return QuotaSnapshot(
            groups=[],
            fetched_at=now,
            raw_error="agy CLI를 찾을 수 없습니다. (%LOCALAPPDATA%\\agy\\bin\\agy.exe)",
        )

    cmd = [agy_bin, "-p", "/usage", "--output-format", "json"]
    run_cwd = str(Path(agy_bin).parent) if Path(agy_bin).parent.is_dir() else None
    diag_notes: List[str] = []
    runner_used = "none"
    t_start = time.perf_counter()

    # Observe any transient visible top-level windows that appear on the real desktop during fetch
    baseline_hwnds = set(_list_visible_windows().keys()) if os.name == "nt" else set()
    seen_new_hwnds: Dict[int, Dict[str, Any]] = {}
    watch_stop = threading.Event()

    def _watch_windows() -> None:
        while not watch_stop.is_set():
            cur = _list_visible_windows()
            for hwnd, info in cur.items():
                if hwnd not in baseline_hwnds and hwnd not in seen_new_hwnds:
                    seen_new_hwnds[hwnd] = info
            watch_stop.wait(0.05)

    watcher = threading.Thread(target=_watch_windows, name="FlashWatcher", daemon=True) if os.name == "nt" else None
    if watcher:
        watcher.start()

    try:
        run_result = None
        if os.name == "nt":
            run_result = _run_in_conpty(cmd, timeout=timeout, cwd=run_cwd, use_hidden_desktop=True, diag_notes=diag_notes)
            if run_result is not None:
                runner_used = "conpty+hidden"
            else:
                run_result = _run_in_conpty(cmd, timeout=timeout, cwd=run_cwd, use_hidden_desktop=False, diag_notes=diag_notes)
                if run_result is not None:
                    runner_used = "conpty"
            if run_result is None:
                run_result = _run_on_hidden_desktop(cmd, timeout=timeout, cwd=run_cwd)
                if run_result is not None:
                    runner_used = "hidden_desktop"
        if run_result is not None:
            returncode, raw_stdout, raw_stderr = run_result
        else:
            runner_used = "subprocess"
            proc = subprocess.run(
                cmd,
                cwd=run_cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            returncode = proc.returncode
            raw_stdout = proc.stdout or ""
            raw_stderr = proc.stderr or ""
    except subprocess.TimeoutExpired:
        watch_stop.set()
        if watcher:
            watcher.join(timeout=0.5)
        _write_diag({
            "timestamp": datetime.now().astimezone().isoformat(),
            "agy_bin": agy_bin,
            "runner": runner_used,
            "notes": diag_notes,
            "delegation": _read_terminal_delegation(),
            "new_visible_windows": list(seen_new_hwnds.values()),
            "error": "timeout",
        })
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=f"조회 시간 초과 ({timeout}초)")
    except OSError as exc:
        watch_stop.set()
        if watcher:
            watcher.join(timeout=0.5)
        _write_diag({
            "timestamp": datetime.now().astimezone().isoformat(),
            "agy_bin": agy_bin,
            "runner": runner_used,
            "notes": diag_notes,
            "delegation": _read_terminal_delegation(),
            "new_visible_windows": list(seen_new_hwnds.values()),
            "error": str(exc),
        })
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=f"agy 실행 실패: {exc}")
    finally:
        watch_stop.set()
        if watcher:
            watcher.join(timeout=0.5)

    _write_diag({
        "timestamp": datetime.now().astimezone().isoformat(),
        "agy_bin": agy_bin,
        "runner": runner_used,
        "notes": diag_notes,
        "delegation": _read_terminal_delegation(),
        "elapsed_ms": int((time.perf_counter() - t_start) * 1000),
        "returncode": returncode,
        "new_visible_windows": list(seen_new_hwnds.values()),
    })

    stdout = raw_stdout.strip()
    stderr = raw_stderr.strip()

    if not stdout:
        err_msg = stderr.splitlines()[-1] if stderr else f"응답 없음 (exit={returncode})"
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=err_msg)

    try:
        return parse_usage_json(stdout, fetched_at=datetime.now(timezone.utc))
    except json.JSONDecodeError:
        groups = _parse_tsv_fallback(stdout)
        if groups:
            return QuotaSnapshot(groups=groups, fetched_at=datetime.now(timezone.utc))
        snippet = (stderr or stdout)[:160]
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=f"응답 파싱 실패: {snippet}")


def format_percent(fraction: float) -> str:
    pct = max(0.0, min(100.0, fraction * 100.0))
    if pct >= 99.95:
        return "100%"
    if pct <= 0.05:
        return "0%"
    return f"{pct:.1f}%"


def format_countdown(reset_time: Optional[datetime], now: Optional[datetime] = None, compact: bool = False) -> str:
    if reset_time is None:
        return "미사용" if not compact else "대기"
    cur = now or datetime.now(timezone.utc)
    delta = int((reset_time - cur).total_seconds())
    if delta <= 0:
        return "곧 리셋"
    days, rem = divmod(delta, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)

    if compact:
        if days > 0:
            return f"{days}d {hours}h"
        if hours > 0:
            return f"{hours}h {minutes:02d}m"
        if minutes > 0:
            return f"{minutes}m {seconds:02d}s"
        return f"{seconds}s"

    if days > 0:
        return f"{days}일 {hours}시간 남음"
    if hours > 0:
        return f"{hours}시간 {minutes}분 남음"
    if minutes > 0:
        return f"{minutes}분 {seconds:02d}초 남음"
    return f"{seconds}초 남음"


def format_reset_local(reset_time: Optional[datetime]) -> str:
    if reset_time is None:
        return "사용 시 카운트 시작"
    local_dt = reset_time.astimezone()
    now_local = datetime.now().astimezone()
    weekdays = ["월", "화", "수", "목", "금", "토", "일"]
    wd = weekdays[local_dt.weekday()]
    if local_dt.date() == now_local.date():
        return f"오늘 {local_dt.strftime('%H:%M')} 리셋"
    delta_days = (local_dt.date() - now_local.date()).days
    if delta_days == 1:
        return f"내일 {local_dt.strftime('%H:%M')} 리셋"
    return f"{local_dt.strftime('%m/%d')}({wd}) {local_dt.strftime('%H:%M')} 리셋"


def short_model_summary(description: str) -> str:
    """Turn 'Models within this group: A, B, C' into a concise bullet list."""
    if not description:
        return ""
    if ":" in description:
        description = description.split(":", 1)[1].strip()
    names = [n.strip() for n in description.split(",") if n.strip()]
    if len(names) > 4:
        return " · ".join(names[:4]) + f" 외 {len(names) - 4}개"
    return " · ".join(names)
