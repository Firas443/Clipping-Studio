"""Apply a campaign's fixed, user-supplied sticker to a finished vertical clip."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .errors import InputValidationError, ProcessingError
from .ffmpeg import require_executable, run_command
from .video import inspect_video

StickerPosition = Literal[
    "top-left", "top-center", "top-right", "bottom-left", "bottom-center", "bottom-right"
]


@dataclass(frozen=True, slots=True)
class StickerOptions:
    position: StickerPosition = "top-center"
    width_percent: float = 30.0
    opacity: float = 1.0
    margin: int = 64

    def validate(self) -> None:
        if self.position not in {
            "top-left", "top-center", "top-right",
            "bottom-left", "bottom-center", "bottom-right",
        }:
            raise InputValidationError("Choose a valid sticker position.")
        if not 3 <= self.width_percent <= 40:
            raise InputValidationError("Sticker width must be between 3% and 40% of the video.")
        if not 0.1 <= self.opacity <= 1:
            raise InputValidationError("Sticker opacity must be between 0.1 and 1.0.")
        if not 0 <= self.margin <= 300:
            raise InputValidationError("Sticker margin must be between 0 and 300 pixels.")


def apply_sticker(
    video_path: str | Path,
    sticker_path: str | Path,
    output_path: str | Path,
    *,
    options: StickerOptions | None = None,
    ffmpeg_binary: str = "ffmpeg",
    ffprobe_binary: str = "ffprobe",
    overwrite: bool = False,
) -> Path:
    style = options or StickerOptions()
    style.validate()
    video = Path(video_path).expanduser().resolve()
    sticker = Path(sticker_path).expanduser().resolve()
    destination = Path(output_path).expanduser().resolve()
    if not video.is_file():
        raise InputValidationError(f"Video does not exist: {video}")
    if not sticker.is_file() or sticker.suffix.lower() not in {".png", ".webp"}:
        raise InputValidationError("Campaign sticker must be an existing PNG or WebP image.")
    if destination.exists() and not overwrite:
        raise InputValidationError(f"Branded output already exists: {destination}")
    metadata = inspect_video(video, ffprobe_binary)
    sticker_width = max(2, round(metadata.width * style.width_percent / 100))
    sticker_width -= sticker_width % 2
    positions = {
        "top-left": (str(style.margin), str(style.margin)),
        "top-center": ("(W-w)/2", str(style.margin)),
        "top-right": (f"W-w-{style.margin}", str(style.margin)),
        "bottom-left": (str(style.margin), f"H-h-{style.margin}"),
        "bottom-center": ("(W-w)/2", f"H-h-{style.margin}"),
        "bottom-right": (f"W-w-{style.margin}", f"H-h-{style.margin}"),
    }
    x, y = positions[style.position]
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(f"{destination.stem}.partial{destination.suffix}")
    partial.unlink(missing_ok=True)
    command = [
        require_executable(ffmpeg_binary, "ffmpeg"),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(video),
        "-loop",
        "1",
        "-i",
        str(sticker),
        "-filter_complex",
        (
            f"[1:v]scale={sticker_width}:-1,format=rgba,"
            f"colorchannelmixer=aa={style.opacity:.3f}[sticker];"
            f"[0:v][sticker]overlay={x}:{y}:format=auto[v]"
        ),
        "-map",
        "[v]",
        "-map",
        "0:a:0?",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        "-shortest",
        str(partial),
    ]
    try:
        run_command(command, "campaign sticker overlay")
        branded = inspect_video(partial, ffprobe_binary)
        if (branded.width, branded.height) != (metadata.width, metadata.height):
            raise ProcessingError("Branded output changed the video resolution.")
        if abs(branded.duration_seconds - metadata.duration_seconds) > 0.3:
            raise ProcessingError("Branded output changed the video duration.")
        partial.replace(destination)
    except (ProcessingError, InputValidationError, KeyboardInterrupt):
        partial.unlink(missing_ok=True)
        raise
    return destination
