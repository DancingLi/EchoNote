from __future__ import annotations

import os
import sys
from pathlib import Path

from .config import APP_ROOT

STARTUP_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
STARTUP_VALUE_NAME = "EchoNote"


def build_autostart_command() -> str:
    """Build the Windows boot auto-start command launching EchoNote silently in the tray."""
    env_exe = os.environ.get("ECHONOTE_EXE_PATH", "").strip()
    if env_exe and Path(env_exe).is_file():
        return f'"{Path(env_exe).resolve()}" --background'

    installed_exe = APP_ROOT / "EchoNote.exe"
    if installed_exe.is_file():
        return f'"{installed_exe.resolve()}" --background'

    # Development fallback (pythonw.exe + desktop.py --background)
    py = Path(sys.executable).resolve()
    pythonw = py.with_name("pythonw.exe")
    launcher_py = pythonw if pythonw.is_file() else py
    desktop_py = (APP_ROOT / "desktop.py").resolve()
    return f'"{launcher_py}" "{desktop_py}" --background'


def get_autostart_enabled(
    *,
    key_path: str = STARTUP_RUN_KEY,
    value_name: str = STARTUP_VALUE_NAME,
    approved_key_path: str = STARTUP_APPROVED_KEY,
) -> bool:
    """Return True if EchoNote is enabled to auto-start on Windows sign-in."""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
        if not str(val or "").strip():
            return False

        # Respect Windows Task Manager's StartupApproved disabled state if present
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, approved_key_path, 0, winreg.KEY_READ) as akey:
                raw, _ = winreg.QueryValueEx(akey, value_name)
            if isinstance(raw, (bytes, bytearray)) and len(raw) >= 1 and raw[0] not in (0x02, 0x06):
                return False
        except FileNotFoundError:
            pass
        except OSError:
            pass

        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_autostart_enabled(
    enabled: bool,
    *,
    command: str | None = None,
    key_path: str = STARTUP_RUN_KEY,
    value_name: str = STARTUP_VALUE_NAME,
    approved_key_path: str = STARTUP_APPROVED_KEY,
) -> bool:
    """Enable or disable silent background launch on Windows startup via HKCU\\...\\Run."""
    if os.name != "nt":
        return False
    import winreg

    if enabled:
        cmd = command or build_autostart_command()
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, cmd)
        # Clear any Task Manager disabled override so Windows actually launches it
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, approved_key_path, 0, winreg.KEY_SET_VALUE) as akey:
                winreg.DeleteValue(akey, value_name)
        except OSError:
            pass
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, value_name)
        except FileNotFoundError:
            pass
        except OSError:
            pass

    return get_autostart_enabled(
        key_path=key_path,
        value_name=value_name,
        approved_key_path=approved_key_path,
    )
