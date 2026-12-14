"""Local Faster-Whisper transcription orchestration."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import InputValidationError, TranscriptionError
from .processing import extract_audio
from .transcript_cache import CacheKey, TranscriptCache, sha256_file
from .transcript_models import Transcript, TranscriptSegment, TranscriptWord
from .video import inspect_video

LOGGER = logging.getLogger(__name__)
ProgressCallback = Callable[[int, float, float], None]


@dataclass(frozen=True, slots=True)
class TranscriptionOptions:
    model: str = "small"
    language: str | None = None
    device: str = "cpu"
    compute_type: str = "int8"
    word_timestamps: bool = True
    beam_size: int = 5
    vad_filter: bool = True

    def validate(self) -> None:
        if not self.model.strip():
            raise InputValidationError("Whisper model name cannot be empty.")
        if self.device not in {"cpu", "cuda", "auto"}:
            raise InputValidationError("Device must be one of: cpu, cuda, auto.")
        if self.beam_size < 1:
            raise InputValidationError("Beam size must be at least 1.")
        if self.language is not None and not self.language.strip():
            raise InputValidationError("Language must be an ISO language code or omitted for detection.")


@dataclass(frozen=True, slots=True)
class TranscriptionRun:
    transcript: Transcript
    cache_hit: bool


def validate_transcript_timestamps(transcript: Transcript) -> None:
    """Reject invalid model timestamps instead of silently adjusting them."""

    duration = transcript.source_duration_seconds
    previous_start = -1.0
    for segment in transcript.segments:
        if not math.isfinite(segment.start) or not math.isfinite(segment.end):
            raise TranscriptionError("The model returned a non-finite segment timestamp.")
        if segment.start < 0 or segment.end <= segment.start or segment.end > duration + 0.1:
            raise TranscriptionError(
                f"The model returned invalid timestamps for segment {segment.id}: "
                f"{segment.start:.3f}-{segment.end:.3f}s (video duration {duration:.3f}s)."
            )
        if segment.start < previous_start:
            raise TranscriptionError("The model returned transcript segments out of order.")
        previous_start = segment.start
        for word in segment.words:
            if (
                not math.isfinite(word.start)
                or not math.isfinite(word.end)
                or word.start < 0
                or word.end > duration + 0.1
                or word.end <= word.start
            ):
                raise TranscriptionError(
                    f"The model returned invalid word timestamps in segment {segment.id}."
                )


def _load_whisper_model(options: TranscriptionOptions, model_dir: Path) -> Any:
    try:
        from faster_whisper import WhisperModel
    except (ImportError, OSError) as exc:
        raise TranscriptionError(
            "Faster-Whisper is unavailable. Activate the project environment and run "
            "python -m pip install -e ."
        ) from exc
    try:
        model_dir.mkdir(parents=True, exist_ok=True)
        return WhisperModel(
            options.model,
            device=options.device,
            compute_type=options.compute_type,
            download_root=str(model_dir.resolve()),
        )
    except Exception as exc:
        raise TranscriptionError(
            f"Could not load Whisper model '{options.model}' on {options.device} "
            f"with compute type '{options.compute_type}': {exc}"
        ) from exc


def _convert_words_with_repair(
    raw_words: Any,
    *,
    segment_id: int,
    segment_start: float,
    segment_end: float,
    source_duration: float,
) -> tuple[TranscriptWord, ...]:
    """Convert word timing and rebuild a segment alignment when Whisper emits bad values."""
    source = list(raw_words or [])
    if not source:
        return ()
    converted: list[TranscriptWord] = []
    invalid = False
    for word in source:
        text = str(getattr(word, "word", ""))
        probability = getattr(word, "probability", None)
        try:
            start = float(word.start)
            end = float(word.end)
            valid = (
                math.isfinite(start)
                and math.isfinite(end)
                and start >= 0
                and end > start
                and end <= source_duration + 0.1
            )
        except (TypeError, ValueError, AttributeError):
            start = end = 0.0
            valid = False
        invalid = invalid or not valid
        converted.append(
            TranscriptWord(
                start=start,
                end=end,
                text=text,
                probability=float(probability) if probability is not None else None,
            )
        )
    if not invalid:
        return tuple(converted)

    # Word timestamps are used for kinetic highlighting, so preserve every word
    # and distribute it proportionally through the valid segment instead of
    # discarding the whole hour-long transcript for one malformed alignment.
    lower = max(0.0, segment_start)
    upper = min(source_duration, segment_end)
    if not math.isfinite(lower) or not math.isfinite(upper) or upper <= lower:
        return tuple(converted)  # Segment validation will raise the more useful error.
    weights = [max(1, len(item.text.strip())) for item in converted]
    total = float(sum(weights))
    cursor = lower
    repaired: list[TranscriptWord] = []
    for index, (item, weight) in enumerate(zip(converted, weights, strict=True)):
        end = upper if index == len(converted) - 1 else cursor + (upper - lower) * weight / total
        repaired.append(TranscriptWord(cursor, end, item.text, item.probability))
        cursor = end
    LOGGER.warning(
        "operation=repair_word_timestamps segment=%s words=%s",
        segment_id,
        len(repaired),
    )
    return tuple(repaired)


def _convert_segments(
    raw_segments: Any,
    info: Any,
    source_path: Path,
    source_sha256: str,
    source_duration: float,
    options: TranscriptionOptions,
    progress_callback: ProgressCallback | None,
) -> Transcript:
    converted: list[TranscriptSegment] = []
    try:
        for raw in raw_segments:
            segment_start = float(raw.start)
            segment_end = float(raw.end)
            words = _convert_words_with_repair(
                raw.words,
                segment_id=int(raw.id),
                segment_start=segment_start,
                segment_end=segment_end,
                source_duration=source_duration,
            )
            segment = TranscriptSegment(
                id=int(raw.id),
                start=segment_start,
                end=segment_end,
                text=str(raw.text).strip(),
                words=words,
            )
            converted.append(segment)
            if progress_callback is not None:
                progress_callback(len(converted), segment.end, source_duration)
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        raise TranscriptionError(f"Transcription failed while processing audio: {exc}") from exc

    if not converted or not any(segment.text.strip() for segment in converted):
        raise TranscriptionError(
            "No speech was detected. Check that the video contains audible speech and try another model."
        )
    language = str(getattr(info, "language", options.language or "unknown"))
    probability = getattr(info, "language_probability", None)
    transcript = Transcript(
        source_path=str(source_path),
        source_sha256=source_sha256,
        source_duration_seconds=source_duration,
        model=options.model,
        language=language,
        language_probability=float(probability) if probability is not None else None,
        word_timestamps=options.word_timestamps,
        segments=tuple(converted),
        created_at=datetime.now(UTC).isoformat(),
    )
    validate_transcript_timestamps(transcript)
    return transcript


def transcribe_video(
    video_path: str | Path,
    *,
    options: TranscriptionOptions | None = None,
    cache_dir: str | Path = ".cache",
    model_dir: str | Path = "models",
    use_cache: bool = True,
    ffmpeg_binary: str = "ffmpeg",
    ffprobe_binary: str = "ffprobe",
    model_factory: Callable[[TranscriptionOptions, Path], Any] | None = None,
    progress_callback: ProgressCallback | None = None,
) -> TranscriptionRun:
    """Transcribe a video's extracted audio locally and cache the result."""

    selected = options or TranscriptionOptions()
    selected.validate()
    metadata = inspect_video(video_path, ffprobe_binary)
    if not metadata.has_audio:
        raise InputValidationError(f"The video has no audio stream: {metadata.path}")

    LOGGER.info("operation=hash_video path=%s", metadata.path)
    source_hash = sha256_file(metadata.path)
    cache = TranscriptCache(Path(cache_dir))
    key = CacheKey(
        source_sha256=source_hash,
        model=selected.model,
        language=selected.language,
        word_timestamps=selected.word_timestamps,
        device=selected.device,
        compute_type=selected.compute_type,
    )
    if use_cache:
        cached = cache.load(key)
        if cached is not None:
            validate_transcript_timestamps(cached)
            LOGGER.info("operation=transcribe cache=hit")
            return TranscriptionRun(cached, cache_hit=True)

    audio_path = cache.audio_path(source_hash)
    if not audio_path.exists():
        LOGGER.info("operation=extract_transcription_audio")
        extract_audio(
            metadata.path,
            audio_path,
            ffmpeg_binary=ffmpeg_binary,
            ffprobe_binary=ffprobe_binary,
        )

    factory = model_factory or _load_whisper_model
    model = factory(selected, Path(model_dir))
    LOGGER.info(
        "operation=transcribe model=%s device=%s compute_type=%s",
        selected.model,
        selected.device,
        selected.compute_type,
    )
    try:
        raw_segments, info = model.transcribe(
            str(audio_path),
            language=selected.language,
            beam_size=selected.beam_size,
            word_timestamps=selected.word_timestamps,
            vad_filter=selected.vad_filter,
        )
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        raise TranscriptionError(f"Failed to start transcription: {exc}") from exc

    transcript = _convert_segments(
        raw_segments,
        info,
        metadata.path,
        source_hash,
        metadata.duration_seconds,
        selected,
        progress_callback,
    )
    if use_cache:
        cache.save(key, transcript)
        LOGGER.info("operation=transcribe cache=saved")
    return TranscriptionRun(transcript, cache_hit=False)
