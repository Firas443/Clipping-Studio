"""Typed records for Phase 7 audiovisual analysis."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .profiles import ContentProfile


@dataclass(frozen=True, slots=True)
class AudioEvent:
    start: float
    end: float
    label: str
    score: float
    source_label: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class VisualLabel:
    label: str
    score: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class VisualObservation:
    timestamp: float
    labels: tuple[VisualLabel, ...]
    semantic_score: float
    scene_change_score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "labels": [label.to_dict() for label in self.labels],
            "semantic_score": self.semantic_score,
            "scene_change_score": self.scene_change_score,
        }


@dataclass(frozen=True, slots=True)
class MultimodalCandidate:
    start: float
    end: float
    duration: float
    reason: str
    transcript_text: str
    profile: ContentProfile
    quality_score: int
    multimodal_score: float
    transcript_support: bool
    audio_events: tuple[AudioEvent, ...]
    visual_labels: tuple[VisualLabel, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "duration": self.duration,
            "reason": self.reason,
            "transcript_text": self.transcript_text,
            "profile": self.profile.value,
            "quality_score": self.quality_score,
            "score_interpretation": (
                "heuristic evidence fusion score; model outputs are not calibrated probabilities"
            ),
            "multimodal_score": self.multimodal_score,
            "transcript_support": self.transcript_support,
            "audio_events": [event.to_dict() for event in self.audio_events],
            "visual_labels": [label.to_dict() for label in self.visual_labels],
        }


@dataclass(frozen=True, slots=True)
class MultimodalAnalysisResult:
    source_path: str
    source_sha256: str
    audio_model: str
    visual_model: str
    profile: ContentProfile
    minimum_duration: float
    maximum_duration: float
    requested_maximum_clips: int
    frame_interval_seconds: float
    audio_window_seconds: float
    audio_events: tuple[AudioEvent, ...]
    visual_observations: tuple[VisualObservation, ...]
    candidates: tuple[MultimodalCandidate, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "analysis_method": "transcript-audio-visual-fusion",
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "audio_model": self.audio_model,
            "visual_model": self.visual_model,
            "profile": self.profile.value,
            "minimum_duration": self.minimum_duration,
            "maximum_duration": self.maximum_duration,
            "requested_maximum_clips": self.requested_maximum_clips,
            "frame_interval_seconds": self.frame_interval_seconds,
            "audio_window_seconds": self.audio_window_seconds,
            "audio_event_count": len(self.audio_events),
            "audio_events": [event.to_dict() for event in self.audio_events],
            "visual_observation_count": len(self.visual_observations),
            "visual_observations": [item.to_dict() for item in self.visual_observations],
            "candidate_count": len(self.candidates),
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "limitations": list(self.limitations),
        }
