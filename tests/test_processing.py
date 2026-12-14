from __future__ import annotations

import math

import pytest

from ai_video_clipper.errors import InputValidationError, ProcessingError
from ai_video_clipper.models import VideoMetadata
from ai_video_clipper.processing import extract_clip, validate_timestamps


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        (-1.0, 2.0, "zero or greater"),
        (2.0, 2.0, "greater than start"),
        (3.0, 2.0, "greater than start"),
        (0.0, 11.0, "exceeds video duration"),
        (math.nan, 2.0, "finite numbers"),
    ],
)
def test_invalid_timestamps(start: float, end: float, message: str) -> None:
    with pytest.raises(InputValidationError, match=message):
        validate_timestamps(start, end, 10.0)


def test_valid_timestamps() -> None:
    validate_timestamps(0.0, 10.0, 10.0)


def test_interrupted_clip_processing_removes_incomplete_output(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    output = tmp_path / "incomplete.mp4"
    metadata = VideoMetadata(source, 10, 1280, 720, 30, "h264", "aac", True, 6)
    monkeypatch.setattr("ai_video_clipper.processing.inspect_video", lambda *args: metadata)
    monkeypatch.setattr("ai_video_clipper.processing.require_executable", lambda *args: "ffmpeg")

    def interrupted(command, operation):
        output.write_bytes(b"partial")
        raise ProcessingError("process interrupted")

    monkeypatch.setattr("ai_video_clipper.processing.run_command", interrupted)

    with pytest.raises(ProcessingError, match="interrupted"):
        extract_clip(source, 1, 2, output)
    assert not output.exists()
