"""Typed models for subtitles and Phase 5 formatted outputs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

Placement = Literal["bottom", "center", "top"]
VerticalMode = Literal["none", "center-crop", "blurred-background", "both"]


@dataclass(frozen=True, slots=True)
class SubtitleStyle:
    font_size: int = 48
    placement: Placement = "bottom"
    outline: int = 3
    background: bool = False
    margin_vertical: int = 120
    word_highlight: bool = False
    highlight_color: str = "#FFD400"
    words_per_caption: int = 4

    def validate(self) -> None:
        if not 8 <= self.font_size <= 200:
            raise ValueError("Subtitle font size must be between 8 and 200.")
        if self.placement not in {"bottom", "center", "top"}:
            raise ValueError("Subtitle placement must be bottom, center, or top.")
        if not 0 <= self.outline <= 20:
            raise ValueError("Subtitle outline must be between 0 and 20.")
        if not 0 <= self.margin_vertical <= 1000:
            raise ValueError("Subtitle vertical margin must be between 0 and 1000.")
        if (
            len(self.highlight_color) != 7
            or not self.highlight_color.startswith("#")
            or any(character not in "0123456789abcdefABCDEF" for character in self.highlight_color[1:])
        ):
            raise ValueError("Subtitle highlight color must be a six-digit hex color such as #FFD400.")
        if not 1 <= self.words_per_caption <= 8:
            raise ValueError("Words per caption must be between 1 and 8.")


@dataclass(frozen=True, slots=True)
class SubtitleCue:
    start: float
    end: float
    text: str


@dataclass(frozen=True, slots=True)
class FormattedClip:
    candidate_index: int
    srt_path: str
    original_subtitled_path: str
    vertical_paths: tuple[str, ...]
    duration: float
    generated_at: str

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["vertical_paths"] = list(self.vertical_paths)
        return result


@dataclass(frozen=True, slots=True)
class FormattingResult:
    generation_manifest_path: str
    transcript_path: str
    source_sha256: str
    vertical_mode: str
    vertical_resolution: str
    subtitle_style: SubtitleStyle
    clips: tuple[FormattedClip, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "generation_manifest_path": self.generation_manifest_path,
            "transcript_path": self.transcript_path,
            "source_sha256": self.source_sha256,
            "vertical_mode": self.vertical_mode,
            "vertical_resolution": self.vertical_resolution,
            "subtitle_style": asdict(self.subtitle_style),
            "clip_count": len(self.clips),
            "clips": [clip.to_dict() for clip in self.clips],
        }
