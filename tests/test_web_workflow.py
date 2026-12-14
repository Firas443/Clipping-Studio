from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_video_clipper.errors import InputValidationError, VideoClipperError
from ai_video_clipper.web_workflow import (
    WebSession,
    candidate_editor_values,
    normalize_candidate_rows,
    save_reviewed_manifest,
    set_candidate_decision,
    update_candidate_timing,
)


@pytest.fixture()
def candidate_rows() -> list[list[object]]:
    return [
        [True, 1, 10.0, 30.0, 20.0, 5, "Strong opening."],
        [False, 2, 40.0, 62.5, 22.5, 4, "Clear payoff."],
    ]


def test_candidate_review_actions(candidate_rows: list[list[object]]) -> None:
    rejected = set_candidate_decision(candidate_rows, 1, False)
    assert rejected[0][0] is False
    assert candidate_editor_values(rejected, 2) == (40.0, 62.5)

    adjusted = update_candidate_timing(rejected, 2, 41.25, 65.0, 90.0)
    assert adjusted[1][2:5] == [41.25, 65.0, 23.75]
    normalized = normalize_candidate_rows(adjusted, 90.0)
    assert normalized[1].duration == 23.75
    assert normalized[1].accepted is False


def test_candidate_validation_rejects_out_of_bounds(candidate_rows: list[list[object]]) -> None:
    candidate_rows[0][3] = 100.0
    with pytest.raises(InputValidationError, match="between 0 and 90"):
        normalize_candidate_rows(candidate_rows, 90.0)


def test_save_reviewed_manifest(tmp_path: Path, candidate_rows: list[list[object]]) -> None:
    session = WebSession(
        source_path=str(tmp_path / "source.mp4"),
        source_sha256="a" * 64,
        source_duration=90.0,
        transcript_path=str(tmp_path / "transcript.json"),
        analysis_path=str(tmp_path / "analysis.json"),
        project_dir=str(tmp_path / "project"),
    )
    reviews = normalize_candidate_rows(candidate_rows, 90.0)
    path = save_reviewed_manifest(session, reviews)
    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["candidate_count"] == 2
    assert payload["candidates"][0]["accepted"] is True
    assert payload["candidates"][1]["duration"] == 22.5


def test_create_gradio_app() -> None:
    from ai_video_clipper.web_app import create_app

    app = create_app()
    assert app.title == "AI Video Clipper"
    assert len(app.blocks) >= 40


def test_weekly_schedule_editor_adds_deduplicates_and_removes_slots() -> None:
    from ai_video_clipper.web_app import WEEKDAYS, edit_weekly_slot_rows

    rows = [[day, ""] for day in WEEKDAYS]
    rows = edit_weekly_slot_rows(rows, "Monday", "8:05")
    rows = edit_weekly_slot_rows(rows, "Monday", "08:05")
    assert rows[0] == ["Monday", "08:05"]

    rows = edit_weekly_slot_rows(rows, "Monday", "08:05", remove=True)
    assert rows[0] == ["Monday", ""]

    with pytest.raises(VideoClipperError, match="24-hour"):
        edit_weekly_slot_rows(rows, "Monday", "29:00")


def test_channel_report_is_bounded_and_keeps_newest_links() -> None:
    from ai_video_clipper.web_app import build_channel_report

    entries = [
        {
            "campaign": "Campaign A",
            "channel": "Youtube · Account",
            "url": f"https://youtu.be/clip-{index}",
            "published_at": index,
            "date": f"2026-10-{index + 1:02d} 18:00",
        }
        for index in range(20)
    ]
    rendered = build_channel_report(entries, limit=12)

    assert rendered.count("<a ") == 12
    assert "8 older links are available in Publishing" in rendered
    assert "https://youtu.be/clip-19" in rendered
    assert "https://youtu.be/clip-0" not in rendered


def test_dashboard_headers_match_each_workspace() -> None:
    from ai_video_clipper.web_app import dashboard_header

    assert "Your publishing dashboard" in dashboard_header("overview")
    assert "Clip Studio" in dashboard_header("studio")
    assert "Content calendar" in dashboard_header("calendar")
    assert "OPUS command center" in dashboard_header("opus")
    assert "Local workspace ready" in dashboard_header("unknown")
