from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
from PIL import Image

from ai_video_clipper.multimodal import (
    analyze_visual_frames,
    detect_audio_events,
    fuse_multimodal_candidates,
)
from ai_video_clipper.multimodal_models import VisualLabel, VisualObservation
from ai_video_clipper.profiles import ContentProfile


class FakeAudioClassifier:
    def classify(self, samples: np.ndarray, sample_rate: int):
        assert sample_rate == 16000
        return [
            {"label": "Laughter", "score": 0.45},
            {"label": "Speech", "score": 0.40},
            {"label": "Applause", "score": 0.10},
        ]


class FakeVisualClassifier:
    def classify(self, image_path: Path, labels):
        assert image_path.is_file()
        return [
            {"label": "people celebrating", "score": 0.55},
            {"label": "a quiet static scene", "score": 0.20},
        ]


def test_detect_audio_events_groups_model_labels(tmp_path: Path) -> None:
    wav_path = tmp_path / "audio.wav"
    with wave.open(str(wav_path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(np.zeros(32000, dtype="<i2").tobytes())

    events = detect_audio_events(
        wav_path,
        FakeAudioClassifier(),
        window_seconds=1.0,
        hop_seconds=1.0,
    )

    assert len(events) == 4
    assert {event.label for event in events} == {"laughter", "applause"}
    assert events[0].start == 0.0


def test_visual_analysis_records_semantics_and_scene_change(tmp_path: Path) -> None:
    frames = []
    for index, color in enumerate((0, 255), start=1):
        path = tmp_path / f"frame_{index:06d}.jpg"
        Image.new("RGB", (64, 64), color=(color, color, color)).save(path)
        frames.append(path)

    observations = analyze_visual_frames(
        frames, FakeVisualClassifier(), interval_seconds=5.0
    )

    assert observations[0].semantic_score == 0.55
    assert observations[1].timestamp == 5.0
    assert observations[1].scene_change_score > 0.9


def test_scene_change_alone_does_not_create_highlight() -> None:
    observations = (
        VisualObservation(
            timestamp=15.0,
            labels=(VisualLabel("quiet scene", 0.9),),
            semantic_score=0.0,
            scene_change_score=1.0,
        ),
    )

    candidates = fuse_multimodal_candidates(
        source_duration=60.0,
        profile=ContentProfile.GENERAL,
        transcript=None,
        transcript_candidates=(),
        audio_events=(),
        visual_observations=observations,
        minimum_duration=20.0,
        maximum_duration=30.0,
        maximum_clips=5,
    )

    assert candidates == ()


def test_visual_semantics_can_support_limited_dialogue_video() -> None:
    observations = (
        VisualObservation(
            timestamp=30.0,
            labels=(VisualLabel("sports action", 0.62),),
            semantic_score=0.62,
            scene_change_score=0.4,
        ),
    )

    candidates = fuse_multimodal_candidates(
        source_duration=90.0,
        profile=ContentProfile.SPORTS,
        transcript=None,
        transcript_candidates=(),
        audio_events=(),
        visual_observations=observations,
        minimum_duration=20.0,
        maximum_duration=30.0,
        maximum_clips=5,
    )

    assert len(candidates) == 1
    assert candidates[0].transcript_support is False
    assert candidates[0].visual_labels[0].label == "sports action"
    assert "representative frames suggest sports action" in candidates[0].reason.lower()
