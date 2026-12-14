from __future__ import annotations

import json
import urllib.parse
import urllib.request

import pytest

from ai_video_clipper.account_models import ConnectedAccount
from ai_video_clipper.account_store import AccountStore
from ai_video_clipper.accounts import account_status, connect_account, disconnect_account, refresh_account
from ai_video_clipper.oauth_providers import authorization_url, provider_for, refresh_tokens


class MemorySecrets:
    def __init__(self):
        self.values = {}

    def set(self, key, value):
        self.values[key] = value

    def get(self, key):
        return self.values.get(key)

    def delete(self, key):
        self.values.pop(key, None)


def test_store_keeps_tokens_out_of_metadata(tmp_path):
    secrets = MemorySecrets()
    store = AccountStore(tmp_path, secrets)
    account = ConnectedAccount(
        "youtube-1", "youtube", "channel-1", "My channel", ["read"], "connected", None, 1, 1
    )
    store.save(account, {"access_token": "super-secret", "refresh_token": "also-secret"})

    metadata = store.index_path.read_text(encoding="utf-8")
    assert "super-secret" not in metadata
    assert "also-secret" not in metadata
    assert store.tokens("youtube-1")["access_token"] == "super-secret"


def test_multiple_accounts_and_disconnect(tmp_path, monkeypatch):
    secrets = MemorySecrets()
    store = AccountStore(tmp_path, secrets)
    first = ConnectedAccount("tiktok-1", "tiktok", "one", "One", ["basic"], "connected", None, 1, 1)
    second = ConnectedAccount("tiktok-2", "tiktok", "two", "Two", ["basic"], "connected", None, 1, 1)
    store.save(first, {"access_token": "a"})
    store.save(second, {"access_token": "b"})
    monkeypatch.setattr("ai_video_clipper.accounts.revoke", lambda provider, tokens: None)

    disconnect_account(first, store)

    assert [item.connection_id for item in store.list()] == ["tiktok-2"]
    assert "tiktok-1" not in secrets.values


def test_browser_flow_validates_callback_and_saves(monkeypatch, tmp_path):
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "client")
    monkeypatch.setenv("YOUTUBE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(
        "ai_video_clipper.accounts.exchange_code",
        lambda provider, code, redirect_uri, **kwargs: {
            "access_token": "access",
            "refresh_token": "refresh",
            "scope": "read profile",
            "expires_in": 3600,
            "obtained_at": 10,
        },
    )
    monkeypatch.setattr(
        "ai_video_clipper.accounts.fetch_identity", lambda provider, tokens: ("abc", "Channel")
    )
    store = AccountStore(tmp_path, MemorySecrets())

    def approve(url):
        params = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        assert params["prompt"][0].split() == ["select_account", "consent"]
        callback = "http://127.0.0.1:18765/oauth/callback/youtube?" + urllib.parse.urlencode(
            {"state": params["state"][0], "code": "authorization-code"}
        )
        urllib.request.urlopen(callback).read()
        return True

    account = connect_account(
        "youtube", store, callback_port=18765, timeout=2, open_browser=approve
    )

    assert account.display_name == "Channel"
    assert account.scopes == ["profile", "read"]
    assert len(store.list()) == 1
    assert store.tokens(account.connection_id)["_client_id"] == "client"
    assert store.tokens(account.connection_id)["_client_secret"] == "secret"


@pytest.mark.parametrize("platform", ["youtube", "instagram", "tiktok"])
def test_connect_additional_account_uses_saved_client(monkeypatch, tmp_path, platform):
    provider = provider_for(platform)
    monkeypatch.delenv(provider.client_id_env, raising=False)
    monkeypatch.delenv(provider.client_secret_env, raising=False)
    store = AccountStore(tmp_path, MemorySecrets())
    first = ConnectedAccount("first", platform, "one", "First", [], "connected", None, 1, 1)
    store.save(first, {"_client_id": "saved-client", "_client_secret": "saved-secret"})

    def exchange(provider, code, redirect_uri, **kwargs):
        assert provider.client_secret == "saved-secret"
        return {"access_token": "access"}

    monkeypatch.setattr("ai_video_clipper.accounts.exchange_code", exchange)
    monkeypatch.setattr("ai_video_clipper.accounts.fetch_identity", lambda *args: ("two", "Second"))

    def approve(url):
        params = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        client_parameter = "client_key" if platform == "tiktok" else "client_id"
        assert params[client_parameter] == ["saved-client"]
        query = urllib.parse.urlencode({"state": params["state"][0], "code": "authorization-code"})
        urllib.request.urlopen(f'{params["redirect_uri"][0]}?{query}').read()
        return True

    connected = connect_account(platform, store, callback_port=18766, timeout=2, open_browser=approve)

    assert [item.display_name for item in store.list()] == ["First", "Second"]
    assert store.tokens(connected.connection_id)["_client_secret"] == "saved-secret"


def test_refresh_uses_client_credentials_from_secure_token_record(monkeypatch):
    monkeypatch.delenv("YOUTUBE_CLIENT_ID", raising=False)
    monkeypatch.delenv("YOUTUBE_CLIENT_SECRET", raising=False)
    captured = {}

    def request(url, *, method="GET", form=None, headers=None):
        captured.update(form or {})
        return {"access_token": "new-access", "expires_in": 3600}

    monkeypatch.setattr("ai_video_clipper.oauth_providers._request_json", request)
    refreshed = refresh_tokens(
        provider_for("youtube"),
        {
            "access_token": "old",
            "refresh_token": "refresh",
            "_client_id": "vault-client",
            "_client_secret": "vault-secret",
        },
    )

    assert refreshed["access_token"] == "new-access"
    assert captured["client_id"] == "vault-client"
    assert captured["client_secret"] == "vault-secret"


def test_failed_refresh_marks_reauthorization_required(monkeypatch, tmp_path):
    secrets = MemorySecrets()
    store = AccountStore(tmp_path, secrets)
    account = ConnectedAccount(
        "instagram-1", "instagram", "one", "Creator", ["basic"], "connected", 1, 1, 1
    )
    store.save(account, {"access_token": "expired"})

    from ai_video_clipper.errors import VideoClipperError

    def fail(provider, tokens):
        raise VideoClipperError("revoked")

    monkeypatch.setattr("ai_video_clipper.accounts.refresh_tokens", fail)
    result = refresh_account(account, store)

    assert result.status == "reauthorization_required"
    assert result.last_error == "revoked"
    assert store.list()[0].status == "reauthorization_required"


def test_expired_status_and_tiktok_desktop_pkce(monkeypatch):
    account = ConnectedAccount(
        "tiktok-1", "tiktok", "one", "Creator", ["basic"], "connected", 10, 1, 1
    )
    assert account_status(account, now=11) == "expired_refresh_available"

    monkeypatch.setenv("TIKTOK_CLIENT_KEY", "key")
    url = authorization_url(
        provider_for("tiktok"),
        "http://127.0.0.1:8765/oauth/callback/tiktok",
        "csrf",
        code_verifier="a" * 64,
    )
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["code_challenge"][0]) == 64
