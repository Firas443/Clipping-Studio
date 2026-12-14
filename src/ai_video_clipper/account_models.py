"""Public, non-secret account connection records."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(slots=True)
class ConnectedAccount:
    connection_id: str
    platform: str
    platform_user_id: str
    display_name: str
    scopes: list[str]
    status: str
    expires_at: float | None
    connected_at: float
    updated_at: float
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ConnectedAccount":
        return cls(
            connection_id=str(value["connection_id"]),
            platform=str(value["platform"]),
            platform_user_id=str(value["platform_user_id"]),
            display_name=str(value["display_name"]),
            scopes=[str(item) for item in value.get("scopes", [])],
            status=str(value.get("status", "connected")),
            expires_at=float(value["expires_at"]) if value.get("expires_at") is not None else None,
            connected_at=float(value["connected_at"]),
            updated_at=float(value["updated_at"]),
            last_error=str(value["last_error"]) if value.get("last_error") else None,
        )
