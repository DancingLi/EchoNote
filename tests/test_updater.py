from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from backend import updater as updater_mod
from backend.updater import AutoUpdater, is_newer_version, parse_semver


class TestAutoUpdater(unittest.TestCase):
    def test_semver_comparison(self) -> None:
        self.assertEqual(parse_semver("v1.2.3"), (1, 2, 3))
        self.assertEqual(parse_semver("2.0.1-beta.1"), (2, 0, 1))
        self.assertTrue(is_newer_version("1.0.1", "1.0.0"))
        self.assertTrue(is_newer_version("v1.1.0", "1.0.9"))
        self.assertFalse(is_newer_version("1.0.0", "1.0.0"))
        self.assertFalse(is_newer_version("0.9.9", "1.0.0"))

    def test_check_download_and_sha256_verify(self) -> None:
        fake_exe = b"MZ-FAKE-INSTALLER-PAYLOAD-FOR-TEST" * 100
        expected_sha = hashlib.sha256(fake_exe).hexdigest()
        sha_body = f"{expected_sha}  EchoNote-Setup-9.9.9.exe\n".encode("utf-8")

        class _MockGitHub(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def do_GET(self) -> None:
                if self.path == "/releases/latest":
                    port = self.server.server_port
                    payload = json.dumps(
                        {
                            "tag_name": "v9.9.9",
                            "html_url": "https://example.com/releases/v9.9.9",
                            "body": "### What's new\n- Faster transcription\n- Auto-update verified",
                            "published_at": "2026-12-05T00:00:00Z",
                            "assets": [
                                {
                                    "name": "EchoNote-Setup-9.9.9.exe",
                                    "size": len(fake_exe),
                                    "browser_download_url": f"http://127.0.0.1:{port}/dl/EchoNote-Setup-9.9.9.exe",
                                },
                                {
                                    "name": "SHA256SUMS.txt",
                                    "size": len(sha_body),
                                    "browser_download_url": f"http://127.0.0.1:{port}/dl/SHA256SUMS.txt",
                                },
                            ],
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                elif self.path.endswith("EchoNote-Setup-9.9.9.exe"):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(fake_exe)))
                    self.end_headers()
                    self.wfile.write(fake_exe)
                elif self.path.endswith("SHA256SUMS.txt"):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(sha_body)))
                    self.end_headers()
                    self.wfile.write(sha_body)
                else:
                    self.send_response(404)
                    self.end_headers()

        srv = HTTPServer(("127.0.0.1", 0), _MockGitHub)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        try:
            with tempfile.TemporaryDirectory() as td:
                with (
                    mock.patch.object(updater_mod, "GITHUB_RELEASES_API", f"http://127.0.0.1:{port}/releases/latest"),
                    mock.patch.object(updater_mod, "DATA_DIR", Path(td)),
                ):
                    upd = AutoUpdater()
                    st = upd.check_for_updates()
                    self.assertTrue(st["update_available"])
                    self.assertEqual(st["latest_version"], "9.9.9")
                    self.assertEqual(st["status"], "available")

                    upd.start_download()
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        cur = upd.status()
                        if cur["status"] in ("ready", "error"):
                            break
                        time.sleep(0.05)

                    final = upd.status()
                    self.assertEqual(final["status"], "ready", final.get("error"))
                    self.assertEqual(final["percent"], 100.0)
                    dl_path = Path(final["downloaded_path"])
                    self.assertTrue(dl_path.is_file())
                    self.assertEqual(dl_path.read_bytes(), fake_exe)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
