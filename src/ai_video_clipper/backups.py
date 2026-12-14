"""Recoverable, secret-free backups for OPUS operational state."""

from __future__ import annotations

import json
import os
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

from .errors import VideoClipperError


class BackupManager:
    def __init__(self, output_dir: Path, account_store_dir: Path, *, keep: int = 30) -> None:
        self.output_dir = output_dir.resolve()
        self.account_store_dir = account_store_dir.resolve()
        self.backup_dir = self.output_dir / "backups"
        self.keep = keep
        self.files = {
            "output/automation.json": self.output_dir / "automation.json",
            "output/schedule.json": self.output_dir / "schedule.json",
            "output/publications.json": self.output_dir / "publications.json",
            ".account-store/accounts.json": self.account_store_dir / "accounts.json",
        }

    def create(self, *, reason: str = "automatic") -> Path:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
        destination = self.backup_dir / f"opus-state-{stamp}-{time.time_ns() % 1_000_000:06d}.zip"
        temporary = destination.with_suffix(".tmp")
        manifest = {"version": 1, "created_at": time.time(), "reason": reason, "files": []}
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for archive_name, source in self.files.items():
                if not source.is_file():
                    continue
                try:
                    json.loads(source.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise VideoClipperError(f"Cannot back up invalid state file: {source}") from exc
                archive.write(source, archive_name)
                manifest["files"].append(archive_name)
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))
        os.replace(temporary, destination)
        old = sorted(self.backup_dir.glob("opus-state-*.zip"), key=lambda path: path.stat().st_mtime)
        for path in old[:-self.keep]:
            path.unlink(missing_ok=True)
        return destination

    def list(self) -> list[Path]:
        if not self.backup_dir.exists():
            return []
        return sorted(self.backup_dir.glob("opus-state-*.zip"), key=lambda path: path.stat().st_mtime, reverse=True)

    def restore(self, backup: str | Path) -> None:
        source = Path(backup).resolve()
        if source not in [item.resolve() for item in self.list()]:
            raise VideoClipperError("Choose a known OPUS backup to restore.")
        self.create(reason="before-restore")
        with zipfile.ZipFile(source, "r") as archive:
            names = set(archive.namelist())
            for archive_name, destination in self.files.items():
                if archive_name not in names:
                    continue
                payload = archive.read(archive_name)
                try:
                    json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as exc:
                    raise VideoClipperError(f"Backup contains invalid JSON: {archive_name}") from exc
                destination.parent.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_name(f".{destination.name}.restore.tmp")
                temporary.write_bytes(payload)
                os.replace(temporary, destination)


class BackupWorker:
    def __init__(self, manager: BackupManager, *, interval: float = 21600) -> None:
        self.manager = manager
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="opus-backups", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def _run(self) -> None:
        try:
            self.manager.create(reason="startup")
        except VideoClipperError:
            pass
        while not self._stop.wait(self.interval):
            try:
                self.manager.create(reason="automatic")
            except VideoClipperError:
                pass
