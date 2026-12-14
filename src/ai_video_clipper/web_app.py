"""Local Gradio interface for the complete review-first clipping workflow."""

from __future__ import annotations

from datetime import datetime, timedelta
import html
from pathlib import Path
from typing import Any

from .account_store import AccountStore
from .accounts import account_status, connect_account, disconnect_account, refresh_account
from .automation import (
    AutomationWorker,
    CampaignStore,
    archive_campaign,
    arm_campaign,
    scan_campaign_inbox,
    request_campaign_generation,
    start_opus,
    stop_campaign_generation,
    update_campaign_accounts,
)
from .backups import BackupManager, BackupWorker
from .config import Settings
from .errors import VideoClipperError
from .ollama_client import OllamaClient
from .profiles import profile_values
from .publishing import (
    PublicationLedger,
    PublishingError,
    fetch_publication_visibility,
    publish_video,
    suggest_metadata,
)
from .publishing_models import PublicationMetadata
from .scheduler import ScheduleStore, SchedulerWorker, SchedulingError, schedule_publication
from .scheduling_models import AccountSchedulePlan
from .web_workflow import (
    CANDIDATE_HEADERS,
    OUTPUT_MODES,
    WebSession,
    analyze_video_for_web,
    candidate_editor_values,
    generate_reviewed_clips,
    set_candidate_decision,
    update_candidate_timing,
)

APP_CSS = """
:root {
  --opus-bg: #090909;
  --opus-panel: #181818;
  --opus-panel-raised: #202020;
  --opus-input: #232323;
  --opus-border: #2b2b2b;
  --opus-text: #f7f7f5;
  --opus-muted: #929292;
  --opus-orange: #ef6840;
  --opus-orange-soft: rgba(239, 104, 64, .13);
  --opus-purple: #7773e8;
}
body, .gradio-container {
  background: var(--opus-bg) !important; color: var(--opus-text) !important;
  font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
}
.gradio-container {
  max-width: none !important; margin: 0 !important; padding: 0 !important;
  --body-background-fill: var(--opus-bg);
  --background-fill-primary: #111111;
  --background-fill-secondary: var(--opus-panel);
  --block-background-fill: var(--opus-panel);
  --block-border-color: var(--opus-border);
  --input-background-fill: var(--opus-input);
  --input-border-color: #363636;
  --border-color-primary: var(--opus-border);
  --border-color-accent: var(--opus-orange);
  --button-primary-background-fill: var(--opus-orange);
  --button-primary-background-fill-hover: #ff7952;
  --button-secondary-background-fill: #252525;
  --button-secondary-background-fill-hover: #303030;
  --body-text-color: var(--opus-text);
  --body-text-color-subdued: var(--opus-muted);
}
#app-shell {
  align-items: flex-start !important; flex-wrap: nowrap !important; gap: 18px !important;
  max-width: 1720px; min-height: 100vh; margin: 0 auto; padding: 18px !important;
}
#dashboard-sidebar {
  position: sticky !important; top: 18px; flex: 0 0 238px !important;
  width: 238px !important; min-width: 238px !important; height: calc(100vh - 36px);
  padding: 18px 14px !important; overflow: hidden; border: 1px solid var(--opus-border);
  border-radius: 20px; background: #171717 !important; box-shadow: 0 16px 45px rgba(0,0,0,.24);
}
.sidebar-brand {padding: 4px 8px 20px;}
.sidebar-brand .mark {
  display: inline-grid; place-items: center; width: 38px; height: 38px;
  border-radius: 10px; margin-bottom: 14px; color: white; font-weight: 900;
  background: var(--opus-orange); box-shadow: 0 10px 24px rgba(239,104,64,.2);
}
.sidebar-brand h2 {margin: 0; font-size: 1.05rem; letter-spacing: -.025em;}
.sidebar-brand p {margin: 5px 0 0; color: var(--opus-muted); font-size: .84rem;}
.sidebar-label {color: #666; font-size: .67rem; font-weight: 800; letter-spacing: .14em; margin: 10px 8px 8px;}
.nav-button button, button.nav-button {
  justify-content: flex-start !important; text-align: left !important; border: 1px solid transparent !important;
  background: transparent !important; color: #d4d4d4 !important; border-radius: 10px !important;
  min-height: 42px !important; font-weight: 600 !important; box-shadow: none !important;
}
.nav-button button:hover, button.nav-button:hover,
.nav-button:focus-within button, button.nav-button:focus {
  color: #ff8a66 !important; border-color: rgba(239,104,64,.12) !important;
  background: var(--opus-orange-soft) !important;
}
.sidebar-note {
  position: static; margin: 54px 0 0; padding: 13px;
  border-radius: 12px; color: #aaa; font-size: .78rem; line-height: 1.45;
  background: #202020; border: 1px solid #2d2d2d;
}
#dashboard-main {flex: 1 1 auto !important; min-width: 0 !important; gap: 0 !important;}
.topbar {
  height: 58px; display: flex; align-items: center; justify-content: space-between;
  gap: 14px; margin-bottom: 16px; padding: 0 4px;
}
.search-shell {
  width: min(510px, 55%); height: 44px; display:flex; align-items:center; gap:10px;
  padding: 0 15px; color:#777; border:1px solid #242424; border-radius:14px; background:#171717;
}
.topbar-actions {display:flex; align-items:center; gap:9px; color:#b4b4b4; font-size:.8rem;}
.date-chip {padding:10px 13px; border-radius:12px; border:1px solid #292929; background:#191919;}
.round-chip {display:grid; place-items:center; width:40px; height:40px; border-radius:50%; background:#202020; border:1px solid #2d2d2d;}
.avatar-chip {color:white; font-weight:800; background:var(--opus-orange);}
.page-header {
  display:flex; justify-content:space-between; align-items:flex-end; gap:18px; margin-bottom:18px;
}
.page-header .eyebrow {color:var(--opus-orange); font-size:.68rem; font-weight:800; text-transform:uppercase; letter-spacing:.15em;}
.page-header h1 {font-size:clamp(1.65rem,3vw,2.4rem); line-height:1.08; margin:5px 0 4px; letter-spacing:-.045em;}
.page-header p {margin:0; color:var(--opus-muted); font-size:.9rem;}
.status-pill {white-space:nowrap; padding:8px 11px; border-radius:999px; color:#9ed9b5; background:rgba(52,211,153,.08); border:1px solid rgba(52,211,153,.15); font-size:.76rem; font-weight:700;}
#dashboard-pages {box-sizing: border-box; min-width: 0;}
#dashboard-pages > .tab-wrapper {display: none !important;}
.step {
  border: 1px solid var(--opus-border) !important; border-radius: 16px !important;
  padding: 16px !important; margin-bottom: 14px !important; background: var(--opus-panel) !important;
  box-shadow: none !important; overflow: hidden;
}
.step > .form, .step > div, .step .prose {background-color: transparent !important;}
.step h2 {letter-spacing: -.025em; margin-top: 0;}
.step h3 {margin:24px 0 12px; padding-top:18px; border-top:1px solid #292929; letter-spacing:-.02em;}
.step .row {gap:12px !important; align-items:flex-end !important;}
.step button.lg:not(.upload-container) {
  min-height:42px !important; border:1px solid #353535 !important; border-radius:10px !important;
  font-size:.82rem !important; font-weight:720 !important; white-space:nowrap; box-shadow:none !important;
  transition:background .16s ease,border-color .16s ease,transform .16s ease !important;
}
.step button.lg:not(.upload-container):hover {border-color:#4a4a4a !important; transform:translateY(-1px);}
.step button.secondary {color:#f2f2f2 !important; background:#252525 !important;}
.step button.primary {border-color:rgba(255,138,102,.35) !important; background:var(--opus-orange) !important; color:white !important;}
.step button.stop {border-color:rgba(248,113,113,.32) !important; background:rgba(127,29,29,.6) !important; color:#fecaca !important;}
.step .block:not(.table-container) {background:transparent !important; border-color:transparent !important; box-shadow:none !important;}
.step input, .step textarea, .step select {border-radius:9px !important; border-color:#363636 !important;}
.step label > span, .step .label-wrap {color:#c7c7c7 !important; font-size:.78rem !important; font-weight:650 !important;}
.step .form {gap:10px !important;}
.step .table-container {border:1px solid #2f2f2f !important; border-radius:12px !important; overflow:hidden !important; background:#151515 !important;}
.step .table-wrap {max-height:390px !important; background:#151515 !important; scrollbar-color:#555 #181818; scrollbar-width:thin;}
.step .table-wrap table {font-family:Inter,ui-sans-serif,system-ui,sans-serif !important; border-collapse:separate !important; border-spacing:0 !important;}
.step .table-wrap th {min-width:110px; white-space:nowrap; background:#222 !important; color:#bdbdbd !important; font-size:.69rem !important; font-weight:800 !important; letter-spacing:.045em !important; text-transform:uppercase; border-color:#343434 !important;}
.step .table-wrap td {min-width:110px; word-break:normal !important; background:#181818 !important; color:#dedede !important; font-size:.75rem !important; line-height:1.35 !important; border-color:#2d2d2d !important;}
.step .table-wrap .virtual-row, .step .table-wrap .body-cell {background:#181818 !important; color:#dedede !important;}
.step .table-wrap .body-cell {min-width:110px; border-color:#2d2d2d !important; font-family:Inter,ui-sans-serif,system-ui,sans-serif !important; font-size:.75rem !important;}
.step .table-wrap .virtual-row:hover, .step .table-wrap .virtual-row:hover .body-cell {background:#202020 !important;}
.step .table-wrap tr:hover td {background:#202020 !important;}
.step .table-container button {border-radius:7px !important; background:#222 !important; border:1px solid #333 !important;}
.step .prose table {display:block; width:100%; max-height:390px; overflow:auto; border:1px solid #303030; border-radius:12px; font-family:Inter,ui-sans-serif,system-ui,sans-serif;}
.step .prose th {position:sticky; top:0; z-index:1; background:#222 !important; color:#bdbdbd; text-transform:uppercase; font-size:.68rem; letter-spacing:.04em;}
.step .prose td {background:#181818 !important; color:#ddd; font-size:.76rem; border-color:#303030 !important;}
.step .prose code {border-radius:6px; color:#ffb39d; background:#27201e;}
.step button.upload-container {border-radius:12px !important; border:1px dashed #454545 !important; background:#1c1c1c !important;}
.step button.upload-container:hover {border-color:var(--opus-orange) !important; background:var(--opus-orange-soft) !important;}
.step .empty {border:1px dashed #333; border-radius:11px; color:#777;}
.section-kicker {color:var(--opus-orange); font-size:.69rem; font-weight:800; letter-spacing:.13em; text-transform:uppercase;}
.metric-grid {display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:12px; margin-bottom:14px;}
.metric-card {padding:16px; min-height:122px; border-radius:15px; background:var(--opus-panel); border:1px solid var(--opus-border);}
.metric-label {color:#a3a3a3; font-size:.76rem; font-weight:650;}
.metric-value {font-size:1.8rem; line-height:1; color:white; font-weight:800; margin:16px 0 8px; letter-spacing:-.04em;}
.metric-meta {font-size:.73rem; color:#707070;}
.metric-trend {float:right; color:#ff8a66; background:var(--opus-orange-soft); border-radius:7px; padding:3px 6px; font-size:.66rem;}
.overview-grid {display:grid; grid-template-columns:1.25fr .75fr; gap:12px; margin-bottom:14px;}
.dashboard-panel {padding:17px; border-radius:15px; background:var(--opus-panel); border:1px solid var(--opus-border); min-height:178px;}
.panel-title {display:flex; justify-content:space-between; align-items:center; margin-bottom:15px; font-size:.86rem; font-weight:750;}
.panel-title span {color:#666; font-size:.72rem; font-weight:500;}
.upload-row {display:grid; grid-template-columns:92px 85px 1fr; gap:10px; padding:10px 0; border-top:1px solid #292929; color:#c8c8c8; font-size:.77rem;}
.upload-row .time {color:#ff8a66; font-weight:700;}.empty-row {color:#777; padding:28px 0; text-align:center; font-size:.8rem;}
.health-row {display:flex; justify-content:space-between; padding:10px 0; border-top:1px solid #292929; font-size:.78rem; color:#aaa;}.health-row strong {color:#eee;}
.channel-report-card {border:1px solid var(--opus-border); border-radius:15px; overflow:hidden; background:var(--opus-panel);}
.channel-report-head {display:flex; align-items:center; justify-content:space-between; gap:12px; padding:14px 16px; border-bottom:1px solid var(--opus-border);}
.channel-report-head strong {font-size:.9rem;}.channel-report-head span {color:var(--opus-muted); font-size:.72rem;}
.channel-report-scroll {max-height:340px; overflow-y:auto; scrollbar-color:#555 #1b1b1b; scrollbar-width:thin;}
.channel-report-row {display:grid; grid-template-columns:minmax(130px,.8fr) minmax(170px,1fr) 120px; align-items:center; gap:12px; padding:12px 16px; border-bottom:1px solid #292929; font-size:.78rem;}
.channel-report-row:last-child {border-bottom:0;}.channel-report-campaign {color:#f4f4f4; font-weight:700; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;}
.channel-report-channel {color:#aaa; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;}.channel-report-row a {color:#ff8a66; font-weight:700; text-align:right; text-decoration:none;}
.channel-report-row a:hover {text-decoration:underline;}.channel-report-empty {padding:30px 16px; color:#777; text-align:center; font-size:.8rem;}
.channel-report-foot {padding:10px 16px; color:#747474; background:#151515; border-top:1px solid var(--opus-border); font-size:.7rem;}
#primary-action button, button#primary-action, .primary-action button {
  border: 0 !important; color: white !important; background: var(--opus-orange) !important;
  box-shadow: none !important;
}
.danger-zone {border-color: rgba(248,113,113,.25) !important; background:rgba(127,29,29,.08) !important;}
.safe-note {color:#929292; font-size:.82rem;}
input, textarea, select {background:var(--opus-input) !important;}
table {border-radius: 10px; overflow: hidden; background:#141414 !important;}
progress {accent-color: var(--opus-orange);}
progress::-webkit-progress-bar {background:#2a2a2a; border-radius:999px;}
progress::-webkit-progress-value {background:var(--opus-orange); border-radius:999px;}
footer, .footer {display:none !important;}
@media (max-width: 960px) {
  #app-shell {display:block !important; padding:10px !important;}
  #dashboard-sidebar {position:relative !important; top:auto; width:100% !important; min-width:0 !important; height:auto; margin-bottom:12px;}
  #dashboard-sidebar .sidebar-brand {display:inline-block; width:210px; vertical-align:top;}
  #dashboard-sidebar .sidebar-label, #dashboard-sidebar .sidebar-note {display:none;}
  #dashboard-sidebar .nav-button {display:inline-flex !important; width:auto !important;}
  .topbar {display:none;}.page-header {margin-top:4px;}.metric-grid {grid-template-columns:repeat(2,minmax(0,1fr));}.overview-grid {grid-template-columns:1fr;}
}
@media (max-width: 620px) {
  .metric-grid {grid-template-columns:1fr;}.page-header {align-items:flex-start; flex-direction:column;}.upload-row {grid-template-columns:74px 70px 1fr;}
  .channel-report-row {grid-template-columns:minmax(110px,1fr) 90px;}.channel-report-channel {display:none;}
  .step .row {display:block !important;}.step .row > * {margin-bottom:10px !important;}
}
"""

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

PAGE_HEADERS = {
    "overview": (
        "Content operations",
        "Your publishing dashboard",
        "Create clips, run campaigns, and control every upload from one place.",
    ),
    "studio": (
        "Create",
        "Clip Studio",
        "Find strong moments, review them, and export polished vertical clips.",
    ),
    "publish": (
        "Distribution",
        "Publishing",
        "Connect accounts, review metadata, and control every public post.",
    ),
    "calendar": (
        "Planning",
        "Content calendar",
        "See what is going out, change upload times, and manage daily limits.",
    ),
    "opus": (
        "Automation",
        "OPUS command center",
        "Run campaigns, generate clips, and monitor autonomous publishing.",
    ),
}


def dashboard_header(page: str = "overview") -> str:
    """Return the compact dashboard header for a navigation destination."""

    eyebrow, title, description = PAGE_HEADERS.get(page, PAGE_HEADERS["overview"])
    return (
        "<div class='page-header'><div>"
        f"<div class='eyebrow'>{html.escape(eyebrow)}</div>"
        f"<h1>{html.escape(title)}</h1>"
        f"<p>{html.escape(description)}</p></div>"
        "<div class='status-pill'>● Local workspace ready</div></div>"
    )


def edit_weekly_slot_rows(
    rows: list[list[Any]] | None,
    day: str,
    time_value: str,
    *,
    remove: bool = False,
) -> list[list[str]]:
    """Add or remove one validated HH:MM value from the seven-day schedule editor."""

    if day not in WEEKDAYS:
        raise SchedulingError("Choose a valid weekday.")
    try:
        hour, minute = (int(part) for part in str(time_value).strip().split(":"))
    except (TypeError, ValueError) as exc:
        raise SchedulingError("Enter the upload time as HH:MM, for example 18:30.") from exc
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise SchedulingError("Enter a valid 24-hour upload time from 00:00 to 23:59.")
    normalized_time = f"{hour:02d}:{minute:02d}"
    values_by_day: dict[str, list[str]] = {name: [] for name in WEEKDAYS}
    for index, weekday in enumerate(WEEKDAYS):
        value = rows[index][1] if rows and index < len(rows) and len(rows[index]) > 1 else ""
        values_by_day[weekday] = [
            item.strip() for item in str(value).replace(";", ",").split(",") if item.strip()
        ]
    values = values_by_day[day]
    if remove:
        if normalized_time not in values:
            raise SchedulingError(f"{day} does not contain the upload time {normalized_time}.")
        values = [item for item in values if item != normalized_time]
    else:
        values.append(normalized_time)
    values_by_day[day] = sorted(dict.fromkeys(values))
    return [[weekday, ", ".join(values_by_day[weekday])] for weekday in WEEKDAYS]


def build_channel_report(entries: list[dict[str, Any]], limit: int = 12) -> str:
    """Render a bounded recent-publications panel without discarding history."""

    safe_limit = max(1, int(limit))
    ordered = sorted(
        entries,
        key=lambda item: float(item.get("published_at") or 0),
        reverse=True,
    )
    shown = ordered[:safe_limit]
    rows: list[str] = []
    for entry in shown:
        campaign = html.escape(str(entry.get("campaign") or "Unknown campaign"))
        channel = html.escape(str(entry.get("channel") or "Unknown channel"))
        date = html.escape(str(entry.get("date") or "Published"))
        raw_url = str(entry.get("url") or "")
        href = html.escape(raw_url, quote=True) if raw_url.startswith(("https://", "http://")) else "#"
        rows.append(
            "<div class='channel-report-row'>"
            f"<div class='channel-report-campaign' title='{campaign}'>{campaign}</div>"
            f"<div class='channel-report-channel' title='{channel}'>{channel}<br><small>{date}</small></div>"
            f"<a href='{href}' target='_blank' rel='noopener noreferrer'>Open Short ↗</a>"
            "</div>"
        )
    count = len(ordered)
    hidden = max(0, count - len(shown))
    body = "".join(rows) or (
        "<div class='channel-report-empty'>No autonomous publications have produced a link yet.</div>"
    )
    if hidden:
        footer = (
            f"Showing the newest {len(shown)} of {count} publications. "
            f"{hidden} older link{'s are' if hidden != 1 else ' is'} available in Publishing."
        )
    else:
        footer = f"Showing all {count} publication{'s' if count != 1 else ''}. Full history remains in Publishing."
    return (
        "<div class='channel-report-card'>"
        "<div class='channel-report-head'><strong>Recent OPUS publications</strong>"
        f"<span>{count} total</span></div>"
        f"<div class='channel-report-scroll'>{body}</div>"
        f"<div class='channel-report-foot'>{footer}</div>"
        "</div>"
    )


def create_app(settings: Settings | None = None) -> Any:
    """Build the Gradio application without launching a server."""

    import gradio as gr

    runtime = settings or Settings.from_environment()

    def account_store() -> AccountStore:
        if not runtime.social_enabled:
            raise VideoClipperError(
                "Social account connections and publishing are disabled in this deployment."
            )
        return AccountStore(runtime.account_store_dir)

    def publication_ledger() -> PublicationLedger:
        return PublicationLedger(runtime.output_dir / "publications.json")

    def schedule_store() -> ScheduleStore:
        return ScheduleStore(runtime.output_dir / "schedule.json")

    def campaign_store() -> CampaignStore:
        return CampaignStore(runtime.output_dir / "automation.json")

    def backup_manager() -> BackupManager:
        return BackupManager(runtime.output_dir, runtime.account_store_dir)

    def publication_rows():
        return [
            [
                item.platform.title(),
                item.remote_id,
                item.status,
                item.workflow,
                item.metadata.get("title") or item.metadata.get("caption") or "",
                item.remote_url or "",
            ]
            for item in reversed(publication_ledger().list())
        ]

    def _job_local_time(job: Any) -> datetime:
        try:
            from zoneinfo import ZoneInfo
            zone = ZoneInfo(job.timezone_name)
        except (KeyError, ValueError):
            zone = datetime.now().astimezone().tzinfo
        return datetime.fromtimestamp(job.scheduled_for, tz=zone)

    def _matches_day_view(job: Any, day_view: str) -> bool:
        local_time = _job_local_time(job)
        today = datetime.now(tz=local_time.tzinfo).date()
        job_day = local_time.date()
        if day_view == "all":
            return True
        if day_view == "tomorrow":
            return job_day == today + timedelta(days=1)
        if day_view == "next_7":
            return today <= job_day <= today + timedelta(days=6)
        return job_day == today

    def _day_view_title(day_view: str) -> str:
        return {
            "today": "Today",
            "tomorrow": "Tomorrow",
            "next_7": "Next 7 days",
            "all": "All dates",
        }.get(day_view, "Today")

    def overview_snapshot() -> str:
        accounts = account_store().list() if runtime.social_enabled else []
        campaigns = campaign_store().list()
        jobs = schedule_store().list_jobs()
        active_campaigns = sum(
            item.status in {"armed", "processing", "scheduled"} for item in campaigns
        )
        pending = sum(item.state == "scheduled" for item in jobs)
        published_today = sum(
            item.state == "published" and _matches_day_view(item, "today") for item in jobs
        )
        connected = sum(item.status != "disconnected" for item in accounts)
        upcoming = [
            item for item in sorted(jobs, key=lambda entry: entry.scheduled_for)
            if item.state == "scheduled"
        ][:4]
        upload_rows = []
        for item in upcoming:
            when = _job_local_time(item)
            title = item.metadata.get("title") or item.metadata.get("caption") or Path(item.video_path).stem
            upload_rows.append(
                "<div class='upload-row'>"
                f"<span class='time'>{when:%a %H:%M}</span>"
                f"<span>{html.escape(item.platform.title())}</span>"
                f"<span>{html.escape(str(title))}</span></div>"
            )
        if not upload_rows:
            upload_rows.append("<div class='empty-row'>No pending uploads. Your calendar is clear.</div>")
        enabled = campaign_store().enabled()
        return (
            "<div class='metric-grid'>"
            f"<div class='metric-card'><div class='metric-label'>Active campaigns <span class='metric-trend'>OPUS</span></div><div class='metric-value'>{active_campaigns}</div><div class='metric-meta'>{len(campaigns)} total campaigns</div></div>"
            f"<div class='metric-card'><div class='metric-label'>Connected accounts</div><div class='metric-value'>{connected}</div><div class='metric-meta'>YouTube · TikTok · Instagram</div></div>"
            f"<div class='metric-card'><div class='metric-label'>Pending uploads</div><div class='metric-value'>{pending}</div><div class='metric-meta'>Across every publishing queue</div></div>"
            f"<div class='metric-card'><div class='metric-label'>Published today</div><div class='metric-value'>{published_today}</div><div class='metric-meta'>Completed posts today</div></div>"
            "</div><div class='overview-grid'>"
            "<div class='dashboard-panel'><div class='panel-title'>Next uploads <span>Live calendar</span></div>"
            + "".join(upload_rows)
            + "</div><div class='dashboard-panel'><div class='panel-title'>System status <span>Local runtime</span></div>"
            f"<div class='health-row'><span>OPUS runner</span><strong>{'Running' if enabled else 'Paused'}</strong></div>"
            f"<div class='health-row'><span>Campaigns processing</span><strong>{sum(item.status == 'processing' for item in campaigns)}</strong></div>"
            f"<div class='health-row'><span>Schedule timezone</span><strong>Africa/Lagos</strong></div>"
            "<div class='health-row'><span>AI processing</span><strong>Local</strong></div></div></div>"
        )

    def schedule_snapshot(day_view: str = "today"):
        accounts = (
            {item.connection_id: item.display_name for item in account_store().list()}
            if runtime.social_enabled
            else {}
        )
        jobs = [job for job in schedule_store().list_jobs() if _matches_day_view(job, day_view)]
        rows = []
        choices = []
        calendar: dict[str, list[str]] = {}
        for item in jobs:
            local_time = _job_local_time(item)
            time_label = local_time.strftime("%A · %Y-%m-%d %H:%M")
            if local_time.date() == datetime.now(tz=local_time.tzinfo).date():
                time_label = f"TODAY · {time_label}"
            title = item.metadata.get("title") or item.metadata.get("caption") or Path(item.video_path).stem
            rows.append(
                [
                    time_label,
                    item.platform.title(),
                    accounts.get(item.connection_id, item.connection_id),
                    item.queue_name,
                    item.state.title(),
                    f"{item.attempts}/{item.max_attempts}",
                    title,
                    item.job_id,
                ]
            )
            if item.state == "scheduled":
                choices.append(
                    (
                        f"{local_time:%Y-%m-%d %H:%M} · {item.platform.title()} · {title}",
                        item.job_id,
                    )
                )
            if item.state in {"scheduled", "processing"}:
                calendar.setdefault(local_time.strftime("%A, %d %B %Y"), []).append(
                    f"- **{local_time:%H:%M}** · {item.platform.title()} · {title} "
                    f"(`{item.queue_name}` queue)"
                )
        markdown = f"### Upcoming content calendar · {_day_view_title(day_view)}\n\n"
        if calendar:
            markdown += "\n\n".join(
                f"**{day}**\n" + "\n".join(entries) for day, entries in calendar.items()
            )
        else:
            markdown += f"No publications in **{_day_view_title(day_view)}**."
        return (
            rows,
            gr.Dropdown(choices=choices, value=choices[0][1] if choices else None),
            markdown,
        )

    def policy_rows():
        return [
            [item.platform.title(), item.queue_name, item.max_per_day]
            for item in schedule_store().policies()
        ]

    def campaign_snapshot():
        campaigns = campaign_store().list()
        accounts = {
            item.connection_id: f"{item.platform.title()} · {item.display_name}"
            for item in account_store().list()
        } if runtime.social_enabled else {}
        rows = []
        choices = []
        jobs = {item.job_id: item for item in schedule_store().list_jobs()}
        report_entries: list[dict[str, Any]] = []
        progress_cards = ["<div style='display:grid;gap:10px'>"]
        for campaign in campaigns:
            end_date = (
                datetime.fromtimestamp(campaign.ends_at).astimezone().strftime("%Y-%m-%d")
                if campaign.ends_at else "Invalid filename"
            )
            rows.append(
                [
                    campaign.name,
                    campaign.status.replace("_", " ").title(),
                    end_date,
                    "Yes" if campaign.sticker_required else "No",
                    ", ".join(accounts.get(item, item) for item in campaign.account_ids),
                    len(campaign.clips),
                    (
                        f"Paused at {len(campaign.clips)}"
                        if campaign.generation_paused
                        else f"{len(campaign.clips)} / {campaign.generation_target or len(campaign.candidate_rows) or 'auto'}"
                    ),
                    len(campaign.schedule_job_ids),
                    f"{campaign.progress_percent:.0f}% · {campaign.progress_stage}",
                    campaign.last_error or "",
                ]
            )
            percent = max(0, min(100, int(campaign.progress_percent)))
            progress_cards.append(
                "<div style='padding:12px;border:1px solid #555;border-radius:10px'>"
                f"<strong>{html.escape(campaign.name)}</strong> · {percent}% · "
                f"{html.escape(campaign.progress_stage)}<br>"
                f"<progress value='{percent}' max='100' style='width:100%;height:20px'></progress>"
                f"<div>{html.escape(campaign.progress_detail or campaign.status.replace('_', ' '))}</div>"
                "</div>"
            )
            if campaign.status in {"needs_setup", "needs_date", "failed"}:
                choices.append((f"{campaign.name} · {campaign.status}", campaign.campaign_id))
            reported = [jobs[item] for item in campaign.schedule_job_ids if item in jobs and jobs[item].remote_url]
            for job in reported:
                channel = accounts.get(job.connection_id, job.platform.title())
                published_at = job.updated_at or job.scheduled_for
                report_entries.append(
                    {
                        "campaign": campaign.name,
                        "channel": channel,
                        "url": job.remote_url,
                        "published_at": published_at,
                        "date": datetime.fromtimestamp(published_at).astimezone().strftime(
                            "%Y-%m-%d %H:%M"
                        ),
                    }
                )
        progress_cards.append("</div>")
        state = "enabled" if campaign_store().enabled() else "paused"
        return (
            rows,
            gr.Dropdown(choices=choices, value=choices[0][1] if choices else None),
            build_channel_report(report_entries),
            f"Autonomous mode is **{state}**. Inbox: `{runtime.campaign_inbox_dir.resolve()}`",
            "".join(progress_cards),
        )

    def opus_schedule_snapshot(day_view: str = "today"):
        accounts = {
            item.connection_id: item for item in account_store().list()
        } if runtime.social_enabled else {}
        campaigns = campaign_store().list()
        campaign_for_job = {
            job_id: campaign.name
            for campaign in campaigns
            for job_id in campaign.schedule_job_ids
        }
        lines = [
            "| Upload time | Campaign | Channel/account | State | Planned privacy | Live visibility | Link |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        choices = []
        jobs = [
            job for job in sorted(schedule_store().list_jobs(), key=lambda item: item.scheduled_for)
            if _matches_day_view(job, day_view)
        ]
        for job in jobs:
            local_time = _job_local_time(job)
            when = local_time.strftime("%A · %Y-%m-%d %H:%M")
            if local_time.date() == datetime.now(tz=local_time.tzinfo).date():
                when = f"TODAY · {when}"
            account = accounts.get(job.connection_id)
            account_name = account.display_name if account else job.connection_id
            planned = str(job.metadata.get("privacy") or "—")
            actual = job.remote_visibility or (
                "Waiting to upload" if job.state == "scheduled" else
                "Refresh needed" if job.state == "published" else "—"
            )
            link = f"[Open]({job.remote_url})" if job.remote_url else "—"
            clean = lambda value: str(value).replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| {clean(when)} | {clean(campaign_for_job.get(job.job_id, 'Manual'))} | "
                f"{clean(job.platform.title() + ' · ' + account_name)} | {clean(job.state.title())} | "
                f"{clean(planned)} | {clean(actual)} | {link} |"
            )
            if job.state == "scheduled":
                choices.append(
                    (f"{when} · {job.platform.title()} · {campaign_for_job.get(job.job_id, 'Manual')}", job.job_id)
                )
        if not jobs:
            lines.append(
                f"| — | No uploads in {_day_view_title(day_view)} | — | — | — | — | — |"
            )
        return (
            "\n".join(lines),
            gr.Dropdown(choices=choices, value=choices[0][1] if choices else None),
        )

    def account_rows():
        if not runtime.social_enabled:
            return [], []
        accounts = account_store().list()
        now = __import__("time").time()
        rows = []
        for account in accounts:
            expires = (
                "No expiry reported"
                if account.expires_at is None
                else ("Expired" if account.expires_at <= now else __import__("datetime").datetime.fromtimestamp(account.expires_at).strftime("%Y-%m-%d %H:%M"))
            )
            rows.append([
                account.platform.title(),
                account.display_name,
                account_status(account, now=now).replace("_", " ").title(),
                ", ".join(account.scopes),
                expires,
                account.connection_id,
            ])
        choices = [(f"{a.platform.title()} · {a.display_name}", a.connection_id) for a in accounts]
        return rows, choices

    def load_accounts_handler():
        try:
            rows, choices = account_rows()
            return rows, gr.Dropdown(choices=choices, value=choices[0][1] if choices else None)
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def load_campaign_accounts_handler():
        try:
            _rows, choices = account_rows()
            return gr.Dropdown(
                choices=choices,
                value=[value for _label, value in choices],
                multiselect=True,
            )
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def campaign_assignment_snapshot(campaign_id: str | None = None):
        campaigns = campaign_store().list()
        choices = [(item.name, item.campaign_id) for item in campaigns]
        selected = campaign_id if any(item.campaign_id == campaign_id for item in campaigns) else (
            choices[0][1] if choices else None
        )
        campaign = next((item for item in campaigns if item.campaign_id == selected), None)
        _rows, account_choices = account_rows()
        return (
            gr.Dropdown(choices=choices, value=selected),
            gr.Dropdown(
                choices=account_choices,
                value=list(campaign.account_ids) if campaign else [],
                multiselect=True,
            ),
        )

    def load_campaign_assignment_handler(campaign_id: str):
        return campaign_assignment_snapshot(campaign_id)[1]

    def save_campaign_assignment_handler(
        campaign_id: str,
        account_ids: list[str] | None,
        cancel_removed: bool,
    ):
        try:
            if not campaign_id:
                raise VideoClipperError("Choose a campaign first.")
            campaign = update_campaign_accounts(
                campaign_id,
                account_ids or [],
                store=campaign_store(),
                account_store=account_store(),
                schedule_store=schedule_store(),
                cancel_removed_pending=bool(cancel_removed),
            )
            return (
                campaign_assignment_snapshot(campaign.campaign_id)[1],
                f"Saved **{len(campaign.account_ids)} account assignment(s)** for **{campaign.name}**.",
            )
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def request_generation_handler(campaign_id: str, additional_clips: int):
        try:
            if not campaign_id:
                raise VideoClipperError("Choose a campaign first.")
            campaign = request_campaign_generation(
                campaign_id,
                int(additional_clips),
                store=campaign_store(),
            )
            return (
                f"OPUS will generate **{int(additional_clips)} more clip(s)** for "
                f"**{campaign.name}**, stopping at **{campaign.generation_target} total rendered clips**."
            )
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    def stop_generation_handler(campaign_id: str):
        try:
            if not campaign_id:
                raise VideoClipperError("Choose a campaign first.")
            campaign = stop_campaign_generation(campaign_id, store=campaign_store())
            return (
                f"Stopped new clip generation for **{campaign.name}**. Existing scheduled uploads "
                "will still publish. If a reel is currently rendering, that one finishes first."
            )
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def account_plan_snapshot(connection_id: str | None = None):
        accounts = account_store().list()
        choices = [(f"{item.platform.title()} · {item.display_name}", item.connection_id) for item in accounts]
        selected = connection_id if any(item.connection_id == connection_id for item in accounts) else (
            choices[0][1] if choices else None
        )
        account = next((item for item in accounts if item.connection_id == selected), None)
        if account is None:
            return (
                gr.Dropdown(choices=choices, value=None), False, "Africa/Lagos", 1,
                "next_slot", [[day, ""] for day in WEEKDAYS],
            )
        plan = schedule_store().account_plan(account.connection_id, account.platform)
        rows = [
            [day, ", ".join(plan.weekly_slots.get(str(index), []))]
            for index, day in enumerate(WEEKDAYS)
        ]
        return (
            gr.Dropdown(choices=choices, value=selected), plan.enabled, plan.timezone_name,
            plan.max_per_day, plan.missed_upload_policy, rows,
        )

    def load_account_plan_handler(connection_id: str):
        return account_plan_snapshot(connection_id)[1:]

    def edit_schedule_slot_handler(
        rows: list[list[Any]] | None,
        day: str,
        time_value: str,
        remove: bool,
    ):
        try:
            updated = edit_weekly_slot_rows(rows, day, time_value, remove=remove)
            action = "Removed" if remove else "Added"
            return updated, (
                f"{action} **{str(time_value).strip()}** on **{day}**. "
                "Press **Save recurring account schedule** to apply this change."
            )
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    def save_account_plan_handler(
        connection_id: str,
        enabled: bool,
        timezone_name: str,
        max_per_day: int,
        missed_policy: str,
        rows: list[list[Any]],
    ):
        try:
            account = next((item for item in account_store().list() if item.connection_id == connection_id), None)
            if account is None:
                raise SchedulingError("Choose a connected account first.")
            weekly: dict[str, list[str]] = {}
            for index in range(7):
                value = rows[index][1] if rows and index < len(rows) and len(rows[index]) > 1 else ""
                weekly[str(index)] = [part.strip() for part in str(value).replace(";", ",").split(",") if part.strip()]
            plan = schedule_store().save_account_plan(AccountSchedulePlan(
                connection_id=account.connection_id,
                platform=account.platform,
                timezone_name=timezone_name.strip(),
                enabled=bool(enabled),
                max_per_day=int(max_per_day),
                missed_upload_policy=missed_policy,
                weekly_slots=weekly,
            ))
            if plan.enabled:
                store = campaign_store()
                for campaign in store.list():
                    if (
                        account.connection_id in campaign.account_ids
                        and campaign.rights_confirmed
                        and campaign.status == "scheduled"
                        and (campaign.ends_at is None or campaign.ends_at > __import__("time").time())
                    ):
                        campaign.status = "armed"
                        campaign.progress_stage = "Schedule"
                        campaign.progress_detail = "Recurring account schedule changed; checking for open slots"
                        store.save(campaign)
            return f"Saved the recurring schedule for **{account.display_name}** ({plan.timezone_name})."
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    def backup_snapshot():
        choices = []
        for path in backup_manager().list():
            when = datetime.fromtimestamp(path.stat().st_mtime).astimezone().strftime("%Y-%m-%d %H:%M:%S")
            choices.append((f"{when} · {path.name}", str(path)))
        return gr.Dropdown(choices=choices, value=choices[0][1] if choices else None)

    def create_backup_handler():
        try:
            path = backup_manager().create(reason="manual")
            return backup_snapshot(), f"Created recoverable backup **{path.name}**. Secret tokens were not copied."
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def restore_backup_handler(path: str, confirmed: bool):
        try:
            if not confirmed:
                raise VideoClipperError("Confirm the restore first. A safety backup will be created automatically.")
            if not path:
                raise VideoClipperError("Choose a backup to restore first.")
            backup_manager().restore(path)
            campaign_store().set_enabled(False)
            return backup_snapshot(), "Backup restored. Restart the app before OPUS continues processing."
        except (VideoClipperError, OSError) as exc:
            raise gr.Error(str(exc)) from exc

    def connect_handler(platform: str):
        try:
            account = connect_account(
                platform,
                account_store(),
                callback_host=runtime.oauth_callback_host,
                callback_port=runtime.oauth_callback_port,
            )
            rows, choices = account_rows()
            return (
                rows,
                gr.Dropdown(choices=choices, value=account.connection_id),
                f"Connected **{account.display_name}** on {account.platform.title()}.",
            )
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def refresh_account_handler(connection_id: str):
        try:
            store = account_store()
            account = next((a for a in store.list() if a.connection_id == connection_id), None)
            if account is None:
                raise VideoClipperError("Choose a connected account first.")
            refreshed = refresh_account(account, store)
            rows, choices = account_rows()
            message = (
                f"Connection refreshed for **{refreshed.display_name}**."
                if refreshed.status == "connected"
                else f"**{refreshed.display_name}** must be connected again: {refreshed.last_error}"
            )
            return rows, gr.Dropdown(choices=choices, value=refreshed.connection_id), message
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def disconnect_handler(connection_id: str):
        try:
            store = account_store()
            account = next((a for a in store.list() if a.connection_id == connection_id), None)
            if account is None:
                raise VideoClipperError("Choose a connected account first.")
            disconnect_account(account, store)
            rows, choices = account_rows()
            return (
                rows,
                gr.Dropdown(choices=choices, value=choices[0][1] if choices else None),
                f"Disconnected **{account.display_name}** from {account.platform.title()}.",
            )
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def suggest_handler(platform: str, context: str):
        try:
            if not context or not context.strip():
                raise VideoClipperError("Paste the clip transcript or a short description first.")
            client = OllamaClient(model=runtime.ollama_model, base_url=runtime.ollama_base_url)
            client.ensure_ready()
            suggestion = suggest_metadata(client, transcript_text=context, platform=platform)
            return (
                suggestion.title,
                suggestion.description,
                suggestion.caption,
                " ".join(f"#{tag}" for tag in suggestion.hashtags),
                "Local AI suggestions generated. Review and edit every field before publishing.",
            )
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def publish_handler(
        video_path: str,
        connection_id: str,
        title: str,
        description: str,
        caption: str,
        hashtags: str,
        privacy: str,
        share_to_feed: bool,
        approved: bool,
        progress=gr.Progress(),
    ):
        try:
            store = account_store()
            account = next((a for a in store.list() if a.connection_id == connection_id), None)
            if account is None:
                raise PublishingError("Choose an eligible connected account first.")
            tags = [part.lstrip("#") for part in hashtags.replace(",", " ").split() if part]
            result = publish_video(
                video_path,
                account,
                PublicationMetadata(
                    title=title or "",
                    description=description or "",
                    caption=caption or "",
                    hashtags=tags,
                    privacy=privacy,
                    share_to_feed=share_to_feed,
                ),
                approved=approved,
                account_store=store,
                ledger=publication_ledger(),
                ffprobe_binary=runtime.ffprobe_binary,
                progress=progress_adapter(progress),
            )
            destination = f" [Open publication]({result.remote_url})" if result.remote_url else ""
            return (
                publication_rows(),
                f"Submitted to **{result.platform.title()}** via `{result.workflow}`. "
                f"Status: **{result.status}**; ID: `{result.remote_id}`.{destination}",
            )
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    def _scheduled_timestamp(value: Any, timezone_name: str) -> float:
        try:
            if isinstance(value, (int, float)):
                return float(value)
            parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
            if parsed.tzinfo is None:
                from zoneinfo import ZoneInfo

                parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
            return parsed.timestamp()
        except (ValueError, KeyError, TypeError) as exc:
            raise SchedulingError("Choose a valid publication date, time, and timezone.") from exc

    def schedule_handler(
        video_path: str,
        connection_id: str,
        title: str,
        description: str,
        caption: str,
        hashtags: str,
        privacy: str,
        share_to_feed: bool,
        scheduled_at: Any,
        timezone_name: str,
        queue_name: str,
        max_attempts: int,
        approved: bool,
        day_view: str,
    ):
        try:
            store = account_store()
            account = next((a for a in store.list() if a.connection_id == connection_id), None)
            if account is None:
                raise SchedulingError("Choose an eligible connected account first.")
            tags = [part.lstrip("#") for part in hashtags.replace(",", " ").split() if part]
            job = schedule_publication(
                video_path,
                account,
                PublicationMetadata(
                    title=title or "",
                    description=description or "",
                    caption=caption or "",
                    hashtags=tags,
                    privacy=privacy,
                    share_to_feed=share_to_feed,
                ),
                scheduled_for=_scheduled_timestamp(scheduled_at, timezone_name),
                timezone_name=timezone_name,
                queue_name=queue_name,
                approved=approved,
                store=schedule_store(),
                ffprobe_binary=runtime.ffprobe_binary,
                max_attempts=int(max_attempts),
            )
            rows, choices, calendar = schedule_snapshot(day_view)
            when = datetime.fromtimestamp(job.scheduled_for).astimezone().strftime("%Y-%m-%d %H:%M")
            return rows, choices, calendar, f"Scheduled **{job.platform.title()}** publication for **{when}**."
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    def cancel_schedule_handler(job_id: str, day_view: str):
        try:
            if not job_id:
                raise SchedulingError("Choose a pending publication first.")
            job = schedule_store().cancel(job_id)
            rows, choices, calendar = schedule_snapshot(day_view)
            return rows, choices, calendar, f"Cancelled scheduled publication `{job.job_id}`."
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def refresh_schedule_handler(day_view: str = "today"):
        try:
            return schedule_snapshot(day_view)
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def reschedule_opus_handler(
        job_id: str, scheduled_at: Any, timezone_name: str, day_view: str
    ):
        try:
            if not job_id:
                raise SchedulingError("Choose a pending OPUS upload first.")
            job = schedule_store().reschedule(
                job_id,
                _scheduled_timestamp(scheduled_at, timezone_name),
                timezone_name,
            )
            report, choices = opus_schedule_snapshot(day_view)
            when = datetime.fromtimestamp(job.scheduled_for).astimezone().strftime("%Y-%m-%d %H:%M")
            return report, choices, f"Rescheduled **{job.platform.title()}** upload to **{when}**."
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    def publish_opus_now_handler(job_id: str, approved: bool, day_view: str):
        try:
            if not approved:
                raise SchedulingError("Confirm that you want to publish the selected upload now.")
            if not job_id:
                raise SchedulingError("Choose a pending OPUS upload first.")
            job = schedule_store().release_now(job_id)
            report, choices = opus_schedule_snapshot(day_view)
            return (
                report,
                choices,
                f"**{job.platform.title()}** upload released for immediate publishing. "
                "The publisher normally begins within 15 seconds.",
            )
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def next_slot_opus_handler(job_id: str, day_view: str):
        try:
            if not job_id:
                raise SchedulingError("Choose a pending OPUS upload first.")
            job = schedule_store().move_to_next_preferred_slot(job_id)
            report, choices = opus_schedule_snapshot(day_view)
            when = datetime.fromtimestamp(job.scheduled_for).astimezone().strftime("%Y-%m-%d %H:%M")
            return report, choices, f"Moved upload to the next available preferred time: **{when}**."
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def refresh_visibility_handler(day_view: str = "today"):
        store = schedule_store()
        accounts = {item.connection_id: item for item in account_store().list()}
        checked = 0
        errors: list[str] = []
        for job in store.list_jobs():
            if job.state != "published" or not job.remote_id:
                continue
            account = accounts.get(job.connection_id)
            if account is None:
                errors.append(f"{job.platform}: account disconnected")
                continue
            try:
                job.remote_visibility = fetch_publication_visibility(
                    account, job.remote_id, account_store()
                )
                job.visibility_checked_at = __import__("time").time()
                store.save(job)
                checked += 1
            except VideoClipperError as exc:
                errors.append(f"{account.display_name}: {exc}")
        report, choices = opus_schedule_snapshot(day_view)
        message = f"Refreshed visibility for **{checked}** uploaded reel(s)."
        if errors:
            message += " " + " ".join(errors)
        return report, choices, message

    def policy_handler(platform: str, queue_name: str, max_per_day: int):
        try:
            policy = schedule_store().set_policy(platform, queue_name, int(max_per_day))
            return (
                policy_rows(),
                f"Updated **{policy.platform.title()} / {policy.queue_name}** to "
                f"**{policy.max_per_day} publication(s) per day**.",
            )
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def scan_campaigns_handler():
        try:
            scan_campaign_inbox(runtime.campaign_inbox_dir, campaign_store())
            return campaign_snapshot()
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def delete_campaign_handler(campaign_id: str, confirmed: bool):
        try:
            if not campaign_id:
                raise VideoClipperError("Choose a campaign to delete first.")
            if not confirmed:
                raise VideoClipperError(
                    "Confirm campaign deletion first. Source files will be moved to the archive."
                )
            store = campaign_store()
            backup_manager().create(reason="before-campaign-delete")
            campaign, cancelled, archived_path = archive_campaign(
                campaign_id,
                store=store,
                schedule_store=schedule_store(),
                inbox=runtime.campaign_inbox_dir,
            )

            rows, choices, links, state, progress = campaign_snapshot()
            assignment_choice, assignment_accounts_update = campaign_assignment_snapshot()
            location = f" Source archived at `{archived_path}`." if archived_path else ""
            message = (
                f"Deleted **{campaign.name}** from OPUS and cancelled **{cancelled}** pending "
                f"upload(s).{location} A safety backup was created first."
            )
            return (
                rows, choices, links, state, progress,
                assignment_choice, assignment_accounts_update, message, False,
            )
        except (VideoClipperError, OSError) as exc:
            raise gr.Error(str(exc)) from exc

    def arm_campaign_handler(
        campaign_id: str,
        rights_confirmed: bool,
        sticker_required: bool,
        sticker_path: str | None,
        sticker_position: str,
        sticker_width: float,
        sticker_opacity: float,
        account_ids: list[str] | None,
        youtube_public_audit_approved: bool,
    ):
        try:
            if not campaign_id:
                raise VideoClipperError("Scan the inbox and choose a campaign first.")
            campaign = arm_campaign(
                campaign_id,
                store=campaign_store(),
                account_store=account_store(),
                rights_confirmed=rights_confirmed,
                sticker_required=sticker_required,
                uploaded_sticker=sticker_path,
                sticker_position=sticker_position,
                sticker_width_percent=sticker_width,
                sticker_opacity=sticker_opacity,
                account_ids=account_ids,
                youtube_public_audit_approved=youtube_public_audit_approved,
            )
            rows, choices, links, _state, progress = campaign_snapshot()
            return (
                rows,
                choices,
                links,
                f"Campaign **{campaign.name}** is armed. Processing begins automatically while the app is running.",
                progress,
            )
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def set_automation_handler(enabled: bool):
        campaign_store().set_enabled(enabled)
        rows, choices, links, _state, progress = campaign_snapshot()
        word = "enabled" if enabled else "paused"
        return rows, choices, links, f"Autonomous mode is **{word}**.", progress

    def start_opus_handler():
        try:
            armed, waiting = start_opus(
                runtime.campaign_inbox_dir,
                store=campaign_store(),
                account_store=account_store(),
            )
            rows, choices, links, _state, progress = campaign_snapshot()
            active = sum(1 for item in campaign_store().list() if item.status in {"armed", "processing", "scheduled"})
            note = f"OPUS is running with {active} active campaign(s). Added {armed} new campaign(s)."
            if waiting:
                note += f" {waiting} video(s) need a valid end-date filename."
            return rows, choices, links, note, progress
        except VideoClipperError as exc:
            raise gr.Error(str(exc)) from exc

    def progress_adapter(progress: Any):
        return lambda fraction, message: progress(fraction, desc=message)

    def analyze_handler(
        video: str,
        profile: str,
        minimum_duration: float,
        maximum_duration: float,
        maximum_clips: int,
        transcription_model: str,
        transcript_formats: list[str],
        use_multimodal: bool,
        progress=gr.Progress(),
    ):
        try:
            session, rows, exports, status = analyze_video_for_web(
                video,
                profile=profile,
                minimum_duration=minimum_duration,
                maximum_duration=maximum_duration,
                maximum_clips=maximum_clips,
                transcription_model=transcription_model,
                transcript_formats=transcript_formats or [],
                use_multimodal=use_multimodal,
                settings=runtime,
                progress=progress_adapter(progress),
            )
            choices = list(range(1, len(rows) + 1))
            first_start, first_end = candidate_editor_values(rows, 1)
            return (
                session.to_dict(),
                rows,
                exports,
                status,
                gr.Dropdown(choices=choices, value=1, interactive=True),
                first_start,
                first_end,
            )
        except (VideoClipperError, ValueError) as exc:
            raise gr.Error(str(exc)) from exc

    def editor_handler(rows: Any, candidate_index: int):
        try:
            return candidate_editor_values(rows, candidate_index)
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    def decision_handler(rows: Any, candidate_index: int, accepted: bool):
        try:
            updated = set_candidate_decision(rows, candidate_index, accepted)
            word = "accepted" if accepted else "rejected"
            return updated, f"Candidate {int(candidate_index)} {word}."
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    def timing_handler(
        session_payload: dict[str, Any] | None,
        rows: Any,
        candidate_index: int,
        start: float,
        end: float,
    ):
        try:
            session = WebSession.from_dict(session_payload)
            updated = update_candidate_timing(
                rows, candidate_index, start, end, session.source_duration
            )
            return updated, (
                f"Candidate {int(candidate_index)} updated to "
                f"{float(start):.3f}–{float(end):.3f}s."
            )
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    def generate_handler(
        session_payload: dict[str, Any] | None,
        rows: Any,
        output_mode: str,
        quality: str,
        font_size: int,
        placement: str,
        outline: int,
        subtitle_background: bool,
        margin_vertical: int,
        word_highlight: bool,
        highlight_color: str,
        words_per_caption: int,
        progress=gr.Progress(),
    ):
        try:
            return generate_reviewed_clips(
                session_payload,
                rows,
                output_mode=output_mode,
                quality=quality,
                font_size=font_size,
                placement=placement,
                outline=outline,
                subtitle_background=subtitle_background,
                margin_vertical=margin_vertical,
                word_highlight=word_highlight,
                highlight_color=highlight_color,
                words_per_caption=words_per_caption,
                candidate_index=None,
                settings=runtime,
                progress=progress_adapter(progress),
            )
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    def regenerate_handler(
        session_payload: dict[str, Any] | None,
        rows: Any,
        candidate_index: int,
        output_mode: str,
        quality: str,
        font_size: int,
        placement: str,
        outline: int,
        subtitle_background: bool,
        margin_vertical: int,
        word_highlight: bool,
        highlight_color: str,
        words_per_caption: int,
        progress=gr.Progress(),
    ):
        try:
            return generate_reviewed_clips(
                session_payload,
                rows,
                output_mode=output_mode,
                quality=quality,
                font_size=font_size,
                placement=placement,
                outline=outline,
                subtitle_background=subtitle_background,
                margin_vertical=margin_vertical,
                word_highlight=word_highlight,
                highlight_color=highlight_color,
                words_per_caption=words_per_caption,
                candidate_index=int(candidate_index),
                settings=runtime,
                progress=progress_adapter(progress),
            )
        except (VideoClipperError, ValueError, TypeError) as exc:
            raise gr.Error(str(exc)) from exc

    with gr.Blocks(title="AI Video Clipper", analytics_enabled=False) as app:
        session_state = gr.State(value=None)
        app_shell = gr.Row(elem_id="app-shell")
        app_shell.__enter__()
        sidebar_column = gr.Column(scale=0, min_width=238, elem_id="dashboard-sidebar")
        sidebar_column.__enter__()
        gr.HTML(
            "<div class='sidebar-brand'><div class='mark'>◆</div>"
            "<h2>OPUS</h2><p>AI clipping workspace</p></div>"
        )
        gr.HTML("<div class='sidebar-label'>WORKSPACE</div>")
        nav_overview = gr.Button("⌂  Dashboard", elem_classes="nav-button")
        nav_studio = gr.Button("✦  Clip Studio", elem_classes="nav-button")
        nav_publish = gr.Button("↗  Publishing", elem_classes="nav-button")
        nav_calendar = gr.Button("▦  Calendar", elem_classes="nav-button")
        nav_opus = gr.Button("◎  OPUS Automation", elem_classes="nav-button")
        gr.HTML(
            "<div class='sidebar-note'><strong style='color:#eee'>Local workspace</strong><br>"
            "Video analysis and AI processing stay on this computer.</div>"
        )
        sidebar_column.__exit__(None, None, None)

        main_column = gr.Column(scale=1, min_width=0, elem_id="dashboard-main")
        main_column.__enter__()
        today_label = datetime.now().astimezone().strftime("%a, %d %b %Y")
        gr.HTML(
            "<div class='topbar'><div class='search-shell'>⌕ <span>Search campaigns, clips, or uploads</span></div>"
            f"<div class='topbar-actions'><div class='date-chip'>{today_label}</div>"
            "<div class='round-chip'>●</div><div class='round-chip avatar-chip'>O</div></div></div>"
        )
        page_header = gr.HTML(dashboard_header("overview"))

        dashboard_tabs = gr.Tabs(selected="overview", elem_id="dashboard-pages")
        dashboard_tabs.__enter__()

        overview_page = gr.Tab("Overview", id="overview", render_children=True)
        overview_page.__enter__()
        overview_metrics = gr.HTML(overview_snapshot())
        with gr.Group(elem_classes="step"):
            gr.Markdown(
                "<span class='section-kicker'>Quick actions</span>\n\n"
                "## Keep production moving\n\n"
                "Use **Clip Studio** for hands-on editing, **Publishing** to connect accounts and "
                "approve posts, **Calendar** for manual uploads, or **OPUS Automation** to let the "
                "campaign runner generate and schedule clips for you."
            )
            with gr.Row():
                overview_studio = gr.Button("Create clips", variant="primary", elem_classes="primary-action")
                overview_opus = gr.Button("Open OPUS automation")
                overview_calendar = gr.Button("View upload calendar")
        overview_page.__exit__(None, None, None)

        studio_page = gr.Tab("Clip Studio", id="studio", render_children=True)
        studio_page.__enter__()

        with gr.Group(elem_classes="step"):
            gr.Markdown("<span class='section-kicker'>Create</span>\n\n## 1 · Upload and find moments")
            with gr.Row():
                video_input = gr.Video(
                    label="Source video",
                    sources=["upload"],
                    format=None,
                    height=360,
                    scale=3,
                )
                with gr.Column(scale=2):
                    profile = gr.Dropdown(
                        choices=["auto", *profile_values()], value="auto", label="Content profile"
                    )
                    transcription_model = gr.Dropdown(
                        choices=["tiny", "base", "small", "medium", "large-v3"],
                        value="small",
                        allow_custom_value=True,
                        label="Transcription model",
                    )
                    with gr.Row():
                        minimum_duration = gr.Number(value=20, label="Minimum seconds", minimum=1)
                        maximum_duration = gr.Number(value=36, label="Maximum seconds", minimum=1)
                    maximum_clips = gr.Slider(1, 20, value=5, step=1, label="Maximum clips")
                    transcript_formats = gr.CheckboxGroup(
                        choices=["json", "txt", "srt"],
                        value=["json", "txt", "srt"],
                        label="Transcript downloads",
                    )
                    use_multimodal = gr.Checkbox(
                        value=True,
                        label="Use local audio + visual analysis",
                        info=(
                            "Recommended for sports, gaming, reactions, and limited-dialogue video. "
                            "The first run downloads the local AST and CLIP models."
                        ),
                    )
                    analyze_button = gr.Button(
                        "Transcribe and find clips", variant="primary", elem_id="primary-action"
                    )
            discovery_status = gr.Markdown("Upload a video to begin.")
            transcript_downloads = gr.Files(label="Transcript downloads", interactive=False)

        with gr.Group(elem_classes="step"):
            gr.Markdown("## 2 · Review and adjust candidates")
            candidate_table = gr.Dataframe(
                headers=list(CANDIDATE_HEADERS),
                datatype=["bool", "number", "number", "number", "number", "number", "str"],
                type="array",
                interactive=True,
                static_columns=[1, 4, 5, 6],
                wrap=True,
                label="Candidate clips",
            )
            with gr.Row():
                selected_candidate = gr.Dropdown(
                    choices=[], label="Selected candidate", interactive=True, scale=1
                )
                edit_start = gr.Number(label="Start time (seconds)", scale=1)
                edit_end = gr.Number(label="End time (seconds)", scale=1)
                apply_timing = gr.Button("Apply timestamps", scale=1)
            with gr.Row():
                accept_button = gr.Button("Accept selected", variant="primary")
                reject_button = gr.Button("Reject selected", variant="stop")
            review_status = gr.Markdown("Review controls become available after analysis.")

        with gr.Group(elem_classes="step"):
            gr.Markdown("## 3 · Style and export")
            with gr.Row():
                output_mode = gr.Dropdown(
                    choices=list(OUTPUT_MODES), value="All versions", label="Output versions"
                )
                quality = gr.Dropdown(
                    choices=["low", "medium", "high"], value="medium", label="Video quality"
                )
                placement = gr.Dropdown(
                    choices=["bottom", "center", "top"], value="bottom", label="Subtitle placement"
                )
            with gr.Row():
                font_size = gr.Slider(8, 120, value=72, step=1, label="Subtitle font size")
                outline = gr.Slider(0, 12, value=3, step=1, label="Outline width")
                margin_vertical = gr.Slider(
                    0, 600, value=360, step=5, label="Vertical margin"
                )
                subtitle_background = gr.Checkbox(value=False, label="Subtitle background")
            with gr.Row():
                word_highlight = gr.Checkbox(
                    value=True, label="Highlight each spoken word (yellow)"
                )
                highlight_color = gr.Textbox(
                    value="#FFD400", label="Highlight color", max_lines=1
                )
                words_per_caption = gr.Slider(
                    1, 8, value=3, step=1, label="Words per caption"
                )
            with gr.Row():
                generate_button = gr.Button("Generate accepted clips", variant="primary")
                regenerate_button = gr.Button("Regenerate selected clip")
            export_status = gr.Markdown("Accepted clips will appear below.")
            preview_gallery = gr.Gallery(
                label="Generated clip previews",
                columns=2,
                height="auto",
                object_fit="contain",
                file_types=["video"],
                buttons=["download", "fullscreen"],
            )
            clip_downloads = gr.Files(label="Download generated files", interactive=False)

        studio_page.__exit__(None, None, None)
        publish_page = gr.Tab("Publishing", id="publish", render_children=True)
        publish_page.__enter__()

        with gr.Group(elem_classes="step"):
            gr.Markdown(
                "## 4 · Connected accounts\n"
                "Authorization opens the platform's official sign-in page. This app never asks for "
                "or stores your social-media password. Tokens are kept in Windows Credential Manager."
            )
            with gr.Row():
                connect_youtube = gr.Button("Connect YouTube")
                connect_tiktok = gr.Button("Connect TikTok")
                connect_instagram = gr.Button("Connect Instagram")
                reload_accounts = gr.Button("Reload accounts")
            accounts_table = gr.Dataframe(
                headers=["Platform", "Account", "Status", "Granted permissions", "Token expiry", "Connection ID"],
                datatype=["str", "str", "str", "str", "str", "str"],
                type="array",
                interactive=False,
                wrap=True,
                label="Authorized accounts",
            )
            with gr.Row():
                selected_account = gr.Dropdown(choices=[], label="Account", scale=2)
                refresh_account_button = gr.Button("Check / refresh", scale=1)
                disconnect_account_button = gr.Button("Disconnect", variant="stop", scale=1)
            accounts_status = gr.Markdown(
                "Configure each platform's developer credentials to enable its Connect button."
            )

        with gr.Group(elem_classes="step"):
            gr.Markdown(
                "## 5 · Review and publish\n"
                "Select a generated clip, review all metadata, and explicitly approve the final post. "
                "Nothing is published automatically."
            )
            publish_video_input = gr.File(
                label="Approved generated MP4", file_types=["video"], type="filepath"
            )
            with gr.Row():
                publish_platform = gr.Dropdown(
                    choices=["youtube", "tiktok", "instagram"], value="youtube", label="Suggestion platform"
                )
                privacy = gr.Dropdown(
                    choices=["private", "unlisted", "public", "SELF_ONLY", "MUTUAL_FOLLOW_FRIENDS", "PUBLIC_TO_EVERYONE"],
                    value="private",
                    label="Privacy",
                )
                share_to_feed = gr.Checkbox(value=True, label="Instagram: also share to Feed")
            ai_context = gr.Textbox(
                label="Clip transcript or context for optional local AI suggestions", lines=3
            )
            suggest_button = gr.Button("Suggest metadata locally with Ollama")
            publish_title = gr.Textbox(label="YouTube title", max_lines=2)
            publish_description = gr.Textbox(label="YouTube description", lines=3)
            publish_caption = gr.Textbox(label="TikTok / Instagram caption", lines=3)
            publish_hashtags = gr.Textbox(label="Hashtags", placeholder="#shorts #funny")
            final_approval = gr.Checkbox(
                value=False,
                label="I reviewed this exact clip, account, privacy, caption, and metadata and approve publication",
            )
            publish_button = gr.Button("Publish approved clip", variant="stop")
            publish_status = gr.Markdown("Publishing requires an account with the platform's publishing scope.")
            publication_history = gr.Dataframe(
                headers=["Platform", "Remote ID", "Status", "Workflow", "Title / caption", "URL"],
                datatype=["str"] * 6,
                type="array",
                interactive=False,
                wrap=True,
                label="Publication history",
            )

        publish_page.__exit__(None, None, None)
        calendar_page = gr.Tab("Calendar", id="calendar", render_children=True)
        calendar_page.__enter__()

        with gr.Group(elem_classes="step"):
            gr.Markdown(
                "## 6 · Schedule and content calendar\n"
                "Schedule only clips you have reviewed and approved. The local app must remain "
                "running at the scheduled time; jobs cannot run while this computer is off."
            )
            with gr.Row():
                scheduled_at = gr.DateTime(
                    value=(datetime.now() + timedelta(days=1)).replace(second=0, microsecond=0),
                    include_time=True,
                    type="datetime",
                    label="Publication date and time",
                )
                schedule_timezone = gr.Textbox(value="Africa/Lagos", label="Timezone")
                schedule_queue = gr.Textbox(value="default", label="Queue name")
                schedule_attempts = gr.Slider(1, 10, value=3, step=1, label="Maximum attempts")
            schedule_approval = gr.Checkbox(
                value=False,
                label="I reviewed this exact clip, account, time, privacy, caption, and metadata and approve scheduling",
            )
            with gr.Row():
                schedule_button = gr.Button("Schedule approved clip", variant="primary")
                reload_schedule = gr.Button("Refresh calendar")
                schedule_day_view = gr.Dropdown(
                    choices=[
                        ("Today", "today"), ("Tomorrow", "tomorrow"),
                        ("Next 7 days", "next_7"), ("All dates", "all"),
                    ],
                    value="today",
                    label="Show calendar day",
                )
            schedule_status = gr.Markdown("No publication is scheduled until you approve and press Schedule.")
            schedule_calendar = gr.Markdown("### Upcoming content calendar\n\nNo upcoming publications.")
            schedule_table = gr.Dataframe(
                headers=["Date/time", "Platform", "Account", "Queue", "State", "Attempts", "Title / caption", "Job ID"],
                datatype=["str"] * 8,
                type="array",
                interactive=False,
                wrap=True,
                label="All scheduled publication jobs",
            )
            with gr.Row():
                scheduled_job = gr.Dropdown(choices=[], label="Pending publication")
                cancel_schedule = gr.Button("Cancel pending publication", variant="stop")
            gr.Markdown("### Queue frequency limits")
            with gr.Row():
                policy_platform = gr.Dropdown(
                    choices=["youtube", "tiktok", "instagram"], value="youtube", label="Platform"
                )
                policy_queue = gr.Textbox(value="default", label="Queue name")
                policy_per_day = gr.Slider(1, 100, value=2, step=1, label="Maximum posts per day")
                save_policy = gr.Button("Save frequency")
            policy_status = gr.Markdown(
                "Defaults per connected account: YouTube 2/day, TikTok 1/day, Instagram 1/day."
            )
            policy_table = gr.Dataframe(
                headers=["Platform", "Queue", "Maximum per day"],
                datatype=["str", "str", "number"],
                type="array",
                interactive=False,
                label="Publishing queues",
            )

        calendar_page.__exit__(None, None, None)
        opus_page = gr.Tab("OPUS Automation", id="opus", render_children=True)
        opus_page.__enter__()

        with gr.Group(elem_classes="step"):
            gr.Markdown(
                "## 7 · Autonomous campaign inbox\n"
                "Create `campaigns\\inbox\\campaign-name`, name its video with the campaign's "
                "end date (for example `2026-10-31.mp4`), add an optional PNG/WebP sticker, "
                "then press Start OPUS."
            )
            with gr.Row():
                scan_campaigns = gr.Button("Scan campaign inbox", variant="primary")
                enable_automation = gr.Button(
                    "Start OPUS · authorize all dated inbox campaigns", variant="primary"
                )
                pause_automation = gr.Button("Pause OPUS", variant="stop")
            automation_status = gr.Markdown(
                f"Autonomous mode is **paused**. Inbox: `{runtime.campaign_inbox_dir.resolve()}`"
            )
            campaign_progress = gr.HTML(
                "<div>No campaign processing progress is available yet.</div>",
                label="Live OPUS progress",
            )
            campaign_table = gr.Dataframe(
                headers=["Campaign", "State", "Ends", "Sticker", "Accounts", "Clips", "Generation", "Jobs", "Progress", "Error"],
                datatype=["str"] * 10,
                type="array",
                interactive=False,
                wrap=True,
                label="Campaign automation status",
            )
            gr.Markdown("### Campaign and account assignments")
            with gr.Row():
                assignment_campaign = gr.Dropdown(choices=[], label="Campaign")
                assignment_accounts = gr.Dropdown(
                    choices=[], multiselect=True, label="Accounts used by this campaign"
                )
            with gr.Row():
                assignment_cancel_removed = gr.Checkbox(
                    value=True, label="Cancel pending uploads on accounts removed from this campaign"
                )
                save_assignment = gr.Button("Save campaign accounts", variant="primary")
            assignment_status = gr.Markdown(
                "Newly added accounts use the campaign's saved clips; finished uploads are never deleted."
            )
            gr.Markdown("### Clip generation controls")
            with gr.Row():
                generation_count = gr.Slider(
                    1, 20, value=2, step=1, label="How many additional clips to generate now"
                )
                request_generation = gr.Button("Generate this many more", variant="primary")
                stop_generation = gr.Button(
                    "Stop generating · keep scheduled uploads", variant="stop"
                )
            generation_status = gr.Markdown(
                "Generation runs one reel per campaign turn and stops at your requested total."
            )
            gr.Markdown("### Recurring schedule for each account")
            schedule_plan_account = gr.Dropdown(choices=[], label="Account schedule to edit")
            with gr.Row():
                schedule_plan_enabled = gr.Checkbox(value=True, label="Autonomous publishing enabled")
                schedule_plan_timezone = gr.Textbox(value="Africa/Lagos", label="Timezone")
                schedule_plan_limit = gr.Slider(1, 10, value=1, step=1, label="Maximum posts per day")
                schedule_plan_missed = gr.Dropdown(
                    choices=[
                        ("Move to the next preferred time", "next_slot"),
                        ("Upload immediately when OPUS returns", "upload_now"),
                        ("Spread overdue uploads 15 minutes apart", "spread"),
                    ],
                    value="next_slot",
                    label="If an upload time was missed",
                )
            schedule_plan_week = gr.Dataframe(
                headers=["Day", "Upload times (HH:MM, comma separated)"],
                datatype=["str", "str"],
                type="array",
                interactive=True,
                row_count=7,
                column_count=2,
                label="Weekly preferred upload times",
            )
            with gr.Row():
                schedule_slot_day = gr.Dropdown(
                    choices=WEEKDAYS, value="Monday", label="Day"
                )
                schedule_slot_time = gr.Textbox(
                    value="18:30", label="Upload time", placeholder="HH:MM", max_lines=1
                )
                add_schedule_slot = gr.Button("＋ Add upload time", variant="primary")
                remove_schedule_slot = gr.Button("− Remove upload time", variant="stop")
            save_schedule_plan = gr.Button("Save recurring account schedule", variant="primary")
            schedule_plan_status = gr.Markdown(
                "Add or remove times above, then save. These slots control future autonomous scheduling."
            )
            gr.Markdown(
                "### OPUS upload schedule and daily report\n"
                "Use **Refresh upload visibility** after changing a private YouTube video to public."
            )
            opus_day_view = gr.Dropdown(
                choices=[
                    ("Today", "today"), ("Tomorrow", "tomorrow"),
                    ("Next 7 days", "next_7"), ("All dates", "all"),
                ],
                value="today",
                label="Show OPUS uploads for",
            )
            opus_schedule_report = gr.Markdown(
                "No OPUS uploads have been scheduled yet."
            )
            with gr.Row():
                opus_job_choice = gr.Dropdown(choices=[], label="Pending upload to modify")
                opus_new_time = gr.DateTime(
                    value=(datetime.now() + timedelta(days=1)).replace(
                        hour=18, minute=30, second=0, microsecond=0
                    ),
                    include_time=True,
                    type="datetime",
                    label="New upload date and time",
                )
                opus_timezone = gr.Textbox(value="Africa/Lagos", label="Timezone")
            with gr.Row():
                opus_reschedule = gr.Button("Save new upload time", variant="primary")
                opus_next_slot = gr.Button("Move to next preferred time")
                opus_refresh_visibility = gr.Button("Refresh upload visibility")
            opus_publish_now_approval = gr.Checkbox(
                value=False,
                label="I approve publishing the selected pending upload immediately",
            )
            opus_publish_now = gr.Button("Publish selected upload now", variant="stop")
            opus_schedule_status = gr.Markdown(
                "Pending uploads can be moved before processing begins."
            )
            campaign_choice = gr.Dropdown(choices=[], label="Campaign requiring setup")
            campaign_rights = gr.Checkbox(
                value=False,
                label="I confirm I have permission to clip and publish this entire campaign",
            )
            with gr.Row():
                campaign_sticker_required = gr.Checkbox(
                    value=False, label="Campaign requires a fixed sticker / watermark"
                )
                campaign_sticker = gr.File(
                    label="Transparent campaign sticker (PNG or WebP)",
                    file_types=["image"],
                    type="filepath",
                )
                campaign_sticker_position = gr.Dropdown(
                    choices=[
                        "top-left", "top-center", "top-right",
                        "bottom-left", "bottom-center", "bottom-right",
                    ],
                    value="top-center",
                    label="Sticker position",
                )
            with gr.Row():
                campaign_sticker_width = gr.Slider(
                    3, 40, value=30, step=1, label="Sticker width (% of video)"
                )
                campaign_sticker_opacity = gr.Slider(
                    0.1, 1.0, value=1.0, step=0.05, label="Sticker opacity"
                )
                campaign_accounts = gr.Dropdown(
                    choices=[], multiselect=True, label="Destination accounts (defaults to all)"
                )
            youtube_public_audit = gr.Checkbox(
                value=False,
                label="My YouTube API project passed Google's audit and may upload publicly",
            )
            gr.Markdown(
                "If that audit box is not checked, YouTube jobs stay private. TikTok autonomous "
                "exports are drafts requiring your final approval. Instagram publishes only when "
                "the connected professional account and approved permissions allow it. Daily limits: "
                "YouTube 2/account, TikTok 1/account, Instagram 1/account."
            )
            gr.Markdown(
                "**OPUS naming:** name each source video with the campaign end date, such as "
                "`2026-10-31.mp4`. Put an optional PNG/WebP in the same campaign folder and "
                "OPUS automatically uses it as the fixed sticker. Pressing Start OPUS confirms "
                "you have publishing rights for every dated video in this inbox."
            )
            arm_campaign_button = gr.Button("Save settings and arm campaign", variant="primary")
            campaign_links = gr.HTML(build_channel_report([]))
            with gr.Group(elem_classes=["step", "danger-zone"]):
                gr.Markdown(
                    "### Delete or archive a campaign\n"
                    "Pending uploads are cancelled and the source folder is moved to "
                    "`campaigns\\archive`, so it will not return on the next scan. Published posts "
                    "are never deleted. A state backup is created first."
                )
                delete_campaign_confirm = gr.Checkbox(
                    value=False,
                    label="I understand this removes the selected campaign from active OPUS",
                )
                delete_campaign_button = gr.Button(
                    "Delete selected campaign from OPUS", variant="stop"
                )
                delete_campaign_status = gr.Markdown(
                    "Choose the campaign in **Campaign and account assignments** above."
                )
            gr.Markdown("### Automatic state backups")
            with gr.Row():
                backup_choice = gr.Dropdown(choices=[], label="Recoverable backup")
                create_backup = gr.Button("Back up now")
                restore_backup = gr.Button("Restore selected backup", variant="stop")
            backup_confirm = gr.Checkbox(
                value=False,
                label="I understand restoring replaces the campaign, schedule, publication, and account-reference state",
            )
            backup_status = gr.Markdown(
                "OPUS creates a startup backup and another every six hours, keeping the newest 30. Login tokens remain in Windows Credential Manager and are never copied."
            )
            campaign_refresh_timer = gr.Timer(value=10, active=True)

        opus_page.__exit__(None, None, None)
        dashboard_tabs.__exit__(None, None, None)
        main_column.__exit__(None, None, None)
        app_shell.__exit__(None, None, None)

        def navigate(page: str):
            return gr.Tabs(selected=page), dashboard_header(page)

        scroll_to_top = "() => { window.scrollTo({top: 0, behavior: 'smooth'}); return []; }"
        nav_overview.click(
            lambda: navigate("overview"), outputs=[dashboard_tabs, page_header],
            queue=False, js=scroll_to_top,
        )
        nav_studio.click(
            lambda: navigate("studio"), outputs=[dashboard_tabs, page_header],
            queue=False, js=scroll_to_top,
        )
        nav_publish.click(
            lambda: navigate("publish"), outputs=[dashboard_tabs, page_header],
            queue=False, js=scroll_to_top,
        )
        nav_calendar.click(
            lambda: navigate("calendar"), outputs=[dashboard_tabs, page_header],
            queue=False, js=scroll_to_top,
        )
        nav_opus.click(
            lambda: navigate("opus"), outputs=[dashboard_tabs, page_header],
            queue=False, js=scroll_to_top,
        )
        overview_studio.click(
            lambda: navigate("studio"), outputs=[dashboard_tabs, page_header],
            queue=False, js=scroll_to_top,
        )
        overview_opus.click(
            lambda: navigate("opus"), outputs=[dashboard_tabs, page_header],
            queue=False, js=scroll_to_top,
        )
        overview_calendar.click(
            lambda: navigate("calendar"), outputs=[dashboard_tabs, page_header],
            queue=False, js=scroll_to_top,
        )
        analyze_button.click(
            analyze_handler,
            inputs=[
                video_input,
                profile,
                minimum_duration,
                maximum_duration,
                maximum_clips,
                transcription_model,
                transcript_formats,
                use_multimodal,
            ],
            outputs=[
                session_state,
                candidate_table,
                transcript_downloads,
                discovery_status,
                selected_candidate,
                edit_start,
                edit_end,
            ],
            concurrency_limit=1,
        )
        selected_candidate.change(
            editor_handler,
            inputs=[candidate_table, selected_candidate],
            outputs=[edit_start, edit_end],
        )
        accept_button.click(
            lambda rows, index: decision_handler(rows, index, True),
            inputs=[candidate_table, selected_candidate],
            outputs=[candidate_table, review_status],
        )
        reject_button.click(
            lambda rows, index: decision_handler(rows, index, False),
            inputs=[candidate_table, selected_candidate],
            outputs=[candidate_table, review_status],
        )
        apply_timing.click(
            timing_handler,
            inputs=[session_state, candidate_table, selected_candidate, edit_start, edit_end],
            outputs=[candidate_table, review_status],
        )
        common_generation_inputs = [
            session_state,
            candidate_table,
            output_mode,
            quality,
            font_size,
            placement,
            outline,
            subtitle_background,
            margin_vertical,
            word_highlight,
            highlight_color,
            words_per_caption,
        ]
        generate_button.click(
            generate_handler,
            inputs=common_generation_inputs,
            outputs=[preview_gallery, clip_downloads, export_status],
            concurrency_limit=1,
        )
        regenerate_button.click(
            regenerate_handler,
            inputs=[
                session_state,
                candidate_table,
                selected_candidate,
                output_mode,
                quality,
                font_size,
                placement,
                outline,
                subtitle_background,
                margin_vertical,
                word_highlight,
                highlight_color,
                words_per_caption,
            ],
            outputs=[preview_gallery, clip_downloads, export_status],
            concurrency_limit=1,
        )
        app.load(overview_snapshot, outputs=[overview_metrics])
        app.load(load_accounts_handler, outputs=[accounts_table, selected_account])
        app.load(load_campaign_accounts_handler, outputs=[campaign_accounts])
        app.load(publication_rows, outputs=[publication_history])
        app.load(
            lambda: refresh_schedule_handler("today"),
            outputs=[schedule_table, scheduled_job, schedule_calendar],
        )
        app.load(policy_rows, outputs=[policy_table])
        app.load(
            campaign_snapshot,
            outputs=[campaign_table, campaign_choice, campaign_links, automation_status, campaign_progress],
        )
        app.load(
            lambda: opus_schedule_snapshot("today"),
            outputs=[opus_schedule_report, opus_job_choice],
        )
        app.load(
            campaign_assignment_snapshot,
            outputs=[assignment_campaign, assignment_accounts],
        )
        app.load(
            account_plan_snapshot,
            outputs=[
                schedule_plan_account, schedule_plan_enabled, schedule_plan_timezone,
                schedule_plan_limit, schedule_plan_missed, schedule_plan_week,
            ],
        )
        app.load(backup_snapshot, outputs=[backup_choice])
        connect_youtube.click(
            lambda: connect_handler("youtube"),
            outputs=[accounts_table, selected_account, accounts_status],
            concurrency_limit=1,
        )
        connect_tiktok.click(
            lambda: connect_handler("tiktok"),
            outputs=[accounts_table, selected_account, accounts_status],
            concurrency_limit=1,
        )
        connect_instagram.click(
            lambda: connect_handler("instagram"),
            outputs=[accounts_table, selected_account, accounts_status],
            concurrency_limit=1,
        )
        reload_accounts.click(load_accounts_handler, outputs=[accounts_table, selected_account])
        refresh_account_button.click(
            refresh_account_handler,
            inputs=[selected_account],
            outputs=[accounts_table, selected_account, accounts_status],
            concurrency_limit=1,
        )
        disconnect_account_button.click(
            disconnect_handler,
            inputs=[selected_account],
            outputs=[accounts_table, selected_account, accounts_status],
            concurrency_limit=1,
        )
        suggest_button.click(
            suggest_handler,
            inputs=[publish_platform, ai_context],
            outputs=[publish_title, publish_description, publish_caption, publish_hashtags, publish_status],
            concurrency_limit=1,
        )
        publish_button.click(
            publish_handler,
            inputs=[
                publish_video_input,
                selected_account,
                publish_title,
                publish_description,
                publish_caption,
                publish_hashtags,
                privacy,
                share_to_feed,
                final_approval,
            ],
            outputs=[publication_history, publish_status],
            concurrency_limit=1,
        )
        schedule_button.click(
            schedule_handler,
            inputs=[
                publish_video_input,
                selected_account,
                publish_title,
                publish_description,
                publish_caption,
                publish_hashtags,
                privacy,
                share_to_feed,
                scheduled_at,
                schedule_timezone,
                schedule_queue,
                schedule_attempts,
                schedule_approval,
                schedule_day_view,
            ],
            outputs=[schedule_table, scheduled_job, schedule_calendar, schedule_status],
            concurrency_limit=1,
        )
        reload_schedule.click(
            refresh_schedule_handler,
            inputs=[schedule_day_view],
            outputs=[schedule_table, scheduled_job, schedule_calendar],
        )
        schedule_day_view.change(
            refresh_schedule_handler,
            inputs=[schedule_day_view],
            outputs=[schedule_table, scheduled_job, schedule_calendar],
        )
        cancel_schedule.click(
            cancel_schedule_handler,
            inputs=[scheduled_job, schedule_day_view],
            outputs=[schedule_table, scheduled_job, schedule_calendar, schedule_status],
            concurrency_limit=1,
        )
        save_policy.click(
            policy_handler,
            inputs=[policy_platform, policy_queue, policy_per_day],
            outputs=[policy_table, policy_status],
            concurrency_limit=1,
        )
        scan_campaigns.click(
            scan_campaigns_handler,
            outputs=[campaign_table, campaign_choice, campaign_links, automation_status, campaign_progress],
            concurrency_limit=1,
        )
        arm_campaign_button.click(
            arm_campaign_handler,
            inputs=[
                campaign_choice,
                campaign_rights,
                campaign_sticker_required,
                campaign_sticker,
                campaign_sticker_position,
                campaign_sticker_width,
                campaign_sticker_opacity,
                campaign_accounts,
                youtube_public_audit,
            ],
            outputs=[campaign_table, campaign_choice, campaign_links, automation_status, campaign_progress],
            concurrency_limit=1,
        )
        enable_automation.click(
            start_opus_handler,
            outputs=[campaign_table, campaign_choice, campaign_links, automation_status, campaign_progress],
        )
        pause_automation.click(
            lambda: set_automation_handler(False),
            outputs=[campaign_table, campaign_choice, campaign_links, automation_status, campaign_progress],
        )
        campaign_refresh_timer.tick(
            campaign_snapshot,
            outputs=[campaign_table, campaign_choice, campaign_links, automation_status, campaign_progress],
        )
        campaign_refresh_timer.tick(
            opus_schedule_snapshot,
            inputs=[opus_day_view],
            outputs=[opus_schedule_report, opus_job_choice],
        )
        campaign_refresh_timer.tick(
            campaign_assignment_snapshot,
            inputs=[assignment_campaign],
            outputs=[assignment_campaign, assignment_accounts],
        )
        campaign_refresh_timer.tick(overview_snapshot, outputs=[overview_metrics])
        opus_day_view.change(
            opus_schedule_snapshot,
            inputs=[opus_day_view],
            outputs=[opus_schedule_report, opus_job_choice],
        )
        opus_reschedule.click(
            reschedule_opus_handler,
            inputs=[opus_job_choice, opus_new_time, opus_timezone, opus_day_view],
            outputs=[opus_schedule_report, opus_job_choice, opus_schedule_status],
            concurrency_limit=1,
        )
        opus_refresh_visibility.click(
            refresh_visibility_handler,
            inputs=[opus_day_view],
            outputs=[opus_schedule_report, opus_job_choice, opus_schedule_status],
            concurrency_limit=1,
        )
        opus_publish_now.click(
            publish_opus_now_handler,
            inputs=[opus_job_choice, opus_publish_now_approval, opus_day_view],
            outputs=[opus_schedule_report, opus_job_choice, opus_schedule_status],
            concurrency_limit=1,
        )
        opus_next_slot.click(
            next_slot_opus_handler,
            inputs=[opus_job_choice, opus_day_view],
            outputs=[opus_schedule_report, opus_job_choice, opus_schedule_status],
            concurrency_limit=1,
        )
        assignment_campaign.change(
            load_campaign_assignment_handler,
            inputs=[assignment_campaign],
            outputs=[assignment_accounts],
        )
        save_assignment.click(
            save_campaign_assignment_handler,
            inputs=[assignment_campaign, assignment_accounts, assignment_cancel_removed],
            outputs=[assignment_accounts, assignment_status],
            concurrency_limit=1,
        )
        request_generation.click(
            request_generation_handler,
            inputs=[assignment_campaign, generation_count],
            outputs=[generation_status],
            concurrency_limit=1,
        )
        stop_generation.click(
            stop_generation_handler,
            inputs=[assignment_campaign],
            outputs=[generation_status],
            concurrency_limit=1,
        )
        schedule_plan_account.change(
            load_account_plan_handler,
            inputs=[schedule_plan_account],
            outputs=[
                schedule_plan_enabled, schedule_plan_timezone, schedule_plan_limit,
                schedule_plan_missed, schedule_plan_week,
            ],
        )
        save_schedule_plan.click(
            save_account_plan_handler,
            inputs=[
                schedule_plan_account, schedule_plan_enabled, schedule_plan_timezone,
                schedule_plan_limit, schedule_plan_missed, schedule_plan_week,
            ],
            outputs=[schedule_plan_status],
            concurrency_limit=1,
        )
        add_schedule_slot.click(
            lambda rows, day, value: edit_schedule_slot_handler(
                rows, day, value, False
            ),
            inputs=[schedule_plan_week, schedule_slot_day, schedule_slot_time],
            outputs=[schedule_plan_week, schedule_plan_status],
            concurrency_limit=1,
        )
        remove_schedule_slot.click(
            lambda rows, day, value: edit_schedule_slot_handler(
                rows, day, value, True
            ),
            inputs=[schedule_plan_week, schedule_slot_day, schedule_slot_time],
            outputs=[schedule_plan_week, schedule_plan_status],
            concurrency_limit=1,
        )
        delete_campaign_button.click(
            delete_campaign_handler,
            inputs=[assignment_campaign, delete_campaign_confirm],
            outputs=[
                campaign_table, campaign_choice, campaign_links, automation_status,
                campaign_progress, assignment_campaign, assignment_accounts,
                delete_campaign_status, delete_campaign_confirm,
            ],
            concurrency_limit=1,
        )
        create_backup.click(
            create_backup_handler,
            outputs=[backup_choice, backup_status],
            concurrency_limit=1,
        )
        restore_backup.click(
            restore_backup_handler,
            inputs=[backup_choice, backup_confirm],
            outputs=[backup_choice, backup_status],
            concurrency_limit=1,
        )
    return app


def launch_app(
    *,
    host: str = "127.0.0.1",
    port: int = 7860,
    inbrowser: bool = True,
    settings: Settings | None = None,
) -> None:
    """Launch the queued local UI."""

    runtime = settings or Settings.from_environment()
    app = create_app(runtime)
    worker = None
    automation_worker = None
    backup_worker = None
    if runtime.social_enabled:
        worker = SchedulerWorker(
            ScheduleStore(runtime.output_dir / "schedule.json"),
            AccountStore(runtime.account_store_dir),
            PublicationLedger(runtime.output_dir / "publications.json"),
            ffprobe_binary=runtime.ffprobe_binary,
        )
        worker.start()
        automation_worker = AutomationWorker(
            runtime.campaign_inbox_dir,
            CampaignStore(runtime.output_dir / "automation.json"),
            AccountStore(runtime.account_store_dir),
            ScheduleStore(runtime.output_dir / "schedule.json"),
            runtime,
        )
        automation_worker.start()
        backup_worker = BackupWorker(BackupManager(runtime.output_dir, runtime.account_store_dir))
        backup_worker.start()
    try:
        app.queue(default_concurrency_limit=1, max_size=20).launch(
            server_name=host,
            server_port=port,
            inbrowser=inbrowser,
            share=False,
            show_error=True,
            css=APP_CSS,
            allowed_paths=[str(runtime.output_dir.resolve())],
        )
    finally:
        if backup_worker is not None:
            backup_worker.stop()
        if automation_worker is not None:
            automation_worker.stop()
        if worker is not None:
            worker.stop()
