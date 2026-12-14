"""Official OAuth endpoints and account lookups for supported platforms."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, replace
from typing import Any

from .errors import VideoClipperError


def _request_json(
    url: str,
    *,
    method: str = "GET",
    form: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")
            return json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise VideoClipperError(f"OAuth provider returned HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise VideoClipperError(f"Could not reach the OAuth provider: {exc}") from exc


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    platform: str
    client_id_env: str
    client_secret_env: str
    authorization_url: str
    token_url: str
    revoke_url: str | None
    scopes: tuple[str, ...]
    saved_client_id: str = field(default="", repr=False)
    saved_client_secret: str = field(default="", repr=False)

    @property
    def client_id(self) -> str:
        value = self.saved_client_id or os.getenv(self.client_id_env, "").strip()
        if not value:
            raise VideoClipperError(f"Set {self.client_id_env} before connecting {self.platform.title()}.")
        return value

    @property
    def client_secret(self) -> str:
        value = self.saved_client_secret or os.getenv(self.client_secret_env, "").strip()
        if not value:
            raise VideoClipperError(
                f"Set {self.client_secret_env} before connecting {self.platform.title()}."
            )
        return value


PROVIDERS: dict[str, ProviderConfig] = {
    "youtube": ProviderConfig(
        "youtube",
        "YOUTUBE_CLIENT_ID",
        "YOUTUBE_CLIENT_SECRET",
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        "https://oauth2.googleapis.com/revoke",
        (
            "https://www.googleapis.com/auth/youtube.readonly",
            "https://www.googleapis.com/auth/youtube.upload",
        ),
    ),
    "tiktok": ProviderConfig(
        "tiktok",
        "TIKTOK_CLIENT_KEY",
        "TIKTOK_CLIENT_SECRET",
        "https://www.tiktok.com/v2/auth/authorize/",
        "https://open.tiktokapis.com/v2/oauth/token/",
        "https://open.tiktokapis.com/v2/oauth/revoke/",
        ("user.info.basic", "video.upload"),
    ),
    "instagram": ProviderConfig(
        "instagram",
        "INSTAGRAM_APP_ID",
        "INSTAGRAM_APP_SECRET",
        "https://www.instagram.com/oauth/authorize",
        "https://api.instagram.com/oauth/access_token",
        None,
        ("instagram_business_basic", "instagram_business_content_publish"),
    ),
}


def provider_for(platform: str) -> ProviderConfig:
    try:
        provider = PROVIDERS[platform.lower()]
        if provider.platform == "tiktok" and os.getenv("TIKTOK_ENABLE_DIRECT_POST", "").lower() in {
            "1", "true", "yes"
        }:
            provider = replace(provider, scopes=(*provider.scopes, "video.publish"))
        return provider
    except KeyError as exc:
        raise VideoClipperError(f"Unsupported platform: {platform}") from exc


def authorization_url(
    provider: ProviderConfig, redirect_uri: str, state: str, *, code_verifier: str | None = None
) -> str:
    params: dict[str, str] = {
        "client_id": provider.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(provider.scopes),
        "state": state,
    }
    if provider.platform == "youtube":
        params.update(access_type="offline", include_granted_scopes="true", prompt="select_account consent")
    elif provider.platform == "tiktok":
        params["client_key"] = params.pop("client_id")
        params["scope"] = ",".join(provider.scopes)
        if not code_verifier:
            raise VideoClipperError("TikTok desktop authorization requires PKCE.")
        import hashlib

        params["code_challenge"] = hashlib.sha256(code_verifier.encode()).hexdigest()
        params["code_challenge_method"] = "S256"
    elif provider.platform == "instagram":
        params["enable_fb_login"] = "0"
        params["force_authentication"] = "1"
    return f"{provider.authorization_url}?{urllib.parse.urlencode(params)}"


def exchange_code(
    provider: ProviderConfig,
    code: str,
    redirect_uri: str,
    *,
    code_verifier: str | None = None,
) -> dict[str, Any]:
    form = {
        "client_id": provider.client_id,
        "client_secret": provider.client_secret,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }
    if provider.platform == "tiktok":
        form["client_key"] = form.pop("client_id")
        if not code_verifier:
            raise VideoClipperError("TikTok desktop authorization requires PKCE.")
        form["code_verifier"] = code_verifier
    tokens = _request_json(provider.token_url, method="POST", form=form)
    if "access_token" not in tokens:
        raise VideoClipperError("The platform did not return an access token.")
    if provider.platform == "instagram":
        tokens = _instagram_long_lived(provider, tokens)
    tokens["obtained_at"] = time.time()
    return tokens


def refresh_tokens(provider: ProviderConfig, tokens: dict[str, Any]) -> dict[str, Any]:
    refresh_token = str(tokens.get("refresh_token", ""))
    if provider.platform == "instagram":
        access = urllib.parse.quote(str(tokens["access_token"]), safe="")
        refreshed = _request_json(
            f"https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token&access_token={access}"
        )
    else:
        if not refresh_token:
            raise VideoClipperError("This connection has no refresh token; reconnect the account.")
        form = {
            "client_id": str(tokens.get("_client_id") or provider.client_id),
            "client_secret": str(tokens.get("_client_secret") or provider.client_secret),
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        if provider.platform == "tiktok":
            form["client_key"] = form.pop("client_id")
        refreshed = _request_json(provider.token_url, method="POST", form=form)
    merged = {**tokens, **refreshed, "obtained_at": time.time()}
    if not merged.get("refresh_token") and refresh_token:
        merged["refresh_token"] = refresh_token
    return merged


def fetch_identity(provider: ProviderConfig, tokens: dict[str, Any]) -> tuple[str, str]:
    access_token = str(tokens["access_token"])
    headers = {"Authorization": f"Bearer {access_token}"}
    if provider.platform == "youtube":
        payload = _request_json(
            "https://www.googleapis.com/youtube/v3/channels?part=id%2Csnippet&mine=true",
            headers=headers,
        )
        items = payload.get("items", [])
        if not items:
            raise VideoClipperError("No YouTube channel is attached to this Google account.")
        return str(items[0]["id"]), str(items[0].get("snippet", {}).get("title", items[0]["id"]))
    if provider.platform == "tiktok":
        payload = _request_json(
            "https://open.tiktokapis.com/v2/user/info/?fields=open_id,display_name",
            headers=headers,
        ).get("data", {}).get("user", {})
        return str(payload["open_id"]), str(payload.get("display_name", payload["open_id"]))
    query = urllib.parse.urlencode(
        {"fields": "user_id,username,name", "access_token": access_token}
    )
    payload = _request_json(f"https://graph.instagram.com/me?{query}")
    user_id = str(payload.get("user_id") or payload.get("id"))
    return user_id, str(payload.get("username") or payload.get("name") or user_id)


def revoke(provider: ProviderConfig, tokens: dict[str, Any]) -> None:
    if not provider.revoke_url:
        return
    token = str(
        tokens.get("access_token")
        if provider.platform == "tiktok"
        else tokens.get("refresh_token") or tokens.get("access_token") or ""
    )
    if not token:
        return
    if provider.platform == "youtube":
        _request_json(provider.revoke_url, method="POST", form={"token": token})
    else:
        _request_json(
            provider.revoke_url,
            method="POST",
            form={
                "client_key": str(tokens.get("_client_id") or provider.client_id),
                "client_secret": str(tokens.get("_client_secret") or provider.client_secret),
                "token": token,
            },
        )


def _instagram_long_lived(provider: ProviderConfig, tokens: dict[str, Any]) -> dict[str, Any]:
    query = urllib.parse.urlencode(
        {
            "grant_type": "ig_exchange_token",
            "client_secret": provider.client_secret,
            "access_token": str(tokens["access_token"]),
        }
    )
    return _request_json(f"https://graph.instagram.com/access_token?{query}")
