"""Official YouTube, TikTok, and Instagram publishing workflows."""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx

from .account_models import ConnectedAccount
from .account_store import AccountStore
from .errors import VideoClipperError
from .models import VideoMetadata
from .oauth_providers import provider_for, refresh_tokens
from .publishing_models import PublicationMetadata, PublicationResult
from .video import inspect_video


class PublishingError(VideoClipperError):
    pass


class Transport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        form: dict[str, Any] | None = None,
        content: Any = None,
    ) -> tuple[dict[str, Any], dict[str, str]]: ...


class HttpxTransport:
    def __init__(self) -> None:
        self._client = httpx.Client(
            timeout=httpx.Timeout(60, read=600), follow_redirects=True
        )

    def request(self, method, url, *, headers=None, json_body=None, form=None, content=None):
        try:
            response = self._client.request(
                method, url, headers=headers, json=json_body, data=form, content=content
            )
            if response.status_code >= 400:
                retry = response.headers.get("retry-after")
                suffix = f" Retry after {retry}s." if retry else ""
                raise PublishingError(
                    f"Platform API returned HTTP {response.status_code}: {response.text[:600]}.{suffix}"
                )
            if not response.content:
                return {}, dict(response.headers)
            try:
                payload = response.json()
            except ValueError as exc:
                raise PublishingError("Platform API returned an invalid JSON response.") from exc
            if isinstance(payload, dict):
                error = payload.get("error")
                if isinstance(error, dict) and error and error.get("code") not in {None, "ok"}:
                    raise PublishingError(f"Platform API error: {error}")
                if error and not isinstance(error, dict):
                    raise PublishingError(f"Platform API error: {error}")
            return payload, dict(response.headers)
        except httpx.HTTPError as exc:
            raise PublishingError(f"Publishing network request failed: {exc}") from exc

    def close(self) -> None:
        self._client.close()


class PublicationLedger:
    def __init__(self, path: Path) -> None:
        self.path = path

    def list(self) -> list[PublicationResult]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [PublicationResult.from_dict(item) for item in data.get("publications", [])]
        except (OSError, ValueError, TypeError) as exc:
            raise PublishingError(f"Publication ledger is invalid: {self.path}") from exc

    def find_duplicate(self, video_path: Path, account: ConnectedAccount) -> PublicationResult | None:
        source_hash = _sha256(video_path)
        return next(
            (
                item
                for item in self.list()
                if item.connection_id == account.connection_id
                and item.details.get("source_sha256") == source_hash
                and item.status not in {"failed", "cancelled"}
            ),
            None,
        )

    def save(self, result: PublicationResult) -> None:
        items = [item for item in self.list() if item.publication_id != result.publication_id]
        items.append(result)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(
            json.dumps({"version": 1, "publications": [item.to_dict() for item in items]}, indent=2),
            encoding="utf-8",
        )
        os.replace(temp, self.path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_scope(account: ConnectedAccount, scope: str) -> None:
    if scope not in account.scopes:
        raise PublishingError(
            f"{account.display_name} has not granted '{scope}'. Reconnect the account after enabling that permission."
        )


def _access_token(account: ConnectedAccount, store: AccountStore) -> str:
    tokens = store.tokens(account.connection_id)
    if account.expires_at is not None and account.expires_at <= time.time() + 60:
        tokens = refresh_tokens(provider_for(account.platform), tokens)
        account.expires_at = time.time() + float(tokens.get("expires_in", 0)) or None
        account.updated_at = time.time()
        store.save(account, tokens)
    value = tokens.get("access_token")
    if not value:
        raise PublishingError("The connection has no usable access token; reconnect it.")
    return str(value)


def validate_video(platform: str, metadata: VideoMetadata, publication: PublicationMetadata) -> None:
    if metadata.video_codec not in {"h264", "hevc", "vp9", "av1"}:
        raise PublishingError(f"{platform.title()} does not accept video codec {metadata.video_codec!r}.")
    if platform == "youtube":
        if metadata.file_size_bytes > 256 * 1024**3:
            raise PublishingError("YouTube video exceeds 256 GB.")
        if not publication.title.strip() or len(publication.title) > 100:
            raise PublishingError("YouTube title must contain 1–100 characters.")
        if len(publication.description) > 5000:
            raise PublishingError("YouTube description exceeds 5,000 characters.")
    elif platform == "tiktok":
        if metadata.path.suffix.lower() != ".mp4" or metadata.video_codec != "h264":
            raise PublishingError("TikTok publishing requires an H.264 MP4 from this app.")
        if len(publication.combined_caption()) > 2200:
            raise PublishingError("TikTok caption and hashtags exceed 2,200 characters.")
    elif platform == "instagram":
        if metadata.path.suffix.lower() not in {".mp4", ".mov"}:
            raise PublishingError("Instagram Reels require MP4 or MOV.")
        if not 3 <= metadata.duration_seconds <= 900:
            raise PublishingError("Instagram Reels must be between 3 seconds and 15 minutes.")
        if metadata.file_size_bytes > 1024**3 or metadata.width > 1920:
            raise PublishingError("Instagram Reel exceeds the 1 GB or 1920-pixel-width limit.")
        if not 23 <= metadata.frame_rate <= 60:
            raise PublishingError("Instagram Reel frame rate must be between 23 and 60 FPS.")
        if metadata.video_codec not in {"h264", "hevc"}:
            raise PublishingError("Instagram Reels require H.264 or HEVC video.")


def fetch_publication_visibility(
    account: ConnectedAccount,
    remote_id: str,
    account_store: AccountStore,
    *,
    transport: Transport | None = None,
) -> str:
    """Read current remote visibility where the official platform API exposes it."""
    if not remote_id:
        raise PublishingError("The publication has no remote platform ID yet.")
    if account.platform == "tiktok":
        return "draft / creator review"
    if account.platform == "instagram":
        return "published"
    if account.platform != "youtube":
        return "unknown"
    token = _access_token(account, account_store)
    active_transport = transport or HttpxTransport()
    try:
        payload, _ = active_transport.request(
            "GET",
            f"https://www.googleapis.com/youtube/v3/videos?part=status&id={remote_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
    finally:
        if transport is None:
            active_transport.close()
    items = payload.get("items") or []
    if not items:
        return "not found"
    return str(items[0].get("status", {}).get("privacyStatus") or "unknown")


class YouTubePublisher:
    platform = "youtube"

    def __init__(self, transport: Transport):
        self.transport = transport

    def publish(self, path, account, token, meta, progress):
        _require_scope(account, "https://www.googleapis.com/auth/youtube.upload")
        body = {
            "snippet": {
                "title": meta.title.strip(),
                "description": "\n\n".join(
                    p for p in (meta.description.strip(), meta.combined_caption()) if p
                ),
                "tags": [tag.lstrip("#") for tag in meta.hashtags],
                "categoryId": "22",
            },
            "status": {"privacyStatus": meta.privacy if meta.privacy in {"private", "unlisted", "public"} else "private"},
        }
        size = path.stat().st_size
        progress(0.1, "Starting YouTube resumable upload")
        _, headers = self.transport.request(
            "POST",
            "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Upload-Content-Length": str(size),
                "X-Upload-Content-Type": "video/mp4",
            },
            json_body=body,
        )
        upload_url = headers.get("location") or headers.get("Location")
        if not upload_url:
            raise PublishingError("YouTube did not return a resumable upload URL.")
        progress(0.25, "Uploading video to YouTube")
        with path.open("rb") as stream:
            payload, _ = self.transport.request(
                "PUT", upload_url, headers={"Content-Type": "video/mp4"}, content=stream
            )
        video_id = str(payload.get("id", ""))
        if not video_id:
            raise PublishingError("YouTube upload completed without a video ID.")
        status = "processing"
        for attempt in range(12):
            progress(0.75 + attempt / 60, "Checking YouTube processing status")
            check, _ = self.transport.request(
                "GET",
                f"https://www.googleapis.com/youtube/v3/videos?part=processingDetails,status&id={video_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
            item = (check.get("items") or [{}])[0]
            status = item.get("processingDetails", {}).get("processingStatus", "processing")
            if status != "processing":
                break
            time.sleep(min(2 + attempt, 10))
        return video_id, status, "direct", f"https://youtu.be/{video_id}", payload


class TikTokPublisher:
    platform = "tiktok"

    def __init__(self, transport: Transport):
        self.transport = transport

    def publish(self, path, account, token, meta, progress):
        direct = "video.publish" in account.scopes and not meta.force_draft
        required = "video.publish" if direct else "video.upload"
        _require_scope(account, required)
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        if direct:
            creator, _ = self.transport.request(
                "POST", "https://open.tiktokapis.com/v2/post/publish/creator_info/query/", headers=headers
            )
            options = creator.get("data", {}).get("privacy_level_options", ["SELF_ONLY"])
            privacy = meta.privacy if meta.privacy in options else "SELF_ONLY"
            url = "https://open.tiktokapis.com/v2/post/publish/video/init/"
            body = {
                "post_info": {"title": meta.combined_caption(), "privacy_level": privacy},
                "source_info": _tiktok_source(path),
            }
            workflow = "direct"
        else:
            url = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
            body = {"source_info": _tiktok_source(path)}
            workflow = "draft"
        progress(0.15, f"Starting TikTok {workflow} upload")
        initialized, _ = self.transport.request("POST", url, headers=headers, json_body=body)
        _tiktok_ok(initialized)
        data = initialized.get("data", {})
        publish_id, upload_url = str(data.get("publish_id", "")), data.get("upload_url")
        if not publish_id or not upload_url:
            raise PublishingError("TikTok did not return upload details.")
        progress(0.3, "Uploading video to TikTok")
        size = path.stat().st_size
        chunk_size, total_chunks = _tiktok_chunk_plan(size)
        with path.open("rb") as stream:
            for index in range(total_chunks):
                start = index * chunk_size
                end = min(size, start + chunk_size)
                stream.seek(start)

                def content(length=end - start, source=stream):
                    remaining = length
                    while remaining:
                        block = source.read(min(1024 * 1024, remaining))
                        if not block:
                            break
                        remaining -= len(block)
                        yield block

                progress(0.3 + 0.4 * ((index + 1) / total_chunks), f"Uploading TikTok chunk {index + 1}/{total_chunks}")
                self.transport.request(
                    "PUT",
                    str(upload_url),
                    headers={"Content-Type": "video/mp4", "Content-Range": f"bytes {start}-{end - 1}/{size}"},
                    content=content(),
                )
        status, status_payload = "PROCESSING_UPLOAD", {}
        for attempt in range(12):
            progress(0.75 + attempt / 60, "Checking TikTok processing status")
            status_payload, _ = self.transport.request(
                "POST",
                "https://open.tiktokapis.com/v2/post/publish/status/fetch/",
                headers=headers,
                json_body={"publish_id": publish_id},
            )
            _tiktok_ok(status_payload)
            status = str(status_payload.get("data", {}).get("status", "PROCESSING_UPLOAD"))
            if status not in {"PROCESSING_UPLOAD", "PROCESSING_DOWNLOAD", "SENDING_TO_USER_INBOX"}:
                break
            time.sleep(min(2 + attempt, 10))
        return publish_id, status.lower(), workflow, None, status_payload


def _tiktok_source(path: Path) -> dict[str, Any]:
    size = path.stat().st_size
    chunk_size, total = _tiktok_chunk_plan(size)
    return {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk_size, "total_chunk_count": total}


def _tiktok_chunk_plan(size: int) -> tuple[int, int]:
    maximum = 64 * 1024 * 1024
    if size <= maximum:
        return size, 1
    total = math.ceil(size / maximum)
    return math.ceil(size / total), total


def _tiktok_ok(payload: dict[str, Any]) -> None:
    error = payload.get("error") or {}
    if error and error.get("code") not in {None, "ok"}:
        raise PublishingError(f"TikTok API error: {error.get('code')}: {error.get('message')}")


class InstagramPublisher:
    platform = "instagram"

    def __init__(self, transport: Transport, api_version: str = "v24.0"):
        self.transport, self.api_version = transport, api_version

    def publish(self, path, account, token, meta, progress):
        _require_scope(account, "instagram_business_content_publish")
        base = f"https://graph.instagram.com/{self.api_version}"
        progress(0.1, "Creating Instagram Reel upload container")
        initialized, _ = self.transport.request(
            "POST",
            f"{base}/{account.platform_user_id}/media",
            form={
                "media_type": "REELS",
                "upload_type": "resumable",
                "caption": meta.combined_caption(),
                "share_to_feed": str(meta.share_to_feed).lower(),
                "access_token": token,
            },
        )
        container_id = str(initialized.get("id", ""))
        upload_uri = initialized.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{container_id}"
        if not container_id:
            raise PublishingError("Instagram did not return a media-container ID.")
        progress(0.25, "Uploading the Reel directly to Instagram")
        with path.open("rb") as stream:
            self.transport.request(
                "POST",
                str(upload_uri),
                headers={
                    "Authorization": f"OAuth {token}",
                    "offset": "0",
                    "file_size": str(path.stat().st_size),
                    "Content-Type": "application/octet-stream",
                },
                content=stream,
            )
        status, status_payload = "IN_PROGRESS", {}
        for attempt in range(18):
            progress(0.65 + attempt / 60, "Checking Instagram Reel processing")
            status_payload, _ = self.transport.request(
                "GET",
                f"{base}/{container_id}?fields=status_code,status&access_token={token}",
            )
            status = str(status_payload.get("status_code", "IN_PROGRESS"))
            if status in {"FINISHED", "ERROR", "EXPIRED"}:
                break
            time.sleep(min(2 + attempt, 8))
        if status != "FINISHED":
            raise PublishingError(f"Instagram processing did not finish successfully: {status_payload}")
        progress(0.95, "Publishing Instagram Reel")
        published, _ = self.transport.request(
            "POST",
            f"{base}/{account.platform_user_id}/media_publish",
            form={"creation_id": container_id, "access_token": token},
        )
        media_id = str(published.get("id", ""))
        if not media_id:
            raise PublishingError("Instagram did not return a published media ID.")
        return media_id, "published", "direct_resumable", None, {**status_payload, **published}


PUBLISHERS = {"youtube": YouTubePublisher, "tiktok": TikTokPublisher, "instagram": InstagramPublisher}


def publish_video(
    video_path: str | Path,
    account: ConnectedAccount,
    metadata: PublicationMetadata,
    *,
    approved: bool,
    account_store: AccountStore,
    ledger: PublicationLedger,
    ffprobe_binary: str = "ffprobe",
    transport: Transport | None = None,
    allow_duplicate: bool = False,
    progress: Callable[[float, str], None] | None = None,
) -> PublicationResult:
    if not approved:
        raise PublishingError("Publication requires explicit clip approval.")
    if not video_path:
        raise PublishingError("Select an approved generated video first.")
    path = Path(video_path).expanduser().resolve()
    if not path.is_file():
        raise PublishingError(f"Video does not exist: {path}")
    duplicate = ledger.find_duplicate(path, account)
    if duplicate and not allow_duplicate:
        raise PublishingError(
            f"This clip was already submitted to {account.display_name} as {duplicate.remote_id}."
        )
    video = inspect_video(path, ffprobe_binary)
    validate_video(account.platform, video, metadata)
    callback = progress or (lambda fraction, message: None)
    callback(0.02, f"Validating {account.platform.title()} publication")
    token = _access_token(account, account_store)
    try:
        publisher_type = PUBLISHERS[account.platform]
    except KeyError as exc:
        raise PublishingError(f"Publishing is unsupported for {account.platform}.") from exc
    active_transport = transport or HttpxTransport()
    publisher = publisher_type(active_transport)
    try:
        remote_id, status, workflow, remote_url, details = publisher.publish(
            path, account, token, metadata, callback
        )
    finally:
        if transport is None:
            active_transport.close()
    result = PublicationResult(
        publication_id=str(uuid.uuid4()),
        platform=account.platform,
        connection_id=account.connection_id,
        video_path=str(path),
        remote_id=remote_id,
        status=status,
        workflow=workflow,
        created_at=time.time(),
        metadata={
            "title": metadata.title,
            "description": metadata.description,
            "caption": metadata.caption,
            "hashtags": metadata.hashtags,
            "privacy": metadata.privacy,
            "force_draft": metadata.force_draft,
        },
        remote_url=remote_url,
        details={"source_sha256": _sha256(path), **details},
    )
    ledger.save(result)
    callback(1.0, f"{account.platform.title()} submission complete")
    return result


def suggest_metadata(generator, *, transcript_text: str, platform: str) -> PublicationMetadata:
    schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "description": {"type": "string"},
            "caption": {"type": "string"},
            "hashtags": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
        },
        "required": ["title", "description", "caption", "hashtags"],
    }
    payload = generator.generate(
        f"Platform: {platform}\nTranscript/context:\n{transcript_text[:6000]}",
        schema,
        "Suggest accurate social metadata. Do not invent facts. Avoid clickbait and return JSON only.",
    )
    return PublicationMetadata(
        title=str(payload.get("title", ""))[:100],
        description=str(payload.get("description", ""))[:5000],
        caption=str(payload.get("caption", ""))[:2000],
        hashtags=[str(tag).lstrip("#") for tag in payload.get("hashtags", [])][:8],
    )
