from __future__ import annotations

import os
import threading
import time
import unittest

from backend.hotkey import GlobalSilentHotkeyListener


class TestGlobalSilentHotkey(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows-only WH_KEYBOARD_LL test")
    def test_hook_lifecycle_starts_and_stops_cleanly(self) -> None:
        fired = threading.Event()
        listener = GlobalSilentHotkeyListener(on_trigger=fired.set)
        started = listener.start()
        try:
            self.assertTrue(started)
            self.assertTrue(listener.active)
            time.sleep(0.1)
            self.assertFalse(fired.is_set())
        finally:
            listener.stop()
        self.assertFalse(listener.active)


if __name__ == "__main__":
    unittest.main()
