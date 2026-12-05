from __future__ import annotations

import argparse
import ctypes
import os
import queue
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
APP_MUTEX_NAME = "EchoNoteStudioAppMutex"
ERROR_ALREADY_EXISTS = 183

# Keep strong references to Win32 HICON handles, WinForms timers, & mutex for process lifetime
_WIN32_ICON_HANDLES: list[int] = []
_APP_MUTEX_HANDLE: int = 0
_KEEPALIVE_REFS: list = []


def _set_windows_app_id(app_id: str) -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def _acquire_single_instance_mutex(name: str = APP_MUTEX_NAME) -> bool:
    """Create the named app mutex. Returns True if we are the primary instance, False if another already holds it."""
    global _APP_MUTEX_HANDLE
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, False, name)
        err = ctypes.get_last_error()
        if handle:
            _APP_MUTEX_HANDLE = int(handle)
        if err == ERROR_ALREADY_EXISTS:
            return False
        return True
    except Exception:
        return True


def _release_app_mutex() -> None:
    global _APP_MUTEX_HANDLE
    if os.name != "nt" or not _APP_MUTEX_HANDLE:
        return
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle(_APP_MUTEX_HANDLE)
    except Exception:
        pass
    _APP_MUTEX_HANDLE = 0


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


def _bring_hwnd_foreground(hwnd: int) -> None:
    if os.name != "nt" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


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
    parser.add_argument("--background", action="store_true", help="Start silently in the Windows System Tray without showing the window")
    parser.add_argument("--quit", action="store_true", help="Signal an already-running EchoNote instance to exit cleanly")
    args = parser.parse_args()

    from backend.tray import WindowsTrayController, signal_existing_instance
    from backend.version import APP_USER_MODEL_ID

    if args.quit:
        signal_existing_instance(quit_app=True)
        return 0

    is_desktop_mode = not args.headless and not args.browser

    if is_desktop_mode:
        # Instant single-instance wakeup if EchoNote is already running (foreground or hidden in tray)
        if signal_existing_instance(show_window=not args.background):
            return 0

        _set_windows_app_id(APP_USER_MODEL_ID)
        if not _acquire_single_instance_mutex():
            # Another instance is mid-startup; wait briefly for its tray window then wake it up
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if signal_existing_instance(show_window=not args.background):
                    break
                time.sleep(0.2)
            _release_app_mutex()
            return 0
    else:
        _set_windows_app_id(APP_USER_MODEL_ID)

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

    ui_cmds: queue.Queue[str] = queue.Queue()
    quitting = threading.Event()
    exit_lock = threading.Lock()
    server_holder: list[uvicorn.Server] = []
    tray_holder: list[WindowsTrayController] = []
    app_holder: list = []

    def request_show() -> None:
        if not quitting.is_set():
            ui_cmds.put("show")

    def request_hide() -> None:
        if not quitting.is_set():
            ui_cmds.put("hide")

    def request_exit() -> None:
        with exit_lock:
            if quitting.is_set():
                return
            quitting.set()

        # Safely preserve any active meeting recording before shutting down
        if app_holder:
            app_ref = app_holder[0]
            try:
                if app_ref.state.recorder.status().get("active"):
                    app_ref.state.stop_recording_and_save(auto_transcribe=False)
            except Exception:
                pass
            try:
                hotkey = getattr(app_ref.state, "hotkey", None)
                if hotkey is not None:
                    hotkey.stop()
            except Exception:
                pass

        for t in list(tray_holder):
            try:
                t.stop()
            except Exception:
                pass

        ui_cmds.put("quit")

        for s in list(server_holder):
            s.should_exit = True

    fastapi_app = create_app(
        on_request_exit=request_exit if is_desktop_mode else None,
        on_request_hide=request_hide if is_desktop_mode else None,
        enable_global_hotkey=not args.headless,
    )
    app_holder.append(fastapi_app)

    config = uvicorn.Config(fastapi_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server_holder.append(server)

    server_thread = threading.Thread(target=server.run, name="echonote-uvicorn", daemon=True)
    server_thread.start()

    if not _wait_for_server(url, timeout=18.0):
        print(f"EchoNote server failed to start at {url}", file=sys.stderr)
        _release_app_mutex()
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

    icon_candidate = APP_ROOT / "assets" / "echonote.ico"

    def _tray_stop_recording() -> None:
        if fastapi_app.state.recorder.status().get("active"):
            fastapi_app.state.stop_recording_and_save(auto_transcribe=True)

    tray = WindowsTrayController(
        icon_path=icon_candidate,
        on_open=request_show,
        on_quit=request_exit,
        on_start_recording=fastapi_app.state.start_silent_recording,
        on_stop_recording=_tray_stop_recording,
        get_recorder_status=fastapi_app.state.recorder.status,
    )
    tray.start()
    tray_holder.append(tray)
    fastapi_app.state.tray = tray

    try:
        import webview

        win = webview.create_window(
            title=WINDOW_TITLE,
            url=url,
            width=1400,
            height=900,
            min_size=(1024, 680),
            hidden=bool(args.background),
            background_color="#FAFAF9",
            text_select=True,
        )

        hwnd_holder: list[int] = [0]
        hwnd_ready = threading.Event()

        def _sync_icon_async(hwnd: int) -> None:
            if not hwnd or not icon_candidate.is_file():
                return
            threading.Thread(
                target=_apply_windows_taskbar_icon_safe,
                args=(hwnd, icon_candidate, APP_USER_MODEL_ID),
                name="echonote-icon-sync",
                daemon=True,
            ).start()

        def _on_before_show() -> None:
            """Runs synchronously on the WinForms UI thread before initial show."""
            try:
                from webview.platforms import winforms as wf_mod  # type: ignore[import-not-found]
                import System.Windows.Forms as WinForms  # type: ignore[import-not-found]

                form = wf_mod.BrowserView.instances.get(win.uid)
                if form is None:
                    return
                hwnd_holder[0] = int(form.Handle.ToInt64())
                hwnd_ready.set()

                # UI-thread command pump — executes show/hide/quit natively on WinForms thread (zero Invoke deadlock!)
                cmd_timer = WinForms.Timer()
                cmd_timer.Interval = 60

                def _on_cmd_tick(_sender, _e) -> None:
                    while True:
                        try:
                            cmd = ui_cmds.get_nowait()
                        except queue.Empty:
                            break
                        hwnd = int(form.Handle.ToInt64())
                        if cmd == "show":
                            try:
                                if form.WindowState == WinForms.FormWindowState.Minimized:
                                    form.WindowState = WinForms.FormWindowState.Normal
                                form.Show()
                                prev_top = bool(form.TopMost)
                                form.TopMost = True
                                form.Activate()
                                form.TopMost = prev_top
                                _bring_hwnd_foreground(hwnd)
                                _sync_icon_async(hwnd)
                            except Exception:
                                pass
                        elif cmd == "hide":
                            try:
                                form.Hide()
                            except Exception:
                                pass
                        elif cmd == "quit":
                            quitting.set()
                            try:
                                cmd_timer.Stop()
                                form.Close()
                            except Exception:
                                try:
                                    WinForms.Application.Exit()
                                except Exception:
                                    pass
                            return

                cmd_timer.Tick += _on_cmd_tick
                cmd_timer.Start()
                _KEEPALIVE_REFS.append((cmd_timer, _on_cmd_tick))
            except Exception:
                pass

        def _on_closing() -> bool:
            """Intercept window X button on WinForms UI thread: hide to System Tray unless quitting."""
            if quitting.is_set():
                return True
            try:
                close_to_tray = bool(fastapi_app.state.db.get_settings().get("close_to_tray", True))
            except Exception:
                close_to_tray = True

            if close_to_tray and tray.active:
                try:
                    from webview.platforms import winforms as wf_mod  # type: ignore[import-not-found]

                    form = wf_mod.BrowserView.instances.get(win.uid)
                    if form is not None:
                        form.Hide()
                    return False  # Cancel FormClosing — stay alive in tray & remove from taskbar!
                except Exception:
                    pass

            quitting.set()
            return True

        win.events.before_show += _on_before_show
        win.events.closing += _on_closing

        # Initial deadlock-free Win32 taskbar icon & Shell AUMID sync
        if icon_candidate.is_file():
            def _win32_icon_worker() -> None:
                hwnd = hwnd_holder[0] if hwnd_ready.wait(timeout=12.0) else 0
                if not hwnd:
                    hwnd = _find_own_window_hwnd(WINDOW_TITLE, timeout=8.0)
                if hwnd:
                    time.sleep(0.25)
                    _apply_windows_taskbar_icon_safe(hwnd, icon_candidate, APP_USER_MODEL_ID)

            threading.Thread(target=_win32_icon_worker, name="echonote-icon-init", daemon=True).start()

        start_kwargs: dict = {"gui": "edgechromium"}
        if icon_candidate.is_file():
            start_kwargs["icon"] = str(icon_candidate)
        webview.start(**start_kwargs)
    except Exception as exc:
        print(f"Native desktop window unavailable ({exc}); falling back to default browser.", file=sys.stderr)
        if not args.background:
            webbrowser.open(url)
        try:
            while server_thread.is_alive() and not server.should_exit:
                time.sleep(0.4)
        except KeyboardInterrupt:
            pass
    finally:
        tray.stop()
        hotkey = getattr(fastapi_app.state, "hotkey", None)
        if hotkey is not None:
            hotkey.stop()
        server.should_exit = True
        server_thread.join(timeout=3.0)
        _release_app_mutex()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
