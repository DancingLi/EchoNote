from __future__ import annotations

import argparse
import ctypes
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from ctypes import wintypes
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")

APP_ROOT = Path(os.environ.get("ECHONOTE_INSTALL_DIR") or Path(__file__).resolve().parent).resolve()
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

WINDOW_TITLE = "EchoNote — Qwen3-ASR Meeting Studio"

# Keep strong references to Win32 HICON handles & mutex for process lifetime
_WIN32_ICON_HANDLES: list[int] = []
_APP_MUTEX_HANDLE: int = 0


def _set_windows_app_id(app_id: str) -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def _create_app_mutex(name: str = "EchoNoteStudioAppMutex") -> None:
    global _APP_MUTEX_HANDLE
    if os.name != "nt":
        return
    try:
        _APP_MUTEX_HANDLE = ctypes.windll.kernel32.CreateMutexW(None, False, name)
    except Exception:
        pass


def _find_own_window_hwnd(title: str, timeout: float = 12.0) -> int:
    """Locate our process's top-level window using pure Win32 calls (zero cross-thread pythonnet calls)."""
    user32 = ctypes.windll.user32
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    own_pid = os.getpid()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) == own_pid:
                return int(hwnd)
        time.sleep(0.15)
    return 0


def _apply_windows_taskbar_icon_safe(hwnd: int, icon_path: Path, app_id: str) -> None:
    """Apply HiDPI taskbar/titlebar icons & Shell AppUserModel properties using deadlock-free Win32 APIs.

    IMPORTANT: Never touch pythonnet WinForms properties (form.Icon / form.ShowInTaskbar) from a
    background thread — pythonnet holds the Python GIL while WinForms synchronously waits on the UI
    thread, causing an AB-BA deadlock. Pure ctypes calls release the GIL, and SendMessageTimeoutW
    is strictly bounded so it can never freeze the window.
    """
    if os.name != "nt" or not hwnd or not icon_path.is_file():
        return
    try:
        user32 = ctypes.windll.user32
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        GCLP_HICON = -14
        GCLP_HICONSM = -34
        SMTO_ABORTIFHUNG = 0x0002

        cx_big = max(32, int(user32.GetSystemMetrics(11)))  # SM_CXICON
        cy_big = max(32, int(user32.GetSystemMetrics(12)))  # SM_CYICON
        cx_small = max(16, int(user32.GetSystemMetrics(49)))  # SM_CXSMICON
        cy_small = max(16, int(user32.GetSystemMetrics(50)))  # SM_CYSMICON

        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = ctypes.c_void_p

        h_big = user32.LoadImageW(0, str(icon_path), IMAGE_ICON, cx_big, cy_big, LR_LOADFROMFILE)
        h_small = user32.LoadImageW(0, str(icon_path), IMAGE_ICON, cx_small, cy_small, LR_LOADFROMFILE)

        set_class_ptr = getattr(user32, "SetClassLongPtrW", user32.SetClassLongW)
        set_class_ptr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        set_class_ptr.restype = ctypes.c_void_p

        user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t

        res = ctypes.c_void_p(0)
        if h_big:
            _WIN32_ICON_HANDLES.append(int(h_big))
            set_class_ptr(hwnd, GCLP_HICON, h_big)
            user32.SendMessageTimeoutW(hwnd, WM_SETICON, ICON_BIG, h_big, SMTO_ABORTIFHUNG, 1000, ctypes.byref(res))
        if h_small:
            _WIN32_ICON_HANDLES.append(int(h_small))
            set_class_ptr(hwnd, GCLP_HICONSM, h_small)
            user32.SendMessageTimeoutW(hwnd, WM_SETICON, ICON_SMALL, h_small, SMTO_ABORTIFHUNG, 1000, ctypes.byref(res))
    except Exception:
        pass

    # Bind Shell Property Store (RelaunchIconResource & AppUserModel.ID) for Windows 11 taskbar & pinning
    com_inited = False
    try:
        import pythoncom  # type: ignore[import-not-found]
        from win32com.propsys import propsys, pscon  # type: ignore[import-not-found]

        pythoncom.CoInitialize()
        com_inited = True
        store = propsys.SHGetPropertyStoreForWindow(hwnd)
        store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(app_id))
        store.SetValue(
            pscon.PKEY_AppUserModel_RelaunchDisplayNameResource,
            propsys.PROPVARIANTType("EchoNote"),
        )
        exe_path = os.environ.get("ECHONOTE_EXE_PATH") or str(APP_ROOT / "EchoNote.exe")
        if Path(exe_path).is_file():
            store.SetValue(
                pscon.PKEY_AppUserModel_RelaunchCommand,
                propsys.PROPVARIANTType(exe_path),
            )
            store.SetValue(
                pscon.PKEY_AppUserModel_RelaunchIconResource,
                propsys.PROPVARIANTType(f"{exe_path},0"),
            )
        else:
            store.SetValue(
                pscon.PKEY_AppUserModel_RelaunchIconResource,
                propsys.PROPVARIANTType(f"{icon_path},0"),
            )
        store.Commit()
    except Exception:
        pass
    finally:
        if com_inited:
            try:
                import pythoncom  # type: ignore[import-not-found]

                pythoncom.CoUninitialize()
            except Exception:
                pass


def _find_free_port(preferred: int = 18790) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
            except OSError:
                continue
    return preferred


def _wait_for_server(url: str, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/system/status", timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="EchoNote — Local Qwen3-ASR Meeting Transcription Studio")
    parser.add_argument("--port", type=int, default=18790, help="Local server port (default: 18790)")
    parser.add_argument("--browser", action="store_true", help="Open in default web browser instead of native desktop window")
    parser.add_argument("--headless", action="store_true", help="Start only the local API/UI server without opening a window")
    args = parser.parse_args()

    from backend.version import APP_USER_MODEL_ID

    _set_windows_app_id(APP_USER_MODEL_ID)
    _create_app_mutex()

    # When launched via pythonw.exe (no console), redirect logs to %LOCALAPPDATA%\EchoNote\echonote.log
    if sys.stdout is None or sys.stderr is None:
        from backend.config import DATA_DIR, ensure_directories

        ensure_directories()
        log_file = (DATA_DIR / "echonote.log").open("a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file

    port = _find_free_port(args.port)
    url = f"http://127.0.0.1:{port}"

    import uvicorn
    from backend.server import create_app

    window_holder: list = []
    server_holder: list[uvicorn.Server] = []

    def request_exit() -> None:
        for w in list(window_holder):
            try:
                w.destroy()
            except Exception:
                pass
        for s in list(server_holder):
            s.should_exit = True

    fastapi_app = create_app(on_request_exit=request_exit, enable_global_hotkey=not args.headless)
    config = uvicorn.Config(fastapi_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server_holder.append(server)

    server_thread = threading.Thread(target=server.run, name="echonote-uvicorn", daemon=True)
    server_thread.start()

    if not _wait_for_server(url, timeout=18.0):
        print(f"EchoNote server failed to start at {url}", file=sys.stderr)
        return 1

    print(f"EchoNote Studio running at {url}", flush=True)

    if args.headless:
        try:
            while server_thread.is_alive() and not server.should_exit:
                time.sleep(0.4)
        except KeyboardInterrupt:
            server.should_exit = True
        return 0

    if args.browser:
        webbrowser.open(url)
        try:
            while server_thread.is_alive() and not server.should_exit:
                time.sleep(0.4)
        except KeyboardInterrupt:
            server.should_exit = True
        return 0

    try:
        import webview

        icon_candidate = APP_ROOT / "assets" / "echonote.ico"
        win = webview.create_window(
            title=WINDOW_TITLE,
            url=url,
            width=1400,
            height=900,
            min_size=(1024, 680),
            background_color="#FAFAF9",
            text_select=True,
        )
        window_holder.append(win)

        # Deadlock-free background Win32 icon & Shell AUMID patcher (uses pure ctypes, never pythonnet cross-thread!)
        if icon_candidate.is_file():
            def _win32_icon_worker() -> None:
                hwnd = _find_own_window_hwnd(WINDOW_TITLE, timeout=15.0)
                if hwnd:
                    time.sleep(0.25)
                    _apply_windows_taskbar_icon_safe(hwnd, icon_candidate, APP_USER_MODEL_ID)

            threading.Thread(target=_win32_icon_worker, name="echonote-icon-sync", daemon=True).start()

        start_kwargs: dict = {"gui": "edgechromium"}
        if icon_candidate.is_file():
            start_kwargs["icon"] = str(icon_candidate)
        webview.start(**start_kwargs)
    except Exception as exc:
        print(f"Native desktop window unavailable ({exc}); falling back to default browser.", file=sys.stderr)
        webbrowser.open(url)
        try:
            while server_thread.is_alive() and not server.should_exit:
                time.sleep(0.4)
        except KeyboardInterrupt:
            pass
    finally:
        hotkey = getattr(fastapi_app.state, "hotkey", None)
        if hotkey is not None:
            hotkey.stop()
        server.should_exit = True
        server_thread.join(timeout=3.0)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
