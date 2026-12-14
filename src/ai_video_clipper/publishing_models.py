"""Models shared by the independent social publishing adapters."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class PublicationMetadata:
    title: str = ""
    description: str = ""
    caption: str = ""
    hashtags: list[str] = field(default_factory=list)
    privacy: str = "private"
    share_to_feed: bool = True
    force_draft: bool = False

    def combined_caption(self) -> str:
        tags = " ".join(f"#{tag.lstrip('#').strip()}" for tag in self.hashtags if tag.strip())
        return "\n\n".join(part for part in (self.caption.strip(), tags) if part)


@dataclass(slots=True)
class PublicationResult:
    publication_id: str
    platform: str
    connection_id: str
    video_path: str
    remote_id: str
    status: str
    workflow: str
    created_at: float
    metadata: dict[str, Any]
    remote_url: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "PublicationResult":
        return cls(**value)
