"""Typed models for Phase 3 clip analysis results."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .profiles import ContentProfile


@dataclass(frozen=True, slots=True)
class TranscriptWindow:
    index: int
    start: float
    end: float
    text: str


@dataclass(frozen=True, slots=True)
class CandidateSpan:
    id: int
    start: float
    end: float
    transcript_text: str


@dataclass(frozen=True, slots=True)
class ClipCandidate:
    start: float
    end: float
    duration: float
    reason: str
    transcript_text: str
    profile: ContentProfile
    quality_score: int
    score_interpretation: str = "uncalibrated model ranking from 1 (weak) to 5 (strong)"

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["profile"] = self.profile.value
        return result


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    source_path: str
    source_sha256: str
    model: str
    profile: ContentProfile
    profile_selection: str
    classification_reason: str | None
    minimum_duration: float
    maximum_duration: float
    requested_maximum_clips: int
    windows_analyzed: int
    failed_windows: tuple[int, ...]
    candidates: tuple[ClipCandidate, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "model": self.model,
            "profile": self.profile.value,
            "profile_selection": self.profile_selection,
            "classification_reason": self.classification_reason,
            "minimum_duration": self.minimum_duration,
            "maximum_duration": self.maximum_duration,
            "requested_maximum_clips": self.requested_maximum_clips,
            "windows_analyzed": self.windows_analyzed,
            "failed_windows": list(self.failed_windows),
            "candidate_count": len(self.candidates),
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "limitations": list(self.limitations),
        }
