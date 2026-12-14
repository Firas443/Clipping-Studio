from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_video_clipper.clip_generation import load_analysis_manifest, parse_resolution
from ai_video_clipper.errors import InputValidationError


@pytest.mark.parametrize(
    ("value", "expected"),
    [("source", None), ("1280x720", (1280, 720)), (" 640X360 ", (640, 360))],
)
def test_parse_resolution(value: str, expected: tuple[int, int] | None) -> None:
    assert parse_resolution(value) == expected


@pytest.mark.parametrize("value", ["720p", "1280*720", "1279x720", "0x720"])
def test_invalid_resolution(value: str) -> None:
    with pytest.raises(InputValidationError):
        parse_resolution(value)


def test_load_analysis_manifest(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    manifest = tmp_path / "analysis.json"
    manifest.write_text(
        json.dumps(
            {
                "source_path": str(source),
                "source_sha256": "a" * 64,
                "candidate_count": 1,
                "candidates": [{"start": 10, "end": 35, "duration": 25}],
            }
        ),
        encoding="utf-8",
    )
    loaded = load_analysis_manifest(manifest)
    assert loaded.source_path == source.resolve()
    assert loaded.candidates[0].index == 1
    assert loaded.candidates[0].duration == 25


def test_manifest_rejects_inconsistent_duration(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    manifest = tmp_path / "analysis.json"
    manifest.write_text(
        json.dumps(
            {
                "source_path": str(source),
                "source_sha256": "a" * 64,
                "candidate_count": 1,
                "candidates": [{"start": 10, "end": 35, "duration": 20}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(InputValidationError, match="invalid timestamps or duration"):
        load_analysis_manifest(manifest)

