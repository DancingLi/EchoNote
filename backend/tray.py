from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable

# Shared across Rust launcher (main.rs), Python desktop.py, and Inno Setup (echonote.iss)
TRAY_WINDOW_CLASS = "EchoNoteTrayControlWindow"
TRAY_WINDOW_TITLE = "EchoNote Tray Controller"

WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUIT = 0x0012
WM_ENDSESSION = 0x0016
WM_QUERYENDSESSION = 0x0011
WM_COMMAND = 0x0111
WM_TIMER = 0x0113
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_APP = 0x8000

WM_TRAYICON = WM_APP + 100
WM_ECHONOTE_SHOW = WM_APP + 101  # 0x8065 — Single-instance wakeup from EchoNote.exe / desktop.py
WM_ECHONOTE_QUIT = WM_APP + 102  # 0x8066 — Graceful exit signal from Inno Setup / CLI

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100
TPM_BOTTOMALIGN = 0x0020

CMD_OPEN = 1001
CMD_START_REC = 1002
CMD_STOP_REC = 1003
CMD_QUIT = 1004

_TIMER_SYNC_ID = 1

_WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    wintypes.HWND,
    wintypes.UINT,
    ctypes.c_size_t,
    ctypes.c_ssize_t,
)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def _configure_win32_apis() -> tuple[Any, Any, Any]:
    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32

    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    user32.UnregisterClassW.restype = wintypes.BOOL
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t

    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    user32.AppendMenuW.restype = wintypes.BOOL
    user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
    user32.SetMenuDefaultItem.restype = wintypes.BOOL
    user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        ctypes.c_void_p,
    ]
    user32.TrackPopupMenu.restype = wintypes.BOOL
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.DestroyMenu.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL

    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE,
        wintypes.LPCWSTR,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.DestroyIcon.restype = wintypes.BOOL
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    user32.LoadIconW.restype = wintypes.HICON

    user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    user32.KillTimer.restype = wintypes.BOOL

    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL

    return user32, shell32, kernel32


def signal_existing_instance(
    *,
    show_window: bool = True,
    quit_app: bool = False,
    class_name: str = TRAY_WINDOW_CLASS,
) -> bool:
    """Locate an already-running EchoNote tray control window and signal it to wake or quit."""
    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    user32.AllowSetForegroundWindow.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.PostMessageW.restype = wintypes.BOOL

    hwnd = user32.FindWindowW(class_name, None)
    if not hwnd:
        return False

    if quit_app:
        user32.PostMessageW(hwnd, WM_ECHONOTE_QUIT, 0, 0)
        return True

    if show_window:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            user32.AllowSetForegroundWindow(pid.value)
        user32.PostMessageW(hwnd, WM_ECHONOTE_SHOW, 0, 0)
    return True


def _format_mm_ss(seconds: float) -> str:
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    return f"{mins:02d}:{secs:02d}"


class WindowsTrayController:
    """Pure Win32 System Tray icon + single-instance wakeup controller (zero pythonnet/GIL coupling).

    Features:
    - Displays EchoNote icon in the Windows notification area (system tray) with zero balloon popups.
    - Double-click tray icon -> opens/restores the EchoNote main window.
    - Right-click context menu -> Open EchoNote / Start or Stop Recording / Quit EchoNote.
    - Receives WM_ECHONOTE_SHOW for instant single-instance wakeup from EchoNote.exe.
    - Receives WM_ECHONOTE_QUIT (Inno Setup upgrades) & WM_ENDSESSION (Windows shutdown) for clean exit.
    - Automatically restores the tray icon on Explorer restart (TaskbarCreated).
    """

    def __init__(
        self,
        *,
        icon_path: Path,
        on_open: Callable[[], None],
        on_quit: Callable[[], None],
        on_start_recording: Callable[[], None],
        on_stop_recording: Callable[[], None],
        get_recorder_status: Callable[[], dict[str, Any]],
        class_name: str = TRAY_WINDOW_CLASS,
    ) -> None:
        self._icon_path = Path(icon_path)
        self._on_open = on_open
        self._on_quit = on_quit
        self._on_start_recording = on_start_recording
        self._on_stop_recording = on_stop_recording
        self._get_recorder_status = get_recorder_status
        self._class_name = class_name

        self._thread: threading.Thread | None = None
        self._hwnd: int = 0
        self._hicon: int = 0
        self._owns_icon: bool = False
        self._active: bool = False
        self._last_tip: str = ""
        self._stop_requested = threading.Event()
        self._wndproc_ref: Any = None

    @property
    def active(self) -> bool:
        return self._active

    @property
    def hwnd(self) -> int:
        return self._hwnd

    def start(self) -> bool:
        if os.name != "nt":
            return False
        if self._thread and self._thread.is_alive():
            return self._active

        self._stop_requested.clear()
        ready = threading.Event()
        self._thread = threading.Thread(
            target=self._run_loop,
            args=(ready,),
            name="echonote-win32-tray",
            daemon=True,
        )
        self._thread.start()
        ready.wait(timeout=4.0)
        return self._active

    def stop(self) -> None:
        self._stop_requested.set()
        if os.name == "nt" and self._hwnd:
            try:
                user32 = ctypes.windll.user32
                user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
                user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.5)
        self._active = False

    def _build_tooltip(self) -> str:
        try:
            st = self._get_recorder_status() or {}
            if st.get("active"):
                return f"EchoNote — Recording ({_format_mm_ss(float(st.get('elapsed_sec') or 0))})"
        except Exception:
            pass
        return "EchoNote — Running in background (Right Alt + /)"

    def _run_loop(self, ready: threading.Event) -> None:
        user32, shell32, kernel32 = _configure_win32_apis()
        hinst = kernel32.GetModuleHandleW(None)
        wm_taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")

        # Load small HiDPI tray icon (falls back to default app icon if missing)
        cx_sm = max(16, int(user32.GetSystemMetrics(49)))
        cy_sm = max(16, int(user32.GetSystemMetrics(50)))
        if self._icon_path.is_file():
            self._hicon = int(
                user32.LoadImageW(0, str(self._icon_path), IMAGE_ICON, cx_sm, cy_sm, LR_LOADFROMFILE) or 0
            )
            self._owns_icon = bool(self._hicon)
        if not self._hicon:
            # IDI_APPLICATION = 32512
            self._hicon = int(user32.LoadIconW(None, ctypes.c_void_p(32512)) or 0)
            self._owns_icon = False

        def _make_nid(tip: str) -> _NOTIFYICONDATAW:
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = self._hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAYICON
            nid.hIcon = self._hicon
            nid.szTip = tip[:127]
            return nid

        def _add_icon() -> bool:
            tip = self._build_tooltip()
            self._last_tip = tip
            nid = _make_nid(tip)
            return bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))

        def _update_tooltip_if_changed() -> None:
            if not self._hwnd:
                return
            tip = self._build_tooltip()
            if tip == self._last_tip:
                return
            self._last_tip = tip
            nid = _make_nid(tip)
            nid.uFlags = NIF_TIP
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

        def _remove_icon() -> None:
            if not self._hwnd:
                return
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = self._hwnd
            nid.uID = 1
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

        def _spawn_async(fn: Callable[[], None]) -> None:
            def _worker() -> None:
                try:
                    fn()
                except Exception:
                    pass

            threading.Thread(target=_worker, name="echonote-tray-action", daemon=True).start()

        def _show_context_menu(hwnd: int) -> None:
            menu = user32.CreatePopupMenu()
            if not menu:
                return
            try:
                user32.AppendMenuW(menu, MF_STRING, CMD_OPEN, "Open EchoNote")
                user32.SetMenuDefaultItem(menu, CMD_OPEN, 0)
                user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)

                rec_active = False
                rec_elapsed = 0.0
                try:
                    st = self._get_recorder_status() or {}
                    rec_active = bool(st.get("active"))
                    rec_elapsed = float(st.get("elapsed_sec") or 0.0)
                except Exception:
                    pass

                if rec_active:
                    label = f"Stop Recording ({_format_mm_ss(rec_elapsed)}) && Transcribe"
                    user32.AppendMenuW(menu, MF_STRING, CMD_STOP_REC, label)
                else:
                    user32.AppendMenuW(menu, MF_STRING, CMD_START_REC, "Start Meeting Recording (Right Alt + /)")

                user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(menu, MF_STRING, CMD_QUIT, "Quit EchoNote")

                pt = _POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                # Required by Windows so clicking outside the popup closes it immediately (KB135788)
                user32.SetForegroundWindow(hwnd)
                cmd = int(
                    user32.TrackPopupMenu(
                        menu,
                        TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD | TPM_BOTTOMALIGN,
                        pt.x,
                        pt.y,
                        0,
                        hwnd,
                        None,
                    )
                )
                user32.PostMessageW(hwnd, WM_NULL, 0, 0)

                if cmd == CMD_OPEN:
                    self._on_open()
                elif cmd == CMD_START_REC:
                    _spawn_async(self._on_start_recording)
                elif cmd == CMD_STOP_REC:
                    _spawn_async(self._on_stop_recording)
                elif cmd == CMD_QUIT:
                    _spawn_async(self._on_quit)
            finally:
                user32.DestroyMenu(menu)

        def _wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == WM_TRAYICON:
                event = lparam & 0xFFFF
                if event == WM_LBUTTONDBLCLK:
                    self._on_open()
                    return 0
                if event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    _show_context_menu(hwnd)
                    return 0
            elif msg == WM_ECHONOTE_SHOW:
                self._on_open()
                return 0
            elif msg == WM_ECHONOTE_QUIT:
                _spawn_async(self._on_quit)
                return 0
            elif msg == WM_QUERYENDSESSION:
                return 1
            elif msg == WM_ENDSESSION:
                if wparam:
                    _spawn_async(self._on_quit)
                return 0
            elif msg == WM_TIMER and wparam == _TIMER_SYNC_ID:
                _update_tooltip_if_changed()
                return 0
            elif wm_taskbar_created and msg == wm_taskbar_created:
                _add_icon()
                return 0
            elif msg == WM_CLOSE:
                user32.KillTimer(hwnd, _TIMER_SYNC_ID)
                _remove_icon()
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wndproc_ref = _WNDPROC(_wnd_proc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name
        wc.hIcon = self._hicon
        wc.hIconSm = self._hicon

        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            # Class may already be registered in same process (e.g., during unit tests)
            err = ctypes.get_last_error()
            _ = err

        hwnd = user32.CreateWindowExW(
            0,
            self._class_name,
            TRAY_WINDOW_TITLE,
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            hinst,
            None,
        )
        if not hwnd:
            self._active = False
            ready.set()
            return

        self._hwnd = int(hwnd)
        added = _add_icon()
        user32.SetTimer(self._hwnd, _TIMER_SYNC_ID, 2000, None)
        self._active = bool(added)
        ready.set()

        msg = wintypes.MSG()
        try:
            while not self._stop_requested.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            _remove_icon()
            self._hwnd = 0
            self._active = False
            if self._owns_icon and self._hicon:
                user32.DestroyIcon(self._hicon)
                self._hicon = 0
                self._owns_icon = False
            try:
                user32.UnregisterClassW(self._class_name, hinst)
            except Exception:
                pass
