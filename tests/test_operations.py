from __future__ import annotations

import os

from ai_video_clipper.cache_management import cache_stats, prune_cache
from ai_video_clipper.config import Settings
from ai_video_clipper.logging_config import redact_secrets


def test_log_redaction_removes_oauth_credentials() -> None:
    message = (
        "GET https://example.test?access_token=abc123&x=1 "
        "Authorization: Bearer very.secret-token client_secret='hidden-value'"
    )

    redacted = redact_secrets(message)

    assert "abc123" not in redacted
    assert "very.secret-token" not in redacted
    assert "hidden-value" not in redacted
    assert redacted.count("<redacted>") == 3


def test_cache_status_and_confirmed_prune(tmp_path) -> None:
    cache = tmp_path / "cache"
    old = cache / "audio" / "old.wav"
    recent = cache / "transcripts" / "recent.json"
    old.parent.mkdir(parents=True)
    recent.parent.mkdir(parents=True)
    old.write_bytes(b"old")
    recent.write_bytes(b"recent")
    os.utime(old, (100, 100))
    os.utime(recent, (900, 900))

    stats = cache_stats(cache)
    assert stats.files == 2
    assert stats.bytes == 9

    preview, size = prune_cache(cache, older_than_days=5 / 86400, confirm=False, now=200)
    assert preview == [old.resolve()]
    assert size == 3
    assert old.exists()

    deleted, _ = prune_cache(cache, older_than_days=5 / 86400, confirm=True, now=200)
    assert deleted == [old.resolve()]
    assert not old.exists()
    assert recent.exists()


def test_social_features_can_be_disabled_for_container(monkeypatch) -> None:
    monkeypatch.setenv("VIDEO_CLIPPER_SOCIAL_ENABLED", "false")
    assert Settings.from_environment().social_enabled is False

