from __future__ import annotations

import json
import time
from pathlib import Path

import ai_video_clipper.automation as automation
from ai_video_clipper.account_store import AccountStore
from ai_video_clipper.automation import Campaign, CampaignStore, process_campaign, update_campaign_results
from ai_video_clipper.config import Settings
from ai_video_clipper.publishing_models import PublicationMetadata
from ai_video_clipper.scheduling_models import ScheduledPublication
from ai_video_clipper.transcript_models import Transcript, TranscriptSegment
from ai_video_clipper.web_workflow import WebSession

from test_automation import MemorySecrets, youtube_account


class FakeScheduleStore:
    def __init__(self) -> None:
        self.jobs: list[ScheduledPublication] = []

    def list_jobs(self) -> list[ScheduledPublication]:
        return list(self.jobs)


class FakeOllama:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def ensure_ready(self) -> None:
        pass


def test_opus_full_simulation_checkpoints_and_resumes_without_reanalysis(tmp_path, monkeypatch) -> None:
    source = tmp_path / "2099-12-31.mp4"
    source.write_bytes(b"simulated source")
    transcript_path = tmp_path / "transcript.json"
    transcript = Transcript(
        source_path=str(tmp_path / "nonexistent-original.mp4"),
        source_sha256="a" * 64,
        source_duration_seconds=60.0,
        model="tiny",
        language="en",
        language_probability=1.0,
        word_timestamps=True,
        segments=(TranscriptSegment(0, 0.0, 25.0, "A complete useful campaign moment."),),
        created_at="2026-10-02T00:00:00+00:00",
    )
    transcript_path.write_text(json.dumps(transcript.to_dict()), encoding="utf-8")
    session = WebSession(
        source_path=str(source), source_sha256="a" * 64, source_duration=60.0,
        transcript_path=str(transcript_path), analysis_path=str(tmp_path / "analysis.json"),
        project_dir=str(tmp_path / "project"),
    )
    analysis_calls = {"count": 0}

    def fake_analyze(*args, **kwargs):
        analysis_calls["count"] += 1
        return session, [[True, 1, 0.0, 25.0, 25.0, 5, "Strong moment"]], [], "ready"

    monkeypatch.setattr(automation, "analyze_video_for_web", fake_analyze)
    monkeypatch.setattr(automation, "OllamaClient", FakeOllama)
    monkeypatch.setattr(
        automation,
        "_metadata_for_platform",
        lambda *args, **kwargs: PublicationMetadata(title="Title", privacy="private"),
    )
    monkeypatch.setattr(
        automation,
        "generate_reviewed_clips",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("simulated render interruption")),
    )

    campaign_store = CampaignStore(tmp_path / "automation.json")
    account_store = AccountStore(tmp_path / "accounts", MemorySecrets())
    account_store.save(youtube_account(), {"access_token": "token"})
    schedule_store = FakeScheduleStore()
    campaign = Campaign(
        campaign_id="campaign-1", name="simulation", directory=str(tmp_path),
        source_path=str(source), status="armed", rights_confirmed=True,
        account_ids=["youtube-1"], ends_at=time.time() + 3 * 86400,
        opus_managed=True, created_at=time.time(), updated_at=time.time(),
    )
    campaign_store.save(campaign)
    settings = Settings(output_dir=tmp_path / "output", cache_dir=tmp_path / "cache")

    failed = process_campaign(
        campaign, store=campaign_store, account_store=account_store,
        schedule_store=schedule_store, settings=settings,
    )
    assert failed.status == "failed"
    assert failed.analysis_session is not None
    assert failed.candidate_rows
    assert analysis_calls["count"] == 1

    clip = tmp_path / "clip_blurred.mp4"
    clip.write_bytes(b"rendered clip")
    monkeypatch.setattr(
        automation,
        "generate_reviewed_clips",
        lambda *args, **kwargs: ([(str(clip), "Original + blurred background")], [], "done"),
    )

    def fake_schedule(video_path, account, metadata, **kwargs):
        job = ScheduledPublication(
            job_id="job-1", video_path=str(Path(video_path).resolve()), source_sha256="b" * 64,
            connection_id=account.connection_id, platform=account.platform,
            queue_name="autonomous", scheduled_for=kwargs["scheduled_for"],
            timezone_name=kwargs["timezone_name"], metadata={"title": metadata.title},
            created_at=time.time(), updated_at=time.time(),
        )
        schedule_store.jobs.append(job)
        return job

    monkeypatch.setattr(automation, "schedule_publication", fake_schedule)
    failed.status = "armed"
    campaign_store.save(failed)
    resumed = process_campaign(
        failed, store=campaign_store, account_store=account_store,
        schedule_store=schedule_store, settings=settings,
    )

    assert analysis_calls["count"] == 1, "saved analysis must be reused after restart"
    assert resumed.status == "scheduled"
    assert resumed.clips == [str(clip)]
    assert resumed.schedule_job_ids == ["job-1"]
    assert resumed.progress_percent == 100

    schedule_store.jobs[0].state = "published"
    schedule_store.jobs[0].remote_url = "https://youtu.be/simulated"
    update_campaign_results(campaign_store, schedule_store)
    assert campaign_store.get("campaign-1").published_links == ["https://youtu.be/simulated"]


def test_opus_replenishes_exhausted_cached_campaign_and_schedules_next_reel(tmp_path, monkeypatch) -> None:
    source = tmp_path / "2099-12-31.mp4"
    source.write_bytes(b"source")
    segments = tuple(
        TranscriptSegment(
            index,
            float(index * 5),
            float(index * 5 + 5),
            f"This is complete comedy story section {index} with a setup, useful context, and a clear payoff.",
        )
        for index in range(36)
    )
    transcript = Transcript(
        source_path=str(tmp_path / "missing.mp4"), source_sha256="c" * 64,
        source_duration_seconds=180.0, model="tiny", language="en",
        language_probability=1.0, word_timestamps=True, segments=segments,
        created_at="2026-10-03T00:00:00+00:00",
    )
    transcript_path = tmp_path / "transcript.json"
    transcript_path.write_text(json.dumps(transcript.to_dict()), encoding="utf-8")
    session = WebSession(
        source_path=str(source), source_sha256="c" * 64, source_duration=180,
        transcript_path=str(transcript_path), analysis_path=str(tmp_path / "analysis.json"),
        project_dir=str(tmp_path / "project"),
    )
    old_clip = tmp_path / "old.mp4"
    old_clip.write_bytes(b"old")
    new_clip = tmp_path / "new_blurred.mp4"
    new_clip.write_bytes(b"new")
    schedule_store = FakeScheduleStore()
    schedule_store.jobs.append(ScheduledPublication(
        job_id="published-old", video_path=str(old_clip.resolve()), source_sha256="d" * 64,
        connection_id="youtube-1", platform="youtube", queue_name="autonomous",
        scheduled_for=time.time() - 100, timezone_name="Africa/Lagos", metadata={},
        state="published", created_at=time.time() - 200, updated_at=time.time() - 100,
    ))
    rendered_indexes: list[int] = []

    def fake_render(*args, **kwargs):
        rendered_indexes.append(kwargs["candidate_index"])
        return [(str(new_clip), "Candidate 2 · blurred background")], [], "done"

    def fake_schedule(video_path, account, metadata, **kwargs):
        job = ScheduledPublication(
            job_id="scheduled-new", video_path=str(Path(video_path).resolve()), source_sha256="e" * 64,
            connection_id=account.connection_id, platform=account.platform,
            queue_name="autonomous", scheduled_for=kwargs["scheduled_for"],
            timezone_name=kwargs["timezone_name"], metadata={"title": metadata.title},
            created_at=time.time(), updated_at=time.time(),
        )
        schedule_store.jobs.append(job)
        return job

    monkeypatch.setattr(automation, "generate_reviewed_clips", fake_render)
    monkeypatch.setattr(automation, "schedule_publication", fake_schedule)
    monkeypatch.setattr(automation, "OllamaClient", FakeOllama)
    monkeypatch.setattr(
        automation, "_metadata_for_platform",
        lambda *args, **kwargs: PublicationMetadata(title="Next", privacy="private"),
    )
    campaign_store = CampaignStore(tmp_path / "automation.json")
    account_store = AccountStore(tmp_path / "accounts", MemorySecrets())
    account_store.save(youtube_account(), {"access_token": "token"})
    campaign = Campaign(
        campaign_id="campaign-replenish", name="replenish", directory=str(tmp_path),
        source_path=str(source), status="armed", rights_confirmed=True,
        account_ids=["youtube-1"], ends_at=time.time() + 3 * 86400,
        opus_managed=True, clips=[str(old_clip)], clip_contexts=["first context"],
        schedule_job_ids=["published-old"], analysis_session=session.to_dict(),
        candidate_rows=[[True, 1, 0.0, 25.0, 25.0, 4, "First story"]],
        created_at=time.time(), updated_at=time.time(),
    )
    campaign_store.save(campaign)

    result = process_campaign(
        campaign, store=campaign_store, account_store=account_store,
        schedule_store=schedule_store, settings=Settings(output_dir=tmp_path / "output"),
    )

    assert len(result.candidate_rows) > 1
    assert rendered_indexes == [2]
    assert result.clips == [str(old_clip), str(new_clip)]
    assert "scheduled-new" in result.schedule_job_ids
    assert result.status == "armed"
