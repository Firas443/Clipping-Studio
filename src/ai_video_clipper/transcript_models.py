"""Typed transcript models independent of the transcription engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class TranscriptWord:
    start: float
    end: float
    text: str
    probability: float | None = None


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    id: int
    start: float
    end: float
    text: str
    words: tuple[TranscriptWord, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class Transcript:
    """Serializable timestamped transcript and its provenance."""

    source_path: str
    source_sha256: str
    source_duration_seconds: float
    model: str
    language: str
    language_probability: float | None
    word_timestamps: bool
    segments: tuple[TranscriptSegment, ...]
    created_at: str
    schema_version: int = 1

    @property
    def text(self) -> str:
        return " ".join(segment.text.strip() for segment in self.segments).strip()

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["text"] = self.text
        return result

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Transcript":
        """Restore a cached transcript while rejecting incompatible schemas."""

        if payload.get("schema_version") != 1:
            raise ValueError("Unsupported transcript cache schema.")
        segments = tuple(
            TranscriptSegment(
                id=int(segment["id"]),
                start=float(segment["start"]),
                end=float(segment["end"]),
                text=str(segment["text"]),
                words=tuple(
                    TranscriptWord(
                        start=float(word["start"]),
                        end=float(word["end"]),
                        text=str(word["text"]),
                        probability=(
                            float(word["probability"])
                            if word.get("probability") is not None
                            else None
                        ),
                    )
                    for word in segment.get("words", [])
                ),
            )
            for segment in payload["segments"]
        )
        return cls(
            source_path=str(payload["source_path"]),
            source_sha256=str(payload["source_sha256"]),
            source_duration_seconds=float(payload["source_duration_seconds"]),
            model=str(payload["model"]),
            language=str(payload["language"]),
            language_probability=(
                float(payload["language_probability"])
                if payload.get("language_probability") is not None
                else None
            ),
            word_timestamps=bool(payload["word_timestamps"]),
            segments=segments,
            created_at=str(payload["created_at"]),
            schema_version=1,
        )

