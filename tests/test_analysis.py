from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ai_video_clipper.analysis import (
    analyze_transcript,
    backfill_transcript_candidates,
    build_transcript_windows,
    load_transcript,
    save_analysis,
    validate_analysis_options,
)
from ai_video_clipper.analysis_models import ClipCandidate
from ai_video_clipper.errors import InputValidationError
from ai_video_clipper.profiles import ContentProfile
from ai_video_clipper.transcript_models import Transcript, TranscriptSegment, TranscriptWord


class FakeClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = iter(responses)
        self.prompts: list[str] = []

    def generate(self, prompt: str, schema: dict[str, Any], system: str) -> dict[str, Any]:
        self.prompts.append(prompt)
        assert schema["type"] == "object"
        assert "transcript" in system.lower()
        return next(self.responses)


@pytest.fixture()
def long_transcript() -> Transcript:
    segments = []
    for index in range(24):
        start = float(index * 5)
        end = start + 5.0
        segments.append(
            TranscriptSegment(
                id=index,
                start=start,
                end=end,
                text=f"Educational explanation part {index} with useful context.",
                words=(
                    TranscriptWord(start, start + 2.5, " Educational", 0.9),
                    TranscriptWord(start + 2.5, end, f" part {index}.", 0.9),
                ),
            )
        )
    return Transcript(
        source_path="lesson.mp4",
        source_sha256="b" * 64,
        source_duration_seconds=120.0,
        model="small",
        language="en",
        language_probability=0.99,
        word_timestamps=True,
        segments=tuple(segments),
        created_at="2026-09-24T00:00:00+00:00",
    )


def test_build_overlapping_windows(long_transcript: Transcript) -> None:
    windows = build_transcript_windows(long_transcript, window_seconds=60, overlap_seconds=15)
    assert [(window.start, window.end) for window in windows] == [
        (0.0, 60.0),
        (45.0, 105.0),
        (90.0, 120.0),
    ]
    assert "Educational explanation" in windows[0].text


def test_auto_profile_candidate_validation_and_deduplication(long_transcript: Transcript) -> None:
    client = FakeClient(
        [
            {"profile": "educational", "reason": "It teaches a structured lesson."},
            {
                "candidates": [
                    {"span_id": 1, "reason": "Complete educational explanation", "quality_score": 4},
                    {"span_id": 5, "reason": "Stronger educational explanation", "quality_score": 5},
                    {"span_id": -1, "reason": "Invalid identifier", "quality_score": 5},
                    {"span_id": 50, "reason": "Separate educational explanation", "quality_score": 3},
                    {"span_id": 73, "reason": "Educational explanation but weak", "quality_score": 1},
                ]
            },
        ]
    )

    result = analyze_transcript(long_transcript, client, model="qwen3:4b", maximum_clips=2)

    assert result.profile is ContentProfile.EDUCATIONAL
    assert result.profile_selection == "automatic"
    assert result.classification_reason
    assert [(candidate.start, candidate.end) for candidate in result.candidates] == [
        (5.0, 30.0),
        (60.0, 90.0),
    ]
    assert result.candidates[0].score_interpretation.startswith("uncalibrated")
    assert len(client.prompts) == 2


def test_manual_profile_skips_classification(long_transcript: Transcript) -> None:
    client = FakeClient([{"candidates": []}])
    result = analyze_transcript(
        long_transcript,
        client,
        model="qwen3:4b",
        profile=ContentProfile.PODCAST,
    )
    assert result.profile is ContentProfile.PODCAST
    assert result.profile_selection == "manual"
    assert result.classification_reason is None
    assert len(client.prompts) == 1


def test_sparse_model_result_can_be_backfilled_from_grounded_spans(long_transcript: Transcript) -> None:
    original = ClipCandidate(
        5.0, 30.0, 25.0, "Educational explanation", "Educational explanation part 1.",
        ContentProfile.EDUCATIONAL, 4,
    )
    candidates = backfill_transcript_candidates(
        long_transcript,
        [original],
        profile=ContentProfile.EDUCATIONAL,
        minimum_duration=20,
        maximum_duration=36,
        target_count=4,
    )

    assert len(candidates) >= 3
    assert original in candidates
    for first, second in zip(candidates, candidates[1:]):
        assert min(first.end, second.end) - max(first.start, second.start) <= 1.0


def test_uncertain_auto_classification_falls_back_to_general(long_transcript: Transcript) -> None:
    client = FakeClient(
        [
            {"profile": "motivational", "reason": "Two people discuss an unusual event."},
            {"candidates": []},
        ]
    )

    result = analyze_transcript(long_transcript, client, model="local")

    assert result.profile is ContentProfile.GENERAL
    assert "uncertain" in (result.classification_reason or "").lower()


def test_analysis_manifest_round_trip_file(tmp_path: Path, long_transcript: Transcript) -> None:
    transcript_path = tmp_path / "transcript.json"
    transcript_path.write_text(json.dumps(long_transcript.to_dict()), encoding="utf-8")
    loaded = load_transcript(transcript_path)
    result = analyze_transcript(
        loaded,
        FakeClient([{"candidates": []}]),
        model="local",
        profile=ContentProfile.GENERAL,
    )
    output = save_analysis(result, tmp_path / "analysis.json")
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["candidate_count"] == 0
    assert "silent visual highlights" in payload["limitations"][0]
    with pytest.raises(InputValidationError, match="already exists"):
        save_analysis(result, output)


def test_load_transcript_rejects_changed_source(tmp_path: Path, long_transcript: Transcript) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"current source")
    payload = long_transcript.to_dict()
    payload["source_path"] = str(source)
    payload["source_sha256"] = "0" * 64
    transcript_path = tmp_path / "stale.json"
    transcript_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(InputValidationError, match="older or different"):
        load_transcript(transcript_path)


@pytest.mark.parametrize(
    ("minimum", "maximum", "maximum_clips", "window", "overlap"),
    [
        (0, 36, 10, 180, 30),
        (40, 36, 10, 180, 30),
        (20, 36, 0, 180, 30),
        (20, 36, 10, 30, 5),
        (20, 36, 10, 180, 180),
    ],
)
def test_invalid_analysis_options(
    minimum: float, maximum: float, maximum_clips: int, window: float, overlap: float
) -> None:
    with pytest.raises(InputValidationError):
        validate_analysis_options(minimum, maximum, maximum_clips, window, overlap)


def test_short_transcript_is_rejected(long_transcript: Transcript) -> None:
    short = Transcript(
        source_path=long_transcript.source_path,
        source_sha256=long_transcript.source_sha256,
        source_duration_seconds=10.0,
        model=long_transcript.model,
        language=long_transcript.language,
        language_probability=None,
        word_timestamps=False,
        segments=(TranscriptSegment(0, 0, 10, "Short speech."),),
        created_at=long_transcript.created_at,
    )
    with pytest.raises(InputValidationError, match="shorter than"):
        analyze_transcript(short, FakeClient([]), model="local")
