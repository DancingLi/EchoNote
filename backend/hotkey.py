from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes
from typing import Any, Callable

# Windows low-level keyboard hook constants
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012

VK_RMENU = 0xA5  # Right Alt (also AltGr on international layouts)
VK_OEM_2 = 0xBF  # '/' key (standard ANSI & Chinese IME keyboards)


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_HOOKPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    ctypes.c_int,
    wintypes.WPARAM,
    wintypes.LPARAM,
)


class GlobalSilentHotkeyListener:
    """Global Windows keyboard listener for Right Alt + '/' (silent meeting recording trigger).

    Uses a dedicated WH_KEYBOARD_LL thread so it reliably distinguishes Right Alt (VK_RMENU)
    from Left Alt (VK_LMENU) across all foreground applications without ever stealing focus,
    displaying notifications, playing a system ding, or blocking normal typing.
    """

    def __init__(
        self,
        on_trigger: Callable[[], None],
        *,
        debounce_sec: float = 0.8,
    ) -> None:
        self._on_trigger = on_trigger
        self._debounce_sec = debounce_sec
        self._stop_event = threading.Event()
        self._trigger_event = threading.Event()
        self._hook_thread: threading.Thread | None = None
        self._worker_thread: threading.Thread | None = None
        self._hook_thread_id: int = 0
        self._last_fire: float = 0.0
        self._ralt_down: bool = False
        self._active: bool = False
        # Keep ctypes callback reference alive for hook lifetime
        self._callback_ref: Any = None

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> bool:
        if os.name != "nt":
            return False
        if self._hook_thread and self._hook_thread.is_alive():
            return True

        self._stop_event.clear()
        self._trigger_event.clear()

        self._worker_thread = threading.Thread(
            target=self._dispatch_worker,
            name="echonote-hotkey-worker",
            daemon=True,
        )
        self._worker_thread.start()

        ready = threading.Event()
        self._hook_thread = threading.Thread(
            target=self._hook_loop,
            args=(ready,),
            name="echonote-hotkey-hook",
            daemon=True,
        )
        self._hook_thread.start()
        ready.wait(timeout=3.0)
        return self._active

    def stop(self) -> None:
        self._stop_event.set()
        self._trigger_event.set()
        if os.name == "nt" and self._hook_thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._hook_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._hook_thread and self._hook_thread.is_alive():
            self._hook_thread.join(timeout=2.0)
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
        self._active = False

    def _dispatch_worker(self) -> None:
        while not self._stop_event.is_set():
            self._trigger_event.wait()
            if self._stop_event.is_set():
                break
            self._trigger_event.clear()
            try:
                self._on_trigger()
            except Exception:
                # Stay 100% silent — never pop up dialogs or crash listener
                pass

    def _hook_loop(self, ready: threading.Event) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short

        self._hook_thread_id = int(kernel32.GetCurrentThreadId())

        def _low_level_proc(n_code: int, w_param: int, l_param: int) -> int:
            if n_code == 0 and l_param:
                kb = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                vk = int(kb.vkCode)
                if vk == VK_RMENU:
                    if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        self._ralt_down = True
                    elif w_param in (WM_KEYUP, WM_SYSKEYUP):
                        self._ralt_down = False
                elif vk == VK_OEM_2 and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    ralt_pressed = self._ralt_down or bool(user32.GetAsyncKeyState(VK_RMENU) & 0x8000)
                    if ralt_pressed:
                        now = time.monotonic()
                        if (now - self._last_fire) >= self._debounce_sec:
                            self._last_fire = now
                            self._trigger_event.set()
                        # Swallow only '/' while Right Alt is held to prevent Windows Alt-shortcut ding
                        return 1
            return int(user32.CallNextHookEx(hook_handle, n_code, w_param, l_param))

        self._callback_ref = _HOOKPROC(_low_level_proc)
        hook_handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._callback_ref, 0, 0)
        if not hook_handle:
            self._active = False
            ready.set()
            return

        self._active = True
        ready.set()

        msg = wintypes.MSG()
        try:
            while not self._stop_event.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), 0, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            user32.UnhookWindowsHookEx(hook_handle)
            self._active = False
            self._hook_thread_id = 0
