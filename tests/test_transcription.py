from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from ai_video_clipper.errors import InputValidationError, TranscriptionError
from ai_video_clipper.exporters import export_transcript, format_srt_timestamp, render_srt
from ai_video_clipper.transcript_cache import CacheKey, TranscriptCache, sha256_file
from ai_video_clipper.transcript_models import Transcript, TranscriptSegment, TranscriptWord
from ai_video_clipper.transcription import (
    TranscriptionOptions,
    _convert_words_with_repair,
    _load_whisper_model,
    validate_transcript_timestamps,
)


@pytest.fixture()
def transcript() -> Transcript:
    return Transcript(
        source_path="video.mp4",
        source_sha256="a" * 64,
        source_duration_seconds=10.0,
        model="small",
        language="en",
        language_probability=0.95,
        word_timestamps=True,
        segments=(
            TranscriptSegment(
                id=0,
                start=0.5,
                end=2.25,
                text="Hello world.",
                words=(
                    TranscriptWord(0.5, 1.0, " Hello", 0.9),
                    TranscriptWord(1.0, 2.25, " world.", 0.8),
                ),
            ),
        ),
        created_at="2026-09-24T00:00:00+00:00",
    )


def test_transcript_round_trip(transcript: Transcript) -> None:
    restored = Transcript.from_dict(transcript.to_dict())
    assert restored == transcript
    assert restored.text == "Hello world."


def test_export_all_formats(tmp_path: Path, transcript: Transcript) -> None:
    paths = export_transcript(transcript, tmp_path, "sample", ["json", "txt", "srt"])
    assert {path.suffix for path in paths} == {".json", ".txt", ".srt"}
    payload = json.loads((tmp_path / "sample.json").read_text(encoding="utf-8"))
    assert payload["segments"][0]["words"][0]["start"] == 0.5
    assert "[0.500 --> 2.250] Hello world." in (tmp_path / "sample.txt").read_text(encoding="utf-8")
    assert "00:00:00,500 --> 00:00:02,250" in (tmp_path / "sample.srt").read_text(encoding="utf-8")


def test_export_protects_existing_file(tmp_path: Path, transcript: Transcript) -> None:
    export_transcript(transcript, tmp_path, "sample", ["srt"])
    with pytest.raises(InputValidationError, match="already exists"):
        export_transcript(transcript, tmp_path, "sample", ["srt"])


def test_srt_timestamp_rollover(transcript: Transcript) -> None:
    assert format_srt_timestamp(3661.005) == "01:01:01,005"
    assert render_srt(transcript).startswith("1\n00:00:00,500")


def test_cache_round_trip(tmp_path: Path, transcript: Transcript) -> None:
    key = CacheKey("a" * 64, "small", None, True, "cpu", "int8")
    cache = TranscriptCache(tmp_path)
    assert cache.load(key) is None
    cache.save(key, transcript)
    assert cache.load(key) == transcript


def test_file_hash_uses_content(tmp_path: Path) -> None:
    first = tmp_path / "first.bin"
    second = tmp_path / "second.bin"
    first.write_bytes(b"same content")
    second.write_bytes(b"same content")
    assert sha256_file(first) == sha256_file(second)


def test_invalid_transcript_timestamp_rejected(transcript: Transcript) -> None:
    invalid = Transcript(
        source_path=transcript.source_path,
        source_sha256=transcript.source_sha256,
        source_duration_seconds=1.0,
        model=transcript.model,
        language=transcript.language,
        language_probability=None,
        word_timestamps=False,
        segments=(TranscriptSegment(0, 0.0, 2.0, "Too long"),),
        created_at=transcript.created_at,
    )
    with pytest.raises(TranscriptionError, match="invalid timestamps"):
        validate_transcript_timestamps(invalid)


def test_word_may_cross_segment_boundary(transcript: Transcript) -> None:
    crossing = Transcript(
        source_path=transcript.source_path,
        source_sha256=transcript.source_sha256,
        source_duration_seconds=10.0,
        model=transcript.model,
        language=transcript.language,
        language_probability=None,
        word_timestamps=True,
        segments=(
            TranscriptSegment(
                0,
                1.0,
                2.0,
                "Crossing alignment",
                (TranscriptWord(0.95, 2.05, " Crossing", 0.8),),
            ),
        ),
        created_at=transcript.created_at,
    )
    validate_transcript_timestamps(crossing)


def test_invalid_model_word_timing_is_rebuilt_inside_segment() -> None:
    words = [
        SimpleNamespace(start=10.0, end=9.0, word=" Broken", probability=0.7),
        SimpleNamespace(start=float("nan"), end=12.0, word=" timing", probability=0.8),
    ]

    repaired = _convert_words_with_repair(
        words,
        segment_id=22,
        segment_start=8.0,
        segment_end=12.0,
        source_duration=20.0,
    )

    assert [word.text for word in repaired] == [" Broken", " timing"]
    assert repaired[0].start == 8.0
    assert repaired[-1].end == 12.0
    assert all(word.end > word.start for word in repaired)


def test_default_whisper_loader_returns_constructed_model(tmp_path, monkeypatch) -> None:
    sentinel = object()

    def fake_model(*_args, **_kwargs):
        return sentinel

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=fake_model))

    assert _load_whisper_model(TranscriptionOptions(model="tiny"), tmp_path) is sentinel


@pytest.mark.parametrize("device", ["invalid", "gpu"])
def test_options_reject_invalid_device(device: str) -> None:
    with pytest.raises(InputValidationError, match="Device"):
        TranscriptionOptions(device=device).validate()


def make_fake_model() -> SimpleNamespace:
    word = SimpleNamespace(start=0.25, end=0.75, word=" Hello", probability=0.9)
    segment = SimpleNamespace(id=0, start=0.25, end=1.0, text=" Hello.", words=[word])
    info = SimpleNamespace(language="en", language_probability=0.99)
    return SimpleNamespace(transcribe=lambda *_args, **_kwargs: (iter([segment]), info))
