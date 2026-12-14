"""Local audio-event and representative-frame analysis with evidence fusion."""

from __future__ import annotations

import json
import math
import os
import gc
import wave
from collections import defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image

from .analysis_models import ClipCandidate
from .errors import AnalysisError, InputValidationError
from .ffmpeg import require_executable, run_command
from .multimodal_models import (
    AudioEvent,
    MultimodalAnalysisResult,
    MultimodalCandidate,
    VisualLabel,
    VisualObservation,
)
from .processing import extract_audio
from .profiles import ContentProfile
from .transcript_cache import sha256_file
from .transcript_models import Transcript
from .video import inspect_video

DEFAULT_AUDIO_MODEL = "MIT/ast-finetuned-audioset-10-10-0.4593"
DEFAULT_VISUAL_MODEL = "openai/clip-vit-base-patch32"

AUDIO_EVENT_TERMS: dict[str, tuple[str, ...]] = {
    "laughter": ("laughter", "laugh", "giggle", "snicker", "chuckle", "chortle"),
    "applause": ("applause", "clapping"),
    "cheering": ("cheering", "cheer", "whoop", "crowd"),
    "shouting": ("shout", "yell", "scream", "battle cry", "bellow"),
    "impact": ("explosion", "gunshot", "bang", "crash", "smash"),
    "music": ("music", "singing", "choir"),
}

VISUAL_PROMPTS: dict[str, str] = {
    "sports action": "an exciting sports play",
    "gaming action": "video game action",
    "physical comedy": "physical comedy or a stunt",
    "celebration": "people celebrating",
    "emotional reaction": "an emotional human reaction",
    "crowd event": "an energetic crowd event",
    "interview": "an interview or podcast",
    "education": "an educational presentation",
    "quiet scene": "a quiet static scene",
    "ordinary footage": "ordinary background footage",
}
POSITIVE_VISUAL_LABELS = frozenset(
    {"sports action", "gaming action", "physical comedy", "celebration", "emotional reaction", "crowd event"}
)

ProgressCallback = Callable[[str, int, int], None]


class AudioClassifier(Protocol):
    def classify(self, samples: np.ndarray, sample_rate: int) -> list[dict[str, Any]]: ...


class VisualClassifier(Protocol):
    def classify(self, image_path: Path, labels: Sequence[str]) -> list[dict[str, Any]]: ...


class HuggingFaceAudioClassifier:
    def __init__(self, model: str, cache_dir: Path, device: int | None = None) -> None:
        try:
            os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
            import truststore

            truststore.inject_into_ssl()
            from transformers import pipeline
            import torch
        except ImportError as exc:
            raise AnalysisError(
                "Multimodal dependencies are unavailable. Activate the project environment and "
                "run python -m pip install -e ."
            ) from exc
        try:
            self._pipeline = pipeline(
                "audio-classification",
                model=model,
                device=(0 if torch.cuda.is_available() else -1) if device is None else device,
                model_kwargs={"cache_dir": str(cache_dir)},
            )
        except Exception as exc:
            raise AnalysisError(
                f"Could not download or load local audio model '{model}'. Check internet access "
                "for the first run and the Windows trusted certificate store, then retry."
            ) from exc

    def classify(self, samples: np.ndarray, sample_rate: int) -> list[dict[str, Any]]:
        try:
            return list(
                self._pipeline(
                    {"raw": samples, "sampling_rate": sample_rate},
                    top_k=20,
                )
            )
        except Exception as exc:
            raise AnalysisError("The local audio-event model could not classify a window.") from exc


class HuggingFaceVisualClassifier:
    def __init__(self, model: str, cache_dir: Path, device: int | None = None) -> None:
        try:
            os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
            import truststore

            truststore.inject_into_ssl()
            from transformers import pipeline
            import torch
        except ImportError as exc:
            raise AnalysisError(
                "Multimodal dependencies are unavailable. Activate the project environment and "
                "run python -m pip install -e ."
            ) from exc
        try:
            self._pipeline = pipeline(
                "zero-shot-image-classification",
                model=model,
                device=(0 if torch.cuda.is_available() else -1) if device is None else device,
                model_kwargs={"cache_dir": str(cache_dir)},
            )
        except Exception as exc:
            raise AnalysisError(
                f"Could not download or load local visual model '{model}'. Check internet access "
                "for the first run and the Windows trusted certificate store, then retry."
            ) from exc

    def classify(self, image_path: Path, labels: Sequence[str]) -> list[dict[str, Any]]:
        try:
            return list(self._pipeline(str(image_path), candidate_labels=list(labels)))
        except Exception as exc:
            raise AnalysisError("The local visual model could not classify a frame.") from exc


def _audio_group(label: str) -> str | None:
    normalized = label.casefold()
    for group, terms in AUDIO_EVENT_TERMS.items():
        if any(term in normalized for term in terms):
            return group
    return None


def detect_audio_events(
    wav_path: str | Path,
    classifier: AudioClassifier,
    *,
    window_seconds: float = 10.0,
    hop_seconds: float = 10.0,
    score_threshold: float = 0.08,
    progress_callback: Callable[[int, int], None] | None = None,
) -> tuple[AudioEvent, ...]:
    if window_seconds <= 0 or hop_seconds <= 0:
        raise InputValidationError("Audio window and hop durations must be greater than zero.")
    path = Path(wav_path)
    with wave.open(str(path), "rb") as audio:
        if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
            raise AnalysisError("Multimodal audio must be mono 16-bit PCM.")
        sample_rate = audio.getframerate()
        total_frames = audio.getnframes()
        window_frames = max(1, round(window_seconds * sample_rate))
        hop_frames = max(1, round(hop_seconds * sample_rate))
        starts = list(range(0, total_frames, hop_frames))
        events: list[AudioEvent] = []
        for position, frame_start in enumerate(starts, start=1):
            audio.setpos(frame_start)
            raw = audio.readframes(min(window_frames, total_frames - frame_start))
            samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            if samples.size:
                predictions = classifier.classify(samples, sample_rate)
                best_by_group: dict[str, tuple[float, str]] = {}
                for prediction in predictions:
                    source_label = str(prediction.get("label", ""))
                    group = _audio_group(source_label)
                    try:
                        score = float(prediction.get("score", 0.0))
                    except (TypeError, ValueError):
                        continue
                    if group and math.isfinite(score) and score >= score_threshold:
                        current = best_by_group.get(group)
                        if current is None or score > current[0]:
                            best_by_group[group] = (score, source_label)
                start = frame_start / sample_rate
                end = min(total_frames / sample_rate, start + window_seconds)
                events.extend(
                    AudioEvent(start, end, group, score, source_label)
                    for group, (score, source_label) in best_by_group.items()
                )
            if progress_callback is not None:
                progress_callback(position, len(starts))
    return tuple(events)


def extract_representative_frames(
    video_path: str | Path,
    destination: str | Path,
    *,
    interval_seconds: float,
    ffmpeg_binary: str = "ffmpeg",
) -> tuple[Path, ...]:
    if interval_seconds <= 0:
        raise InputValidationError("Frame sampling interval must be greater than zero.")
    output_dir = Path(destination).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    existing = tuple(sorted(output_dir.glob("frame_*.jpg")))
    if existing:
        return existing
    executable = require_executable(ffmpeg_binary, "ffmpeg")
    run_command(
        [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(Path(video_path).resolve()),
            "-vf",
            f"fps=1/{interval_seconds:.6f},scale=640:-2:flags=lanczos",
            "-q:v",
            "3",
            str(output_dir / "frame_%06d.jpg"),
        ],
        "representative frame extraction",
    )
    frames = tuple(sorted(output_dir.glob("frame_*.jpg")))
    if not frames:
        raise AnalysisError("FFmpeg did not produce any representative frames.")
    return frames


def _scene_change(previous: np.ndarray | None, image_path: Path) -> tuple[float, np.ndarray]:
    with Image.open(image_path) as image:
        grayscale = np.asarray(image.convert("L").resize((64, 64)), dtype=np.float32)
    if previous is None:
        return 0.0, grayscale
    return float(np.mean(np.abs(grayscale - previous)) / 255.0), grayscale


def analyze_visual_frames(
    frames: Sequence[Path],
    classifier: VisualClassifier,
    *,
    interval_seconds: float,
    progress_callback: Callable[[int, int], None] | None = None,
) -> tuple[VisualObservation, ...]:
    prompt_to_label = {prompt: label for label, prompt in VISUAL_PROMPTS.items()}
    observations: list[VisualObservation] = []
    previous: np.ndarray | None = None
    for position, frame in enumerate(frames, start=1):
        raw_predictions = classifier.classify(frame, tuple(prompt_to_label))
        labels: list[VisualLabel] = []
        for prediction in raw_predictions:
            prompt = str(prediction.get("label", ""))
            label = prompt_to_label.get(prompt)
            try:
                score = float(prediction.get("score", 0.0))
            except (TypeError, ValueError):
                continue
            if label and math.isfinite(score):
                labels.append(VisualLabel(label, score))
        labels.sort(key=lambda item: -item.score)
        scene_score, previous = _scene_change(previous, frame)
        semantic_score = max(
            (item.score for item in labels if item.label in POSITIVE_VISUAL_LABELS), default=0.0
        )
        observations.append(
            VisualObservation(
                timestamp=(position - 1) * interval_seconds,
                labels=tuple(labels[:3]),
                semantic_score=semantic_score,
                scene_change_score=scene_score,
            )
        )
        if progress_callback is not None:
            progress_callback(position, len(frames))
    return tuple(observations)


def _excerpt(transcript: Transcript | None, start: float, end: float) -> str:
    if transcript is None:
        return ""
    return " ".join(
        segment.text.strip()
        for segment in transcript.segments
        if segment.end > start and segment.start < end
    ).strip()


def _window_around(center: float, duration: float, source_duration: float) -> tuple[float, float]:
    duration = min(duration, source_duration)
    start = max(0.0, min(center - duration / 2, source_duration - duration))
    return start, start + duration


def _visual_evidence(
    observations: Sequence[VisualObservation], start: float, end: float
) -> tuple[tuple[VisualLabel, ...], float, float]:
    best: dict[str, float] = defaultdict(float)
    semantic = 0.0
    scene = 0.0
    for observation in observations:
        if start <= observation.timestamp <= end:
            semantic = max(semantic, observation.semantic_score)
            scene = max(scene, observation.scene_change_score)
            for label in observation.labels:
                if label.label in POSITIVE_VISUAL_LABELS:
                    best[label.label] = max(best[label.label], label.score)
    labels = tuple(
        VisualLabel(label, score)
        for label, score in sorted(best.items(), key=lambda item: -item[1])[:3]
    )
    return labels, semantic, scene


def _audio_evidence(
    events: Sequence[AudioEvent], start: float, end: float
) -> tuple[tuple[AudioEvent, ...], float]:
    overlapping = tuple(event for event in events if event.end > start and event.start < end)
    return overlapping, max((event.score for event in overlapping), default=0.0)


def _reason(
    transcript_reason: str | None,
    events: Sequence[AudioEvent],
    labels: Sequence[VisualLabel],
) -> str:
    parts: list[str] = []
    if transcript_reason:
        parts.append(transcript_reason.rstrip("."))
    if events:
        strongest = max(events, key=lambda event: event.score)
        parts.append(f"audio model suggests {strongest.label} ({strongest.score:.2f})")
    if labels:
        strongest_visual = labels[0]
        parts.append(
            f"representative frames suggest {strongest_visual.label} ({strongest_visual.score:.2f})"
        )
    return "; ".join(parts).capitalize() + "."


def fuse_multimodal_candidates(
    *,
    source_duration: float,
    profile: ContentProfile,
    transcript: Transcript | None,
    transcript_candidates: Sequence[ClipCandidate],
    audio_events: Sequence[AudioEvent],
    visual_observations: Sequence[VisualObservation],
    minimum_duration: float,
    maximum_duration: float,
    maximum_clips: int,
) -> tuple[MultimodalCandidate, ...]:
    target_duration = (minimum_duration + maximum_duration) / 2
    seeds: list[tuple[float, float, ClipCandidate | None]] = [
        (candidate.start, candidate.end, candidate) for candidate in transcript_candidates
    ]
    seeds.extend(
        (*_window_around((event.start + event.end) / 2, target_duration, source_duration), None)
        for event in audio_events
        if event.score >= 0.12
    )
    seeds.extend(
        (*_window_around(observation.timestamp, target_duration, source_duration), None)
        for observation in visual_observations
        if observation.semantic_score >= 0.20
    )

    candidates: list[MultimodalCandidate] = []
    for start, end, transcript_candidate in seeds:
        duration = end - start
        if duration < minimum_duration - 0.05 or duration > maximum_duration + 0.05:
            continue
        events, audio_score = _audio_evidence(audio_events, start, end)
        labels, visual_score, scene_score = _visual_evidence(visual_observations, start, end)
        transcript_support = transcript_candidate is not None
        # A cut or loudness change never qualifies a window. It can add only a small
        # bonus after semantic audio/visual evidence or transcript evidence exists.
        if not transcript_support and not (
            visual_score >= 0.30
            or audio_score >= 0.20
            or (visual_score >= 0.18 and audio_score >= 0.10)
        ):
            continue
        transcript_component = (
            transcript_candidate.quality_score / 5 * 0.55 if transcript_candidate else 0.0
        )
        evidence_score = transcript_component + audio_score * 0.30 + visual_score * 0.35
        if audio_score and visual_score:
            evidence_score += 0.10
        if (transcript_support or audio_score or visual_score) and scene_score:
            evidence_score += min(scene_score, 0.5) * 0.05
        evidence_score = min(1.0, evidence_score)
        quality = max(
            transcript_candidate.quality_score if transcript_candidate else 3,
            min(5, max(3, round(2 + evidence_score * 3))),
        )
        candidates.append(
            MultimodalCandidate(
                start=start,
                end=end,
                duration=duration,
                reason=_reason(
                    transcript_candidate.reason if transcript_candidate else None, events, labels
                ),
                transcript_text=(
                    transcript_candidate.transcript_text
                    if transcript_candidate
                    else _excerpt(transcript, start, end)
                ),
                profile=profile,
                quality_score=quality,
                multimodal_score=round(evidence_score, 4),
                transcript_support=transcript_support,
                audio_events=tuple(sorted(events, key=lambda event: -event.score)[:5]),
                visual_labels=labels,
            )
        )

    ranked = sorted(candidates, key=lambda item: (-item.multimodal_score, item.start))
    selected: list[MultimodalCandidate] = []
    for candidate in ranked:
        if any(
            max(0.0, min(candidate.end, other.end) - max(candidate.start, other.start))
            / min(candidate.duration, other.duration)
            >= 0.5
            for other in selected
        ):
            continue
        selected.append(candidate)
        if len(selected) >= maximum_clips:
            break
    return tuple(sorted(selected, key=lambda item: item.start))


def analyze_multimodal(
    video_path: str | Path,
    *,
    transcript: Transcript | None = None,
    transcript_candidates: Sequence[ClipCandidate] = (),
    profile: ContentProfile = ContentProfile.GENERAL,
    minimum_duration: float = 20.0,
    maximum_duration: float = 36.0,
    maximum_clips: int = 10,
    frame_interval_seconds: float = 10.0,
    audio_window_seconds: float = 10.0,
    audio_model: str = DEFAULT_AUDIO_MODEL,
    visual_model: str = DEFAULT_VISUAL_MODEL,
    cache_dir: str | Path = ".cache/multimodal",
    model_dir: str | Path = "models/multimodal",
    ffmpeg_binary: str = "ffmpeg",
    ffprobe_binary: str = "ffprobe",
    audio_classifier: AudioClassifier | None = None,
    visual_classifier: VisualClassifier | None = None,
    progress_callback: ProgressCallback | None = None,
) -> MultimodalAnalysisResult:
    if minimum_duration <= 0 or maximum_duration < minimum_duration or maximum_clips < 1:
        raise InputValidationError("Multimodal duration and clip-count settings are invalid.")
    metadata = inspect_video(video_path, ffprobe_binary)
    source_hash = sha256_file(metadata.path)
    if transcript is not None and transcript.source_sha256 != source_hash:
        raise InputValidationError("The transcript and video do not have the same content hash.")
    cache_root = Path(cache_dir).expanduser().resolve() / source_hash
    model_root = Path(model_dir).expanduser().resolve()
    model_root.mkdir(parents=True, exist_ok=True)

    events: tuple[AudioEvent, ...] = ()
    if metadata.has_audio:
        wav_path = cache_root / "audio.wav"
        if not wav_path.is_file():
            extract_audio(
                metadata.path,
                wav_path,
                overwrite=False,
                ffmpeg_binary=ffmpeg_binary,
                ffprobe_binary=ffprobe_binary,
            )
        if progress_callback is not None:
            progress_callback("Loading local audio model", 0, 1)
        audio_engine = audio_classifier or HuggingFaceAudioClassifier(
            audio_model, model_root / "audio"
        )
        events = detect_audio_events(
            wav_path,
            audio_engine,
            window_seconds=audio_window_seconds,
            hop_seconds=audio_window_seconds,
            progress_callback=(
                (lambda current, total: progress_callback("Detecting audio events", current, total))
                if progress_callback
                else None
            ),
        )
        del audio_engine
        gc.collect()

    frames = extract_representative_frames(
        metadata.path,
        cache_root / f"frames-{frame_interval_seconds:g}s",
        interval_seconds=frame_interval_seconds,
        ffmpeg_binary=ffmpeg_binary,
    )
    if progress_callback is not None:
        progress_callback("Loading local visual model", 0, 1)
    visual_engine = visual_classifier or HuggingFaceVisualClassifier(
        visual_model, model_root / "visual"
    )
    observations = analyze_visual_frames(
        frames,
        visual_engine,
        interval_seconds=frame_interval_seconds,
        progress_callback=(
            (lambda current, total: progress_callback("Analyzing representative frames", current, total))
            if progress_callback
            else None
        ),
    )
    candidates = fuse_multimodal_candidates(
        source_duration=metadata.duration_seconds,
        profile=profile,
        transcript=transcript,
        transcript_candidates=transcript_candidates,
        audio_events=events,
        visual_observations=observations,
        minimum_duration=minimum_duration,
        maximum_duration=maximum_duration,
        maximum_clips=maximum_clips,
    )
    return MultimodalAnalysisResult(
        source_path=str(metadata.path),
        source_sha256=source_hash,
        audio_model=audio_model,
        visual_model=visual_model,
        profile=profile,
        minimum_duration=minimum_duration,
        maximum_duration=maximum_duration,
        requested_maximum_clips=maximum_clips,
        frame_interval_seconds=frame_interval_seconds,
        audio_window_seconds=audio_window_seconds,
        audio_events=events,
        visual_observations=observations,
        candidates=candidates,
        limitations=(
            "Audio and visual model scores are not calibrated probabilities.",
            "Sparse representative frames can miss brief visual events between samples.",
            "CLIP labels describe broad concepts and do not prove that a moment is interesting.",
            "Scene changes and signal energy never qualify a highlight without semantic evidence.",
            "CPU inference is supported but can be slow for long videos; CUDA can reduce inference time.",
        ),
    )


def save_multimodal_analysis(
    result: MultimodalAnalysisResult, path: str | Path, *, overwrite: bool = False
) -> Path:
    destination = Path(path).expanduser().resolve()
    if destination.exists() and not overwrite:
        raise InputValidationError(
            f"Output already exists: {destination}. Choose another path or pass --overwrite."
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(destination)
    return destination


def load_transcript_candidates(
    path: str | Path, *, expected_source_sha256: str, default_profile: ContentProfile
) -> tuple[ClipCandidate, ...]:
    """Load optional Phase 3 candidates for enrichment by audiovisual evidence."""

    manifest = Path(path).expanduser().resolve()
    if not manifest.is_file():
        raise InputValidationError(f"Transcript analysis manifest does not exist: {manifest}")
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        if payload["source_sha256"] != expected_source_sha256:
            raise InputValidationError(
                "Transcript analysis and video do not have the same content hash."
            )
        raw_candidates = payload["candidates"]
        candidates = tuple(
            ClipCandidate(
                start=float(item["start"]),
                end=float(item["end"]),
                duration=float(item["duration"]),
                reason=str(item.get("reason", "Transcript-selected moment.")),
                transcript_text=str(item.get("transcript_text", "")),
                profile=ContentProfile(item.get("profile", default_profile.value)),
                quality_score=int(item.get("quality_score", 3)),
            )
            for item in raw_candidates
        )
    except InputValidationError:
        raise
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise InputValidationError(f"Invalid transcript analysis manifest: {manifest} ({exc})") from exc
    return candidates
