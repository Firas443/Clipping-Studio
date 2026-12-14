# AI Video Clipper & Social Media Publisher

Phases 1 through 11 provide local video processing, speech transcription, multimodal selection, automatic clip generation, social formatting, review, official OAuth account connections, review-gated publishing, a durable publishing calendar, tests, operational hardening, and supported deployment documentation. The supported target is a single local Windows user; the project is not represented as production-ready.

## Requirements

- Windows 10 or Windows 11
- Python 3.11 or 3.12 (Python 3.12 is recommended on Windows)
- FFmpeg and FFprobe available on `PATH`
- Ollama for Windows with a local text model for Phase 3

Faster-Whisper 1.2.x is the local transcription engine. Its model files are downloaded on first use; no paid API key is required. `pytest` is used for development and testing.

Phase 7 uses the BSD-licensed MIT Audio Spectrogram Transformer fine-tuned on AudioSet and OpenAI CLIP through Hugging Face Transformers. Their first use downloads approximately 346 MB and 605 MB of weights respectively into `models\multimodal\`; subsequent runs use the local cache. No paid API key is required.

Phase 3 uses Ollama's local HTTP API and structured JSON output. The default model is `qwen3:4b`; it is configurable and does not require a paid API.

## Windows installation

### Automatic setup for a new computer

After copying the clean project folder to another Windows 10/11 computer, open PowerShell in the project and run:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1
```

Or double-click `setup_windows.bat`. This installs or configures Python 3.12, the virtual environment, all packages from `requirements.txt`, portable FFmpeg/FFprobe, Ollama, and the default `qwen3:4b` model. See [FRIEND_SETUP.md](FRIEND_SETUP.md) before sharing so private videos, account metadata, generated media, and local caches are excluded. A beginner-friendly startup and social-account walkthrough is available in [TUTORIAL.txt](TUTORIAL.txt).

Open PowerShell in this project directory.

1. Install Python 3.12 from [python.org](https://www.python.org/downloads/) if it is not already installed. Enable **Add Python to PATH** during setup.
2. Install FFmpeg with one of these methods:

   ```powershell
   winget install --id Gyan.FFmpeg -e
   ```

   Or download a Windows build from [ffmpeg.org](https://ffmpeg.org/download.html), extract it, and add its `bin` directory to your user `PATH`.
3. Close and reopen PowerShell, then confirm both tools are available:

   ```powershell
   ffmpeg -version
   ffprobe -version
   ```
4. Create and activate a virtual environment, then install the project:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   python -m pip install -e ".[dev]"
   ```

   If PowerShell blocks activation, run this once for the current shell:

   ```powershell
   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
   ```

5. For Phase 3, install [Ollama for Windows](https://ollama.com/download/windows). It installs without administrator privileges and normally starts in the background. Open a new PowerShell window and download the default model:

   ```powershell
   ollama --version
   ollama pull qwen3:4b
   ollama list
   ```

   The `qwen3:4b` download is approximately 2.5 GB. For a smaller, less capable model, use `qwen3:1.7b` and pass that model name to the analysis command.

If FFmpeg cannot be added to `PATH`, copy `.env.example` to `.env` for reference and set the executable locations in the current PowerShell session:

```powershell
$env:FFMPEG_BINARY = "C:\ffmpeg\bin\ffmpeg.exe"
$env:FFPROBE_BINARY = "C:\ffmpeg\bin\ffprobe.exe"
```

The application reads environment variables directly; it does not automatically load `.env` files.

## Commands

Use the installed command (`video-clipper`) or the convenience entry point (`python main.py`).

### Local web interface

On Windows, double-click `start_web.bat`. The app opens at `http://127.0.0.1:7860` and remains available while its terminal window is open.

Alternatively, start it from the activated project environment:

```powershell
python main.py web
```

The interface guides the full workflow:

1. Upload a source video and configure the profile, duration range, clip count, Whisper model, transcript formats, and whether to use multimodal analysis.
2. Wait for queued local transcription, Ollama analysis, semantic audio-event detection, and representative-frame analysis; progress is displayed in the page.
3. Accept or reject candidates and edit exact start/end timestamps.
4. Choose original, center-cropped 9:16, blurred-background 9:16, or all versions; configure subtitle appearance.
5. Generate all accepted candidates or regenerate one selected candidate, preview the videos, and download the MP4/SRT files.
6. Select an exported MP4, choose a connected account, optionally generate local metadata suggestions, review every field and privacy choice, explicitly approve, and publish.
7. Schedule an approved clip for a future date/time, monitor its queue state in the content calendar, or cancel it before processing begins.

The server binds only to `127.0.0.1` by default, Gradio analytics are disabled, and public sharing is disabled. Processing still uses the same validated local pipeline as the CLI.

See the [complete user guide](docs/USER_GUIDE.md), [deployment guide](docs/DEPLOYMENT.md), and [security notes](docs/SECURITY.md).

The multimodal checkbox is enabled by default. Turn it off when you want the faster transcript-only Phase 3 behavior.

### Social account connections (Phase 8)

The Connected accounts section supports multiple accounts per platform, shows granted permissions and token expiry, refreshes supported credentials, marks rejected/expired credentials for reauthorization, and disconnects accounts. Authorization always happens on the platform's official page. Access and refresh tokens are stored in Windows Credential Manager; `.account-store\accounts.json` contains display metadata only.

For the first connection on each platform, register a developer application and its exact callback URL, then set its credentials in the PowerShell window that launches the app. Subsequent connections can reuse credentials from the most recently connected account on the same platform that has credentials saved in Windows Credential Manager. Credentials explicitly configured in PowerShell take precedence. The default callback URLs are:

```text
http://127.0.0.1:8765/oauth/callback/youtube
http://127.0.0.1:8765/oauth/callback/tiktok
http://127.0.0.1:8765/oauth/callback/instagram
```

Configure only the platforms you want:

```powershell
$env:YOUTUBE_CLIENT_ID = "your Google OAuth client ID"
$env:YOUTUBE_CLIENT_SECRET = "your Google OAuth client secret"

$env:TIKTOK_CLIENT_KEY = "your TikTok client key"
$env:TIKTOK_CLIENT_SECRET = "your TikTok client secret"

$env:INSTAGRAM_APP_ID = "your Meta app ID"
$env:INSTAGRAM_APP_SECRET = "your Meta app secret"
python main.py web
```

Platform setup and review restrictions:

- **YouTube:** enable YouTube Data API v3 and create an OAuth client in Google Cloud using the [official server-side OAuth guide](https://developers.google.com/youtube/v3/guides/auth/server-side-web-apps). The app requests channel read access plus `youtube.upload`. Apps left in Google's testing status are limited to configured test users; uploads from unverified API projects are restricted to private visibility.
- **TikTok:** add Login Kit for Desktop, register the loopback callback, and obtain approval for the scopes used by the app. Phase 9 requests `user.info.basic` and `video.upload` and follows TikTok's [official desktop PKCE flow](https://developers.tiktok.com/docs/en/login-kit-desktop). Add `video.publish` only after TikTok approves Direct Post; otherwise the app uses TikTok's official draft/inbox workflow.
- **Instagram:** configure [Instagram API with Instagram Login](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login) in a Meta app and register the exact redirect URI. The app requests `instagram_business_basic` and `instagram_business_content_publish` for eligible professional accounts; production access may require Meta App Review. Instagram's official endpoint does not provide the same programmatic revocation operation used by Google and TikTok, so Disconnect removes the locally stored credential; users can also revoke the app in Instagram settings.

You can also manage connections from PowerShell:

```powershell
python main.py accounts connect youtube
python main.py accounts list
python main.py accounts refresh CONNECTION_ID
python main.py accounts disconnect CONNECTION_ID
```

Existing connections created before Phase 9 must be connected again to grant publishing scopes. For approved TikTok Direct Post clients, set `TIKTOK_ENABLE_DIRECT_POST=true` before reconnecting; otherwise leave it unset and the app uses TikTok's official `video.upload` draft workflow.

### Publishing (Phase 9)

Publication is never automatic. The UI requires an exported video, an eligible account, reviewed metadata/privacy, and a checked final-approval box. The CLI similarly requires `--approve`:

```powershell
python main.py publish `
  --video "output\clips\my-video\formatted\clip_vertical.mp4" `
  --account "youtube-CONNECTION_ID" `
  --title "Reviewed title" `
  --description "Reviewed description" `
  --hashtags shorts comedy `
  --privacy private `
  --approve
```

Optional suggestions run through local Ollama and remain editable:

```powershell
python main.py suggest-metadata --platform youtube --context "Transcript or clip summary"
```

The app validates video format, codec, duration, dimensions, frame rate, file size, and metadata where applicable. `output\publications.json` records platform identifiers and results and blocks accidental resubmission of the same file to the same account. YouTube uses its resumable upload protocol and polls processing status. TikTok uses chunked local-file upload and selects Direct Post or draft/inbox based on granted scopes. Instagram uses Meta's official local resumable upload endpoint, polls its media container, and publishes only after the container reports `FINISHED`; no unofficial browser automation or public-file host is used.

Operational restrictions:

- YouTube uploads from unverified API projects created after July 2020 are private until the project passes an audit.
- TikTok unaudited Direct Post clients are restricted to private posts. Draft uploads require the user to finish posting from their TikTok inbox, and both workflows require Content Posting API approval/scopes.
- Instagram publishing requires a Creator or Business account and the `instagram_business_content_publish` permission. Meta enforces media specifications and a rolling publishing limit.
- An adapter is implementation-ready only; it is not considered operational for a particular account until that account grants the required scope and a user-approved private/draft test succeeds.

### Publishing scheduler and content calendar (Phase 10)

The web interface can schedule the exact clip, account, metadata, privacy choice, local date/time, timezone, queue, and retry limit reviewed by the user. Jobs are stored in `output\schedule.json` and move through `scheduled`, `processing`, `published`, `failed`, or `cancelled` states. The worker uses at most three attempts by default, retries temporary network/server/rate-limit failures with exponential backoff, and does not retry permanent validation or authorization failures. Before every retry it checks `output\publications.json`, so a crash after a successful platform upload cannot silently create a duplicate post.

Default queue frequencies are YouTube 2/day per connected account, TikTok 1/day per connected account, and Instagram 1/day per connected account. The UI can change these limits and create multiple independently named queues. A limit is enforced when a job is added for that platform, account, queue, and local calendar date.

The scheduler is local: **the app and computer must be running, awake, online, and retain valid platform credentials at the publication time**. Closing the launcher, shutting down, sleeping, or losing internet access prevents the worker from running. A job remains stored and is processed when the app starts again if it is still eligible. For unattended operation while this computer is off, deploy the application on an always-on server and configure its credential vault and developer credentials there.

CLI examples:

```powershell
python main.py schedule add `
  --video "output\clips\my-video\formatted\clip_vertical.mp4" `
  --account "youtube-CONNECTION_ID" `
  --at "2026-10-01T18:00" `
  --timezone "Africa/Lagos" `
  --queue default `
  --title "Reviewed title" `
  --privacy private `
  --approve

python main.py schedule list
python main.py schedule cancel JOB_ID
python main.py schedule frequency --platform youtube --queue default --per-day 2
python main.py schedule run
```

`schedule run` processes jobs due at the current time once. The web app starts the polling worker automatically.

### OPUS autonomous campaign runner (v0.13)

Place each source in `campaigns\inbox\campaign-name` and name the video with the campaign's final date, for example `2026-10-31.mp4`. Put an optional PNG/WebP beside it when that campaign needs a fixed trademark sticker. Press **Start OPUS** once: that button confirms publishing rights for all dated videos in the inbox and authorizes OPUS to use every available connected account. Files without a valid future end-date filename are held for correction instead of being published.

OPUS keeps its own durable campaign, schedule, and publication ledgers. It checks completed and pending jobs before adding work, creates a clip pool sized for the time remaining, interleaves active campaigns fairly, fills open calendar slots, survives restarts, and groups successful links by campaign and destination channel in the dashboard. It never intentionally schedules a campaign after its stated end date.

Autonomous defaults are two YouTube clips per account daily (18:30 and 21:00 Africa/Lagos), one TikTok draft per account daily, and one Instagram post per account daily (19:30). YouTube remains private unless the developer project has passed Google's audit. TikTok remains a creator-reviewed draft. The app never treats payment as a way around a platform review or permission requirement.

Install the optional Windows daily launcher at 07:30 with:

```powershell
.\scripts\install_daily_autostart.ps1
```

An account connected before v0.12 should be reconnected once so its OAuth client credentials can be retained in Windows Credential Manager for unattended token refresh. They are never written into project files.

### Cache maintenance

Inspect regenerable cache usage or preview files older than 30 days:

```powershell
python main.py cache status
python main.py cache prune --older-than-days 30
```

Pruning is a dry run unless `--confirm` is supplied. It never removes downloaded model weights under `models`.

### Optional Docker deployment

The supplied Docker configuration supports CPU-based processing and review with social features disabled:

```powershell
docker compose build
docker compose up -d
```

Open `http://127.0.0.1:7860`. The stock container deliberately disables social OAuth/publishing because it does not provide a secure OS credential vault. Read [the deployment guide](docs/DEPLOYMENT.md) before changing network exposure or enabling unattended operation.

### Command-line pipeline

Inspect and validate a video:

```powershell
python main.py inspect --video "input\video.mp4"
```

The JSON output includes duration, resolution, frame rate, video/audio codecs, audio availability, and file size.

Extract mono, 16 kHz, 16-bit PCM WAV audio:

```powershell
python main.py extract-audio --video "input\video.mp4"
python main.py extract-audio --video "input\video.mp4" --output "output\speech.wav"
```

Extract an accurately bounded manual clip:

```powershell
python main.py clip --video "input\video.mp4" --start 120 --end 150
python main.py clip --video "input\video.mp4" --start 120 --end 150 --quality high --output "output\clip_001.mp4"
```

Quality presets use H.264 CRF values: `low` = 28, `medium` = 23, and `high` = 18. Audio is encoded as AAC at 192 kb/s. Existing files are protected by default; add `--overwrite` only when replacement is intentional.

Transcribe speech locally with automatic language detection:

```powershell
python main.py transcribe --video "input\video.mp4"
```

Select a model and language, or choose specific export formats:

```powershell
python main.py transcribe --video "input\video.mp4" --model tiny --language en
python main.py transcribe --video "input\video.mp4" --formats json srt --output-dir "transcripts"
```

The defaults are the multilingual `small` model, CPU execution, `int8` computation, automatic language detection, word timestamps, VAD filtering, and JSON/TXT/SRT output. Use `tiny` or `base` for a faster first CPU test. Larger models generally improve accuracy but need more memory and processing time.

Useful transcription options:

```powershell
# Faster output without word-level timestamps
python main.py transcribe --video "input\video.mp4" --no-word-timestamps

# Ignore an existing transcript cache and run inference again
python main.py transcribe --video "input\video.mp4" --no-cache --overwrite

# Optional NVIDIA execution (requires compatible CUDA 12 and cuDNN 9 libraries)
python main.py transcribe --video "input\video.mp4" --device cuda --compute-type float16
```

The first transcription downloads the selected model into `models\`. Extracted audio and transcripts are cached by video content and transcription settings under `.cache\`; repeated runs avoid inference when the inputs are unchanged.

Analyze a transcript using automatic content classification and the default 20–36 second range:

```powershell
python main.py analyze --transcript "output\transcripts\video.json"
```

Select a content profile or adjust the requested clips:

```powershell
python main.py analyze `
    --transcript "output\transcripts\video.json" `
    --profile podcast `
    --min-duration 20 `
    --max-duration 36 `
    --max-clips 5
```

Available profiles are `general`, `comedy`, `podcast`, `interview`, `educational`, `documentary`, `gaming`, `sports`, and `motivational`. Use `--profile auto` (the default) for transcript-based classification.

To select a different installed Ollama model:

```powershell
python main.py analyze --transcript "output\transcripts\video.json" --model qwen3:1.7b
```

Candidate manifests are written under `output\analysis\`. The application precomputes duration-valid spans from natural transcript boundaries, so the language model selects span IDs rather than inventing timestamps. Each accepted candidate contains start/end times, duration, the locally derived transcript excerpt, a content-grounded selection reason, profile, and an ordinal quality rank. Weak or ungrounded candidates are rejected. The rank is explicitly not a calibrated probability.

Run multimodal analysis directly from the CLI, optionally enriching an existing transcript candidate manifest:

```powershell
python main.py analyze-multimodal `
    --video "input\video.mp4" `
    --transcript "output\transcripts\video.json" `
    --analysis "output\analysis\video_candidates.json" `
    --profile sports `
    --max-clips 5
```

The default analysis samples one 10-second audio window and one representative frame every 10 seconds. AST identifies semantic AudioSet events including laughter, applause, cheering, shouting, impacts, and music. CLIP compares frames with concepts such as sports action, game action, physical comedy, celebration, crowd activity, and emotional reactions. Transcript candidates are enriched with this evidence, and strong audiovisual evidence can propose a candidate when dialogue is sparse. Loudness and scene changes cannot qualify a candidate by themselves.

Generate MP4 files for every candidate in an analysis manifest:

```powershell
python main.py generate-clips `
    --analysis "output\analysis\video_candidates.json" `
    --quality medium
```

Keep the source resolution (the default), or fit the original picture inside a configured canvas without distorting its aspect ratio:

```powershell
python main.py generate-clips `
    --analysis "output\analysis\video_candidates.json" `
    --resolution 1280x720 `
    --quality high
```

Regenerate only candidate 1 without rerunning transcription or analysis:

```powershell
python main.py generate-clips `
    --analysis "output\analysis\video_candidates.json" `
    --candidate-index 1 `
    --quality high `
    --overwrite
```

Batch output defaults to `output\clips\<analysis-name>\`. Every clip is encoded to a temporary file, inspected for duration, resolution, and audio, and only then moved to its final filename. `generation_manifest.json` records the source hash and every generated output. Existing outputs are protected unless `--overwrite` is explicitly supplied.

Create SRT files, subtitled original-aspect clips, and both supported 9:16 layouts:

```powershell
python main.py format-clips `
    --generation-manifest "output\clips\video\generation_manifest.json" `
    --transcript "output\transcripts\video.json"
```

Use only center cropping or only a blurred background, and customize subtitle styling:

```powershell
python main.py format-clips `
    --generation-manifest "output\clips\video\generation_manifest.json" `
    --transcript "output\transcripts\video.json" `
    --vertical-mode blurred-background `
    --font-size 54 `
    --placement bottom `
    --outline 4 `
    --subtitle-background `
    --word-highlight `
    --highlight-color "#FFD400" `
    --words-per-caption 3 `
    --overwrite
```

The default portrait canvas is `1080x1920`. `center-crop` fills that canvas and crops its sides; `blurred-background` preserves the complete original picture over a blurred full-frame backdrop. Every run also exports an original-aspect subtitled MP4 and a clip-relative SRT. Use `--candidate-index 1 --overwrite` to reformat one generated clip. Outputs default to the `formatted` directory beside the Phase 4 manifest and are duration, resolution, and audio checked before publication.

When `--output` is omitted, results are written under `output\`. The directory is created automatically.

## Project structure

```text
.
|-- main.py                         # convenient CLI entry point
|-- pyproject.toml                  # package metadata and test dependencies
|-- src/ai_video_clipper/
|   |-- cli.py                      # command parsing and user-facing output
|   |-- config.py                   # environment-based settings
|   |-- errors.py                   # domain-specific exceptions
|   |-- ffmpeg.py                   # safe external-process execution
|   |-- logging_config.py           # application logging setup
|   |-- models.py                   # structured video metadata model
|   |-- processing.py               # audio and clip extraction
|   |-- transcription.py            # Faster-Whisper orchestration and validation
|   |-- transcript_models.py        # timestamped transcript data models
|   |-- transcript_cache.py         # content-addressed local cache
|   |-- exporters.py                # JSON, TXT, and SRT writers
|   |-- profiles.py                 # configurable content-profile guidance
|   |-- analysis_models.py          # clip candidates and analysis manifests
|   |-- analysis.py                 # windowing, validation, ranking, and deduplication
|   |-- ollama_client.py            # local structured-output Ollama client
|   |-- clip_generation.py          # atomic batch and single-clip generation
|   |-- generation_models.py        # verified output and manifest records
|   |-- formatting.py               # SRT, subtitle burning, and 9:16 rendering
|   |-- formatting_models.py        # subtitle style and formatted-output records
|   |-- multimodal.py               # AST/CLIP inference, sampling, and evidence fusion
|   |-- multimodal_models.py        # audio, visual, and fused candidate records
|   |-- account_models.py           # non-secret social connection records
|   |-- account_store.py            # metadata plus OS credential-vault storage
|   |-- oauth_providers.py          # official provider endpoints and token lifecycle
|   |-- accounts.py                 # loopback OAuth and account management
|   |-- publishing_models.py        # publication metadata and result records
|   |-- publishing.py               # validation, official adapters, and duplicate ledger
|   |-- scheduling_models.py        # scheduled job, state, and queue policy records
|   |-- scheduler.py                # durable queues, retry/backoff, and background worker
|   |-- web_workflow.py              # review state and complete GUI orchestration
|   |-- web_app.py                   # queued local Gradio interface
|   `-- video.py                    # input validation and FFprobe inspection
|-- start_web.bat                   # double-click Windows launcher
|-- Dockerfile                      # unprivileged CPU processing/review image
|-- compose.yaml                    # loopback-only local container deployment
|-- docs/                           # user, deployment, and security guides
`-- tests/
    |-- test_video.py               # path and metadata parsing tests
    |-- test_processing.py          # timestamp validation tests
    |-- test_transcription.py       # transcript, cache, and exporter tests
    |-- test_analysis.py            # profiles, windows, validation, and selection tests
    |-- test_ollama_client.py       # local API client tests
    |-- test_clip_generation.py     # generation input and resolution tests
    |-- test_formatting.py          # clip-relative subtitle and style tests
    |-- test_multimodal.py          # audio/visual semantics and fusion safeguards
    |-- test_accounts.py            # OAuth safety, vault separation, and lifecycle tests
    |-- test_publishing.py          # approval, validation, adapters, and duplicate tests
    |-- test_scheduler.py           # queues, frequency, cancellation, retry, and recovery tests
    |-- test_operations.py          # log redaction, cache safety, and deployment settings
    |-- test_web_workflow.py        # review actions, validation, and UI construction
    `-- test_integration.py         # generated/formatted-video end-to-end tests
```

## Testing

```powershell
python -m pytest
```

The integration tests create a synthetic video with FFmpeg, inspect it, extract audio, exercise transcription/cache behavior, run multimodal analysis through deterministic model adapters, generate an automatic candidate clip, burn subtitles, produce both 9:16 modes, exercise the web review-to-download workflow, and verify duration/resolution/audio. A live model smoke test additionally verifies the real cached AST and CLIP adapters.

## Phase 7 hardware and model limitations

- CPU inference works and is the default when CUDA is unavailable. For comfortable long-video analysis, 16 GB RAM, several CPU cores, and at least 3 GB free disk space are recommended.
- A CUDA-capable NVIDIA GPU is used automatically when the installed PyTorch build exposes it. Around 4 GB or more VRAM is recommended for these base models.
- The two models are loaded sequentially to reduce peak memory. Representative frames and extracted audio are cached by source-video hash.
- AST classifies 10-second windows. Overlapping sounds, background music, and noisy recordings can cause false positives or hide short events.
- CLIP performs broad zero-shot concept matching, not action recognition or temporal tracking. It can confuse visually similar scenes and inherit biases from its training data.
- Ten-second frame sampling can miss very brief visual highlights. Reduce `--frame-interval` for denser analysis at the cost of additional processing time.
- Multimodal evidence scores are fusion heuristics, not probabilities. Every proposed clip remains subject to human review in the Phase 6 interface.

## Configuration

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `FFMPEG_BINARY` | `ffmpeg` | FFmpeg executable name or absolute path |
| `FFPROBE_BINARY` | `ffprobe` | FFprobe executable name or absolute path |
| `VIDEO_CLIPPER_OUTPUT_DIR` | `output` | Default output directory |
| `VIDEO_CLIPPER_CACHE_DIR` | `.cache` | Extracted-audio and transcript cache |
| `VIDEO_CLIPPER_MODEL_DIR` | `models` | Downloaded Faster-Whisper models |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Local Ollama API endpoint |
| `OLLAMA_MODEL` | `qwen3:4b` | Default Phase 3 language model |
| `VIDEO_CLIPPER_LOG_LEVEL` | `INFO` | Console logging level |
| `VIDEO_CLIPPER_OAUTH_HOST` | `127.0.0.1` | OAuth loopback callback host |
| `VIDEO_CLIPPER_OAUTH_PORT` | `8765` | OAuth loopback callback port; must match registered URIs |
| `VIDEO_CLIPPER_ACCOUNT_STORE_DIR` | `.account-store` | Non-secret account metadata directory |
| `VIDEO_CLIPPER_SOCIAL_ENABLED` | `true` | Disable account/publishing features where no secure credential vault exists |
| `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | unset | Google OAuth application credentials |
| `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET` | unset | TikTok Login Kit credentials |
| `TIKTOK_ENABLE_DIRECT_POST` | unset/false | Request `video.publish` only after TikTok approves Direct Post |
| `INSTAGRAM_APP_ID`, `INSTAGRAM_APP_SECRET` | unset | Meta/Instagram application credentials |

## Troubleshooting

- **FFmpeg/FFprobe was not found:** reopen PowerShell after installation, verify both version commands, or set the binary environment variables shown above.
- **Unsupported or corrupted input:** run `ffprobe -v error "path\to\video"`; the application validates stream content rather than trusting the extension.
- **No audio stream:** inspection still succeeds, but audio extraction reports a clear error. Manual clip extraction supports silent videos.
- **Output already exists:** choose a new destination or deliberately pass `--overwrite`.
- **Timestamp rejected:** start must be at least zero, end must be greater than start, and end cannot exceed the probed source duration.
- **Model download fails:** confirm internet access for the first run and retry. Once downloaded, the model runs locally.
- **No speech detected:** check that the video has audible dialogue, specify the correct `--language`, or try a larger model.
- **CUDA loading error:** use the default CPU mode or install the CUDA/cuDNN versions required by the installed CTranslate2 release.
- **Interrupted transcription:** rerun the same command. Incomplete results are not written to the transcript cache.
- **Long video or word-alignment trouble:** retry with `--no-word-timestamps --overwrite`. Segment timestamps remain suitable for Phase 3 and inference is usually faster.
- **Transcript belongs to an older video:** the analyzer verifies the stored content hash when the source still exists. Transcribe the current source again instead of using stale JSON with the same filename.
- **Cannot reach Ollama:** start Ollama from the Windows Start menu. Its API should respond at `http://localhost:11434`.
- **Ollama model is not installed:** run `ollama pull qwen3:4b`, or pass the name of another installed model with `--model`.
- **No clip candidates:** confirm the transcript is longer than the requested minimum, try the appropriate profile, or lower the duration range. The system deliberately returns no candidate rather than accepting fabricated or invalid timestamps.
- **Generated clip already exists:** choose another output directory or deliberately add `--overwrite`. Batch generation preflights collisions before encoding.
- **Source video changed:** generation compares the current source hash with the analysis manifest. Transcribe and analyze the changed source again.
- **Invalid resolution:** use `source` or positive even dimensions such as `1280x720`; H.264 output requires even dimensions.
- **Subtitle formatting fails:** use a full FFmpeg build containing the `subtitles`/libass filter. The standard Gyan Windows build includes it.
- **No subtitles overlap a clip:** confirm that the Phase 2 transcript matches the generation manifest and contains speech during that candidate's timestamps.
- **Web page does not open:** keep the launcher terminal open and visit `http://127.0.0.1:7860` manually. Another program may already be using port 7860; use `python main.py web --port 7861` in that case.
- **A long web job appears idle:** leave the page open. Whisper, Ollama, and FFmpeg run locally and progress appears in the queued job display; CPU processing can take several minutes.
- **First multimodal run is slow:** AST and CLIP download about 951 MB of model weights once. Keep the terminal open; later runs use the local model cache.
- **Multimodal model download fails:** confirm internet access and retry. Downloads use standard verified HTTPS and the Windows trusted certificate store; TLS verification is never disabled.
- **Multimodal CPU analysis is too slow:** increase the frame interval, disable multimodal analysis for transcript-heavy content, or use a CUDA-capable PyTorch installation.
- **Connect says an environment variable is missing:** register a developer app for that platform, set the listed variables in the same PowerShell window, and restart the web app.
- **Redirect URI mismatch:** copy the exact default callback above into the platform developer console. Scheme, host, port, path, and trailing slash rules must match the configured value.
- **Account requires reauthorization:** the refresh token expired, was revoked, or lost permission. Disconnect it and complete Connect again on the official platform page.
- **Publishing permission missing:** reconnect the account after enabling the platform's publishing product/scope. Connections made in Phase 8 do not automatically gain Phase 9 permissions.
- **YouTube upload is private:** this is mandatory for unverified API projects; keep private tests private or complete Google's audit before public publishing.
- **TikTok draft is not visible:** open the TikTok inbox notification and complete the edit/post flow. Direct Post requires separate `video.publish` approval.
- **Instagram container fails:** verify the account is professional and the MP4 meets the displayed codec, duration, frame-rate, size, and dimension constraints.
- **A scheduled post did not run:** keep the computer awake and the web app running, check the calendar state/error, verify internet access and credentials, then use `python main.py schedule run` after correcting the problem.
- **Queue limit reached:** choose another local date, increase that queue's posts-per-day policy, or deliberately use a separate named queue.
- **Docker account buttons are unavailable:** this is intentional in the stock image because `VIDEO_CLIPPER_SOCIAL_ENABLED=false`; use the supported local Windows deployment for social publishing.

## Current limitations

- Clip extraction re-encodes video to H.264 for accurate boundaries; this is slower than stream copying.
- Output video encoding requires an FFmpeg build containing `libx264` and AAC support (standard Windows builds normally include both).
- Variable-frame-rate inputs are represented using FFprobe's average frame rate.
- The Phase 6 interface is intended for one local user and serializes expensive jobs to avoid exhausting CPU, GPU, or memory. It is not an authenticated multi-user server.
- CPU transcription can take several minutes for long videos, especially with larger models and word timestamps.
- Automatic language detection is less reliable for very short speech samples.
- Word timestamps are model estimates and may be less accurate around overlapping speech, music, or noise.
- Transcript-only mode still cannot identify silent visual highlights. Keep Phase 7 multimodal analysis enabled for visually driven content.
- Candidate quality ranks are model-generated ordinal rankings, not calibrated confidence probabilities.
- Long-video Ollama analysis reports progress per overlapping window. A timed-out window is recorded in the manifest and skipped rather than discarding successful windows.
- Center cropping can remove important action near the sides. Use the blurred-background mode when preserving the complete frame matters more than filling the canvas naturally.
- Subtitle timing follows Faster-Whisper segment estimates and is clipped to each candidate's exact boundaries; it is not manual caption alignment.
- Phase 5 uses fixed framing rather than speaker/face tracking. Phase 7 analyzes frames for selection but does not yet use detection results to pan or track the crop.
- Phase 7 does not guarantee that an audiovisual event is interesting; it provides additional evidence and deliberately keeps human review in the loop.
- Phase 8 cannot bypass developer-app review, test-user restrictions, professional-account eligibility, or scope approval imposed by YouTube, TikTok, or Instagram.
- The local operator supplies initial client credentials through environment variables. The app keeps saved credentials in Windows Credential Manager alongside connection tokens.
- Phase 9 cannot bypass platform audits, visibility restrictions, publishing quotas, or missing scopes. No adapter is claimed as live until tested with an eligible account.
- Phase 10 is an in-process local scheduler, not a cloud service. It cannot run while the application or computer is stopped, and operating-system sleep may delay due jobs until wake-up.
- Phase 11 adds hardening and deployment tooling but does not establish production readiness. There has been no independent security audit, authenticated multi-user validation, load test, or high-availability test.
- Python 3.11 and 3.12 are the supported versions; newer Python releases may work but are not part of the compatibility target.
