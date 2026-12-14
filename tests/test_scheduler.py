from __future__ import annotations

from pathlib import Path
from dataclasses import replace

import pytest

from ai_video_clipper.account_models import ConnectedAccount
from ai_video_clipper.account_store import AccountStore
from ai_video_clipper.models import VideoMetadata
from ai_video_clipper.publishing import PublicationLedger, PublishingError
from ai_video_clipper.publishing_models import PublicationMetadata, PublicationResult
from ai_video_clipper.scheduler import (
    ScheduleStore,
    SchedulingError,
    run_due_jobs,
    schedule_publication,
)
from ai_video_clipper.scheduling_models import AccountSchedulePlan


class MemorySecrets:
    def __init__(self):
        self.values = {}

    def set(self, key, value):
        self.values[key] = value

    def get(self, key):
        return self.values.get(key)

    def delete(self, key):
        self.values.pop(key, None)


def account() -> ConnectedAccount:
    return ConnectedAccount(
        "youtube-1",
        "youtube",
        "remote-user",
        "Creator",
        ["https://www.googleapis.com/auth/youtube.upload"],
        "connected",
        None,
        1,
        1,
    )


def video_metadata(path: Path) -> VideoMetadata:
    return VideoMetadata(path, 20, 1080, 1920, 30, "h264", "aac", True, path.stat().st_size)


def setup_schedule(tmp_path, monkeypatch, *, scheduled_for=1010.0, now=1000.0):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    acct = account()
    secrets = MemorySecrets()
    accounts = AccountStore(tmp_path / "accounts", secrets)
    accounts.save(acct, {"access_token": "token"})
    store = ScheduleStore(tmp_path / "schedule.json")
    monkeypatch.setattr("ai_video_clipper.scheduler.inspect_video", lambda *args: video_metadata(video))
    job = schedule_publication(
        video,
        acct,
        PublicationMetadata(title="Approved private test"),
        scheduled_for=scheduled_for,
        timezone_name="Africa/Lagos",
        queue_name="default",
        approved=True,
        store=store,
        now=now,
    )
    return video, acct, accounts, store, job


def test_schedule_requires_approval_enforces_frequency_and_cancels(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    acct = account()
    store = ScheduleStore(tmp_path / "schedule.json")
    store.set_policy("youtube", "default", 1)
    monkeypatch.setattr("ai_video_clipper.scheduler.inspect_video", lambda *args: video_metadata(video))

    with pytest.raises(SchedulingError, match="explicit approval"):
        schedule_publication(
            video,
            acct,
            PublicationMetadata(title="Test"),
            scheduled_for=1010,
            timezone_name="Africa/Lagos",
            queue_name="default",
            approved=False,
            store=store,
            now=1000,
        )

    first = schedule_publication(
        video,
        acct,
        PublicationMetadata(title="Test"),
        scheduled_for=1010,
        timezone_name="Africa/Lagos",
        queue_name="default",
        approved=True,
        store=store,
        now=1000,
    )
    assert first.state == "scheduled"
    assert store.cancel(first.job_id, now=1001).state == "cancelled"

    second_video = tmp_path / "clip-2.mp4"
    second_video.write_bytes(b"different")
    monkeypatch.setattr(
        "ai_video_clipper.scheduler.inspect_video", lambda path, *args: video_metadata(Path(path))
    )
    schedule_publication(
        second_video,
        acct,
        PublicationMetadata(title="Second"),
        scheduled_for=1020,
        timezone_name="Africa/Lagos",
        queue_name="default",
        approved=True,
        store=store,
        now=1000,
    )
    third_video = tmp_path / "clip-3.mp4"
    third_video.write_bytes(b"third")
    with pytest.raises(SchedulingError, match="allowed"):
        schedule_publication(
            third_video,
            acct,
            PublicationMetadata(title="Third"),
            scheduled_for=1030,
            timezone_name="Africa/Lagos",
            queue_name="default",
            approved=True,
            store=store,
            now=1000,
        )


def test_due_job_retries_with_backoff_then_publishes(tmp_path, monkeypatch):
    video, _acct, accounts, store, job = setup_schedule(tmp_path, monkeypatch)
    ledger = PublicationLedger(tmp_path / "publications.json")
    calls = 0

    def flaky_publish(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PublishingError("Publishing network request failed: temporary timeout")
        result = PublicationResult(
            "publication-1",
            "youtube",
            "youtube-1",
            str(video),
            "remote-1",
            "succeeded",
            "direct",
            1020,
            {"title": "Approved private test"},
            "https://youtu.be/remote-1",
            {"source_sha256": job.source_sha256},
        )
        ledger.save(result)
        return result

    first = run_due_jobs(
        store,
        accounts,
        ledger,
        now=1010,
        retry_backoff_base=5,
        publish=flaky_publish,
    )[0]
    assert first.state == "scheduled"
    assert first.next_attempt_at == 1015
    assert first.attempts == 1

    second = run_due_jobs(store, accounts, ledger, now=1015, publish=flaky_publish)[0]
    assert second.state == "published"
    assert second.remote_id == "remote-1"
    assert second.attempts == 2


def test_retry_recovers_existing_publication_without_reupload(tmp_path, monkeypatch):
    video, acct, accounts, store, job = setup_schedule(tmp_path, monkeypatch)
    ledger = PublicationLedger(tmp_path / "publications.json")
    ledger.save(
        PublicationResult(
            "publication-existing",
            "youtube",
            acct.connection_id,
            str(video),
            "remote-existing",
            "succeeded",
            "direct",
            1005,
            {"title": "Approved private test"},
            "https://youtu.be/remote-existing",
            {"source_sha256": job.source_sha256},
        )
    )

    def must_not_publish(*args, **kwargs):
        raise AssertionError("duplicate upload attempted")

    result = run_due_jobs(store, accounts, ledger, now=1010, publish=must_not_publish)[0]
    assert result.state == "published"
    assert result.remote_id == "remote-existing"


def test_stale_processing_job_is_recovered_after_interruption(tmp_path, monkeypatch):
    _video, _acct, _accounts, store, _job = setup_schedule(tmp_path, monkeypatch)
    claimed = store.claim_due(now=1010)
    assert claimed[0].state == "processing"

    assert store.recover_stale(now=2000, stale_after=100) == 1
    recovered = store.list_jobs()[0]
    assert recovered.state == "scheduled"
    assert recovered.next_attempt_at == 2000
    assert "previous worker stopped" in (recovered.last_error or "")


def test_pending_job_can_be_rescheduled(tmp_path, monkeypatch):
    _video, _acct, _accounts, store, job = setup_schedule(tmp_path, monkeypatch)

    changed = store.reschedule(job.job_id, 2020.0, "Africa/Lagos", now=1001.0)

    assert changed.scheduled_for == 2020.0
    assert changed.next_attempt_at == 2020.0
    assert changed.history[-1]["rescheduled_from"] == 1010.0

    changed.state = "published"
    store.save(changed)
    with pytest.raises(SchedulingError, match="pending"):
        store.reschedule(job.job_id, 3030.0, "Africa/Lagos", now=1002.0)


def test_pending_job_can_publish_now_or_move_to_next_preferred_slot(tmp_path, monkeypatch):
    _video, _acct, _accounts, store, job = setup_schedule(
        tmp_path, monkeypatch, scheduled_for=2000, now=1000,
    )
    moved = store.move_to_next_preferred_slot(job.job_id, now=1100)
    assert moved.scheduled_for > 1100

    released = store.release_now(job.job_id, now=1200)
    assert released.scheduled_for == 1200
    assert released.next_attempt_at == 1200
    assert released.history[-1]["publish_now"] is True


def test_startup_rebalances_duplicate_account_times(tmp_path, monkeypatch):
    _video, _acct, _accounts, store, job = setup_schedule(
        tmp_path, monkeypatch, scheduled_for=2000, now=1000,
    )
    store.add(replace(job, job_id="duplicate", video_path=str(tmp_path / "other.mp4")))

    assert store.rebalance_collisions(now=1100) == 1
    times = [item.scheduled_for for item in store.list_jobs()]
    assert len(set(times)) == 2


def test_account_plan_round_trip_and_pauses_autonomous_jobs(tmp_path, monkeypatch):
    video, _acct, _accounts, store, job = setup_schedule(tmp_path, monkeypatch)
    job.queue_name = "autonomous"
    store.save(job)
    plan = store.save_account_plan(AccountSchedulePlan(
        connection_id="youtube-1",
        platform="youtube",
        enabled=False,
        max_per_day=2,
        missed_upload_policy="next_slot",
        weekly_slots={str(day): ["18:30", "21:00"] for day in range(7)},
    ))

    assert plan.enabled is False
    assert store.account_plan("youtube-1", "youtube").max_per_day == 2
    assert store.claim_due(now=2000) == []
    assert store.list_jobs()[0].state == "scheduled"


def test_missed_autonomous_job_moves_to_next_preferred_slot(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    zone = ZoneInfo("Africa/Lagos")
    scheduled = datetime(2026, 10, 1, 9, 0, tzinfo=zone).timestamp()
    now = datetime(2026, 10, 1, 12, 0, tzinfo=zone).timestamp()
    _video, _acct, _accounts, store, job = setup_schedule(
        tmp_path, monkeypatch, scheduled_for=scheduled, now=scheduled - 100,
    )
    job.queue_name = "autonomous"
    store.save(job)
    store.save_account_plan(AccountSchedulePlan(
        connection_id="youtube-1", platform="youtube", max_per_day=2,
        missed_upload_policy="next_slot",
        weekly_slots={str(day): ["18:30"] for day in range(7)},
    ))

    assert store.claim_due(now=now) == []
    moved = store.list_jobs()[0]
    local = datetime.fromtimestamp(moved.scheduled_for, tz=zone)
    assert (local.hour, local.minute) == (18, 30)
    assert moved.history[-1]["catch_up"] == "next_slot"
