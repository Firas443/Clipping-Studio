from __future__ import annotations

import shutil
import subprocess
import wave
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_video_clipper.processing import extract_audio, extract_clip
from ai_video_clipper.clip_generation import generate_clips
from ai_video_clipper.formatting import format_clips
from ai_video_clipper.formatting_models import SubtitleStyle
from ai_video_clipper.config import Settings
from ai_video_clipper.errors import InputValidationError
from ai_video_clipper.transcript_cache import sha256_file
from ai_video_clipper.transcription import TranscriptionOptions, transcribe_video
from ai_video_clipper.video import inspect_video
from ai_video_clipper.web_workflow import WebSession, generate_reviewed_clips
from ai_video_clipper.multimodal import analyze_multimodal, save_multimodal_analysis
from ai_video_clipper.profiles import ContentProfile

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(
    not FFMPEG or not FFPROBE, reason="FFmpeg and FFprobe are required for integration tests"
)


@pytest.fixture()
def sample_video(tmp_path: Path) -> Path:
    output = tmp_path / "sample.mp4"
    subprocess.run(
        [
            FFMPEG,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x240:rate=25:duration=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:sample_rate=44100:duration=3",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(output),
        ],
        check=True,
        capture_output=True,
    )
    return output


def test_inspect_extract_audio_and_clip(sample_video: Path, tmp_path: Path) -> None:
    metadata = inspect_video(sample_video, FFPROBE)
    assert metadata.width == 320
    assert metadata.height == 240
    assert metadata.duration_seconds == pytest.approx(3.0, abs=0.1)
    assert metadata.has_audio is True

    audio_path = extract_audio(
        sample_video, tmp_path / "audio.wav", ffmpeg_binary=FFMPEG, ffprobe_binary=FFPROBE
    )
    with wave.open(str(audio_path), "rb") as audio:
        assert audio.getnchannels() == 1
        assert audio.getframerate() == 16000
        assert audio.getsampwidth() == 2

    clip_path = extract_clip(
        sample_video,
        0.5,
        2.0,
        tmp_path / "clip.mp4",
        quality="medium",
        ffmpeg_binary=FFMPEG,
        ffprobe_binary=FFPROBE,
    )
    clip_metadata = inspect_video(clip_path, FFPROBE)
    assert clip_metadata.duration_seconds == pytest.approx(1.5, abs=0.15)


def test_transcription_pipeline_and_cache(sample_video: Path, tmp_path: Path) -> None:
    factory_calls = 0

    def factory(_options: TranscriptionOptions, _model_dir: Path):
        nonlocal factory_calls
        factory_calls += 1
        word = SimpleNamespace(start=0.25, end=0.75, word=" Hello", probability=0.9)
        segment = SimpleNamespace(id=0, start=0.25, end=1.0, text=" Hello.", words=[word])
        info = SimpleNamespace(language="en", language_probability=0.99)
        return SimpleNamespace(transcribe=lambda *_args, **_kwargs: (iter([segment]), info))

    kwargs = {
        "options": TranscriptionOptions(model="tiny", language=None),
        "cache_dir": tmp_path / "cache",
        "model_dir": tmp_path / "models",
        "ffmpeg_binary": FFMPEG,
        "ffprobe_binary": FFPROBE,
        "model_factory": factory,
    }
    first = transcribe_video(sample_video, **kwargs)
    second = transcribe_video(sample_video, **kwargs)

    assert first.cache_hit is False
    assert second.cache_hit is True
    assert factory_calls == 1
    assert first.transcript.language == "en"
    assert first.transcript.segments[0].words[0].text == " Hello"


def test_generate_and_regenerate_candidate_clip(sample_video: Path, tmp_path: Path) -> None:
    analysis_path = tmp_path / "analysis.json"
    analysis_path.write_text(
        json.dumps(
            {
                "source_path": str(sample_video),
                "source_sha256": sha256_file(sample_video),
                "candidate_count": 1,
                "candidates": [{"start": 0.5, "end": 2.0, "duration": 1.5}],
            }
        ),
        encoding="utf-8",
    )
    output_dir = tmp_path / "generated"
    result, manifest_path = generate_clips(
        analysis_path,
        output_dir,
        output_resolution=(160, 120),
        ffmpeg_binary=FFMPEG,
        ffprobe_binary=FFPROBE,
    )
    assert manifest_path.is_file()
    assert len(result.clips) == 1
    generated = Path(result.clips[0].output_path)
    metadata = inspect_video(generated, FFPROBE)
    assert metadata.duration_seconds == pytest.approx(1.5, abs=0.15)
    assert (metadata.width, metadata.height) == (160, 120)
    assert metadata.has_audio

    with pytest.raises(InputValidationError, match="already exists"):
        generate_clips(
            analysis_path,
            output_dir,
            ffmpeg_binary=FFMPEG,
            ffprobe_binary=FFPROBE,
        )

    regenerated, _ = generate_clips(
        analysis_path,
        output_dir,
        quality="high",
        candidate_index=1,
        overwrite=True,
        ffmpeg_binary=FFMPEG,
        ffprobe_binary=FFPROBE,
    )
    assert len(regenerated.clips) == 1
    assert regenerated.clips[0].quality == "high"


def test_format_generated_clip_with_subtitles_and_vertical_modes(
    sample_video: Path, tmp_path: Path
) -> None:
    source_hash = sha256_file(sample_video)
    analysis_path = tmp_path / "analysis.json"
    analysis_path.write_text(
        json.dumps(
            {
                "source_path": str(sample_video),
                "source_sha256": source_hash,
                "candidate_count": 1,
                "candidates": [{"start": 0.5, "end": 2.0, "duration": 1.5}],
            }
        ),
        encoding="utf-8",
    )
    _generation, generation_manifest = generate_clips(
        analysis_path,
        tmp_path / "generated",
        output_resolution=(160, 120),
        ffmpeg_binary=FFMPEG,
        ffprobe_binary=FFPROBE,
    )
    transcript_path = tmp_path / "transcript.json"
    transcript_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source_path": str(sample_video),
                "source_sha256": source_hash,
                "source_duration_seconds": 3.0,
                "model": "test",
                "language": "en",
                "language_probability": 1.0,
                "word_timestamps": False,
                "segments": [
                    {"id": 0, "start": 0.25, "end": 1.0, "text": "First line."},
                    {"id": 1, "start": 1.0, "end": 2.5, "text": "Second line."},
                ],
                "created_at": "2026-01-01T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )

    result, manifest = format_clips(
        generation_manifest,
        transcript_path,
        tmp_path / "formatted",
        vertical_resolution=(180, 320),
        subtitle_style=SubtitleStyle(font_size=20, margin_vertical=20),
        ffmpeg_binary=FFMPEG,
        ffprobe_binary=FFPROBE,
    )

    assert manifest.is_file()
    assert len(result.clips) == 1
    formatted = result.clips[0]
    assert "00:00:00,000 --> 00:00:00,500" in Path(formatted.srt_path).read_text(
        encoding="utf-8"
    )
    original = inspect_video(formatted.original_subtitled_path, FFPROBE)
    assert (original.width, original.height) == (160, 120)
    assert original.duration_seconds == pytest.approx(1.5, abs=0.2)
    assert original.has_audio
    assert len(formatted.vertical_paths) == 2
    for vertical_path in formatted.vertical_paths:
        vertical = inspect_video(vertical_path, FFPROBE)
        assert (vertical.width, vertical.height) == (180, 320)
        assert vertical.duration_seconds == pytest.approx(1.5, abs=0.2)
        assert vertical.has_audio


def test_web_review_to_downloadable_export(sample_video: Path, tmp_path: Path) -> None:
    source_hash = sha256_file(sample_video)
    transcript_path = tmp_path / "web-transcript.json"
    transcript_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source_path": str(sample_video),
                "source_sha256": source_hash,
                "source_duration_seconds": 3.0,
                "model": "test",
                "language": "en",
                "language_probability": 1.0,
                "word_timestamps": False,
                "segments": [
                    {"id": 0, "start": 0.4, "end": 1.2, "text": "Web review."},
                    {"id": 1, "start": 1.2, "end": 2.1, "text": "Export ready."},
                ],
                "created_at": "2026-01-01T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    project_dir = tmp_path / "web-project"
    session = WebSession(
        source_path=str(sample_video),
        source_sha256=source_hash,
        source_duration=3.0,
        transcript_path=str(transcript_path),
        analysis_path=str(tmp_path / "unused-analysis.json"),
        project_dir=str(project_dir),
    )
    rows = [[True, 1, 0.5, 2.0, 1.5, 5, "Reviewed in the interface."]]

    gallery, downloads, status = generate_reviewed_clips(
        session.to_dict(),
        rows,
        output_mode="Original subtitled",
        quality="medium",
        font_size=20,
        placement="bottom",
        outline=2,
        subtitle_background=False,
        margin_vertical=20,
        candidate_index=None,
        settings=Settings(
            ffmpeg_binary=FFMPEG,
            ffprobe_binary=FFPROBE,
            output_dir=tmp_path / "output",
            cache_dir=tmp_path / "cache",
            model_dir=tmp_path / "models",
        ),
    )

    assert status == "Exported 1 candidate."
    assert len(gallery) == 1
    assert all(Path(path).is_file() for path in downloads)
    preview = inspect_video(gallery[0][0], FFPROBE)
    assert preview.duration_seconds == pytest.approx(1.5, abs=0.2)
    assert preview.has_audio


def test_multimodal_analysis_with_local_model_adapters(sample_video: Path, tmp_path: Path) -> None:
    class AudioAdapter:
        def classify(self, samples, sample_rate):
            return [{"label": "Laughter", "score": 0.40}]

    class VisualAdapter:
        def classify(self, image_path, labels):
            return [
                {"label": "people celebrating", "score": 0.50},
                {"label": "ordinary background footage", "score": 0.10},
            ]

    result = analyze_multimodal(
        sample_video,
        profile=ContentProfile.COMEDY,
        minimum_duration=1.0,
        maximum_duration=2.0,
        maximum_clips=2,
        frame_interval_seconds=1.0,
        audio_window_seconds=1.0,
        cache_dir=tmp_path / "multimodal-cache",
        model_dir=tmp_path / "models",
        ffmpeg_binary=FFMPEG,
        ffprobe_binary=FFPROBE,
        audio_classifier=AudioAdapter(),
        visual_classifier=VisualAdapter(),
    )
    manifest = save_multimodal_analysis(result, tmp_path / "multimodal.json")

    assert manifest.is_file()
    assert result.audio_events
    assert result.visual_observations
    assert result.candidates
    assert result.candidates[0].transcript_support is False
