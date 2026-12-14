"""Typed records for generated Phase 4 video clips."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class GeneratedClip:
    candidate_index: int
    output_path: str
    start: float
    end: float
    duration: float
    quality: str
    width: int
    height: int
    file_size_bytes: int
    generated_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class GenerationResult:
    analysis_path: str
    source_path: str
    source_sha256: str
    clips: tuple[GeneratedClip, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "analysis_path": self.analysis_path,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "clip_count": len(self.clips),
            "clips": [clip.to_dict() for clip in self.clips],
        }
