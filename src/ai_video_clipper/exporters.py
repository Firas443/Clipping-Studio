"""Transcript exporters for JSON, plain text, and SubRip subtitles."""

from __future__ import annotations

import json
import math
from pathlib import Path

from .errors import InputValidationError
from .transcript_models import Transcript

SUPPORTED_FORMATS = frozenset({"json", "txt", "srt"})


def format_srt_timestamp(seconds: float) -> str:
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("SRT timestamps must be finite and non-negative.")
    milliseconds = round(seconds * 1000)
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def render_text(transcript: Transcript) -> str:
    return "\n".join(
        f"[{segment.start:.3f} --> {segment.end:.3f}] {segment.text.strip()}"
        for segment in transcript.segments
    ) + "\n"


def render_srt(transcript: Transcript) -> str:
    blocks = []
    for index, segment in enumerate(transcript.segments, start=1):
        blocks.append(
            f"{index}\n{format_srt_timestamp(segment.start)} --> "
            f"{format_srt_timestamp(segment.end)}\n{segment.text.strip()}"
        )
    return "\n\n".join(blocks) + "\n"


def export_transcript(
    transcript: Transcript,
    output_dir: str | Path,
    stem: str,
    formats: tuple[str, ...] | list[str],
    *,
    overwrite: bool = False,
) -> list[Path]:
    normalized = tuple(dict.fromkeys(item.lower() for item in formats))
    unsupported = set(normalized) - SUPPORTED_FORMATS
    if unsupported:
        raise InputValidationError(
            f"Unsupported transcript format(s): {', '.join(sorted(unsupported))}."
        )
    destination = Path(output_dir).expanduser().resolve()
    paths = [destination / f"{stem}.{extension}" for extension in normalized]
    existing = [path for path in paths if path.exists()]
    if existing and not overwrite:
        raise InputValidationError(
            f"Output already exists: {existing[0]}. Choose another directory or pass --overwrite."
        )
    destination.mkdir(parents=True, exist_ok=True)
    for path in paths:
        if path.suffix == ".json":
            content = json.dumps(transcript.to_dict(), ensure_ascii=False, indent=2) + "\n"
        elif path.suffix == ".txt":
            content = render_text(transcript)
        else:
            content = render_srt(transcript)
        path.write_text(content, encoding="utf-8")
    return paths

