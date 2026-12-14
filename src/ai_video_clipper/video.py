"""Video input validation and FFprobe metadata inspection."""

from __future__ import annotations

import json
import os
from fractions import Fraction
from pathlib import Path
from typing import Any

from .errors import InputValidationError, ProcessingError, VideoInspectionError
from .ffmpeg import require_executable, run_command
from .models import VideoMetadata


def validate_input_path(video_path: str | Path) -> Path:
    """Return a resolved readable file path without trusting its extension."""

    path = Path(video_path).expanduser()
    if not path.exists():
        raise InputValidationError(f"Input video does not exist: {path}")
    if not path.is_file():
        raise InputValidationError(f"Input video is not a file: {path}")
    try:
        with path.open("rb") as stream:
            stream.read(1)
    except OSError as exc:
        raise InputValidationError(f"Input video is not readable: {path} ({exc})") from exc
    return path.resolve()


def parse_frame_rate(value: str | None) -> float:
    """Parse FFprobe's fractional frame-rate representation."""

    if not value or value == "0/0":
        return 0.0
    try:
        rate = float(Fraction(value))
    except (ValueError, ZeroDivisionError) as exc:
        raise VideoInspectionError(f"FFprobe returned an invalid frame rate: {value}") from exc
    if rate < 0:
        raise VideoInspectionError(f"FFprobe returned a negative frame rate: {value}")
    return rate


def metadata_from_probe(path: Path, payload: dict[str, Any]) -> VideoMetadata:
    """Convert an FFprobe JSON payload into validated metadata."""

    streams = payload.get("streams")
    if not isinstance(streams, list):
        raise VideoInspectionError("FFprobe output did not contain a streams list.")

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video_stream is None:
        raise VideoInspectionError("The input contains no video stream.")

    format_info = payload.get("format") or {}
    duration_value = format_info.get("duration", video_stream.get("duration"))
    try:
        duration = float(duration_value)
        width = int(video_stream["width"])
        height = int(video_stream["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise VideoInspectionError("FFprobe returned incomplete or invalid video metadata.") from exc

    if duration <= 0 or width <= 0 or height <= 0:
        raise VideoInspectionError("Video duration and dimensions must be greater than zero.")

    codec = video_stream.get("codec_name")
    if not codec:
        raise VideoInspectionError("FFprobe did not identify the video codec.")

    file_size = path.stat().st_size
    if file_size <= 0:
        raise VideoInspectionError("The input video file is empty.")

    return VideoMetadata(
        path=path,
        duration_seconds=duration,
        width=width,
        height=height,
        frame_rate=parse_frame_rate(
            video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")
        ),
        video_codec=str(codec),
        audio_codec=str(audio_stream["codec_name"]) if audio_stream and audio_stream.get("codec_name") else None,
        has_audio=audio_stream is not None,
        file_size_bytes=file_size,
    )


def inspect_video(video_path: str | Path, ffprobe_binary: str = "ffprobe") -> VideoMetadata:
    """Validate a file with FFprobe and return normalized metadata."""

    path = validate_input_path(video_path)
    executable = require_executable(ffprobe_binary, "ffprobe")
    try:
        result = run_command(
            [
                executable,
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(path),
            ],
            "video inspection",
        )
    except ProcessingError as exc:
        raise VideoInspectionError(
            f"The file is unsupported, corrupted, or unreadable by FFprobe: {path}. {exc}"
        ) from exc

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise VideoInspectionError("FFprobe returned malformed JSON output.") from exc
    return metadata_from_probe(path, payload)

