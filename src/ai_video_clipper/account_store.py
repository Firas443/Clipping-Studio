"""Account metadata plus OS-backed secret token storage."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Protocol

from .account_models import ConnectedAccount
from .errors import VideoClipperError

SERVICE_NAME = "ai-video-clipper"


class SecretBackend(Protocol):
    def set(self, key: str, value: str) -> None: ...
    def get(self, key: str) -> str | None: ...
    def delete(self, key: str) -> None: ...


class KeyringSecretBackend:
    """Use Windows Credential Manager (or another secure system keyring)."""

    def __init__(self) -> None:
        import keyring
        from keyring.errors import KeyringError

        self._keyring = keyring
        self._error = KeyringError
        backend = keyring.get_keyring()
        if getattr(backend, "priority", 0) <= 0:
            raise VideoClipperError(
                "No secure operating-system credential store is available; tokens were not saved."
            )

    def set(self, key: str, value: str) -> None:
        try:
            self._keyring.set_password(SERVICE_NAME, key, value)
        except self._error as exc:
            raise VideoClipperError(f"The operating-system credential store failed: {exc}") from exc

    def get(self, key: str) -> str | None:
        try:
            return self._keyring.get_password(SERVICE_NAME, key)
        except self._error as exc:
            raise VideoClipperError(f"The operating-system credential store failed: {exc}") from exc

    def delete(self, key: str) -> None:
        try:
            self._keyring.delete_password(SERVICE_NAME, key)
        except self._keyring.errors.PasswordDeleteError:
            pass
        except self._error as exc:
            raise VideoClipperError(f"The operating-system credential store failed: {exc}") from exc


class AccountStore:
    """Keep discoverable metadata on disk and tokens only in a secret backend."""

    def __init__(self, directory: Path, secrets: SecretBackend | None = None) -> None:
        self.directory = directory
        self.index_path = directory / "accounts.json"
        self.secrets = secrets or KeyringSecretBackend()

    def list(self) -> list[ConnectedAccount]:
        if not self.index_path.exists():
            return []
        try:
            payload = json.loads(self.index_path.read_text(encoding="utf-8"))
            return [ConnectedAccount.from_dict(item) for item in payload.get("accounts", [])]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise VideoClipperError(f"Account metadata is invalid: {self.index_path}") from exc

    def save(self, account: ConnectedAccount, tokens: dict[str, Any]) -> None:
        accounts = [item for item in self.list() if item.connection_id != account.connection_id]
        accounts.append(account)
        self.secrets.set(account.connection_id, json.dumps(tokens, separators=(",", ":")))
        self._write(accounts)

    def tokens(self, connection_id: str) -> dict[str, Any]:
        value = self.secrets.get(connection_id)
        if not value:
            raise VideoClipperError("Credentials are missing or were removed from the system vault.")
        try:
            return json.loads(value)
        except ValueError as exc:
            raise VideoClipperError("Stored credentials are corrupt.") from exc

    def update_metadata(self, account: ConnectedAccount) -> None:
        accounts = [account if item.connection_id == account.connection_id else item for item in self.list()]
        self._write(accounts)

    def delete(self, connection_id: str) -> None:
        accounts = [item for item in self.list() if item.connection_id != connection_id]
        self.secrets.delete(connection_id)
        self._write(accounts)

    def _write(self, accounts: list[ConnectedAccount]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "accounts": [item.to_dict() for item in accounts]}
        temporary = self.index_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(temporary, self.index_path)
