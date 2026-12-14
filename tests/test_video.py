from __future__ import annotations

from pathlib import Path

import pytest

from ai_video_clipper.errors import InputValidationError, VideoInspectionError
from ai_video_clipper.video import metadata_from_probe, parse_frame_rate, validate_input_path


def test_parse_fractional_frame_rate() -> None:
    assert parse_frame_rate("30000/1001") == pytest.approx(29.97002997)
    assert parse_frame_rate("0/0") == 0.0


def test_parse_invalid_frame_rate() -> None:
    with pytest.raises(VideoInspectionError, match="invalid frame rate"):
        parse_frame_rate("not-a-rate")


def test_validate_missing_input() -> None:
    with pytest.raises(InputValidationError, match="does not exist"):
        validate_input_path("missing-video.mp4")


def test_metadata_parsing(tmp_path: Path) -> None:
    source = tmp_path / "sample.data"
    source.write_bytes(b"not-empty")
    payload = {
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "h264",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "25/1",
            },
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "12.5"},
    }

    metadata = metadata_from_probe(source.resolve(), payload)

    assert metadata.duration_seconds == 12.5
    assert metadata.width == 1920
    assert metadata.height == 1080
    assert metadata.frame_rate == 25.0
    assert metadata.video_codec == "h264"
    assert metadata.audio_codec == "aac"
    assert metadata.has_audio is True
    assert metadata.file_size_bytes == 9


def test_metadata_rejects_non_video(tmp_path: Path) -> None:
    source = tmp_path / "audio.bin"
    source.write_bytes(b"content")
    with pytest.raises(VideoInspectionError, match="no video stream"):
        metadata_from_probe(
            source.resolve(),
            {"streams": [{"codec_type": "audio", "codec_name": "aac"}], "format": {}},
        )

