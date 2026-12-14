from __future__ import annotations

from pathlib import Path

import pytest

from ai_video_clipper.account_models import ConnectedAccount
from ai_video_clipper.account_store import AccountStore
from ai_video_clipper.models import VideoMetadata
from ai_video_clipper.publishing import (
    fetch_publication_visibility,
    InstagramPublisher,
    PublicationLedger,
    PublishingError,
    TikTokPublisher,
    publish_video,
    validate_video,
)
from ai_video_clipper.publishing_models import PublicationMetadata


class MemorySecrets:
    def __init__(self): self.values = {}
    def set(self, key, value): self.values[key] = value
    def get(self, key): return self.values.get(key)
    def delete(self, key): self.values.pop(key, None)


class FakeTransport:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.replies.pop(0)


def account(platform, scopes):
    return ConnectedAccount(
        f"{platform}-1", platform, "remote-user", "Creator", scopes, "connected", None, 1, 1
    )


def metadata(path: Path, *, duration=10, width=1080, height=1920, fps=30):
    return VideoMetadata(path, duration, width, height, fps, "h264", "aac", True, path.stat().st_size)


def test_requires_explicit_approval_and_prevents_duplicate(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    acct = account("youtube", ["https://www.googleapis.com/auth/youtube.upload"])
    store = AccountStore(tmp_path / "accounts", MemorySecrets())
    store.save(acct, {"access_token": "token"})
    ledger = PublicationLedger(tmp_path / "publications.json")
    meta = PublicationMetadata(title="A title")
    monkeypatch.setattr("ai_video_clipper.publishing.inspect_video", lambda *args: metadata(video))
    transport = FakeTransport([
        ({}, {"location": "https://upload"}),
        ({"id": "yt-123"}, {}),
        ({"items": [{"processingDetails": {"processingStatus": "succeeded"}}]}, {}),
    ])

    with pytest.raises(PublishingError, match="explicit clip approval"):
        publish_video(video, acct, meta, approved=False, account_store=store, ledger=ledger)

    result = publish_video(
        video, acct, meta, approved=True, account_store=store, ledger=ledger, transport=transport
    )
    assert result.remote_id == "yt-123"
    assert result.remote_url == "https://youtu.be/yt-123"
    assert result.status == "succeeded"

    with pytest.raises(PublishingError, match="already submitted"):
        publish_video(
            video, acct, meta, approved=True, account_store=store, ledger=ledger, transport=transport
        )


def test_youtube_visibility_uses_official_status_api(tmp_path):
    acct = account(
        "youtube",
        [
            "https://www.googleapis.com/auth/youtube.readonly",
            "https://www.googleapis.com/auth/youtube.upload",
        ],
    )
    store = AccountStore(tmp_path / "accounts", MemorySecrets())
    store.save(acct, {"access_token": "token"})
    transport = FakeTransport(
        [({"items": [{"status": {"privacyStatus": "public"}}]}, {})]
    )

    visibility = fetch_publication_visibility(
        acct, "yt-123", store, transport=transport
    )

    assert visibility == "public"
    assert "part=status&id=yt-123" in transport.calls[0][1]


def test_tiktok_uses_official_draft_workflow(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"12345")
    transport = FakeTransport([
        ({"data": {"publish_id": "draft-1", "upload_url": "https://upload"}, "error": {"code": "ok"}}, {}),
        ({}, {}),
        ({"data": {"status": "SEND_TO_USER_INBOX"}, "error": {"code": "ok"}}, {}),
    ])
    result = TikTokPublisher(transport).publish(
        video,
        account("tiktok", ["video.upload"]),
        "token",
        PublicationMetadata(caption="Caption"),
        lambda *_: None,
    )
    assert result[2] == "draft"
    assert "/inbox/video/init/" in transport.calls[0][1]


def test_instagram_resumable_upload_and_publish(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"12345")
    transport = FakeTransport([
        ({"id": "container-1", "uri": "https://rupload"}, {}),
        ({"success": True}, {}),
        ({"status_code": "FINISHED"}, {}),
        ({"id": "media-1"}, {}),
    ])
    result = InstagramPublisher(transport).publish(
        video,
        account("instagram", ["instagram_business_content_publish"]),
        "token",
        PublicationMetadata(caption="Caption"),
        lambda *_: None,
    )
    assert result[0] == "media-1"
    assert result[2] == "direct_resumable"
    assert transport.calls[1][1] == "https://rupload"


def test_platform_validation_rejects_invalid_instagram_reel(tmp_path):
    path = tmp_path / "bad.mp4"
    path.write_bytes(b"x")
    with pytest.raises(PublishingError, match="between 3 seconds"):
        validate_video("instagram", metadata(path, duration=1), PublicationMetadata())
