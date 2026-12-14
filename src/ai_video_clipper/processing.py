"""Audio and manually selected clip extraction."""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Literal

from .errors import InputValidationError, ProcessingError
from .ffmpeg import require_executable, run_command
from .models import VideoMetadata
from .video import inspect_video

LOGGER = logging.getLogger(__name__)
Quality = Literal["low", "medium", "high"]
Resolution = tuple[int, int]
QUALITY_CRF: dict[str, int] = {"low": 28, "medium": 23, "high": 18}


def _prepare_output(output_path: str | Path, overwrite: bool) -> Path:
    path = Path(output_path).expanduser().resolve()
    if path.exists() and not overwrite:
        raise InputValidationError(
            f"Output already exists: {path}. Choose another path or pass --overwrite."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def validate_timestamps(start_time: float, end_time: float, duration: float) -> None:
    """Ensure clip timestamps are finite, ordered, and within the source."""

    if not all(math.isfinite(value) for value in (start_time, end_time, duration)):
        raise InputValidationError("Start, end, and duration values must be finite numbers.")
    if start_time < 0:
        raise InputValidationError("Start time must be zero or greater.")
    if end_time <= start_time:
        raise InputValidationError("End time must be greater than start time.")
    if end_time > duration:
        raise InputValidationError(
            f"End time {end_time:.3f}s exceeds video duration {duration:.3f}s."
        )


def extract_audio(
    video_path: str | Path,
    output_path: str | Path,
    *,
    overwrite: bool = False,
    ffmpeg_binary: str = "ffmpeg",
    ffprobe_binary: str = "ffprobe",
) -> Path:
    """Extract mono 16 kHz PCM WAV audio suitable for later transcription."""

    metadata = inspect_video(video_path, ffprobe_binary)
    if not metadata.has_audio:
        raise InputValidationError(f"The video has no audio stream: {metadata.path}")
    destination = _prepare_output(output_path, overwrite)
    executable = require_executable(ffmpeg_binary, "ffmpeg")
    command = [
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y" if overwrite else "-n",
        "-i",
        str(metadata.path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(destination),
    ]
    try:
        run_command(command, "audio extraction")
    except ProcessingError:
        destination.unlink(missing_ok=True)
        raise
    LOGGER.info("operation=extract_audio output=%s", destination)
    return destination


def extract_clip(
    video_path: str | Path,
    start_time: float,
    end_time: float,
    output_path: str | Path,
    *,
    quality: Quality = "medium",
    output_resolution: Resolution | None = None,
    overwrite: bool = False,
    ffmpeg_binary: str = "ffmpeg",
    ffprobe_binary: str = "ffprobe",
) -> Path:
    """Accurately extract and re-encode an MP4 segment at the requested boundaries."""

    if quality not in QUALITY_CRF:
        raise InputValidationError(
            f"Unknown quality '{quality}'. Expected one of: {', '.join(QUALITY_CRF)}."
        )
    if output_resolution is not None:
        width, height = output_resolution
        if width <= 0 or height <= 0 or width % 2 or height % 2:
            raise InputValidationError(
                "Output resolution dimensions must be positive even integers."
            )
    metadata: VideoMetadata = inspect_video(video_path, ffprobe_binary)
    validate_timestamps(start_time, end_time, metadata.duration_seconds)
    destination = _prepare_output(output_path, overwrite)
    executable = require_executable(ffmpeg_binary, "ffmpeg")
    duration = end_time - start_time
    command = [
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y" if overwrite else "-n",
        "-i",
        str(metadata.path),
        "-ss",
        f"{start_time:.6f}",
        "-t",
        f"{duration:.6f}",
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
    ]
    if output_resolution is not None:
        width, height = output_resolution
        command.extend(
            [
                "-vf",
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
            ]
        )
    command.extend(
        [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        str(QUALITY_CRF[quality]),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(destination),
        ]
    )
    try:
        run_command(command, "clip extraction")
    except ProcessingError:
        destination.unlink(missing_ok=True)
        raise
    LOGGER.info(
        "operation=extract_clip start=%.3f end=%.3f quality=%s output=%s",
        start_time,
        end_time,
        quality,
        destination,
    )
    return destination
