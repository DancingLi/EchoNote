from __future__ import annotations

import hashlib
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from .config import APP_ROOT, DATA_DIR
from .version import APP_NAME, APP_VERSION, GITHUB_RELEASES_API, GITHUB_REPO, GITHUB_REPO_URL

_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$", re.IGNORECASE)


def parse_semver(version_str: str) -> tuple[int, int, int]:
    m = _SEMVER_RE.match((version_str or "").strip())
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest: str, current: str) -> bool:
    return parse_semver(latest) > parse_semver(current)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AutoUpdater:
    """Checks GitHub Releases, downloads Windows setup .exe with SHA-256 verification, and self-updates."""

    def __init__(self, on_request_exit: Callable[[], None] | None = None) -> None:
        self._lock = threading.Lock()
        self._on_request_exit = on_request_exit
        self._state: dict[str, Any] = {
            "status": "idle",  # idle | checking | up_to_date | available | downloading | ready | installing | error
            "current_version": APP_VERSION,
            "latest_version": APP_VERSION,
            "update_available": False,
            "repo": GITHUB_REPO,
            "repo_url": GITHUB_REPO_URL,
            "release_url": f"{GITHUB_REPO_URL}/releases",
            "release_notes": "",
            "published_at": "",
            "asset_name": "",
            "asset_size": 0,
            "download_url": "",
            "sha256_url": "",
            "downloaded_path": "",
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "percent": 0.0,
            "checked_at": "",
            "error": "",
            "is_installed_app": (APP_ROOT / ".installed").is_file(),
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def check_for_updates(self) -> dict[str, Any]:
        with self._lock:
            if self._state["status"] in ("downloading", "installing"):
                return dict(self._state)
            self._state["status"] = "checking"
            self._state["error"] = ""

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        }
        try:
            with httpx.Client(timeout=15.0, follow_redirects=True) as client:
                resp = client.get(GITHUB_RELEASES_API, headers=headers)
                if resp.status_code == 404:
                    with self._lock:
                        self._state.update(
                            status="up_to_date",
                            latest_version=APP_VERSION,
                            update_available=False,
                            checked_at=_utc_now(),
                            error="",
                        )
                        return dict(self._state)
                if resp.status_code != 200:
                    raise RuntimeError(f"GitHub Releases API returned HTTP {resp.status_code}")
                data = resp.json()

            tag = str(data.get("tag_name") or "").strip()
            latest = tag.lstrip("vV") or APP_VERSION
            assets = data.get("assets") or []

            installer_asset = None
            sha_asset = None
            for asset in assets:
                name = str(asset.get("name") or "")
                low = name.lower()
                if low.endswith(".exe") and ("setup" in low or "echonote" in low):
                    installer_asset = asset
                elif low in ("sha256sums.txt", "checksums.txt") or low.endswith(".sha256"):
                    sha_asset = asset

            has_update = is_newer_version(latest, APP_VERSION)
            asset_name = str(installer_asset.get("name") or "") if installer_asset else ""
            download_url = str(installer_asset.get("browser_download_url") or "") if installer_asset else ""
            asset_size = int(installer_asset.get("size") or 0) if installer_asset else 0
            sha_url = str(sha_asset.get("browser_download_url") or "") if sha_asset else ""

            # Check if already downloaded locally
            cached_path = DATA_DIR / "updates" / asset_name if asset_name else None
            already_ready = bool(
                has_update
                and cached_path
                and cached_path.is_file()
                and (asset_size == 0 or cached_path.stat().st_size == asset_size)
            )

            with self._lock:
                self._state.update(
                    status="ready" if already_ready else ("available" if has_update else "up_to_date"),
                    latest_version=latest,
                    update_available=has_update,
                    release_url=str(data.get("html_url") or f"{GITHUB_REPO_URL}/releases"),
                    release_notes=str(data.get("body") or "").strip(),
                    published_at=str(data.get("published_at") or ""),
                    asset_name=asset_name,
                    asset_size=asset_size,
                    download_url=download_url,
                    sha256_url=sha_url,
                    downloaded_path=str(cached_path) if already_ready and cached_path else "",
                    downloaded_bytes=asset_size if already_ready else 0,
                    total_bytes=asset_size,
                    percent=100.0 if already_ready else 0.0,
                    checked_at=_utc_now(),
                    error="",
                )
                return dict(self._state)
        except Exception as exc:
            with self._lock:
                self._state["status"] = "error"
                self._state["error"] = f"Update check failed: {exc}"
                self._state["checked_at"] = _utc_now()
                return dict(self._state)

    def start_download(self) -> dict[str, Any]:
        with self._lock:
            if self._state["status"] == "downloading":
                return dict(self._state)
            download_url = self._state.get("download_url") or ""
            asset_name = self._state.get("asset_name") or ""
            sha_url = self._state.get("sha256_url") or ""
            asset_size = int(self._state.get("asset_size") or 0)
            if not download_url or not asset_name:
                raise RuntimeError("No downloadable Windows installer found in the latest GitHub Release.")
            self._state.update(
                status="downloading",
                downloaded_bytes=0,
                total_bytes=asset_size,
                percent=0.0,
                error="",
            )

        t = threading.Thread(
            target=self._download_worker,
            args=(download_url, asset_name, sha_url, asset_size),
            name="echonote-updater-dl",
            daemon=True,
        )
        t.start()
        return self.status()

    def _download_worker(self, url: str, asset_name: str, sha_url: str, expected_size: int) -> None:
        updates_dir = DATA_DIR / "updates"
        updates_dir.mkdir(parents=True, exist_ok=True)
        final_path = updates_dir / asset_name
        tmp_path = final_path.with_suffix(".exe.part")
        headers = {"User-Agent": f"{APP_NAME}/{APP_VERSION}"}
        try:
            hasher = hashlib.sha256()
            with httpx.Client(timeout=httpx.Timeout(connect=20.0, read=120.0, write=30.0, pool=20.0), follow_redirects=True) as client:
                with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code != 200:
                        raise RuntimeError(f"Download failed with HTTP {resp.status_code}")
                    total = int(resp.headers.get("Content-Length") or expected_size or 0)
                    done = 0
                    with tmp_path.open("wb") as out:
                        for chunk in resp.iter_bytes(chunk_size=128 * 1024):
                            if not chunk:
                                continue
                            out.write(chunk)
                            hasher.update(chunk)
                            done += len(chunk)
                            pct = (done / total * 100.0) if total > 0 else 0.0
                            with self._lock:
                                self._state["downloaded_bytes"] = done
                                self._state["total_bytes"] = total
                                self._state["percent"] = round(min(99.5, pct), 1)

                # Optional SHA-256 verification when checksums file is published
                if sha_url:
                    sha_resp = client.get(sha_url, headers=headers)
                    if sha_resp.status_code == 200:
                        expected_hash = self._extract_expected_sha256(sha_resp.text, asset_name)
                        actual_hash = hasher.hexdigest().lower()
                        if expected_hash and expected_hash != actual_hash:
                            tmp_path.unlink(missing_ok=True)
                            raise RuntimeError(
                                f"Checksum mismatch for {asset_name} (expected {expected_hash[:12]}..., got {actual_hash[:12]}...)."
                            )

            tmp_path.replace(final_path)
            with self._lock:
                self._state.update(
                    status="ready",
                    downloaded_path=str(final_path),
                    downloaded_bytes=final_path.stat().st_size,
                    total_bytes=final_path.stat().st_size,
                    percent=100.0,
                    error="",
                )
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            with self._lock:
                self._state["status"] = "error"
                self._state["error"] = f"Download failed: {exc}"

    @staticmethod
    def _extract_expected_sha256(checksum_text: str, filename: str) -> str:
        target = filename.lower()
        for line in checksum_text.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2:
                digest = parts[0].strip().lower()
                fname = parts[-1].lstrip("*").strip().lower()
                if len(digest) == 64 and (fname == target or fname.endswith("/" + target)):
                    return digest
            elif len(parts) == 1 and len(parts[0]) == 64:
                return parts[0].lower()
        return ""

    def launch_installer_and_exit(self) -> dict[str, Any]:
        with self._lock:
            installer = Path(self._state.get("downloaded_path") or "")
            if not installer.is_file():
                raise RuntimeError("Update installer has not been downloaded yet.")
            self._state["status"] = "installing"
            self._state["error"] = ""

        # Spawn Inno Setup installer silently to close current app, upgrade, and auto-relaunch
        cmd = [
            str(installer),
            "/CURRENTUSER",
            "/SILENT",
            "/CLOSEAPPLICATIONS",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/AUTOSTART=1",
        ]
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
        subprocess.Popen(cmd, creationflags=creationflags, close_fds=True)

        if self._on_request_exit:
            def _delayed_exit() -> None:
                time.sleep(0.6)
                try:
                    self._on_request_exit()  # type: ignore[misc]
                except Exception:
                    pass

            threading.Thread(target=_delayed_exit, daemon=True).start()

        return self.status()
