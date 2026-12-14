"""OAuth connection lifecycle for social accounts."""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
import webbrowser
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .account_models import ConnectedAccount
from .account_store import AccountStore
from .errors import VideoClipperError
from .oauth_providers import (
    ProviderConfig,
    authorization_url,
    exchange_code,
    fetch_identity,
    provider_for,
    refresh_tokens,
    revoke,
)


def _scope_list(tokens: dict, fallback: tuple[str, ...]) -> list[str]:
    raw = tokens.get("scope") or tokens.get("scopes")
    if isinstance(raw, list):
        return sorted(str(item) for item in raw)
    if isinstance(raw, str):
        return sorted(part for part in raw.replace(",", " ").split() if part)
    return sorted(fallback)


def _expiry(tokens: dict) -> float | None:
    seconds = tokens.get("expires_in")
    return float(tokens.get("obtained_at", time.time())) + float(seconds) if seconds else None


def account_status(account: ConnectedAccount, *, now: float | None = None) -> str:
    """Return a display status that immediately reflects access-token expiry."""

    current = time.time() if now is None else now
    if account.status == "connected" and account.expires_at is not None and account.expires_at <= current:
        return "expired_refresh_available"
    return account.status


def _connection_provider(platform: str, store: AccountStore) -> ProviderConfig:
    provider = provider_for(platform)
    if os.getenv(provider.client_id_env, "").strip() or os.getenv(provider.client_secret_env, "").strip():
        return provider

    for account in reversed(store.list()):
        if account.platform != provider.platform:
            continue
        try:
            tokens = store.tokens(account.connection_id)
        except VideoClipperError:
            continue
        client_id = tokens.get("_client_id")
        client_secret = tokens.get("_client_secret")
        if (
            isinstance(client_id, str) and client_id.strip()
            and isinstance(client_secret, str) and client_secret.strip()
        ):
            return replace(provider, saved_client_id=client_id, saved_client_secret=client_secret)
    return provider


def connect_account(
    platform: str,
    store: AccountStore,
    *,
    callback_host: str = "127.0.0.1",
    callback_port: int = 8765,
    timeout: float = 180.0,
    open_browser=webbrowser.open,
) -> ConnectedAccount:
    """Run an official browser OAuth flow with a CSRF-protected loopback callback."""

    provider = _connection_provider(platform, store)
    # Validate both credentials before opening the browser.
    client_id = provider.client_id
    client_secret = provider.client_secret
    state = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)[:128] if provider.platform == "tiktok" else None
    redirect_uri = f"http://{callback_host}:{callback_port}/oauth/callback/{provider.platform}"
    result: dict[str, str] = {}
    done = threading.Event()

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != f"/oauth/callback/{provider.platform}":
                self.send_error(404)
                return
            values = parse_qs(parsed.query)
            result.update({key: items[0] for key, items in values.items() if items})
            ok = result.get("state") == state and bool(result.get("code"))
            body = (
                "<h2>Account connected</h2><p>You can close this tab and return to AI Video Clipper.</p>"
                if ok
                else "<h2>Connection failed</h2><p>Return to AI Video Clipper for details.</p>"
            )
            encoded = body.encode("utf-8")
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
            done.set()

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

    try:
        server = ThreadingHTTPServer((callback_host, callback_port), CallbackHandler)
    except OSError as exc:
        raise VideoClipperError(f"OAuth callback port {callback_port} is unavailable: {exc}") from exc
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        if not open_browser(
            authorization_url(provider, redirect_uri, state, code_verifier=code_verifier)
        ):
            raise VideoClipperError("Could not open the authorization page in your browser.")
        if not done.wait(timeout):
            raise VideoClipperError("Authorization timed out. Try connecting again.")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    if result.get("state") != state:
        raise VideoClipperError("OAuth state validation failed; no credentials were saved.")
    if result.get("error"):
        raise VideoClipperError(result.get("error_description") or result["error"])
    code = result.get("code")
    if not code:
        raise VideoClipperError("The platform did not return an authorization code.")
    tokens = exchange_code(provider, code, redirect_uri, code_verifier=code_verifier)
    # Developer credentials are retained only inside the same OS credential-vault
    # record as the OAuth tokens so unattended refresh does not require plaintext
    # environment variables on every scheduled start.
    tokens["_client_id"] = client_id
    tokens["_client_secret"] = client_secret
    user_id, display_name = fetch_identity(provider, tokens)
    now = time.time()
    digest = hashlib.sha256(f"{provider.platform}:{user_id}".encode()).hexdigest()[:24]
    account = ConnectedAccount(
        connection_id=f"{provider.platform}-{digest}",
        platform=provider.platform,
        platform_user_id=user_id,
        display_name=display_name,
        scopes=_scope_list(tokens, provider.scopes),
        status="connected",
        expires_at=_expiry(tokens),
        connected_at=now,
        updated_at=now,
    )
    store.save(account, tokens)
    return account


def refresh_account(account: ConnectedAccount, store: AccountStore) -> ConnectedAccount:
    provider = provider_for(account.platform)
    try:
        tokens = refresh_tokens(provider, store.tokens(account.connection_id))
        user_id, display_name = fetch_identity(provider, tokens)
        account.platform_user_id = user_id
        account.display_name = display_name
        account.scopes = _scope_list(tokens, provider.scopes)
        account.expires_at = _expiry(tokens)
        account.status = "connected"
        account.last_error = None
        account.updated_at = time.time()
        store.save(account, tokens)
    except (VideoClipperError, KeyError, TypeError, ValueError) as exc:
        account.status = "reauthorization_required"
        account.last_error = str(exc)
        account.updated_at = time.time()
        store.update_metadata(account)
    return account


def disconnect_account(account: ConnectedAccount, store: AccountStore) -> None:
    try:
        revoke(provider_for(account.platform), store.tokens(account.connection_id))
    finally:
        store.delete(account.connection_id)
