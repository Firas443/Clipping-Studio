"""Create clip-relative subtitles and verified social-video variants."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .analysis import load_transcript
from .errors import FormattingError, InputValidationError, ProcessingError
from .exporters import format_srt_timestamp
from .ffmpeg import require_executable, run_command
from .formatting_models import (
    FormattedClip,
    FormattingResult,
    SubtitleCue,
    SubtitleStyle,
    VerticalMode,
)
from .processing import QUALITY_CRF, Quality, Resolution
from .video import inspect_video


@dataclass(frozen=True, slots=True)
class GenerationClipInput:
    candidate_index: int
    path: Path
    start: float
    end: float
    duration: float


@dataclass(frozen=True, slots=True)
class GenerationInput:
    path: Path
    source_sha256: str
    clips: tuple[GenerationClipInput, ...]


def load_generation_manifest(path: str | Path) -> GenerationInput:
    manifest_path = Path(path).expanduser().resolve()
    if not manifest_path.is_file():
        raise InputValidationError(f"Generation manifest does not exist: {manifest_path}")
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        raw_clips = payload["clips"]
        if payload.get("schema_version") != 1 or not isinstance(raw_clips, list):
            raise TypeError("unsupported schema or invalid clip list")
        clips = tuple(
            GenerationClipInput(
                candidate_index=int(item["candidate_index"]),
                path=Path(str(item["output_path"])).expanduser().resolve(),
                start=float(item["start"]),
                end=float(item["end"]),
                duration=float(item["duration"]),
            )
            for item in raw_clips
        )
        source_sha256 = str(payload["source_sha256"])
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise InputValidationError(f"Invalid generation manifest: {manifest_path} ({exc})") from exc
    if not clips or payload.get("clip_count") != len(clips):
        raise InputValidationError("The generation manifest clip count is empty or inconsistent.")
    seen: set[int] = set()
    for clip in clips:
        if clip.candidate_index in seen:
            raise InputValidationError("The generation manifest contains duplicate candidate indexes.")
        seen.add(clip.candidate_index)
        if not clip.path.is_file():
            raise InputValidationError(f"Generated clip does not exist: {clip.path}")
        if (
            not all(math.isfinite(value) for value in (clip.start, clip.end, clip.duration))
            or clip.start < 0
            or clip.end <= clip.start
            or abs((clip.end - clip.start) - clip.duration) > 0.05
        ):
            raise InputValidationError(
                f"Generated clip {clip.candidate_index} has invalid timestamps or duration."
            )
    return GenerationInput(manifest_path, source_sha256, clips)


def build_clip_cues(transcript: Any, clip_start: float, clip_end: float) -> tuple[SubtitleCue, ...]:
    """Convert source-relative transcript segments to clip-relative subtitle cues."""

    cues: list[SubtitleCue] = []
    for segment in transcript.segments:
        text = segment.text.strip()
        start = max(float(segment.start), clip_start)
        end = min(float(segment.end), clip_end)
        if text and end - start >= 0.01:
            cues.append(SubtitleCue(start - clip_start, end - clip_start, text))
    return tuple(cues)


def render_clip_srt(cues: tuple[SubtitleCue, ...]) -> str:
    blocks = [
        f"{index}\n{format_srt_timestamp(cue.start)} --> "
        f"{format_srt_timestamp(cue.end)}\n{cue.text}"
        for index, cue in enumerate(cues, start=1)
    ]
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def _ass_timestamp(seconds: float) -> str:
    centiseconds = max(0, round(seconds * 100))
    hours, remainder = divmod(centiseconds, 360000)
    minutes, remainder = divmod(remainder, 6000)
    whole_seconds, fraction = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{whole_seconds:02d}.{fraction:02d}"


def _ass_color(hex_color: str) -> str:
    red, green, blue = hex_color[1:3], hex_color[3:5], hex_color[5:7]
    return f"&H00{blue}{green}{red}&"


def _ass_escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def _segment_word_timings(
    segment: Any, clip_start: float, clip_end: float
) -> tuple[tuple[float, float, str], ...]:
    """Return clip-relative word timings, estimating them when only segment timing exists."""

    exact: list[tuple[float, float, str]] = []
    for word in getattr(segment, "words", ()) or ():
        text = str(word.text).strip()
        start = max(float(word.start), clip_start)
        end = min(float(word.end), clip_end)
        if text and end - start >= 0.01:
            exact.append((start - clip_start, end - clip_start, text))
    if exact:
        return tuple(exact)

    text = str(segment.text).strip()
    tokens = re.findall(r"\S+", text)
    start = max(float(segment.start), clip_start)
    end = min(float(segment.end), clip_end)
    if not tokens or end - start < 0.01:
        return ()
    weights = [max(1, len(re.sub(r"\W", "", token))) for token in tokens]
    total_weight = sum(weights)
    duration = end - start
    cursor = start
    estimated: list[tuple[float, float, str]] = []
    for index, (token, weight) in enumerate(zip(tokens, weights, strict=True)):
        word_end = end if index == len(tokens) - 1 else cursor + duration * weight / total_weight
        estimated.append((cursor - clip_start, word_end - clip_start, token))
        cursor = word_end
    return tuple(estimated)


def render_clip_highlight_ass(
    transcript: Any,
    clip_start: float,
    clip_end: float,
    style: SubtitleStyle,
    canvas_resolution: Resolution,
) -> str:
    """Render large kinetic captions with the active word highlighted."""

    width, height = canvas_resolution
    alignment = {"bottom": 2, "center": 5, "top": 8}[style.placement]
    primary = "&H00FFFFFF&"
    highlight = _ass_color(style.highlight_color)
    border_style = 3 if style.background else 1
    outline = 0 if style.background else style.outline
    back_color = "&H80000000" if style.background else "&H00000000"
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,Arial,{style.font_size},{primary},{highlight},&H00000000,{back_color},"
        f"-1,0,0,0,100,100,0,0,{border_style},{outline},0,{alignment},60,60,"
        f"{style.margin_vertical},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events: list[str] = []
    for segment in transcript.segments:
        words = _segment_word_timings(segment, clip_start, clip_end)
        for offset in range(0, len(words), style.words_per_caption):
            group = words[offset : offset + style.words_per_caption]
            for active_index, (word_start, word_end, _word) in enumerate(group):
                event_end = group[active_index + 1][0] if active_index + 1 < len(group) else word_end
                if event_end - word_start < 0.01:
                    continue
                rendered_words = []
                for index, (_start, _end, token) in enumerate(group):
                    color = highlight if index == active_index else primary
                    rendered_words.append(r"{\c" + color + "}" + _ass_escape(token.upper()))
                events.append(
                    "Dialogue: 0,"
                    f"{_ass_timestamp(word_start)},{_ass_timestamp(event_end)},Default,,0,0,0,,"
                    + " ".join(rendered_words)
                )
    return header + "\n".join(events) + ("\n" if events else "")


def _subtitle_filter(
    srt_path: Path, style: SubtitleStyle, canvas_resolution: Resolution
) -> str:
    escaped_path = srt_path.resolve().as_posix().replace(":", r"\:").replace("'", r"\'")
    alignment = {"bottom": 2, "center": 5, "top": 8}[style.placement]
    canvas_width, canvas_height = canvas_resolution
    fields = [
        f"PlayResX={canvas_width}",
        f"PlayResY={canvas_height}",
        "FontName=Arial",
        f"FontSize={style.font_size}",
        "PrimaryColour=&H00FFFFFF",
        f"Alignment={alignment}",
        f"MarginV={style.margin_vertical}",
    ]
    if style.background:
        fields.extend(("BorderStyle=3", "BackColour=&H80000000", "Outline=0", "Shadow=0"))
    else:
        fields.extend(
            (
                "BorderStyle=1",
                f"Outline={style.outline}",
                "OutlineColour=&H00000000",
                "Shadow=0",
            )
        )
    force_style = ",".join(fields)
    return f"subtitles=filename='{escaped_path}':force_style='{force_style}'"


def _encode_variant(
    source: Path,
    destination: Path,
    srt_path: Path,
    style: SubtitleStyle,
    *,
    quality: Quality,
    resolution: Resolution | None,
    subtitle_resolution: Resolution,
    mode: str,
    ffmpeg_binary: str,
) -> None:
    executable = require_executable(ffmpeg_binary, "ffmpeg")
    subtitle_filter = _subtitle_filter(srt_path, style, subtitle_resolution)
    command = [
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
    ]
    if mode == "original":
        command.extend(("-vf", subtitle_filter, "-map", "0:v:0", "-map", "0:a:0?"))
    elif resolution is not None and mode == "center-crop":
        width, height = resolution
        video_filter = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1,{subtitle_filter}"
        )
        command.extend(("-vf", video_filter, "-map", "0:v:0", "-map", "0:a:0?"))
    elif resolution is not None and mode == "blurred-background":
        width, height = resolution
        complex_filter = (
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},boxblur=20:10[bg];"
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,{subtitle_filter}[v]"
        )
        command.extend(("-filter_complex", complex_filter, "-map", "[v]", "-map", "0:a:0?"))
    else:
        raise FormattingError(f"Unknown output mode '{mode}'.")
    command.extend(
        (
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
            "-shortest",
            str(destination),
        )
    )
    run_command(command, f"{mode} subtitle formatting")


def _verify_variant(
    path: Path,
    *,
    expected_duration: float,
    expected_resolution: Resolution,
    expect_audio: bool,
    ffprobe_binary: str,
) -> None:
    metadata = inspect_video(path, ffprobe_binary)
    tolerance = max(0.25, expected_duration * 0.02)
    if abs(metadata.duration_seconds - expected_duration) > tolerance:
        raise FormattingError(
            f"Formatted output duration is {metadata.duration_seconds:.3f}s; "
            f"expected {expected_duration:.3f}s."
        )
    if (metadata.width, metadata.height) != expected_resolution:
        raise FormattingError(
            f"Formatted output resolution is {metadata.width}x{metadata.height}; "
            f"expected {expected_resolution[0]}x{expected_resolution[1]}."
        )
    if expect_audio and not metadata.has_audio:
        raise FormattingError("Formatted output lost its audio stream.")


def _load_existing(path: Path, generation: GenerationInput) -> dict[int, FormattedClip]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if Path(payload["generation_manifest_path"]).resolve() != generation.path:
            return {}
        return {
            int(item["candidate_index"]): FormattedClip(
                candidate_index=int(item["candidate_index"]),
                srt_path=str(item["srt_path"]),
                original_subtitled_path=str(item["original_subtitled_path"]),
                vertical_paths=tuple(str(value) for value in item["vertical_paths"]),
                duration=float(item["duration"]),
                generated_at=str(item["generated_at"]),
            )
            for item in payload.get("clips", [])
        }
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return {}


def _save_manifest(result: FormattingResult, destination: Path) -> Path:
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(destination)
    return destination


def format_clips(
    generation_manifest_path: str | Path,
    transcript_path: str | Path,
    output_dir: str | Path,
    *,
    vertical_mode: VerticalMode = "both",
    vertical_resolution: Resolution = (1080, 1920),
    subtitle_style: SubtitleStyle | None = None,
    quality: Quality = "medium",
    candidate_index: int | None = None,
    overwrite: bool = False,
    ffmpeg_binary: str = "ffmpeg",
    ffprobe_binary: str = "ffprobe",
    progress_callback: Callable[[int, int, Path], None] | None = None,
) -> tuple[FormattingResult, Path]:
    """Create SRT, subtitled source-aspect, and selected 9:16 variants."""

    if vertical_mode not in {"none", "center-crop", "blurred-background", "both"}:
        raise InputValidationError(f"Unknown vertical mode '{vertical_mode}'.")
    if quality not in QUALITY_CRF:
        raise InputValidationError(f"Unknown quality '{quality}'.")
    width, height = vertical_resolution
    if width <= 0 or height <= 0 or width % 2 or height % 2 or height <= width:
        raise InputValidationError(
            "Vertical resolution must use positive even dimensions with height greater than width."
        )
    style = subtitle_style or SubtitleStyle()
    try:
        style.validate()
    except ValueError as exc:
        raise InputValidationError(str(exc)) from exc

    generation = load_generation_manifest(generation_manifest_path)
    transcript = load_transcript(transcript_path)
    resolved_transcript_path = Path(transcript_path).expanduser().resolve()
    if transcript.source_sha256 != generation.source_sha256:
        raise InputValidationError(
            "Transcript and generation manifest belong to different source videos."
        )
    if candidate_index is None:
        selected = generation.clips
    else:
        selected = tuple(
            clip for clip in generation.clips if clip.candidate_index == candidate_index
        )
        if not selected:
            raise InputValidationError(
                f"Candidate index {candidate_index} is not present in the generation manifest."
            )

    destination_dir = Path(output_dir).expanduser().resolve()
    destination_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = destination_dir / "formatting_manifest.json"
    if candidate_index is None and manifest_path.exists() and not overwrite:
        raise InputValidationError(
            f"Formatting manifest already exists: {manifest_path}. Pass --overwrite to regenerate."
        )

    modes = (
        ("center-crop", "blurred-background")
        if vertical_mode == "both"
        else (() if vertical_mode == "none" else (vertical_mode,))
    )
    output_sets: dict[int, tuple[Path, Path, tuple[Path, ...]]] = {}
    for clip in selected:
        stem = clip.path.stem
        srt = destination_dir / f"{stem}.srt"
        original = destination_dir / f"{stem}_subtitled.mp4"
        verticals = tuple(
            destination_dir / f"{stem}_vertical_{mode.replace('-', '_')}.mp4"
            for mode in modes
        )
        output_sets[clip.candidate_index] = (srt, original, verticals)
    collisions = [
        path
        for paths in output_sets.values()
        for path in (paths[0], paths[1], *paths[2])
        if path.exists()
    ]
    if style.word_highlight:
        collisions.extend(
            candidate
            for paths in output_sets.values()
            for candidate in (
                paths[0].with_suffix(".ass"),
                paths[0].with_name(f"{paths[0].stem}_original.ass"),
            )
            if candidate.exists()
        )
    if collisions and not overwrite:
        raise InputValidationError(
            f"Output already exists: {collisions[0]}. Pass --overwrite to regenerate it."
        )

    existing = _load_existing(manifest_path, generation) if candidate_index else {}
    for position, clip in enumerate(selected, start=1):
        source_metadata = inspect_video(clip.path, ffprobe_binary)
        srt_path, original_path, vertical_paths = output_sets[clip.candidate_index]
        cues = build_clip_cues(transcript, clip.start, clip.end)
        if not cues:
            raise InputValidationError(
                f"No transcript speech overlaps generated clip {clip.candidate_index}."
            )
        temporary_srt = srt_path.with_suffix(".tmp")
        temporary_srt.write_text(render_clip_srt(cues), encoding="utf-8")
        temporary_srt.replace(srt_path)
        burn_subtitle_path = srt_path
        original_burn_subtitle_path = srt_path
        if style.word_highlight:
            ass_path = srt_path.with_suffix(".ass")
            temporary_ass = ass_path.with_suffix(".tmp")
            temporary_ass.write_text(
                render_clip_highlight_ass(
                    transcript,
                    clip.start,
                    clip.end,
                    style,
                    vertical_resolution,
                ),
                encoding="utf-8-sig",
            )
            temporary_ass.replace(ass_path)
            burn_subtitle_path = ass_path
            original_ass_path = srt_path.with_name(f"{srt_path.stem}_original.ass")
            temporary_original_ass = original_ass_path.with_suffix(".tmp")
            temporary_original_ass.write_text(
                render_clip_highlight_ass(
                    transcript,
                    clip.start,
                    clip.end,
                    style,
                    (source_metadata.width, source_metadata.height),
                ),
                encoding="utf-8-sig",
            )
            temporary_original_ass.replace(original_ass_path)
            original_burn_subtitle_path = original_ass_path

        variants = [("original", original_path, (source_metadata.width, source_metadata.height))]
        variants.extend(
            (mode, path, vertical_resolution)
            for mode, path in zip(modes, vertical_paths, strict=True)
        )
        try:
            for mode, output, expected_resolution in variants:
                partial = output.with_name(f"{output.stem}.partial{output.suffix}")
                partial.unlink(missing_ok=True)
                _encode_variant(
                    clip.path,
                    partial,
                    original_burn_subtitle_path if mode == "original" else burn_subtitle_path,
                    style,
                    quality=quality,
                    resolution=None if mode == "original" else vertical_resolution,
                    subtitle_resolution=expected_resolution,
                    mode=mode,
                    ffmpeg_binary=ffmpeg_binary,
                )
                _verify_variant(
                    partial,
                    expected_duration=clip.duration,
                    expected_resolution=expected_resolution,
                    expect_audio=source_metadata.has_audio,
                    ffprobe_binary=ffprobe_binary,
                )
                partial.replace(output)
        except (ProcessingError, InputValidationError, KeyboardInterrupt):
            for _mode, output, _resolution in variants:
                output.with_name(f"{output.stem}.partial{output.suffix}").unlink(missing_ok=True)
            raise

        existing[clip.candidate_index] = FormattedClip(
            candidate_index=clip.candidate_index,
            srt_path=str(srt_path),
            original_subtitled_path=str(original_path),
            vertical_paths=tuple(str(path) for path in vertical_paths),
            duration=clip.duration,
            generated_at=datetime.now(UTC).isoformat(),
        )
        if progress_callback is not None:
            progress_callback(position, len(selected), original_path)

    result = FormattingResult(
        generation_manifest_path=str(generation.path),
        transcript_path=str(resolved_transcript_path),
        source_sha256=generation.source_sha256,
        vertical_mode=vertical_mode,
        vertical_resolution=f"{width}x{height}",
        subtitle_style=style,
        clips=tuple(existing[index] for index in sorted(existing)),
    )
    return result, _save_manifest(result, manifest_path)
