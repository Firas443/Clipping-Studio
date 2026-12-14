"""Persistent models for scheduled social publications."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

ScheduleState = Literal["scheduled", "processing", "published", "failed", "cancelled"]
MissedUploadPolicy = Literal["upload_now", "next_slot", "spread"]


@dataclass(slots=True)
class AccountSchedulePlan:
    """Recurring publishing preferences for one connected destination account."""

    connection_id: str
    platform: str
    timezone_name: str = "Africa/Lagos"
    enabled: bool = True
    max_per_day: int = 1
    missed_upload_policy: MissedUploadPolicy = "next_slot"
    weekly_slots: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "AccountSchedulePlan":
        return cls(
            connection_id=str(value["connection_id"]),
            platform=str(value["platform"]),
            timezone_name=str(value.get("timezone_name", "Africa/Lagos")),
            enabled=bool(value.get("enabled", True)),
            max_per_day=int(value.get("max_per_day", 1)),
            missed_upload_policy=str(value.get("missed_upload_policy", "next_slot")),
            weekly_slots={
                str(day): [str(slot) for slot in slots]
                for day, slots in dict(value.get("weekly_slots", {})).items()
            },
        )


@dataclass(slots=True)
class QueuePolicy:
    queue_name: str
    platform: str
    max_per_day: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "QueuePolicy":
        return cls(
            queue_name=str(value["queue_name"]),
            platform=str(value["platform"]),
            max_per_day=int(value["max_per_day"]),
        )


@dataclass(slots=True)
class ScheduledPublication:
    job_id: str
    video_path: str
    source_sha256: str
    connection_id: str
    platform: str
    queue_name: str
    scheduled_for: float
    timezone_name: str
    metadata: dict[str, Any]
    state: ScheduleState = "scheduled"
    attempts: int = 0
    max_attempts: int = 3
    next_attempt_at: float | None = None
    created_at: float = 0.0
    updated_at: float = 0.0
    processing_started_at: float | None = None
    last_error: str | None = None
    publication_id: str | None = None
    remote_id: str | None = None
    remote_url: str | None = None
    remote_visibility: str | None = None
    visibility_checked_at: float | None = None
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ScheduledPublication":
        return cls(**value)
