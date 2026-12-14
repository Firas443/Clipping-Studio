"""Campaign inbox scanning and campaign-authorized autonomous clip orchestration."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time as datetime_time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .account_store import AccountStore
from .analysis import backfill_transcript_candidates, load_transcript
from .analysis_models import ClipCandidate
from .branding import StickerOptions, apply_sticker
from .config import Settings
from .errors import VideoClipperError
from .ollama_client import OllamaClient
from .publishing import PublicationLedger, suggest_metadata
from .publishing_models import PublicationMetadata
from .profiles import ContentProfile
from .scheduler import DEFAULT_FREQUENCIES, ScheduleStore, SchedulingError, schedule_publication
from .web_workflow import WebSession, analyze_video_for_web, generate_reviewed_clips

LOGGER = logging.getLogger(__name__)
VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".avi"}
_AUTOMATION_LOCK = threading.RLock()


@dataclass(slots=True)
class Campaign:
    campaign_id: str
    name: str
    directory: str
    source_path: str
    status: str = "needs_setup"
    rights_confirmed: bool = False
    sticker_required: bool = False
    sticker_path: str | None = None
    sticker_position: str = "top-center"
    sticker_width_percent: float = 30.0
    sticker_opacity: float = 1.0
    account_ids: list[str] = field(default_factory=list)
    youtube_public_audit_approved: bool = False
    created_at: float = 0.0
    updated_at: float = 0.0
    clips: list[str] = field(default_factory=list)
    schedule_job_ids: list[str] = field(default_factory=list)
    published_links: list[str] = field(default_factory=list)
    last_error: str | None = None
    ends_at: float | None = None
    opus_managed: bool = False
    clip_contexts: list[str] = field(default_factory=list)
    last_processed_at: float = 0.0
    progress_percent: float = 0.0
    progress_stage: str = "Waiting"
    progress_detail: str = ""
    analysis_session: dict[str, Any] | None = None
    candidate_rows: list[list[Any]] = field(default_factory=list)
    generation_paused: bool = False
    generation_target: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Campaign":
        return cls(**value)


class CampaignStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> tuple[bool, list[Campaign]]:
        if not self.path.exists():
            return False, []
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            return bool(payload.get("enabled", False)), [
                Campaign.from_dict(item) for item in payload.get("campaigns", [])
            ]
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise VideoClipperError(f"Automation state is invalid: {self.path}") from exc

    def _write(self, enabled: bool, campaigns: list[Campaign]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(
            f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        temporary.write_text(
            json.dumps(
                {
                    "version": 1,
                    "enabled": enabled,
                    "campaigns": [campaign.to_dict() for campaign in campaigns],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        for attempt in range(6):
            try:
                os.replace(temporary, self.path)
                return
            except PermissionError:
                if attempt == 5:
                    temporary.unlink(missing_ok=True)
                    raise
                time.sleep(0.1 * (2**attempt))

    def enabled(self) -> bool:
        with _AUTOMATION_LOCK:
            enabled, _ = self._read()
            return enabled

    def set_enabled(self, enabled: bool) -> None:
        with _AUTOMATION_LOCK:
            _, campaigns = self._read()
            self._write(bool(enabled), campaigns)

    def list(self) -> list[Campaign]:
        with _AUTOMATION_LOCK:
            _, campaigns = self._read()
            return sorted(campaigns, key=lambda item: item.created_at)

    def save(self, campaign: Campaign) -> None:
        with _AUTOMATION_LOCK:
            enabled, campaigns = self._read()
            campaigns = [
                campaign if item.campaign_id == campaign.campaign_id else item
                for item in campaigns
            ]
            if not any(item.campaign_id == campaign.campaign_id for item in campaigns):
                campaigns.append(campaign)
            self._write(enabled, campaigns)

    def replace_all(self, campaigns: list[Campaign]) -> None:
        """Atomically replace campaign rows while preserving the OPUS enabled flag."""
        with _AUTOMATION_LOCK:
            enabled, _ = self._read()
            self._write(enabled, campaigns)

    def get(self, campaign_id: str) -> Campaign:
        campaign = next((item for item in self.list() if item.campaign_id == campaign_id), None)
        if campaign is None:
            raise VideoClipperError(f"Unknown campaign: {campaign_id}")
        return campaign

    def delete(self, campaign_id: str) -> Campaign:
        """Remove one campaign record atomically and return the removed value."""
        with _AUTOMATION_LOCK:
            enabled, campaigns = self._read()
            campaign = next(
                (item for item in campaigns if item.campaign_id == campaign_id), None
            )
            if campaign is None:
                raise VideoClipperError(f"Unknown campaign: {campaign_id}")
            self._write(
                enabled,
                [item for item in campaigns if item.campaign_id != campaign_id],
            )
            return campaign

    def recover_interrupted(self) -> int:
        """Return campaigns abandoned mid-processing to the armed queue."""
        recovered = 0
        with _AUTOMATION_LOCK:
            enabled, campaigns = self._read()
            for campaign in campaigns:
                if campaign.status == "processing":
                    campaign.status = "armed"
                    campaign.updated_at = time.time()
                    campaign.last_error = (
                        "Recovered after the previous autonomous worker stopped during processing."
                    )
                    recovered += 1
            if recovered:
                self._write(enabled, campaigns)
        return recovered


def _campaign_id(identity: Path) -> str:
    return hashlib.sha256(str(identity.resolve()).lower().encode()).hexdigest()[:20]


def campaign_end_timestamp(filename: str, timezone_name: str = "Africa/Lagos") -> float | None:
    """Read an inclusive campaign end date from a video filename."""
    stem = Path(filename).stem.strip()
    parsed: date | None = None
    for pattern in ("%Y-%m-%d", "%Y_%m_%d", "%Y%m%d", "%d-%m-%Y", "%d_%m_%Y"):
        try:
            parsed = datetime.strptime(stem, pattern).date()
            break
        except ValueError:
            continue
    if parsed is None:
        return None
    zone = ZoneInfo(timezone_name)
    return datetime.combine(parsed, datetime_time(23, 59, 59), tzinfo=zone).timestamp()


def archive_campaign(
    campaign_id: str,
    *,
    store: CampaignStore,
    schedule_store: ScheduleStore,
    inbox: str | Path,
    now: float | None = None,
) -> tuple[Campaign, int, Path | None]:
    """Remove a campaign, cancel pending jobs, and move inbox media to an archive."""

    campaign = store.get(campaign_id)
    if campaign.status == "processing":
        raise VideoClipperError(
            "This campaign is processing right now. Stop generation, wait for the current reel "
            "to finish, and then delete it."
        )
    jobs = {item.job_id: item for item in schedule_store.list_jobs()}
    cancelled = 0
    for job_id in campaign.schedule_job_ids:
        job = jobs.get(job_id)
        if job is not None and job.state == "scheduled":
            schedule_store.cancel(job_id, now=now)
            cancelled += 1

    inbox_path = Path(inbox).expanduser().resolve()
    archive_root = inbox_path.parent / "archive"
    directory = Path(campaign.directory).expanduser().resolve()
    source = Path(campaign.source_path).expanduser().resolve()
    archived_path: Path | None = None
    current = time.time() if now is None else now
    stamp = datetime.fromtimestamp(current).strftime("%Y%m%d-%H%M%S")
    if directory.exists() and directory.parent == inbox_path:
        archive_root.mkdir(parents=True, exist_ok=True)
        archived_path = archive_root / f"{directory.name}-{stamp}-{campaign.campaign_id[:6]}"
        shutil.move(str(directory), str(archived_path))
    elif source.exists() and source.parent == inbox_path:
        archive_root.mkdir(parents=True, exist_ok=True)
        archived_path = archive_root / (
            f"{source.stem}-{stamp}-{campaign.campaign_id[:6]}{source.suffix}"
        )
        shutil.move(str(source), str(archived_path))
    store.delete(campaign_id)
    return campaign, cancelled, archived_path


def scan_campaign_inbox(inbox: str | Path, store: CampaignStore) -> list[Campaign]:
    root = Path(inbox).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    existing = store.list()
    candidates: list[tuple[str, Path, Path]] = []
    for directory in sorted(path for path in root.iterdir() if path.is_dir()):
        videos = sorted(path for path in directory.iterdir() if path.suffix.lower() in VIDEO_SUFFIXES)
        if videos:
            candidates.append((directory.name, directory, videos[0]))
    for video in sorted(path for path in root.iterdir() if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES):
        candidates.append((video.stem, root, video))
    now = time.time()
    reconciled: list[Campaign] = []
    used_ids: set[str] = set()
    for name, directory, source in candidates:
        # A folder is the campaign identity. Renaming its dated source must update
        # one record instead of leaving stale rows for every former filename.
        identity = directory if directory != root else source
        identifier = _campaign_id(identity)
        same_campaign = [
            item
            for item in existing
            if Path(item.directory).resolve() == directory.resolve()
            and (directory != root or item.campaign_id == identifier)
        ]
        matching = next(
            (
                item for item in same_campaign
                if Path(item.source_path).resolve() == source.resolve()
            ),
            None,
        )
        campaign = matching or (max(same_campaign, key=lambda item: item.created_at) if same_campaign else None)
        ends_at = campaign_end_timestamp(source.name)
        if campaign is None:
            campaign = Campaign(
                campaign_id=identifier,
                name=name,
                directory=str(directory),
                source_path=str(source.resolve()),
                status="needs_setup" if ends_at is not None else "needs_date",
                created_at=now,
                updated_at=now,
                ends_at=ends_at,
            )
        else:
            source_changed = Path(campaign.source_path).resolve() != source.resolve()
            campaign.campaign_id = identifier
            campaign.name = name
            campaign.directory = str(directory)
            campaign.source_path = str(source.resolve())
            campaign.ends_at = ends_at
            campaign.updated_at = now
            if source_changed and campaign.status in {
                "needs_date", "needs_setup", "failed", "processing", "expired"
            }:
                campaign.status = "armed" if campaign.rights_confirmed else "needs_setup"
                campaign.last_error = None
        if ends_at is None:
            campaign.status = "needs_date"
            campaign.last_error = (
                "Rename the video to its campaign end date, for example 2026-10-31.mp4."
            )
        elif ends_at <= now:
            campaign.status = "expired"
            campaign.last_error = "The campaign end date has already passed."
        reconciled.append(campaign)
        used_ids.add(identifier)
    # Preserve direct-file or removed-folder history only when it contains real
    # publication history. Empty stale rows are safely discarded.
    for campaign in existing:
        if campaign.campaign_id in used_ids:
            continue
        if campaign.schedule_job_ids or campaign.published_links:
            reconciled.append(campaign)
    store.replace_all(reconciled)
    return store.list()


def start_opus(
    inbox: str | Path,
    *,
    store: CampaignStore,
    account_store: AccountStore,
) -> tuple[int, int]:
    """Discover and safely arm every dated campaign with all available accounts."""
    campaigns = scan_campaign_inbox(inbox, store)
    accounts = [item for item in account_store.list() if item.status != "disconnected"]
    if not accounts:
        raise VideoClipperError("Connect at least one publishing account before starting OPUS.")
    armed = 0
    waiting = 0
    now = time.time()
    for campaign in campaigns:
        if campaign.ends_at is None:
            waiting += 1
            continue
        if campaign.ends_at <= now:
            if campaign.status != "expired":
                campaign.status = "expired"
                campaign.last_error = "The campaign end date has passed."
                campaign.updated_at = now
                store.save(campaign)
            continue
        if campaign.status == "scheduled" and campaign.opus_managed and not campaign.generation_paused:
            campaign.status = "armed"
            campaign.generation_target = max(
                campaign.generation_target or 0,
                len(campaign.clips) + 2,
            )
            campaign.progress_stage = "Inventory"
            campaign.progress_detail = "Checking the cached transcript for additional unique clips"
            campaign.updated_at = now
            store.save(campaign)
            armed += 1
            continue
        if campaign.status not in {"needs_setup", "needs_date"}:
            continue
        directory = Path(campaign.directory)
        sticker = next(
            (
                path
                for path in sorted(directory.iterdir())
                if path.is_file()
                and path.suffix.lower() in {".png", ".webp"}
                and path.resolve() != Path(campaign.source_path).resolve()
            ),
            None,
        )
        armed_campaign = arm_campaign(
            campaign.campaign_id,
            store=store,
            account_store=account_store,
            rights_confirmed=True,
            sticker_required=sticker is not None,
            uploaded_sticker=sticker,
            sticker_position="top-center",
            sticker_width_percent=30,
            sticker_opacity=1.0,
            account_ids=[item.connection_id for item in accounts],
            youtube_public_audit_approved=False,
        )
        armed_campaign.opus_managed = True
        store.save(armed_campaign)
        armed += 1
    store.set_enabled(True)
    return armed, waiting


def arm_campaign(
    campaign_id: str,
    *,
    store: CampaignStore,
    account_store: AccountStore,
    rights_confirmed: bool,
    sticker_required: bool,
    uploaded_sticker: str | Path | None,
    sticker_position: str,
    sticker_width_percent: float,
    sticker_opacity: float,
    account_ids: list[str] | None,
    youtube_public_audit_approved: bool,
) -> Campaign:
    campaign = store.get(campaign_id)
    if not rights_confirmed:
        raise VideoClipperError("Confirm that you have permission to clip and publish this campaign.")
    accounts = account_store.list()
    selected = account_ids or [account.connection_id for account in accounts]
    known = {account.connection_id for account in accounts}
    if not selected or any(identifier not in known for identifier in selected):
        raise VideoClipperError("Select at least one currently connected destination account.")
    sticker_path = None
    if sticker_required:
        if not uploaded_sticker:
            raise VideoClipperError("Upload the campaign's PNG or WebP sticker before arming it.")
        source = Path(uploaded_sticker).expanduser().resolve()
        if not source.is_file() or source.suffix.lower() not in {".png", ".webp"}:
            raise VideoClipperError("Campaign sticker must be a PNG or WebP image.")
        destination = Path(campaign.directory) / f"campaign-sticker{source.suffix.lower()}"
        if source != destination.resolve():
            shutil.copy2(source, destination)
        sticker_path = str(destination.resolve())
    StickerOptions(
        position=sticker_position,
        width_percent=float(sticker_width_percent),
        opacity=float(sticker_opacity),
    ).validate()
    campaign.rights_confirmed = True
    campaign.sticker_required = bool(sticker_required)
    campaign.sticker_path = sticker_path
    campaign.sticker_position = sticker_position
    campaign.sticker_width_percent = float(sticker_width_percent)
    campaign.sticker_opacity = float(sticker_opacity)
    campaign.account_ids = list(dict.fromkeys(selected))
    campaign.youtube_public_audit_approved = bool(youtube_public_audit_approved)
    campaign.generation_paused = False
    campaign.generation_target = max(campaign.generation_target or 0, len(campaign.clips) + 2)
    campaign.status = "armed"
    campaign.updated_at = time.time()
    campaign.last_error = None
    store.save(campaign)
    store.set_enabled(True)
    return campaign


def request_campaign_generation(
    campaign_id: str,
    additional_clips: int,
    *,
    store: CampaignStore,
) -> Campaign:
    campaign = store.get(campaign_id)
    amount = int(additional_clips)
    if not 1 <= amount <= 100:
        raise VideoClipperError("Choose between 1 and 100 additional clips.")
    if campaign.ends_at is not None and campaign.ends_at <= time.time():
        raise VideoClipperError("This campaign has already ended.")
    if not campaign.rights_confirmed:
        raise VideoClipperError("Confirm campaign rights before generating clips.")
    campaign.generation_paused = False
    campaign.generation_target = len(campaign.clips) + amount
    if campaign.status != "processing":
        campaign.status = "armed"
    campaign.progress_stage = "Requested"
    campaign.progress_detail = f"Requested {amount} additional clip(s); target total {campaign.generation_target}"
    campaign.last_error = None
    campaign.updated_at = time.time()
    store.save(campaign)
    store.set_enabled(True)
    return campaign


def stop_campaign_generation(campaign_id: str, *, store: CampaignStore) -> Campaign:
    campaign = store.get(campaign_id)
    campaign.generation_paused = True
    campaign.generation_target = len(campaign.clips)
    if campaign.status != "processing":
        campaign.status = "scheduled"
    campaign.progress_stage = "Generation paused"
    campaign.progress_detail = (
        "Clip generation is paused; existing scheduled uploads will still publish"
        if campaign.status != "processing"
        else "Stopping after the reel currently being rendered; scheduled uploads remain active"
    )
    campaign.updated_at = time.time()
    store.save(campaign)
    return campaign


def update_campaign_accounts(
    campaign_id: str,
    account_ids: list[str],
    *,
    store: CampaignStore,
    account_store: AccountStore,
    schedule_store: ScheduleStore,
    cancel_removed_pending: bool = True,
) -> Campaign:
    """Change an existing campaign's destination accounts without rebuilding its clips."""
    campaign = store.get(campaign_id)
    known = {account.connection_id for account in account_store.list()}
    selected = list(dict.fromkeys(account_ids or []))
    if not selected:
        raise VideoClipperError("Select at least one destination account for the campaign.")
    unknown = [identifier for identifier in selected if identifier not in known]
    if unknown:
        raise VideoClipperError("One or more selected accounts are no longer connected.")
    removed = set(campaign.account_ids) - set(selected)
    if cancel_removed_pending and removed:
        jobs = {job.job_id: job for job in schedule_store.list_jobs()}
        for job_id in campaign.schedule_job_ids:
            job = jobs.get(job_id)
            if job is not None and job.connection_id in removed and job.state == "scheduled":
                schedule_store.cancel(job.job_id)
    added = set(selected) - set(campaign.account_ids)
    campaign.account_ids = selected
    if added and campaign.rights_confirmed and campaign.status not in {"expired", "processing"}:
        campaign.status = "armed"
        campaign.progress_stage = "Accounts"
        campaign.progress_detail = "New destination accounts will be scheduled from the saved clip pool"
    campaign.updated_at = time.time()
    campaign.last_error = None
    store.save(campaign)
    return campaign


def _clip_text(transcript: Any, start: float, end: float) -> str:
    return " ".join(
        segment.text.strip()
        for segment in transcript.segments
        if segment.end > start and segment.start < end and segment.text.strip()
    )


def _replenish_candidate_rows(
    session: WebSession,
    rows: list[list[Any]],
    target_count: int,
) -> list[list[Any]]:
    """Append grounded fallback candidates while preserving existing candidate indexes."""
    transcript = load_transcript(session.transcript_path)
    existing = [
        ClipCandidate(
            start=float(row[2]),
            end=float(row[3]),
            duration=float(row[4]),
            reason=str(row[6]),
            transcript_text=_clip_text(transcript, float(row[2]), float(row[3])),
            profile=ContentProfile.GENERAL,
            quality_score=int(row[5]),
        )
        for row in rows
    ]
    expanded = backfill_transcript_candidates(
        transcript,
        existing,
        profile=ContentProfile.GENERAL,
        minimum_duration=20,
        maximum_duration=36,
        target_count=target_count,
    )
    known = {(round(item.start, 3), round(item.end, 3)) for item in existing}
    result = [list(row) for row in rows]
    additions = [
        item for item in expanded
        if (round(item.start, 3), round(item.end, 3)) not in known
    ]
    for candidate in additions:
        result.append([
            True,
            len(result) + 1,
            round(candidate.start, 3),
            round(candidate.end, 3),
            round(candidate.duration, 3),
            candidate.quality_score,
            candidate.reason,
        ])
    return result


def _recover_saved_transcript_analysis(
    campaign: Campaign,
    settings: Settings,
) -> tuple[WebSession, list[list[Any]]] | None:
    """Recover the durable transcript-only checkpoint left before optional multimodal work."""
    source = Path(campaign.source_path).resolve()
    pattern = f"{source.stem}-*/analysis/transcript_candidates.json"
    manifests = sorted(
        settings.output_dir.glob(f"web/{pattern}"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for manifest in manifests:
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            if Path(payload["source_path"]).resolve() != source:
                continue
            project_dir = manifest.parent.parent
            transcript_path = project_dir / "transcripts" / f"{source.stem}.json"
            transcript_payload = json.loads(transcript_path.read_text(encoding="utf-8"))
            candidates = payload.get("candidates", [])
            if not candidates:
                continue
            rows = [
                [
                    True,
                    index,
                    float(item["start"]),
                    float(item["end"]),
                    float(item["duration"]),
                    int(item["quality_score"]),
                    str(item["reason"]),
                ]
                for index, item in enumerate(candidates, start=1)
            ]
            return (
                WebSession(
                    source_path=str(source),
                    source_sha256=str(payload["source_sha256"]),
                    source_duration=float(transcript_payload["source_duration_seconds"]),
                    transcript_path=str(transcript_path.resolve()),
                    analysis_path=str(manifest.resolve()),
                    project_dir=str(project_dir.resolve()),
                ),
                rows,
            )
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            continue
    return None


def _slot_times(platform: str, day: datetime) -> list[tuple[int, int]]:
    if platform == "youtube":
        return [(18, 30), (21, 0)]
    if platform == "instagram":
        return [(19, 30)]
    by_weekday = {
        0: (17, 0),
        1: (12, 0),
        2: (17, 0),
        3: (8, 0),
        4: (17, 0),
        5: (12, 0),
        6: (10, 0),
    }
    return [by_weekday[day.weekday()]]


def next_publication_slots(
    platform: str,
    connection_id: str,
    count: int,
    existing_jobs: list[Any],
    *,
    timezone_name: str = "Africa/Lagos",
    now: float | None = None,
    not_after: float | None = None,
    weekly_slots: dict[str, list[str]] | None = None,
    daily_limit: int | None = None,
) -> list[float]:
    zone = ZoneInfo(timezone_name)
    current = datetime.fromtimestamp(time.time() if now is None else now, tz=zone)
    slots: list[float] = []
    day = current.replace(hour=0, minute=0, second=0, microsecond=0)
    maximum = DEFAULT_FREQUENCIES[platform] if daily_limit is None else int(daily_limit)
    for _ in range(90):
        active_that_day = sum(
            1
            for job in existing_jobs
            if job.platform == platform
            and job.connection_id == connection_id
            and job.state in {"scheduled", "processing", "published"}
            and datetime.fromtimestamp(job.scheduled_for, tz=zone).date() == day.date()
        )
        available = max(0, maximum - active_that_day)
        configured = weekly_slots.get(str(day.weekday()), []) if weekly_slots is not None else []
        times = (
            [tuple(int(part) for part in value.split(":")) for value in configured]
            if weekly_slots is not None else _slot_times(platform, day)
        )
        for hour, minute in times:
            candidate = day.replace(hour=hour, minute=minute)
            if not_after is not None and candidate.timestamp() > not_after:
                continue
            if candidate <= current + timedelta(minutes=5) or available <= 0:
                continue
            if any(
                job.connection_id == connection_id
                and job.state in {"scheduled", "processing", "published"}
                and abs(float(job.scheduled_for) - candidate.timestamp()) < 60
                for job in existing_jobs
            ):
                continue
            slots.append(candidate.timestamp())
            available -= 1
            if len(slots) == count:
                return slots
        day += timedelta(days=1)
    if not_after is not None:
        return slots
    raise SchedulingError("Could not find enough publication slots within the next 90 days.")


def _metadata_for_platform(
    generator: OllamaClient,
    *,
    context: str,
    platform: str,
    youtube_public: bool,
) -> PublicationMetadata:
    suggestion = suggest_metadata(generator, transcript_text=context, platform=platform)
    suggestion.privacy = (
        "public"
        if platform == "youtube" and youtube_public
        else ("SELF_ONLY" if platform == "tiktok" else "private")
    )
    # Autonomous TikTok exports remain official drafts so the creator retains the
    # platform-required final review/consent step.
    suggestion.force_draft = platform == "tiktok"
    return suggestion


def process_campaign(
    campaign: Campaign,
    *,
    store: CampaignStore,
    account_store: AccountStore,
    schedule_store: ScheduleStore,
    settings: Settings,
) -> Campaign:
    if campaign.status != "armed":
        return campaign
    current = time.time()
    if campaign.ends_at is not None and campaign.ends_at <= current:
        campaign.status = "expired"
        campaign.last_error = "The campaign end date has passed."
        campaign.updated_at = current
        store.save(campaign)
        return campaign
    campaign.status = "processing"
    campaign.updated_at = current
    campaign.progress_percent = 1.0
    campaign.progress_stage = "Starting"
    campaign.progress_detail = "Preparing the campaign source"
    store.save(campaign)
    last_progress = {"percent": -1, "stage": "", "saved_at": 0.0}

    def save_progress(percent: float, detail: str) -> None:
        bounded = max(0.0, min(100.0, float(percent)))
        stage = detail.split(" ", 1)[0].strip().title() or "Processing"
        now = time.time()
        rounded = int(bounded)
        if (
            rounded == last_progress["percent"]
            and stage == last_progress["stage"]
            and now - last_progress["saved_at"] < 3
        ):
            return
        campaign.progress_percent = bounded
        campaign.progress_stage = stage
        campaign.progress_detail = detail
        campaign.updated_at = now
        store.save(campaign)
        last_progress.update(percent=rounded, stage=stage, saved_at=now)
    try:
        accounts_by_id = {account.connection_id: account for account in account_store.list()}
        accounts = [accounts_by_id[item] for item in campaign.account_ids if item in accounts_by_id]
        if not accounts:
            raise VideoClipperError("No selected campaign accounts remain connected.")
        plans = {
            account.connection_id: (
                schedule_store.account_plan(account.connection_id, account.platform)
                if hasattr(schedule_store, "account_plan") else None
            )
            for account in accounts
        }
        active_accounts = [
            account for account in accounts
            if plans[account.connection_id] is None or plans[account.connection_id].enabled
        ]
        if not active_accounts:
            campaign.status = "scheduled"
            campaign.progress_percent = 100
            campaign.progress_stage = "Paused"
            campaign.progress_detail = "Every assigned account is paused"
            campaign.updated_at = time.time()
            store.save(campaign)
            return campaign
        remaining_days = 5
        if campaign.ends_at is not None:
            remaining_days = max(1, int((campaign.ends_at - current) / 86400) + 1)
        maximum_daily_need = max(
            (
                plans[account.connection_id].max_per_day
                if plans[account.connection_id] is not None
                else DEFAULT_FREQUENCIES[account.platform]
            )
            for account in active_accounts
        )
        candidate_limit = min(100, max(10, remaining_days * maximum_daily_need))
        if campaign.analysis_session and campaign.candidate_rows:
            session = WebSession.from_dict(campaign.analysis_session)
            rows = [list(row) for row in campaign.candidate_rows]
            save_progress(68, "Cached Reusing saved transcript and candidate analysis")
        else:
            save_progress(3, "Validating Inspecting the source video")
            recovered = _recover_saved_transcript_analysis(campaign, settings)
            if recovered is not None:
                session, rows = recovered
                save_progress(68, "Cached Recovered saved transcript candidate analysis")
            else:
                session, rows, _exports, _status = analyze_video_for_web(
                    campaign.source_path,
                    profile="auto",
                    minimum_duration=20,
                    maximum_duration=36,
                    maximum_clips=candidate_limit,
                    transcription_model="tiny",
                    transcript_formats=["json", "srt"],
                    use_multimodal=False,
                    settings=settings,
                    progress=lambda fraction, message: save_progress(
                        5 + float(fraction) * 60,
                        message,
                    ),
                )

        save_progress(70, "Inventory Expanding sparse results with grounded transcript passages")
        rows = _replenish_candidate_rows(session, rows, candidate_limit)
        if not rows:
            raise VideoClipperError("The transcript did not contain any duration-valid clip passages.")
        campaign.analysis_session = session.to_dict()
        campaign.candidate_rows = rows
        campaign.progress_percent = 71
        campaign.progress_stage = "Inventory"
        campaign.progress_detail = f"{len(rows)} unique candidate(s) saved for gradual rendering"
        campaign.updated_at = time.time()
        store.save(campaign)

        final_clips = [Path(path) for path in campaign.clips]
        contexts = list(campaign.clip_contexts)
        if (
            any(not path.is_file() for path in final_clips)
            or len(final_clips) != len(contexts)
            or len(final_clips) > len(rows)
        ):
            raise VideoClipperError("The saved OPUS clip pool is incomplete; re-add the campaign.")
        rendered_new = 0
        render_limit = min(
            len(rows),
            campaign.generation_target if campaign.generation_target is not None else len(rows),
        )
        # Render one new reel per fair campaign turn. This keeps the dashboard
        # responsive and lets multiple campaigns alternate instead of blocking for hours.
        if not campaign.generation_paused and len(final_clips) < render_limit:
            candidate_index = len(final_clips) + 1
            save_progress(
                72,
                f"Rendering Creating inventory reel {candidate_index} of {len(rows)}",
            )
            gallery, _downloads, _message = generate_reviewed_clips(
                session.to_dict(), rows,
                output_mode="Original + blurred background", quality="medium",
                font_size=72, placement="bottom", outline=5,
                subtitle_background=False, margin_vertical=360,
                word_highlight=True, highlight_color="#FFD400", words_per_caption=3,
                candidate_index=candidate_index, settings=settings,
                progress=lambda fraction, message: save_progress(
                    72 + float(fraction) * 13,
                    message,
                ),
            )
            verticals = [Path(path) for path, label in gallery if "blurred background" in label]
            if len(verticals) != 1:
                raise VideoClipperError("Autonomous formatting did not produce exactly one inventory reel.")
            clip = verticals[0]
            if campaign.sticker_required:
                destination = clip.with_name(f"{clip.stem}_campaign_sticker.mp4")
                clip = apply_sticker(
                    clip, campaign.sticker_path or "", destination,
                    options=StickerOptions(
                        position=campaign.sticker_position,
                        width_percent=campaign.sticker_width_percent,
                        opacity=campaign.sticker_opacity,
                    ),
                    ffmpeg_binary=settings.ffmpeg_binary,
                    ffprobe_binary=settings.ffprobe_binary,
                    overwrite=True,
                )
            transcript = load_transcript(session.transcript_path)
            row = rows[candidate_index - 1]
            final_clips.append(clip)
            contexts.append(_clip_text(transcript, float(row[2]), float(row[3])))
            campaign.clips = [str(path) for path in final_clips]
            campaign.clip_contexts = contexts
            rendered_new = 1
            campaign.progress_percent = 85
            campaign.progress_stage = "Metadata"
            campaign.progress_detail = f"Inventory reel {candidate_index} ready; generating its publishing plan"
            campaign.updated_at = time.time()
            store.save(campaign)
        save_progress(86, "Metadata Checking the local writing model")
        generator = OllamaClient(model=settings.ollama_model, base_url=settings.ollama_base_url)
        generator.ensure_ready()
        existing = schedule_store.list_jobs()
        scheduled_ids: list[str] = list(campaign.schedule_job_ids)
        scheduled_new = 0
        for account in active_accounts:
            save_progress(
                88 + (scheduled_new / max(1, len(accounts))) * 10,
                f"Scheduling Planning {account.platform.title()} for {account.display_name}",
            )
            pending: list[tuple[Path, str]] = []
            for clip, context in zip(final_clips, contexts, strict=True):
                resolved_clip = clip.resolve()
                prior = next(
                    (
                        job
                        for job in existing
                        if job.connection_id == account.connection_id
                        and Path(job.video_path).resolve() == resolved_clip
                        and job.state in {"scheduled", "processing", "published"}
                    ),
                    None,
                )
                if prior is not None:
                    if prior.job_id not in scheduled_ids:
                        scheduled_ids.append(prior.job_id)
                    continue
                pending.append((clip, context))
            # One clip per account per turn keeps multiple live campaigns fairly interleaved.
            pending = pending[:1]
            plan = plans[account.connection_id]
            slots = next_publication_slots(
                account.platform,
                account.connection_id,
                len(pending),
                existing,
                timezone_name=plan.timezone_name if plan is not None else "Africa/Lagos",
                not_after=campaign.ends_at,
                weekly_slots=plan.weekly_slots if plan is not None else None,
                daily_limit=plan.max_per_day if plan is not None else None,
            ) if pending else []
            for (clip, context), scheduled_for in zip(pending, slots, strict=True):
                metadata = _metadata_for_platform(
                    generator,
                    context=f"Campaign: {campaign.name}\n{context}",
                    platform=account.platform,
                    youtube_public=campaign.youtube_public_audit_approved,
                )
                job = schedule_publication(
                    clip,
                    account,
                    metadata,
                    scheduled_for=scheduled_for,
                    timezone_name=plan.timezone_name if plan is not None else "Africa/Lagos",
                    queue_name="autonomous",
                    approved=True,
                    store=schedule_store,
                    ffprobe_binary=settings.ffprobe_binary,
                )
                existing.append(job)
                scheduled_ids.append(job.job_id)
                scheduled_new += 1
                campaign.schedule_job_ids = list(scheduled_ids)
                campaign.updated_at = time.time()
                store.save(campaign)
        campaign.schedule_job_ids = list(scheduled_ids)
        remaining_scheduling = any(
            not any(
                job.connection_id == account.connection_id
                and Path(job.video_path).resolve() == clip.resolve()
                and job.state in {"scheduled", "processing", "published"}
                for job in existing
            )
            for account in active_accounts
            for clip in final_clips
        )
        remaining_inventory = (
            not campaign.generation_paused and len(final_clips) < render_limit
        )
        remaining = remaining_scheduling or remaining_inventory
        campaign.status = "armed" if remaining and (scheduled_new or rendered_new) else "scheduled"
        campaign.last_processed_at = time.time()
        campaign.updated_at = time.time()
        campaign.progress_percent = 100.0
        campaign.progress_stage = "Queued"
        campaign.progress_detail = (
            "Calendar filled; OPUS will return for the next fair scheduling turn"
            if campaign.status == "armed"
            else (
                "Generation target reached; existing uploads remain on the calendar"
                if campaign.generation_paused or len(final_clips) >= render_limit
                else "All available unique clips are represented on the calendar"
            )
        )
        campaign.last_error = None if scheduled_new or rendered_new or not remaining else (
            "No publication slot remains before this campaign's end date."
        )
    except Exception as exc:
        campaign.status = "failed"
        campaign.last_error = str(exc)
        campaign.progress_stage = "Failed"
        campaign.progress_detail = str(exc)
        campaign.updated_at = time.time()
        LOGGER.exception("operation=autonomous_campaign campaign=%s error=%s", campaign.name, exc)
    store.save(campaign)
    return campaign


def update_campaign_results(store: CampaignStore, schedule_store: ScheduleStore) -> None:
    jobs = {job.job_id: job for job in schedule_store.list_jobs()}
    for campaign in store.list():
        if campaign.ends_at is not None and campaign.ends_at <= time.time():
            campaign.status = "expired"
        if not campaign.schedule_job_ids:
            if campaign.status == "expired":
                campaign.updated_at = time.time()
                store.save(campaign)
            continue
        selected = [jobs[item] for item in campaign.schedule_job_ids if item in jobs]
        campaign.published_links = list(
            dict.fromkeys(job.remote_url for job in selected if job.remote_url)
        )
        terminal = {"published", "failed", "cancelled"}
        if selected and all(job.state in terminal for job in selected) and not campaign.opus_managed:
            campaign.status = "completed" if any(job.state == "published" for job in selected) else "failed"
            failures = [job.last_error for job in selected if job.state == "failed" and job.last_error]
            campaign.last_error = "; ".join(failures) if failures else None
        campaign.updated_at = time.time()
        store.save(campaign)


class AutomationWorker:
    def __init__(
        self,
        inbox: Path,
        store: CampaignStore,
        account_store: AccountStore,
        schedule_store: ScheduleStore,
        settings: Settings,
        *,
        poll_interval: float = 20.0,
    ) -> None:
        self.inbox = inbox
        self.store = store
        self.account_store = account_store
        self.schedule_store = schedule_store
        self.settings = settings
        self.poll_interval = poll_interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        recovered = self.store.recover_interrupted()
        if recovered:
            LOGGER.warning("operation=automation_recover campaigns=%s", recovered)
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="campaign-automation", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                scan_campaign_inbox(self.inbox, self.store)
                update_campaign_results(self.store, self.schedule_store)
                if self.store.enabled():
                    ready = [item for item in self.store.list() if item.status == "armed"]
                    campaign = min(
                        ready,
                        key=lambda item: (item.last_processed_at, item.created_at),
                        default=None,
                    )
                    if campaign is not None:
                        process_campaign(
                            campaign,
                            store=self.store,
                            account_store=self.account_store,
                            schedule_store=self.schedule_store,
                            settings=self.settings,
                        )
            except Exception as exc:
                LOGGER.exception("operation=automation_tick error=%s", exc)
            self._stop.wait(self.poll_interval)
