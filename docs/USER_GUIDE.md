# AI Video Clipper User Guide

This guide covers the supported local Windows workflow for version 0.11.0. The application is review-first: it does not select, publish, or schedule a post without a user action.

## 1. Start the application

From PowerShell:

```powershell
cd "C:\Users\YOUR-NAME\Documents\Clipping ai"
.\.venv\Scripts\Activate.ps1
python main.py web
```

Keep that terminal open. Visit `http://127.0.0.1:7860` if the browser does not open automatically.

## 2. Find clips

1. Select a local source video in **Upload and find moments**.
2. Choose a profile or leave automatic classification enabled.
3. Set minimum/maximum clip length and the requested number of candidates.
4. Use the `tiny` Whisper model for a fast test or `small` for better CPU accuracy.
5. Leave multimodal analysis enabled when visual or audio reactions matter.
6. Start analysis and keep the page open until candidates appear.

The first run can download Whisper, AST, CLIP, and Ollama model data. Later runs reuse local caches.

## 3. Review candidates

Listen to and inspect every proposed moment. Accept useful candidates, reject unsuitable ones, and adjust start/end timestamps when needed. Model scores are rankings, not guarantees. Confirm that you have the right to use the source material.

## 4. Style and export

For the current vertical style:

- Output: **Blurred background**
- Subtitle placement: **Bottom**
- Font size: **72**
- Outline: **5**
- Vertical margin: **360**
- Spoken-word highlighting: enabled
- Highlight color: `#FFD400`
- Words per caption: **3**

Generate the accepted candidate, preview it, and download the MP4 if desired. Word highlighting uses exact word timestamps when available and proportional estimates when the transcript contains only sentence timestamps.

## 5. Connect a social account

For the first connection on each platform, set developer credentials in the PowerShell session that launches the app. To add another account on that platform, the app can reuse developer credentials already saved in Windows Credential Manager. Never paste a client secret into chat, source code, screenshots, or Git.

```powershell
$env:YOUTUBE_CLIENT_ID = Read-Host -Prompt "Paste client ID now"
$secret = Read-Host -Prompt "Paste client secret now" -AsSecureString
$env:YOUTUBE_CLIENT_SECRET = [Net.NetworkCredential]::new("", $secret).Password
python main.py web
```

Use **Connected accounts** to start the official OAuth flow. Tokens are stored in Windows Credential Manager. Account display metadata is stored under `.account-store`; the token itself is not written there.

## 6. Publish a reviewed clip

1. Select the exact generated MP4.
2. Select the destination account.
3. Review the title, description/caption, hashtags, privacy, and feed setting.
4. Check the final approval box.
5. Publish.

YouTube publishing has been live-tested with a private upload. TikTok and Instagram adapters are covered by mocked API tests but still require validation with each user's eligible live accounts. Platform audits, scopes, quotas, account eligibility, and visibility rules still apply.

## 7. Schedule a publication

The scheduler uses the same selected clip, account, and metadata from the publishing section.

1. Choose a future local date/time and confirm the timezone.
2. Choose a queue name such as `default`, `comedy`, or `campaign-a`.
3. Leave the default maximum of three attempts unless there is a reason to change it.
4. Review everything again and check the scheduling approval box.
5. Press **Schedule approved clip**.

Pending jobs can be cancelled. The calendar shows scheduled, processing, published, failed, and cancelled states. Temporary network, server, timeout, and rate-limit errors use exponential backoff. Permanent validation and authorization errors fail without wasteful retries.

The scheduler is not a cloud service. The computer must be awake, online, and running the app at the publication time. If the app stops during processing, stale work is recovered at the next start and the publication ledger is checked before any retry to prevent duplicate uploads.

## 8. Queue frequency

Defaults:

| Platform | Default queue maximum |
| --- | ---: |
| YouTube | 2 per account per day |
| TikTok | 1 per account per day |
| Instagram | 1 per account per day |

Limits apply per platform, connected account, queue name, and local calendar date. Change them in **Queue frequency limits** only after considering the platform's own quotas and anti-spam rules.

## 9. Autonomous campaigns

Create one folder per campaign under `campaigns\inbox`. Name its source video with the final campaign date. For example:

```text
campaigns\inbox\new-campaign\2026-10-31.mp4
```

If a campaign requires a fixed trademark, place one PNG/WebP image beside its video. Open section **7 · Autonomous campaign inbox** and press **Start OPUS**. Pressing that button confirms that every dated campaign in the inbox is authorized for clipping and publishing. OPUS automatically selects all available connected accounts and detects the sticker. A video with a missing, invalid, or past date is held instead of published.

OPUS transcribes each source, selects candidates ranked 3 or better, builds enough unique candidates for the remaining campaign period when the source permits, formats them with the established subtitle style, adds the detected sticker, writes titles/captions/hashtags with the local Ollama model, and fills the publication calendar. It rotates between campaigns while filling slots, checks existing jobs and uploads to prevent duplicates, and stops scheduling at the campaign end date. Defaults in Africa/Lagos are:

If the local writing model returns too few highlights, OPUS now replenishes the inventory from duration-valid transcript passages distributed across the entire source. Model-selected highlights keep priority; fallback passages are grounded in the saved transcript, deduplicated, and limited to at most one second of overlap. OPUS renders one new inventory reel per fair campaign turn, preserving existing reels and candidate indexes instead of retranscribing or rebuilding the whole campaign.

Use **Clip generation controls** to request an exact number of additional rendered clips for one campaign. OPUS stops rendering when that target is reached. **Stop generating · keep scheduled uploads** prevents new rendering for that campaign without cancelling its existing publication calendar; a reel already inside FFmpeg finishes safely before the stop takes effect.

| Platform | Daily limit per account | Planned time |
| --- | ---: | --- |
| YouTube | 2 | 18:30 and 21:00 |
| TikTok | 1 | Day-specific, usually 12:00 or 17:00 |
| Instagram | 1 | 19:30 |

YouTube stays private unless the API project has passed Google's required audit and you explicitly check that fact. TikTok is prepared as an official draft so you can complete its creator-consent step in TikTok. Instagram publishes only when the connected professional account and approved permission support publishing. These safeguards are platform requirements, not paid upgrades in this tool.

The OPUS channel report groups platform links by campaign and destination account as jobs finish. Use **Pause OPUS** to stop starting new work; already scheduled posts remain on the calendar and can be cancelled there.

The **OPUS upload schedule and daily report** shows every planned time, campaign, destination account, job state, intended privacy, current remote visibility, and publication link. Select a pending upload, choose a new local date/time, and press **Save new upload time** to move it while preserving daily limits. After changing a YouTube video in YouTube Studio, press **Refresh upload visibility** to confirm whether it is still private or is now public.

Both the manual content calendar and the OPUS calendar default to **Today**. Use the day selector to switch between **Today**, **Tomorrow**, **Next 7 days**, and **All dates**. Calendar timestamps include the weekday, and current-day rows are marked **TODAY** so a large future queue never hides the uploads requiring attention now.

For quicker calendar changes, select a pending upload and use **Move to next preferred time**. To publish before its scheduled time, check the explicit approval box and press **Publish selected upload now**; the local publishing worker normally begins within 15 seconds. Generation can remain stopped while existing scheduled or immediately released uploads continue normally.

Use **Campaign and account assignments** to add or remove destination accounts from any existing campaign. Adding an account re-arms the campaign and reuses its saved transcript and clip pool. Removing an account can also cancel that account's pending campaign uploads; already published uploads are never deleted.

Use **Recurring schedule for each account** to set the timezone, daily limit, enabled/paused state, preferred times for every weekday, and the missed-upload rule. The three missed-upload choices are: upload immediately when OPUS returns, move to the next preferred time, or spread overdue uploads 15 minutes apart. These account plans control future autonomous jobs and do not change manual publishing queues.

OPUS creates a secret-free state backup when the app starts and every six hours, retaining the newest 30 archives under `output/backups`. The interface can create an immediate backup or restore a selected archive. Backups contain campaign, calendar, publication, and account-reference JSON only; OAuth tokens remain exclusively in the operating-system credential vault. Restart the app after a restore.

For daily startup at 07:30, run this once from an ordinary PowerShell window:

```powershell
.\scripts\install_daily_autostart.ps1
```

Windows may start a missed task when the computer becomes available. The PC must still be awake, online, signed into the same Windows user, and able to reach Ollama and the platform APIs.

## 10. Cache and disk usage

Model weights under `models` are not removed by cache maintenance.

```powershell
python main.py cache status
python main.py cache prune --older-than-days 30
```

The prune command is a dry run unless `--confirm` is included:

```powershell
python main.py cache prune --older-than-days 30 --confirm
```

## 11. Important files

| Path | Contents |
| --- | --- |
| `input` | Source videos placed by the user |
| `output/transcripts` | JSON, SRT, and text transcripts |
| `output/analysis` | Candidate analysis manifests |
| `output/clips` | Generated and formatted clips |
| `output/publications.json` | Publication IDs and duplicate-prevention ledger |
| `output/schedule.json` | Calendar jobs, retry history, and queue policies |
| `output/automation.json` | Campaign configuration, progress, and collected links |
| `campaigns/inbox` | One subfolder and source video for each campaign |
| `.cache` | Regenerable audio/transcript/multimodal cache |
| `models` | Downloaded local model weights |
| `.account-store/accounts.json` | Non-secret account metadata |

Back up `output` if publication history and schedules matter. Windows Credential Manager must be backed up or reauthorized separately; copying `.account-store` does not copy OAuth tokens.

## 12. Command-line recovery

```powershell
python main.py accounts list
python main.py schedule list
python main.py schedule run
python main.py cache status
python -m pytest
```

If a job fails because authorization expired, reconnect the account, review the failed job, and create a new approved schedule. Failed jobs are retained for audit history rather than silently reset.

## 13. Supported deployment status

The supported configuration is a single local Windows user on Python 3.11 or 3.12. Docker provides a compatible CPU processing/review deployment with social features disabled by default. See [DEPLOYMENT.md](DEPLOYMENT.md).

This application is not represented as production-ready. It has automated tests and a live private YouTube test, but it has not undergone an independent security audit, multi-user hardening, load testing, high-availability validation, or live TikTok/Instagram certification.
