"""Durable publication queues and a small always-on background worker."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .account_models import ConnectedAccount
from .account_store import AccountStore
from .errors import VideoClipperError
from .publishing import PublicationLedger, PublishingError, publish_video, validate_video
from .publishing_models import PublicationMetadata, PublicationResult
from .scheduling_models import AccountSchedulePlan, QueuePolicy, ScheduledPublication
from .video import inspect_video


class SchedulingError(VideoClipperError):
    pass


DEFAULT_FREQUENCIES = {"youtube": 2, "tiktok": 1, "instagram": 1}
DEFAULT_WEEKLY_SLOTS = {
    "youtube": {day: ["18:30", "21:00"] for day in range(7)},
    "instagram": {day: ["19:30"] for day in range(7)},
    "tiktok": {
        0: ["17:00"], 1: ["12:00"], 2: ["17:00"], 3: ["08:00"],
        4: ["17:00"], 5: ["12:00"], 6: ["10:00"],
    },
}
_STORE_LOCK = threading.RLock()
LOGGER = logging.getLogger(__name__)


def default_account_plan(connection_id: str, platform: str) -> AccountSchedulePlan:
    slots = DEFAULT_WEEKLY_SLOTS.get(platform, {day: ["18:00"] for day in range(7)})
    return AccountSchedulePlan(
        connection_id=connection_id,
        platform=platform,
        max_per_day=DEFAULT_FREQUENCIES.get(platform, 1),
        weekly_slots={str(day): list(values) for day, values in slots.items()},
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _metadata_dict(metadata: PublicationMetadata) -> dict[str, Any]:
    return {
        "title": metadata.title,
        "description": metadata.description,
        "caption": metadata.caption,
        "hashtags": list(metadata.hashtags),
        "privacy": metadata.privacy,
        "share_to_feed": metadata.share_to_feed,
        "force_draft": metadata.force_draft,
    }


def _metadata(value: dict[str, Any]) -> PublicationMetadata:
    return PublicationMetadata(
        title=str(value.get("title", "")),
        description=str(value.get("description", "")),
        caption=str(value.get("caption", "")),
        hashtags=[str(tag) for tag in value.get("hashtags", [])],
        privacy=str(value.get("privacy", "private")),
        share_to_feed=bool(value.get("share_to_feed", True)),
        force_draft=bool(value.get("force_draft", False)),
    )


class ScheduleStore:
    """Atomic JSON storage for jobs and per-queue daily frequency limits."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> tuple[list[ScheduledPublication], list[QueuePolicy], list[AccountSchedulePlan]]:
        if not self.path.exists():
            policies = [QueuePolicy("default", platform, maximum) for platform, maximum in DEFAULT_FREQUENCIES.items()]
            return [], policies, []
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            jobs = [ScheduledPublication.from_dict(item) for item in payload.get("jobs", [])]
            policies = [QueuePolicy.from_dict(item) for item in payload.get("policies", [])]
            plans = [AccountSchedulePlan.from_dict(item) for item in payload.get("account_plans", [])]
            return jobs, policies, plans
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise SchedulingError(f"Schedule store is invalid: {self.path}") from exc

    def _write(
        self,
        jobs: list[ScheduledPublication],
        policies: list[QueuePolicy],
        plans: list[AccountSchedulePlan],
    ) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(
            f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        temporary.write_text(
            json.dumps(
                {
                    "version": 1,
                    "jobs": [job.to_dict() for job in jobs],
                    "policies": [policy.to_dict() for policy in policies],
                    "account_plans": [plan.to_dict() for plan in plans],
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

    def list_jobs(self) -> list[ScheduledPublication]:
        with _STORE_LOCK:
            jobs, _, _ = self._read()
            return sorted(jobs, key=lambda item: (item.scheduled_for, item.created_at))

    def policies(self) -> list[QueuePolicy]:
        with _STORE_LOCK:
            _, policies, _ = self._read()
            return sorted(policies, key=lambda item: (item.platform, item.queue_name))

    def policy_for(self, platform: str, queue_name: str) -> QueuePolicy:
        policies = self.policies()
        return next(
            (
                item
                for item in policies
                if item.platform == platform and item.queue_name == queue_name
            ),
            QueuePolicy(queue_name, platform, DEFAULT_FREQUENCIES.get(platform, 1)),
        )

    def set_policy(self, platform: str, queue_name: str, max_per_day: int) -> QueuePolicy:
        if platform not in DEFAULT_FREQUENCIES:
            raise SchedulingError(f"Unsupported scheduling platform: {platform}")
        queue_name = queue_name.strip()
        if not queue_name:
            raise SchedulingError("Queue name cannot be empty.")
        if not 1 <= int(max_per_day) <= 100:
            raise SchedulingError("Publication frequency must be between 1 and 100 posts per day.")
        policy = QueuePolicy(queue_name, platform, int(max_per_day))
        with _STORE_LOCK:
            jobs, policies, plans = self._read()
            policies = [
                item
                for item in policies
                if not (item.platform == platform and item.queue_name == queue_name)
            ]
            policies.append(policy)
            self._write(jobs, policies, plans)
        return policy

    def account_plans(self) -> list[AccountSchedulePlan]:
        with _STORE_LOCK:
            _, _, plans = self._read()
            return sorted(plans, key=lambda item: (item.platform, item.connection_id))

    def account_plan(self, connection_id: str, platform: str) -> AccountSchedulePlan:
        plan = next(
            (item for item in self.account_plans() if item.connection_id == connection_id),
            None,
        )
        if plan is not None:
            return plan
        return default_account_plan(connection_id, platform)

    def save_account_plan(self, plan: AccountSchedulePlan) -> AccountSchedulePlan:
        if plan.platform not in DEFAULT_FREQUENCIES:
            raise SchedulingError(f"Unsupported scheduling platform: {plan.platform}")
        if not 1 <= int(plan.max_per_day) <= 100:
            raise SchedulingError("Daily account limit must be between 1 and 100.")
        if plan.missed_upload_policy not in {"upload_now", "next_slot", "spread"}:
            raise SchedulingError("Choose a valid missed-upload policy.")
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(plan.timezone_name)
        except (KeyError, ValueError) as exc:
            raise SchedulingError(f"Unknown timezone: {plan.timezone_name}") from exc
        normalized: dict[str, list[str]] = {}
        for day in range(7):
            values = list(plan.weekly_slots.get(str(day), []))
            parsed: list[str] = []
            for value in values:
                try:
                    hour, minute = (int(part) for part in value.strip().split(":"))
                except (TypeError, ValueError) as exc:
                    raise SchedulingError(f"Invalid time '{value}'. Use HH:MM.") from exc
                if not 0 <= hour <= 23 or not 0 <= minute <= 59:
                    raise SchedulingError(f"Invalid time '{value}'. Use HH:MM.")
                parsed.append(f"{hour:02d}:{minute:02d}")
            normalized[str(day)] = sorted(dict.fromkeys(parsed))
        if plan.enabled and not any(normalized.values()):
            raise SchedulingError("An enabled account schedule needs at least one weekly time.")
        plan.weekly_slots = normalized
        plan.max_per_day = int(plan.max_per_day)
        with _STORE_LOCK:
            jobs, policies, plans = self._read()
            plans = [item for item in plans if item.connection_id != plan.connection_id]
            plans.append(plan)
            self._write(jobs, policies, plans)
        return plan

    def add(self, job: ScheduledPublication) -> None:
        with _STORE_LOCK:
            jobs, policies, plans = self._read()
            jobs.append(job)
            self._write(jobs, policies, plans)

    def save(self, job: ScheduledPublication) -> None:
        with _STORE_LOCK:
            jobs, policies, plans = self._read()
            if not any(item.job_id == job.job_id for item in jobs):
                raise SchedulingError(f"Unknown scheduled job: {job.job_id}")
            jobs = [job if item.job_id == job.job_id else item for item in jobs]
            self._write(jobs, policies, plans)

    def cancel(self, job_id: str, *, now: float | None = None) -> ScheduledPublication:
        current = time.time() if now is None else now
        with _STORE_LOCK:
            jobs, policies, plans = self._read()
            job = next((item for item in jobs if item.job_id == job_id), None)
            if job is None:
                raise SchedulingError(f"Unknown scheduled job: {job_id}")
            if job.state != "scheduled":
                raise SchedulingError("Only pending scheduled publications can be cancelled.")
            job.state = "cancelled"
            job.updated_at = current
            job.history.append({"at": current, "state": "cancelled"})
            self._write(jobs, policies, plans)
            return job

    def reschedule(
        self,
        job_id: str,
        scheduled_for: float,
        timezone_name: str,
        *,
        now: float | None = None,
    ) -> ScheduledPublication:
        current = time.time() if now is None else now
        if scheduled_for <= current:
            raise SchedulingError("Choose a reschedule time in the future.")
        with _STORE_LOCK:
            jobs, policies, plans = self._read()
            job = next((item for item in jobs if item.job_id == job_id), None)
            if job is None:
                raise SchedulingError(f"Unknown scheduled job: {job_id}")
            if job.state != "scheduled":
                raise SchedulingError("Only pending scheduled publications can be rescheduled.")
            account_plan = next((item for item in plans if item.connection_id == job.connection_id), None)
            policy = next(
                (
                    item for item in policies
                    if item.platform == job.platform and item.queue_name == job.queue_name
                ),
                QueuePolicy(job.queue_name, job.platform, DEFAULT_FREQUENCIES[job.platform]),
            )
            target_day = _local_day(scheduled_for, timezone_name)
            same_day = sum(
                1 for item in jobs
                if item.job_id != job.job_id
                and item.platform == job.platform
                and item.connection_id == job.connection_id
                and item.queue_name == job.queue_name
                and item.state in {"scheduled", "processing", "published"}
                and _local_day(item.scheduled_for, item.timezone_name) == target_day
            )
            maximum = (
                account_plan.max_per_day
                if account_plan and job.queue_name == "autonomous"
                else policy.max_per_day
            )
            if same_day >= maximum:
                raise SchedulingError(
                    f"Queue '{job.queue_name}' already has its {maximum} allowed "
                    f"{job.platform.title()} publication(s) for {target_day}."
                )
            if any(
                item.job_id != job.job_id
                and item.connection_id == job.connection_id
                and item.state in {"scheduled", "processing", "published"}
                and abs(float(item.scheduled_for) - float(scheduled_for)) < 60
                for item in jobs
            ):
                raise SchedulingError("That account already has an upload at this exact time.")
            previous = job.scheduled_for
            job.scheduled_for = float(scheduled_for)
            job.timezone_name = timezone_name
            job.next_attempt_at = float(scheduled_for)
            job.updated_at = current
            job.history.append(
                {"at": current, "state": "scheduled", "rescheduled_from": previous}
            )
            self._write(jobs, policies, plans)
            return job

    def release_now(self, job_id: str, *, now: float | None = None) -> ScheduledPublication:
        """Make a pending job immediately claimable without bypassing the publisher worker."""
        current = time.time() if now is None else now
        with _STORE_LOCK:
            jobs, policies, plans = self._read()
            job = next((item for item in jobs if item.job_id == job_id), None)
            if job is None:
                raise SchedulingError(f"Unknown scheduled job: {job_id}")
            if job.state != "scheduled":
                raise SchedulingError("Only a pending scheduled upload can be published now.")
            previous = job.scheduled_for
            job.scheduled_for = current
            job.next_attempt_at = current
            job.updated_at = current
            job.history.append({
                "at": current,
                "state": "scheduled",
                "publish_now": True,
                "rescheduled_from": previous,
            })
            self._write(jobs, policies, plans)
            return job

    def move_to_next_preferred_slot(
        self,
        job_id: str,
        *,
        now: float | None = None,
    ) -> ScheduledPublication:
        current = time.time() if now is None else now
        jobs = self.list_jobs()
        job = next((item for item in jobs if item.job_id == job_id), None)
        if job is None:
            raise SchedulingError(f"Unknown scheduled job: {job_id}")
        if job.state != "scheduled":
            raise SchedulingError("Only a pending scheduled upload can be moved.")
        plan = self.account_plan(job.connection_id, job.platform)
        candidate = _next_plan_slot(plan, current + 300)
        # Skip full days for this account while preserving its configured times.
        for _ in range(100):
            try:
                return self.reschedule(job_id, candidate, plan.timezone_name, now=current)
            except SchedulingError as exc:
                if "already has" not in str(exc):
                    raise
                candidate = _next_plan_slot(plan, candidate + 60)
        raise SchedulingError("Could not find an available preferred slot.")

    def rebalance_collisions(self, *, now: float | None = None) -> int:
        """Move duplicate pending account timestamps to later preferred slots."""
        current = time.time() if now is None else now
        seen: set[tuple[str, int]] = set()
        moved = 0
        for job in self.list_jobs():
            if job.state != "scheduled":
                continue
            key = (job.connection_id, round(job.scheduled_for / 60))
            if key not in seen:
                seen.add(key)
                continue
            plan = self.account_plan(job.connection_id, job.platform)
            candidate = _next_plan_slot(plan, max(current + 300, job.scheduled_for + 60))
            for _ in range(100):
                try:
                    changed = self.reschedule(job.job_id, candidate, plan.timezone_name, now=current)
                    seen.add((changed.connection_id, round(changed.scheduled_for / 60)))
                    moved += 1
                    break
                except SchedulingError as exc:
                    if "already has" not in str(exc):
                        raise
                    candidate = _next_plan_slot(plan, candidate + 60)
        return moved

    def claim_due(self, *, now: float | None = None, limit: int = 10) -> list[ScheduledPublication]:
        current = time.time() if now is None else now
        claimed: list[ScheduledPublication] = []
        with _STORE_LOCK:
            jobs, policies, plans = self._read()
            changed = False
            # Apply each account's catch-up rule only when a job is genuinely late.
            overdue = [
                job for job in jobs
                if job.state == "scheduled" and job.queue_name == "autonomous"
                and (job.next_attempt_at if job.next_attempt_at is not None else job.scheduled_for) <= current - 600
            ]
            by_account: dict[str, list[ScheduledPublication]] = {}
            for job in overdue:
                by_account.setdefault(job.connection_id, []).append(job)
            for connection_id, account_jobs in by_account.items():
                platform = account_jobs[0].platform
                plan = next(
                    (item for item in plans if item.connection_id == connection_id),
                    default_account_plan(connection_id, platform),
                )
                policy = plan.missed_upload_policy
                ordered = sorted(account_jobs, key=lambda item: item.scheduled_for)
                if policy == "spread":
                    for index, job in enumerate(ordered):
                        job.next_attempt_at = current + index * 900
                        job.history.append({"at": current, "state": "scheduled", "catch_up": "spread"})
                        changed = True
                elif policy == "next_slot":
                    cursor = current
                    for job in ordered:
                        cursor = _next_plan_slot(plan, cursor + 60)
                        job.scheduled_for = cursor
                        job.next_attempt_at = cursor
                        job.timezone_name = plan.timezone_name
                        job.history.append({"at": current, "state": "scheduled", "catch_up": "next_slot"})
                        changed = True
            for job in sorted(jobs, key=lambda item: item.scheduled_for):
                due_at = job.next_attempt_at if job.next_attempt_at is not None else job.scheduled_for
                plan = next((item for item in plans if item.connection_id == job.connection_id), None)
                if job.queue_name == "autonomous" and plan is not None and not plan.enabled:
                    continue
                if job.state == "scheduled" and due_at <= current and len(claimed) < limit:
                    job.state = "processing"
                    job.attempts += 1
                    job.processing_started_at = current
                    job.updated_at = current
                    job.history.append(
                        {"at": current, "state": "processing", "attempt": job.attempts}
                    )
                    claimed.append(job)
                    changed = True
            if changed:
                self._write(jobs, policies, plans)
        return claimed

    def recover_stale(self, *, now: float | None = None, stale_after: float = 900) -> int:
        current = time.time() if now is None else now
        recovered = 0
        with _STORE_LOCK:
            jobs, policies, plans = self._read()
            for job in jobs:
                if (
                    job.state == "processing"
                    and job.processing_started_at is not None
                    and job.processing_started_at <= current - stale_after
                ):
                    job.state = "scheduled"
                    job.next_attempt_at = current
                    job.updated_at = current
                    job.last_error = "Recovered after the previous worker stopped during processing."
                    job.history.append({"at": current, "state": "scheduled", "recovered": True})
                    recovered += 1
            if recovered:
                self._write(jobs, policies, plans)
        return recovered


def _next_plan_slot(plan: AccountSchedulePlan, after: float) -> float:
    from zoneinfo import ZoneInfo

    zone = ZoneInfo(plan.timezone_name)
    current = datetime.fromtimestamp(after, tz=zone)
    for offset in range(15):
        day = (current + timedelta(days=offset)).replace(second=0, microsecond=0)
        for value in plan.weekly_slots.get(str(day.weekday()), []):
            hour, minute = (int(part) for part in value.split(":"))
            candidate = day.replace(hour=hour, minute=minute)
            if candidate.timestamp() >= after:
                return candidate.timestamp()
    raise SchedulingError("No enabled publication time exists in the next two weeks.")


def _local_day(timestamp: float, timezone_name: str) -> str:
    try:
        from zoneinfo import ZoneInfo

        zone = ZoneInfo(timezone_name)
    except (KeyError, ValueError):
        zone = datetime.now().astimezone().tzinfo
    return datetime.fromtimestamp(timestamp, tz=zone).date().isoformat()


def schedule_publication(
    video_path: str | Path,
    account: ConnectedAccount,
    metadata: PublicationMetadata,
    *,
    scheduled_for: float,
    timezone_name: str,
    queue_name: str,
    approved: bool,
    store: ScheduleStore,
    ffprobe_binary: str = "ffprobe",
    max_attempts: int = 3,
    now: float | None = None,
) -> ScheduledPublication:
    current = time.time() if now is None else now
    if not approved:
        raise SchedulingError("Scheduling requires explicit approval of the exact clip and metadata.")
    path = Path(video_path).expanduser().resolve()
    if not path.is_file():
        raise SchedulingError(f"Video does not exist: {path}")
    if scheduled_for <= current:
        raise SchedulingError("Choose a publication time in the future.")
    queue_name = queue_name.strip() or "default"
    if not 1 <= int(max_attempts) <= 10:
        raise SchedulingError("Retry attempts must be between 1 and 10.")
    validate_video(account.platform, inspect_video(path, ffprobe_binary), metadata)
    source_hash = _sha256(path)
    jobs = store.list_jobs()
    duplicate = next(
        (
            item
            for item in jobs
            if item.connection_id == account.connection_id
            and item.source_sha256 == source_hash
            and item.state in {"scheduled", "processing", "published"}
        ),
        None,
    )
    if duplicate:
        raise SchedulingError(
            f"This clip already has an active or completed job ({duplicate.job_id})."
        )
    account_plan = store.account_plan(account.connection_id, account.platform)
    if queue_name == "autonomous" and not account_plan.enabled:
        raise SchedulingError(f"Autonomous publishing is paused for {account.display_name}.")
    policy = store.policy_for(account.platform, queue_name)
    maximum = account_plan.max_per_day if queue_name == "autonomous" else policy.max_per_day
    target_day = _local_day(scheduled_for, timezone_name)
    same_day = sum(
        1
        for item in jobs
        if item.platform == account.platform
        and item.connection_id == account.connection_id
        and item.queue_name == queue_name
        and item.state in {"scheduled", "processing", "published"}
        and _local_day(item.scheduled_for, item.timezone_name) == target_day
    )
    if same_day >= maximum:
        raise SchedulingError(
            f"Queue '{queue_name}' already has its {maximum} allowed "
            f"{account.platform.title()} publication(s) for {target_day}."
        )
    if any(
        item.connection_id == account.connection_id
        and item.state in {"scheduled", "processing", "published"}
        and abs(float(item.scheduled_for) - float(scheduled_for)) < 60
        for item in jobs
    ):
        raise SchedulingError("That account already has an upload at this exact time.")
    job = ScheduledPublication(
        job_id=str(uuid.uuid4()),
        video_path=str(path),
        source_sha256=source_hash,
        connection_id=account.connection_id,
        platform=account.platform,
        queue_name=queue_name,
        scheduled_for=float(scheduled_for),
        timezone_name=timezone_name,
        metadata=_metadata_dict(metadata),
        max_attempts=int(max_attempts),
        next_attempt_at=float(scheduled_for),
        created_at=current,
        updated_at=current,
        history=[{"at": current, "state": "scheduled"}],
    )
    store.add(job)
    return job


def _retryable(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(
        marker in message
        for marker in (
            "network request failed",
            "timed out",
            "timeout",
            "http 429",
            "http 500",
            "http 502",
            "http 503",
            "http 504",
            "retry after",
        )
    )


def run_due_jobs(
    store: ScheduleStore,
    account_store: AccountStore,
    ledger: PublicationLedger,
    *,
    ffprobe_binary: str = "ffprobe",
    now: float | None = None,
    retry_backoff_base: float = 60.0,
    publish: Callable[..., PublicationResult] = publish_video,
) -> list[ScheduledPublication]:
    current = time.time() if now is None else now
    completed: list[ScheduledPublication] = []
    accounts = {item.connection_id: item for item in account_store.list()}
    for job in store.claim_due(now=current):
        account = accounts.get(job.connection_id)
        try:
            if account is None:
                raise SchedulingError("The destination account is no longer connected.")
            existing = ledger.find_duplicate(Path(job.video_path), account)
            if existing is not None:
                result = existing
            else:
                result = publish(
                    job.video_path,
                    account,
                    _metadata(job.metadata),
                    approved=True,
                    account_store=account_store,
                    ledger=ledger,
                    ffprobe_binary=ffprobe_binary,
                    allow_duplicate=False,
                )
            job.state = "published"
            job.publication_id = result.publication_id
            job.remote_id = result.remote_id
            job.remote_url = result.remote_url
            platform_visibility = (
                result.details.get("status", {}).get("privacyStatus")
                if isinstance(result.details.get("status"), dict)
                else None
            )
            job.remote_visibility = str(
                platform_visibility
                or result.metadata.get("privacy")
                or ("draft / creator review" if result.workflow == "draft" else "published")
            )
            job.visibility_checked_at = current
            job.last_error = None
            job.next_attempt_at = None
            job.updated_at = current
            job.history.append({"at": current, "state": "published", "remote_id": result.remote_id})
        except (VideoClipperError, OSError, ValueError, TypeError) as exc:
            job.last_error = str(exc)
            job.updated_at = current
            if _retryable(exc) and job.attempts < job.max_attempts:
                delay = min(3600.0, retry_backoff_base * (2 ** (job.attempts - 1)))
                job.state = "scheduled"
                job.next_attempt_at = current + delay
                job.history.append(
                    {"at": current, "state": "scheduled", "retry_in_seconds": delay}
                )
            else:
                job.state = "failed"
                job.next_attempt_at = None
                job.history.append({"at": current, "state": "failed", "error": str(exc)})
        store.save(job)
        completed.append(job)
    return completed


class SchedulerWorker:
    """Process due jobs while the local application remains running."""

    def __init__(
        self,
        store: ScheduleStore,
        account_store: AccountStore,
        ledger: PublicationLedger,
        *,
        ffprobe_binary: str = "ffprobe",
        poll_interval: float = 15.0,
    ) -> None:
        self.store = store
        self.account_store = account_store
        self.ledger = ledger
        self.ffprobe_binary = ffprobe_binary
        self.poll_interval = poll_interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.store.rebalance_collisions()
        self.store.recover_stale()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="publication-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=max(2.0, self.poll_interval + 1))

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                run_due_jobs(
                    self.store,
                    self.account_store,
                    self.ledger,
                    ffprobe_binary=self.ffprobe_binary,
                )
            except Exception as exc:
                # A corrupt job must not permanently kill the always-on worker.
                LOGGER.exception("operation=scheduler_tick error=%s", exc)
            self._stop.wait(self.poll_interval)
