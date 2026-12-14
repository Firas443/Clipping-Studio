from __future__ import annotations

import json

from ai_video_clipper.backups import BackupManager


def test_backup_and_restore_state_without_secrets(tmp_path) -> None:
    output = tmp_path / "output"
    accounts = tmp_path / ".account-store"
    output.mkdir()
    accounts.mkdir()
    (output / "automation.json").write_text(json.dumps({"enabled": True}), encoding="utf-8")
    (output / "schedule.json").write_text(json.dumps({"jobs": []}), encoding="utf-8")
    (accounts / "accounts.json").write_text(json.dumps({"accounts": [{"id": "safe"}]}), encoding="utf-8")

    manager = BackupManager(output, accounts)
    backup = manager.create(reason="test")
    (output / "automation.json").write_text(json.dumps({"enabled": False}), encoding="utf-8")
    manager.restore(backup)

    assert json.loads((output / "automation.json").read_text())["enabled"] is True
    assert backup in manager.list()
