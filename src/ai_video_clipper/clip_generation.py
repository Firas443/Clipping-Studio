"""Generate verified MP4 files from Phase 3 candidate manifests."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import ClipGenerationError, InputValidationError, ProcessingError
from .generation_models import GeneratedClip, GenerationResult
from .processing import QUALITY_CRF, Quality, Resolution, extract_clip
from .transcript_cache import sha256_file
from .video import inspect_video


@dataclass(frozen=True, slots=True)
class CandidateInput:
    index: int
    start: float
    end: float
    duration: float


@dataclass(frozen=True, slots=True)
class AnalysisInput:
    path: Path
    source_path: Path
    source_sha256: str
    candidates: tuple[CandidateInput, ...]


def parse_resolution(value: str) -> Resolution | None:
    normalized = value.strip().lower()
    if normalized == "source":
        return None
    match = re.fullmatch(r"(\d+)x(\d+)", normalized)
    if match is None:
        raise InputValidationError("Resolution must be 'source' or WIDTHxHEIGHT, such as 1280x720.")
    resolution = (int(match.group(1)), int(match.group(2)))
    if min(resolution) <= 0 or resolution[0] % 2 or resolution[1] % 2:
        raise InputValidationError("Resolution dimensions must be positive even integers.")
    return resolution


def load_analysis_manifest(path: str | Path) -> AnalysisInput:
    manifest_path = Path(path).expanduser().resolve()
    if not manifest_path.is_file():
        raise InputValidationError(f"Analysis manifest does not exist: {manifest_path}")
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        source_path = Path(str(payload["source_path"])).expanduser().resolve()
        source_sha256 = str(payload["source_sha256"])
        raw_candidates = payload["candidates"]
        if not isinstance(raw_candidates, list):
            raise TypeError("candidates must be a list")
        candidates = tuple(
            CandidateInput(
                index=index,
                start=float(candidate["start"]),
                end=float(candidate["end"]),
                duration=float(candidate["duration"]),
            )
            for index, candidate in enumerate(raw_candidates, start=1)
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise InputValidationError(f"Invalid analysis manifest: {manifest_path} ({exc})") from exc
    if not candidates:
        raise InputValidationError("The analysis manifest contains no clip candidates.")
    if not source_path.is_file():
        raise InputValidationError(f"Source video from analysis manifest does not exist: {source_path}")
    if payload.get("candidate_count") != len(candidates):
        raise InputValidationError("Analysis candidate_count does not match the candidate list.")
    for candidate in candidates:
        if (
            not all(math.isfinite(value) for value in (candidate.start, candidate.end, candidate.duration))
            or candidate.start < 0
            or candidate.end <= candidate.start
            or abs((candidate.end - candidate.start) - candidate.duration) > 0.05
        ):
            raise InputValidationError(
                f"Analysis candidate {candidate.index} has invalid timestamps or duration."
            )
    return AnalysisInput(manifest_path, source_path, source_sha256, candidates)


def _clip_filename(candidate: CandidateInput) -> str:
    start_ms = round(candidate.start * 1000)
    end_ms = round(candidate.end * 1000)
    return f"clip_{candidate.index:03d}_{start_ms:010d}-{end_ms:010d}.mp4"


def _load_existing_generation(path: Path, analysis: AnalysisInput) -> dict[int, GeneratedClip]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if (
            payload.get("source_sha256") != analysis.source_sha256
            or Path(payload.get("analysis_path", "")).resolve() != analysis.path
        ):
            return {}
        return {
            int(item["candidate_index"]): GeneratedClip(
                candidate_index=int(item["candidate_index"]),
                output_path=str(item["output_path"]),
                start=float(item["start"]),
                end=float(item["end"]),
                duration=float(item["duration"]),
                quality=str(item["quality"]),
                width=int(item["width"]),
                height=int(item["height"]),
                file_size_bytes=int(item["file_size_bytes"]),
                generated_at=str(item["generated_at"]),
            )
            for item in payload.get("clips", [])
        }
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return {}


def _save_generation_manifest(result: GenerationResult, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(destination)
    return destination


def generate_clips(
    analysis_path: str | Path,
    output_dir: str | Path,
    *,
    quality: Quality = "medium",
    output_resolution: Resolution | None = None,
    candidate_index: int | None = None,
    overwrite: bool = False,
    ffmpeg_binary: str = "ffmpeg",
    ffprobe_binary: str = "ffprobe",
    progress_callback: Callable[[int, int, Path], None] | None = None,
) -> tuple[GenerationResult, Path]:
    """Generate all or one candidate, verifying outputs before atomically publishing them."""

    if quality not in QUALITY_CRF:
        raise InputValidationError(f"Unknown quality '{quality}'.")
    analysis = load_analysis_manifest(analysis_path)
    actual_hash = sha256_file(analysis.source_path)
    if actual_hash != analysis.source_sha256:
        raise InputValidationError(
            "The source video has changed since analysis. Transcribe and analyze it again."
        )
    source_metadata = inspect_video(analysis.source_path, ffprobe_binary)
    destination_dir = Path(output_dir).expanduser().resolve()
    destination_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = destination_dir / "generation_manifest.json"

    if candidate_index is None:
        selected = analysis.candidates
        if manifest_path.exists() and not overwrite:
            raise InputValidationError(
                f"Generation manifest already exists: {manifest_path}. Pass --overwrite to regenerate."
            )
    else:
        if candidate_index < 1 or candidate_index > len(analysis.candidates):
            raise InputValidationError(
                f"Candidate index must be between 1 and {len(analysis.candidates)}."
            )
        selected = (analysis.candidates[candidate_index - 1],)

    outputs = {candidate.index: destination_dir / _clip_filename(candidate) for candidate in selected}
    collisions = [path for path in outputs.values() if path.exists()]
    if collisions and not overwrite:
        raise InputValidationError(
            f"Output already exists: {collisions[0]}. Pass --overwrite to regenerate it."
        )

    existing = _load_existing_generation(manifest_path, analysis) if candidate_index else {}
    total = len(selected)
    for position, candidate in enumerate(selected, start=1):
        output = outputs[candidate.index]
        partial = output.with_name(f"{output.stem}.partial{output.suffix}")
        partial.unlink(missing_ok=True)
        try:
            extract_clip(
                analysis.source_path,
                candidate.start,
                candidate.end,
                partial,
                quality=quality,
                output_resolution=output_resolution,
                overwrite=True,
                ffmpeg_binary=ffmpeg_binary,
                ffprobe_binary=ffprobe_binary,
            )
            metadata = inspect_video(partial, ffprobe_binary)
            tolerance = max(0.25, candidate.duration * 0.02)
            if abs(metadata.duration_seconds - candidate.duration) > tolerance:
                raise ClipGenerationError(
                    f"Generated clip {candidate.index} duration is {metadata.duration_seconds:.3f}s; "
                    f"expected {candidate.duration:.3f}s."
                )
            if source_metadata.has_audio and not metadata.has_audio:
                raise ClipGenerationError(f"Generated clip {candidate.index} lost its audio stream.")
            if output_resolution is not None and (metadata.width, metadata.height) != output_resolution:
                raise ClipGenerationError(
                    f"Generated clip {candidate.index} has resolution {metadata.width}x{metadata.height}; "
                    f"expected {output_resolution[0]}x{output_resolution[1]}."
                )
            partial.replace(output)
        except (ProcessingError, InputValidationError, ClipGenerationError, KeyboardInterrupt):
            partial.unlink(missing_ok=True)
            raise

        existing[candidate.index] = GeneratedClip(
            candidate_index=candidate.index,
            output_path=str(output),
            start=candidate.start,
            end=candidate.end,
            duration=candidate.duration,
            quality=quality,
            width=metadata.width,
            height=metadata.height,
            file_size_bytes=output.stat().st_size,
            generated_at=datetime.now(UTC).isoformat(),
        )
        if progress_callback is not None:
            progress_callback(position, total, output)

    result = GenerationResult(
        analysis_path=str(analysis.path),
        source_path=str(analysis.source_path),
        source_sha256=analysis.source_sha256,
        clips=tuple(existing[index] for index in sorted(existing)),
    )
    return result, _save_generation_manifest(result, manifest_path)

