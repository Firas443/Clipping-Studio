from __future__ import annotations

from types import SimpleNamespace

import pytest

from ai_video_clipper.formatting import (
    build_clip_cues,
    render_clip_highlight_ass,
    render_clip_srt,
)
from ai_video_clipper.formatting_models import SubtitleStyle


def test_build_clip_cues_clips_and_rebases_timestamps() -> None:
    transcript = SimpleNamespace(
        segments=(
            SimpleNamespace(start=8.0, end=11.0, text=" begins before "),
            SimpleNamespace(start=12.0, end=14.0, text="middle"),
            SimpleNamespace(start=15.0, end=18.0, text="ends after"),
            SimpleNamespace(start=20.0, end=21.0, text="outside"),
        )
    )

    cues = build_clip_cues(transcript, 10.0, 16.0)

    assert [(cue.start, cue.end, cue.text) for cue in cues] == [
        (0.0, 1.0, "begins before"),
        (2.0, 4.0, "middle"),
        (5.0, 6.0, "ends after"),
    ]


def test_render_clip_srt() -> None:
    transcript = SimpleNamespace(
        segments=(SimpleNamespace(start=10.25, end=11.75, text="Hello world."),)
    )
    cues = build_clip_cues(transcript, 10.0, 12.0)

    assert render_clip_srt(cues) == (
        "1\n00:00:00,250 --> 00:00:01,750\nHello world.\n"
    )


def test_render_word_highlight_ass_estimates_missing_word_timestamps() -> None:
    transcript = SimpleNamespace(
        segments=(
            SimpleNamespace(start=10.0, end=12.0, text="Hello bright world!", words=()),
        )
    )
    style = SubtitleStyle(
        font_size=76,
        placement="center",
        word_highlight=True,
        highlight_color="#FFD400",
        words_per_caption=3,
    )

    rendered = render_clip_highlight_ass(transcript, 10.0, 12.0, style, (1080, 1920))

    assert "PlayResX: 1080" in rendered
    assert "Style: Default,Arial,76" in rendered
    assert rendered.count("Dialogue: 0,") == 3
    assert r"{\c&H0000D4FF&}HELLO" in rendered
    assert r"{\c&H0000D4FF&}BRIGHT" in rendered
    assert r"{\c&H0000D4FF&}WORLD!" in rendered


@pytest.mark.parametrize(
    ("style", "message"),
    [
        (SubtitleStyle(font_size=7), "font size"),
        (SubtitleStyle(outline=21), "outline"),
        (SubtitleStyle(margin_vertical=-1), "margin"),
        (SubtitleStyle(highlight_color="yellow"), "highlight color"),
        (SubtitleStyle(words_per_caption=9), "Words per caption"),
    ],
)
def test_subtitle_style_validation(style: SubtitleStyle, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        style.validate()
