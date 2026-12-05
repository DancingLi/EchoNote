from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend.autostart import build_autostart_command, get_autostart_enabled, set_autostart_enabled
from backend.server import create_app
from backend.tray import WindowsTrayController, signal_existing_instance


class TestTrayAndAutostart(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows-only System Tray & IPC test")
    def test_tray_controller_lifecycle_and_single_instance_signals(self) -> None:
        opened = threading.Event()
        quitted = threading.Event()
        cls = "EchoNoteUnitTestTrayWnd"

        tray = WindowsTrayController(
            icon_path=Path(__file__).resolve().parent.parent / "assets" / "echonote.ico",
            on_open=opened.set,
            on_quit=quitted.set,
            on_start_recording=lambda: None,
            on_stop_recording=lambda: None,
            get_recorder_status=lambda: {"active": False, "elapsed_sec": 0.0},
            class_name=cls,
        )
        try:
            self.assertTrue(tray.start())
            self.assertTrue(tray.active)
            self.assertGreater(tray.hwnd, 0)

            self.assertTrue(signal_existing_instance(show_window=True, class_name=cls))
            self.assertTrue(opened.wait(timeout=2.0))

            self.assertTrue(signal_existing_instance(quit_app=True, class_name=cls))
            self.assertTrue(quitted.wait(timeout=2.0))
        finally:
            tray.stop()
        self.assertFalse(tray.active)

    @unittest.skipUnless(os.name == "nt", "Windows-only registry test")
    def test_windows_autostart_registry_roundtrip_isolated_key(self) -> None:
        import winreg

        test_key = r"Software\EchoNoteUnitTestAutostart"
        test_approved = r"Software\EchoNoteUnitTestAutostartApproved"
        val_name = "EchoNoteTest"
        try:
            self.assertFalse(
                get_autostart_enabled(key_path=test_key, value_name=val_name, approved_key_path=test_approved)
            )
            cmd = build_autostart_command()
            self.assertIn("--background", cmd)

            enabled = set_autostart_enabled(
                True,
                command=cmd,
                key_path=test_key,
                value_name=val_name,
                approved_key_path=test_approved,
            )
            self.assertTrue(enabled)
            self.assertTrue(
                get_autostart_enabled(key_path=test_key, value_name=val_name, approved_key_path=test_approved)
            )

            disabled = set_autostart_enabled(
                False,
                key_path=test_key,
                value_name=val_name,
                approved_key_path=test_approved,
            )
            self.assertFalse(disabled)
            self.assertFalse(
                get_autostart_enabled(key_path=test_key, value_name=val_name, approved_key_path=test_approved)
            )
        finally:
            for k in (test_key, test_approved):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, k)
                except OSError:
                    pass

    def test_app_lifecycle_and_settings_endpoints(self) -> None:
        hidden_ev = threading.Event()
        quit_ev = threading.Event()
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "test.db"
            with (
                mock.patch("backend.server.get_autostart_enabled", return_value=False),
                mock.patch("backend.server.set_autostart_enabled", side_effect=lambda v: bool(v)) as mock_set,
            ):
                app = create_app(
                    db_path=db_path,
                    on_request_exit=quit_ev.set,
                    on_request_hide=hidden_ev.set,
                )
                with TestClient(app) as client:
                    st = client.get("/api/system/status").json()
                    self.assertTrue(st["desktop_mode"])
                    self.assertFalse(st["tray_active"])

                    s0 = client.get("/api/settings").json()
                    self.assertTrue(s0["close_to_tray"])
                    self.assertFalse(s0["launch_on_startup"])

                    r_patch = client.patch("/api/settings", json={"close_to_tray": False, "launch_on_startup": True})
                    self.assertEqual(r_patch.status_code, 200)
                    mock_set.assert_called_once_with(True)
                    self.assertFalse(r_patch.json()["close_to_tray"])

                    r_hide = client.post("/api/app/hide")
                    self.assertEqual(r_hide.status_code, 200)
                    self.assertTrue(hidden_ev.is_set())

                    r_quit = client.post("/api/app/quit")
                    self.assertEqual(r_quit.status_code, 200)
                    self.assertTrue(quit_ev.wait(timeout=2.0))


if __name__ == "__main__":
    unittest.main()
