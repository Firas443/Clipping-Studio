"""Testable orchestration helpers for the Phase 6 Gradio interface."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .analysis import analyze_transcript, save_analysis
from .clip_generation import generate_clips
from .config import Settings
from .errors import InputValidationError
from .exporters import export_transcript
from .formatting import format_clips
from .formatting_models import SubtitleStyle, VerticalMode
from .multimodal import analyze_multimodal, save_multimodal_analysis
from .ollama_client import OllamaClient
from .profiles import ContentProfile
from .transcription import TranscriptionOptions, transcribe_video
from .video import inspect_video

ProgressCallback = Callable[[float, str], None]

CANDIDATE_HEADERS = ("Accepted", "Candidate", "Start", "End", "Duration", "Rank", "Reason")
OUTPUT_MODES: dict[str, VerticalMode] = {
    "Original subtitled": "none",
    "Original + center crop": "center-crop",
    "Original + blurred background": "blurred-background",
    "All versions": "both",
}


@dataclass(frozen=True, slots=True)
class WebSession:
    source_path: str
    source_sha256: str
    source_duration: float
    transcript_path: str
    analysis_path: str
    project_dir: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> "WebSession":
        if not payload:
            raise InputValidationError("Analyze a video before reviewing or generating clips.")
        try:
            return cls(
                source_path=str(payload["source_path"]),
                source_sha256=str(payload["source_sha256"]),
                source_duration=float(payload["source_duration"]),
                transcript_path=str(payload["transcript_path"]),
                analysis_path=str(payload["analysis_path"]),
                project_dir=str(payload["project_dir"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise InputValidationError("The web workflow state is invalid; analyze the video again.") from exc


@dataclass(frozen=True, slots=True)
class CandidateReview:
    accepted: bool
    index: int
    start: float
    end: float
    duration: float
    rank: int
    reason: str

    def row(self) -> list[Any]:
        return [
            self.accepted,
            self.index,
            round(self.start, 3),
            round(self.end, 3),
            round(self.duration, 3),
            self.rank,
            self.reason,
        ]


def _report(progress: ProgressCallback | None, fraction: float, message: str) -> None:
    if progress is not None:
        progress(max(0.0, min(1.0, fraction)), message)


def _table_rows(value: Any) -> list[list[Any]]:
    if value is None:
        return []
    if hasattr(value, "values") and hasattr(value.values, "tolist"):
        value = value.values.tolist()
    elif hasattr(value, "tolist") and not isinstance(value, list):
        value = value.tolist()
    return [list(row) for row in value]


def normalize_candidate_rows(value: Any, source_duration: float) -> tuple[CandidateReview, ...]:
    rows = _table_rows(value)
    if not rows:
        raise InputValidationError("There are no candidate rows to generate.")
    normalized: list[CandidateReview] = []
    for position, row in enumerate(rows, start=1):
        if len(row) < len(CANDIDATE_HEADERS):
            raise InputValidationError(f"Candidate row {position} is incomplete.")
        try:
            start = float(row[2])
            end = float(row[3])
            rank = int(float(row[5]))
        except (TypeError, ValueError) as exc:
            raise InputValidationError(
                f"Candidate {position} has a non-numeric start, end, or rank."
            ) from exc
        if (
            not all(math.isfinite(item) for item in (start, end))
            or start < 0
            or end <= start
            or end > source_duration + 0.05
        ):
            raise InputValidationError(
                f"Candidate {position} must have ordered timestamps between 0 and "
                f"{source_duration:.3f} seconds."
            )
        if rank < 1 or rank > 5:
            raise InputValidationError(f"Candidate {position} rank must be between 1 and 5.")
        accepted_value = row[0]
        accepted = (
            accepted_value.strip().lower() in {"true", "yes", "1", "accepted"}
            if isinstance(accepted_value, str)
            else bool(accepted_value)
        )
        normalized.append(
            CandidateReview(
                accepted=accepted,
                index=position,
                start=start,
                end=end,
                duration=end - start,
                rank=rank,
                reason=str(row[6]).strip() or "Manually reviewed clip.",
            )
        )
    return tuple(normalized)


def set_candidate_decision(value: Any, candidate_index: int, accepted: bool) -> list[list[Any]]:
    rows = _table_rows(value)
    index = int(candidate_index) - 1
    if index < 0 or index >= len(rows):
        raise InputValidationError("Choose a valid candidate before accepting or rejecting it.")
    rows[index][0] = accepted
    return rows


def candidate_editor_values(value: Any, candidate_index: int) -> tuple[float, float]:
    rows = _table_rows(value)
    index = int(candidate_index) - 1
    if index < 0 or index >= len(rows):
        raise InputValidationError("Choose a valid candidate to edit.")
    return float(rows[index][2]), float(rows[index][3])


def update_candidate_timing(
    value: Any, candidate_index: int, start: float, end: float, source_duration: float
) -> list[list[Any]]:
    rows = _table_rows(value)
    index = int(candidate_index) - 1
    if index < 0 or index >= len(rows):
        raise InputValidationError("Choose a valid candidate to edit.")
    if not all(math.isfinite(float(item)) for item in (start, end)):
        raise InputValidationError("Clip timestamps must be finite numbers.")
    if start < 0 or end <= start or end > source_duration + 0.05:
        raise InputValidationError(
            f"Clip timestamps must be ordered and between 0 and {source_duration:.3f} seconds."
        )
    rows[index][2] = round(float(start), 3)
    rows[index][3] = round(float(end), 3)
    rows[index][4] = round(float(end) - float(start), 3)
    return rows


def analyze_video_for_web(
    video_path: str | Path,
    *,
    profile: str,
    minimum_duration: float,
    maximum_duration: float,
    maximum_clips: int,
    transcription_model: str,
    transcript_formats: Sequence[str],
    use_multimodal: bool,
    settings: Settings,
    progress: ProgressCallback | None = None,
) -> tuple[WebSession, list[list[Any]], list[str], str]:
    if not video_path:
        raise InputValidationError("Upload a video before starting analysis.")
    _report(progress, 0.01, "Validating video")
    metadata = inspect_video(video_path, settings.ffprobe_binary)
    _report(progress, 0.04, "Transcribing speech locally")

    def transcription_progress(_count: int, current: float, total: float) -> None:
        ratio = current / total if total else 0.0
        _report(progress, 0.05 + ratio * 0.50, "Transcribing speech locally")

    run = transcribe_video(
        video_path,
        options=TranscriptionOptions(model=transcription_model),
        cache_dir=settings.cache_dir,
        model_dir=settings.model_dir,
        ffmpeg_binary=settings.ffmpeg_binary,
        ffprobe_binary=settings.ffprobe_binary,
        progress_callback=transcription_progress,
    )
    project_dir = (
        settings.output_dir
        / "web"
        / f"{Path(video_path).stem}-{run.transcript.source_sha256[:10]}"
    ).resolve()
    transcript_dir = project_dir / "transcripts"
    requested_formats = tuple(dict.fromkeys(["json", *transcript_formats]))
    exports = export_transcript(
        run.transcript,
        transcript_dir,
        Path(video_path).stem,
        requested_formats,
        overwrite=True,
    )
    transcript_path = next(path for path in exports if path.suffix == ".json")

    _report(progress, 0.58, "Checking Ollama")
    client = OllamaClient(model=settings.ollama_model, base_url=settings.ollama_base_url)
    client.ensure_ready()

    def analysis_progress(current: int, total: int) -> None:
        ratio = current / total if total else 0.0
        maximum = 0.70 if use_multimodal else 0.97
        _report(
            progress,
            0.62 + ratio * (maximum - 0.62),
            f"Analyzing transcript window {current}/{total}",
        )

    selected_profile = None if profile == "auto" else ContentProfile(profile)
    result = analyze_transcript(
        run.transcript,
        client,
        model=settings.ollama_model,
        profile=selected_profile,
        minimum_duration=float(minimum_duration),
        maximum_duration=float(maximum_duration),
        maximum_clips=int(maximum_clips),
        progress_callback=analysis_progress,
    )
    transcript_analysis_path = save_analysis(
        result,
        project_dir / "analysis" / (
            "transcript_candidates.json" if use_multimodal else "candidates.json"
        ),
        overwrite=True,
    )
    candidates: Sequence[Any] = result.candidates
    analysis_path = transcript_analysis_path
    analysis_method = "transcript"
    if use_multimodal:
        def multimodal_progress(stage: str, current: int, total: int) -> None:
            ratio = current / total if total else 0.0
            if "audio" in stage.lower():
                fraction = 0.72 + ratio * 0.10
            elif "frame" in stage.lower() or "visual" in stage.lower():
                fraction = 0.84 + ratio * 0.14
            else:
                fraction = 0.72
            _report(progress, fraction, stage)

        multimodal = analyze_multimodal(
            video_path,
            transcript=run.transcript,
            transcript_candidates=result.candidates,
            profile=result.profile,
            minimum_duration=float(minimum_duration),
            maximum_duration=float(maximum_duration),
            maximum_clips=int(maximum_clips),
            cache_dir=settings.cache_dir / "multimodal",
            model_dir=settings.model_dir / "multimodal",
            ffmpeg_binary=settings.ffmpeg_binary,
            ffprobe_binary=settings.ffprobe_binary,
            progress_callback=multimodal_progress,
        )
        analysis_path = save_multimodal_analysis(
            multimodal, project_dir / "analysis" / "candidates.json", overwrite=True
        )
        candidates = multimodal.candidates
        analysis_method = "transcript + audio + visual"
    if not candidates:
        raise InputValidationError(
            "Analysis produced no candidates. Try another profile or a shorter duration range."
        )
    rows = [
        CandidateReview(
            accepted=True,
            index=index,
            start=candidate.start,
            end=candidate.end,
            duration=candidate.duration,
            rank=candidate.quality_score,
            reason=candidate.reason,
        ).row()
        for index, candidate in enumerate(candidates, start=1)
    ]
    session = WebSession(
        source_path=str(Path(video_path).resolve()),
        source_sha256=run.transcript.source_sha256,
        source_duration=metadata.duration_seconds,
        transcript_path=str(transcript_path),
        analysis_path=str(analysis_path),
        project_dir=str(project_dir),
    )
    visible_exports = [str(path) for path in exports if path.suffix.lstrip(".") in transcript_formats]
    cache_text = "cached transcript" if run.cache_hit else "local transcription"
    status = (
        f"Ready for review: {len(rows)} candidate(s), profile **{result.profile.value}**, "
        f"using {cache_text} and **{analysis_method} analysis**. "
        "Adjust timestamps or acceptance below before generating."
    )
    _report(progress, 1.0, "Candidates ready for review")
    return session, rows, visible_exports, status


def save_reviewed_manifest(session: WebSession, reviews: tuple[CandidateReview, ...]) -> Path:
    destination = Path(session.project_dir) / "analysis" / "reviewed_candidates.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "source_path": session.source_path,
        "source_sha256": session.source_sha256,
        "candidate_count": len(reviews),
        "candidates": [
            {
                "start": review.start,
                "end": review.end,
                "duration": review.duration,
                "reason": review.reason,
                "quality_score": review.rank,
                "accepted": review.accepted,
            }
            for review in reviews
        ],
    }
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(destination)
    return destination


def generate_reviewed_clips(
    session_payload: dict[str, Any] | None,
    candidate_rows: Any,
    *,
    output_mode: str,
    quality: str,
    font_size: int,
    placement: str,
    outline: int,
    subtitle_background: bool,
    margin_vertical: int,
    candidate_index: int | None,
    settings: Settings,
    word_highlight: bool = False,
    highlight_color: str = "#FFD400",
    words_per_caption: int = 4,
    progress: ProgressCallback | None = None,
) -> tuple[list[tuple[str, str]], list[str], str]:
    session = WebSession.from_dict(session_payload)
    reviews = normalize_candidate_rows(candidate_rows, session.source_duration)
    if output_mode not in OUTPUT_MODES:
        raise InputValidationError("Choose a valid output format.")
    if candidate_index is None:
        selected = tuple(review.index for review in reviews if review.accepted)
        if not selected:
            raise InputValidationError("Accept at least one candidate before generating clips.")
    else:
        selected_index = int(candidate_index)
        if selected_index < 1 or selected_index > len(reviews):
            raise InputValidationError("Choose a valid candidate to regenerate.")
        selected = (selected_index,)

    reviewed_manifest = save_reviewed_manifest(session, reviews)
    clip_dir = Path(session.project_dir) / "clips"
    formatted_dir = clip_dir / "formatted"
    style = SubtitleStyle(
        font_size=int(font_size),
        placement=str(placement),
        outline=int(outline),
        background=bool(subtitle_background),
        margin_vertical=int(margin_vertical),
        word_highlight=bool(word_highlight),
        highlight_color=str(highlight_color),
        words_per_caption=int(words_per_caption),
    )
    vertical_mode = OUTPUT_MODES[output_mode]
    gallery: list[tuple[str, str]] = []
    downloads: list[str] = []
    total_steps = len(selected) * 2
    completed = 0
    for index in selected:
        _report(progress, completed / total_steps, f"Generating candidate {index}")
        generation, generation_manifest = generate_clips(
            reviewed_manifest,
            clip_dir,
            quality=quality,
            candidate_index=index,
            overwrite=True,
            ffmpeg_binary=settings.ffmpeg_binary,
            ffprobe_binary=settings.ffprobe_binary,
        )
        completed += 1
        generated = next(clip for clip in generation.clips if clip.candidate_index == index)
        _report(progress, completed / total_steps, f"Formatting candidate {index}")
        formatting, _formatting_manifest = format_clips(
            generation_manifest,
            session.transcript_path,
            formatted_dir,
            vertical_mode=vertical_mode,
            subtitle_style=style,
            quality=quality,
            candidate_index=index,
            overwrite=True,
            ffmpeg_binary=settings.ffmpeg_binary,
            ffprobe_binary=settings.ffprobe_binary,
        )
        completed += 1
        formatted = next(clip for clip in formatting.clips if clip.candidate_index == index)
        original = formatted.original_subtitled_path
        gallery.append((original, f"Candidate {index} · original subtitled"))
        downloads.extend((original, formatted.srt_path))
        labels = (
            ("center crop", "blurred background")
            if vertical_mode == "both"
            else (() if vertical_mode == "none" else (vertical_mode.replace("-", " "),))
        )
        for path, label in zip(formatted.vertical_paths, labels, strict=True):
            gallery.append((path, f"Candidate {index} · {label}"))
            downloads.append(path)
        # Include the clean generated source clip as a useful editable master.
        downloads.append(generated.output_path)
        _report(progress, completed / total_steps, f"Candidate {index} complete")
    _report(progress, 1.0, "Exports ready")
    noun = "candidate" if len(selected) == 1 else "candidates"
    return gallery, list(dict.fromkeys(downloads)), f"Exported {len(selected)} {noun}."
