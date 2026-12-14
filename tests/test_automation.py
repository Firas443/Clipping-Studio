from __future__ import annotations

from datetime import datetime
from pathlib import Path
import shutil
import subprocess
from zoneinfo import ZoneInfo

import pytest
from PIL import Image, ImageDraw

from ai_video_clipper.account_models import ConnectedAccount
from ai_video_clipper.account_store import AccountStore
from ai_video_clipper.automation import (
    CampaignStore,
    _metadata_for_platform,
    archive_campaign,
    arm_campaign,
    campaign_end_timestamp,
    next_publication_slots,
    request_campaign_generation,
    scan_campaign_inbox,
    start_opus,
    stop_campaign_generation,
    update_campaign_accounts,
)
from ai_video_clipper.branding import StickerOptions, apply_sticker
from ai_video_clipper.errors import VideoClipperError
from ai_video_clipper.video import inspect_video


class MemorySecrets:
    def __init__(self):
        self.values = {}

    def set(self, key, value):
        self.values[key] = value

    def get(self, key):
        return self.values.get(key)

    def delete(self, key):
        self.values.pop(key, None)


def youtube_account() -> ConnectedAccount:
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


def test_campaign_scan_requires_setup_then_arms_all_accounts(tmp_path) -> None:
    inbox = tmp_path / "campaigns" / "inbox"
    directory = inbox / "brand-a"
    directory.mkdir(parents=True)
    (directory / "2099-12-31.mp4").write_bytes(b"video")
    campaigns = CampaignStore(tmp_path / "output" / "automation.json")
    accounts = AccountStore(tmp_path / "accounts", MemorySecrets())
    accounts.save(youtube_account(), {"access_token": "token"})

    found = scan_campaign_inbox(inbox, campaigns)
    assert len(found) == 1
    assert found[0].status == "needs_setup"

    with pytest.raises(VideoClipperError, match="permission"):
        arm_campaign(
            found[0].campaign_id,
            store=campaigns,
            account_store=accounts,
            rights_confirmed=False,
            sticker_required=False,
            uploaded_sticker=None,
            sticker_position="top-right",
            sticker_width_percent=16,
            sticker_opacity=0.9,
            account_ids=None,
            youtube_public_audit_approved=False,
        )

    armed = arm_campaign(
        found[0].campaign_id,
        store=campaigns,
        account_store=accounts,
        rights_confirmed=True,
        sticker_required=False,
        uploaded_sticker=None,
        sticker_position="top-right",
        sticker_width_percent=16,
        sticker_opacity=0.9,
        account_ids=None,
        youtube_public_audit_approved=False,
    )
    assert armed.status == "armed"
    assert armed.account_ids == ["youtube-1"]
    assert campaigns.enabled() is True


def test_youtube_autonomous_slots_are_two_per_account_daily() -> None:
    zone = ZoneInfo("Africa/Lagos")
    now = datetime(2026, 10, 1, 7, 30, tzinfo=zone).timestamp()

    slots = next_publication_slots("youtube", "youtube-1", 3, [], now=now)
    local = [datetime.fromtimestamp(value, tz=zone) for value in slots]

    assert [(item.day, item.hour, item.minute) for item in local] == [
        (1, 18, 30),
        (1, 21, 0),
        (2, 18, 30),
    ]

    class Existing:
        platform = "youtube"
        connection_id = "youtube-1"
        state = "scheduled"
        scheduled_for = slots[0]

    collision_free = next_publication_slots("youtube", "youtube-1", 1, [Existing()], now=now)
    moved = datetime.fromtimestamp(collision_free[0], tz=zone)
    assert (moved.day, moved.hour, moved.minute) == (1, 21, 0)


def test_interrupted_campaign_is_rearmed_on_worker_restart(tmp_path) -> None:
    store = CampaignStore(tmp_path / "automation.json")
    inbox = tmp_path / "campaigns" / "inbox" / "campaign"
    inbox.mkdir(parents=True)
    (inbox / "2099-12-31.mp4").write_bytes(b"video")
    campaign = scan_campaign_inbox(inbox.parent, store)[0]
    campaign.status = "processing"
    store.save(campaign)

    assert store.recover_interrupted() == 1
    recovered = store.get(campaign.campaign_id)
    assert recovered.status == "armed"
    assert "Recovered" in (recovered.last_error or "")


def test_campaign_store_can_delete_one_campaign_without_disabling_opus(tmp_path) -> None:
    store = CampaignStore(tmp_path / "automation.json")
    inbox = tmp_path / "campaigns" / "inbox" / "campaign"
    inbox.mkdir(parents=True)
    (inbox / "2099-12-31.mp4").write_bytes(b"video")
    campaign = scan_campaign_inbox(inbox.parent, store)[0]
    store.set_enabled(True)

    removed = store.delete(campaign.campaign_id)

    assert removed.campaign_id == campaign.campaign_id
    assert store.list() == []
    assert store.enabled() is True
    with pytest.raises(VideoClipperError, match="Unknown campaign"):
        store.delete(campaign.campaign_id)


def test_archive_campaign_moves_inbox_folder_and_removes_active_record(tmp_path) -> None:
    from ai_video_clipper.scheduler import ScheduleStore

    inbox = tmp_path / "campaigns" / "inbox"
    directory = inbox / "brand-campaign"
    directory.mkdir(parents=True)
    (directory / "2099-12-31.mp4").write_bytes(b"video")
    store = CampaignStore(tmp_path / "output" / "automation.json")
    campaign = scan_campaign_inbox(inbox, store)[0]

    removed, cancelled, archived_path = archive_campaign(
        campaign.campaign_id,
        store=store,
        schedule_store=ScheduleStore(tmp_path / "output" / "schedule.json"),
        inbox=inbox,
        now=1_800_000_000,
    )

    assert removed.campaign_id == campaign.campaign_id
    assert cancelled == 0
    assert archived_path is not None and archived_path.is_dir()
    assert (archived_path / "2099-12-31.mp4").is_file()
    assert not directory.exists()
    assert store.list() == []
    assert scan_campaign_inbox(inbox, store) == []


def test_campaign_end_date_is_read_from_video_name() -> None:
    value = campaign_end_timestamp("2027-04-09.mp4")
    assert value is not None
    local = datetime.fromtimestamp(value, tz=ZoneInfo("Africa/Lagos"))
    assert (local.year, local.month, local.day, local.hour, local.minute) == (2027, 4, 9, 23, 59)
    assert campaign_end_timestamp("source-video.mp4") is None


def test_opus_arms_all_dated_campaigns_and_detects_sticker(tmp_path) -> None:
    inbox = tmp_path / "campaigns" / "inbox"
    directory = inbox / "campaign-a"
    directory.mkdir(parents=True)
    (directory / "2099-12-31.mp4").write_bytes(b"video")
    Image.new("RGBA", (20, 20), (255, 255, 255, 255)).save(directory / "logo.png")
    campaigns = CampaignStore(tmp_path / "automation.json")
    accounts = AccountStore(tmp_path / "accounts", MemorySecrets())
    accounts.save(youtube_account(), {"access_token": "token"})

    armed, waiting = start_opus(inbox, store=campaigns, account_store=accounts)

    campaign = campaigns.list()[0]
    assert (armed, waiting) == (1, 0)
    assert campaign.status == "armed"
    assert campaign.opus_managed is True
    assert campaign.sticker_required is True

    campaign.status = "scheduled"
    campaigns.save(campaign)
    armed_again, _waiting = start_opus(inbox, store=campaigns, account_store=accounts)
    assert armed_again == 1
    assert campaigns.get(campaign.campaign_id).status == "armed"


def test_existing_campaign_can_add_and_remove_accounts(tmp_path) -> None:
    from ai_video_clipper.scheduler import ScheduleStore

    inbox = tmp_path / "campaigns" / "inbox" / "campaign-a"
    inbox.mkdir(parents=True)
    (inbox / "2099-12-31.mp4").write_bytes(b"video")
    campaigns = CampaignStore(tmp_path / "automation.json")
    accounts = AccountStore(tmp_path / "accounts", MemorySecrets())
    first = youtube_account()
    second = ConnectedAccount(
        "youtube-2", "youtube", "remote-2", "Second", first.scopes,
        "connected", None, 1, 1,
    )
    accounts.save(first, {"access_token": "one"})
    accounts.save(second, {"access_token": "two"})
    campaign = scan_campaign_inbox(inbox.parent, campaigns)[0]
    campaign.rights_confirmed = True
    campaign.account_ids = [first.connection_id]
    campaign.status = "scheduled"
    campaigns.save(campaign)

    changed = update_campaign_accounts(
        campaign.campaign_id,
        [second.connection_id],
        store=campaigns,
        account_store=accounts,
        schedule_store=ScheduleStore(tmp_path / "schedule.json"),
    )

    assert changed.account_ids == [second.connection_id]
    assert changed.status == "armed"


def test_campaign_generation_can_be_bounded_and_paused(tmp_path) -> None:
    store = CampaignStore(tmp_path / "automation.json")
    inbox = tmp_path / "campaigns" / "inbox" / "campaign"
    inbox.mkdir(parents=True)
    (inbox / "2099-12-31.mp4").write_bytes(b"video")
    campaign = scan_campaign_inbox(inbox.parent, store)[0]
    campaign.rights_confirmed = True
    campaign.clips = [str(tmp_path / "one.mp4")]
    campaign.status = "scheduled"
    store.save(campaign)

    requested = request_campaign_generation(campaign.campaign_id, 3, store=store)
    assert requested.generation_target == 4
    assert requested.generation_paused is False
    assert requested.status == "armed"

    stopped = stop_campaign_generation(campaign.campaign_id, store=store)
    assert stopped.generation_paused is True
    assert stopped.generation_target == 1
    assert stopped.status == "scheduled"


def test_renaming_campaign_video_updates_one_folder_record(tmp_path) -> None:
    inbox = tmp_path / "campaigns" / "inbox"
    directory = inbox / "campaign-a"
    directory.mkdir(parents=True)
    original = directory / "source.mp4"
    original.write_bytes(b"video")
    store = CampaignStore(tmp_path / "automation.json")

    first = scan_campaign_inbox(inbox, store)[0]
    assert first.status == "needs_date"
    renamed = directory / "2099-12-31.mp4"
    original.rename(renamed)
    rescanned = scan_campaign_inbox(inbox, store)

    assert len(rescanned) == 1
    assert Path(rescanned[0].source_path) == renamed.resolve()
    assert rescanned[0].status == "needs_setup"
    assert rescanned[0].ends_at is not None


class FakeGenerator:
    def generate(self, prompt, schema, system):
        return {
            "title": "Title",
            "description": "Description",
            "caption": "Caption",
            "hashtags": ["clip"],
        }


def test_autonomous_tiktok_metadata_forces_creator_review_draft() -> None:
    metadata = _metadata_for_platform(
        FakeGenerator(), context="Clip text", platform="tiktok", youtube_public=False
    )
    assert metadata.force_draft is True
    assert metadata.privacy == "SELF_ONLY"


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_fixed_campaign_sticker_preserves_video_shape_and_duration(tmp_path) -> None:
    source = tmp_path / "source.mp4"
    sticker = tmp_path / "sticker.png"
    output = tmp_path / "branded.mp4"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=navy:s=360x640:d=1:r=25",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source),
        ],
        check=True,
    )
    image = Image.new("RGBA", (180, 70), (0, 0, 0, 0))
    ImageDraw.Draw(image).rounded_rectangle((2, 2, 178, 68), radius=12, fill=(255, 210, 0, 230))
    image.save(sticker)

    apply_sticker(
        source,
        sticker,
        output,
        options=StickerOptions(position="top-center", width_percent=30, opacity=1.0),
    )

    original = inspect_video(source)
    branded = inspect_video(output)
    assert (branded.width, branded.height) == (original.width, original.height)
    assert abs(branded.duration_seconds - original.duration_seconds) < 0.3


def test_default_campaign_sticker_is_large_opaque_and_centered() -> None:
    options = StickerOptions()
    assert options.position == "top-center"
    assert options.width_percent == 30
    assert options.opacity == 1
