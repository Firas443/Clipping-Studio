"""Command-line interface for the local video-clipping pipeline."""

from __future__ import annotations

import argparse
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Sequence

from .account_store import AccountStore
from .accounts import account_status, connect_account, disconnect_account, refresh_account
from .analysis import analyze_transcript, load_transcript, save_analysis
from .cache_management import cache_stats, prune_cache
from .clip_generation import generate_clips, parse_resolution
from .config import Settings, ensure_media_tools
from .errors import InputValidationError, VideoClipperError
from .exporters import export_transcript
from .formatting import format_clips
from .formatting_models import SubtitleStyle
from .logging_config import configure_logging
from .multimodal import (
    DEFAULT_AUDIO_MODEL,
    DEFAULT_VISUAL_MODEL,
    analyze_multimodal,
    load_transcript_candidates,
    save_multimodal_analysis,
)
from .ollama_client import OllamaClient
from .processing import extract_audio, extract_clip
from .publishing import PublicationLedger, publish_video, suggest_metadata
from .publishing_models import PublicationMetadata
from .scheduler import ScheduleStore, run_due_jobs, schedule_publication
from .profiles import ContentProfile, profile_values
from .transcription import TranscriptionOptions, transcribe_video
from .transcript_cache import sha256_file
from .video import inspect_video

LOGGER = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="video-clipper",
        description="Process, transcribe, analyze, generate, and format clips from local videos.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    inspect_parser = subparsers.add_parser("inspect", help="Validate and display video metadata.")
    inspect_parser.add_argument("--video", required=True, type=Path, help="Path to the input video.")

    audio_parser = subparsers.add_parser("extract-audio", help="Extract mono 16 kHz WAV audio.")
    audio_parser.add_argument("--video", required=True, type=Path, help="Path to the input video.")
    audio_parser.add_argument("--output", type=Path, help="Destination WAV path.")
    audio_parser.add_argument("--overwrite", action="store_true", help="Replace an existing output file.")

    clip_parser = subparsers.add_parser("clip", help="Extract an accurately bounded MP4 clip.")
    clip_parser.add_argument("--video", required=True, type=Path, help="Path to the input video.")
    clip_parser.add_argument("--start", required=True, type=float, help="Start time in seconds.")
    clip_parser.add_argument("--end", required=True, type=float, help="End time in seconds.")
    clip_parser.add_argument("--output", type=Path, help="Destination MP4 path.")
    clip_parser.add_argument(
        "--quality", choices=("low", "medium", "high"), default="medium", help="H.264 output quality."
    )
    clip_parser.add_argument("--overwrite", action="store_true", help="Replace an existing output file.")

    transcript_parser = subparsers.add_parser(
        "transcribe", help="Transcribe a video's speech locally with Faster-Whisper."
    )
    transcript_parser.add_argument("--video", required=True, type=Path, help="Path to the input video.")
    transcript_parser.add_argument("--model", default="small", help="Whisper model name or local model path.")
    transcript_parser.add_argument(
        "--language", help="ISO language code such as en or fr; omit for automatic detection."
    )
    transcript_parser.add_argument(
        "--device", choices=("cpu", "cuda", "auto"), default="cpu", help="Inference device."
    )
    transcript_parser.add_argument(
        "--compute-type", default="int8", help="CTranslate2 compute type (CPU default: int8)."
    )
    transcript_parser.add_argument(
        "--word-timestamps",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Include word-level timestamps (enabled by default).",
    )
    transcript_parser.add_argument(
        "--formats",
        nargs="+",
        choices=("json", "txt", "srt"),
        default=("json", "txt", "srt"),
        help="One or more transcript output formats.",
    )
    transcript_parser.add_argument("--output-dir", type=Path, help="Transcript output directory.")
    transcript_parser.add_argument("--no-cache", action="store_true", help="Do not read or save transcript cache.")
    transcript_parser.add_argument("--overwrite", action="store_true", help="Replace existing transcript exports.")

    analysis_parser = subparsers.add_parser(
        "analyze", help="Select short-form clip candidates from a Phase 2 transcript."
    )
    analysis_parser.add_argument(
        "--transcript", required=True, type=Path, help="Path to a Phase 2 transcript JSON file."
    )
    analysis_parser.add_argument(
        "--profile",
        choices=("auto", *profile_values()),
        default="auto",
        help="Content profile; auto asks the local model to classify it.",
    )
    analysis_parser.add_argument("--min-duration", type=float, default=20.0, help="Minimum clip seconds.")
    analysis_parser.add_argument("--max-duration", type=float, default=36.0, help="Maximum clip seconds.")
    analysis_parser.add_argument("--max-clips", type=int, default=10, help="Maximum candidates to retain.")
    analysis_parser.add_argument("--model", help="Installed Ollama model name.")
    analysis_parser.add_argument("--ollama-url", help="Ollama server base URL.")
    analysis_parser.add_argument("--output", type=Path, help="Candidate manifest JSON path.")
    analysis_parser.add_argument("--overwrite", action="store_true", help="Replace an existing manifest.")

    multimodal_parser = subparsers.add_parser(
        "analyze-multimodal",
        help="Fuse transcript candidates with local audio-event and visual-frame models.",
    )
    multimodal_parser.add_argument("--video", required=True, type=Path, help="Source video path.")
    multimodal_parser.add_argument(
        "--transcript", type=Path, help="Optional matching Phase 2 transcript JSON."
    )
    multimodal_parser.add_argument(
        "--analysis", type=Path, help="Optional Phase 3 candidate manifest to enrich."
    )
    multimodal_parser.add_argument(
        "--profile", choices=profile_values(), default="general", help="Content profile."
    )
    multimodal_parser.add_argument("--min-duration", type=float, default=20.0)
    multimodal_parser.add_argument("--max-duration", type=float, default=36.0)
    multimodal_parser.add_argument("--max-clips", type=int, default=10)
    multimodal_parser.add_argument("--frame-interval", type=float, default=10.0)
    multimodal_parser.add_argument("--audio-window", type=float, default=10.0)
    multimodal_parser.add_argument("--audio-model", default=DEFAULT_AUDIO_MODEL)
    multimodal_parser.add_argument("--visual-model", default=DEFAULT_VISUAL_MODEL)
    multimodal_parser.add_argument("--output", type=Path)
    multimodal_parser.add_argument("--overwrite", action="store_true")

    generation_parser = subparsers.add_parser(
        "generate-clips", help="Generate verified MP4 clips from a Phase 3 candidate manifest."
    )
    generation_parser.add_argument(
        "--analysis", required=True, type=Path, help="Path to a Phase 3 candidate manifest."
    )
    generation_parser.add_argument("--output-dir", type=Path, help="Directory for clips and manifest.")
    generation_parser.add_argument(
        "--quality", choices=("low", "medium", "high"), default="medium", help="H.264 quality preset."
    )
    generation_parser.add_argument(
        "--resolution", default="source", help="'source' or an even WIDTHxHEIGHT value."
    )
    generation_parser.add_argument(
        "--candidate-index", type=int, help="Generate only this one-based candidate index."
    )
    generation_parser.add_argument(
        "--overwrite", action="store_true", help="Replace selected existing clip outputs."
    )

    formatting_parser = subparsers.add_parser(
        "format-clips", help="Create SRT, burned-in subtitles, and 9:16 video variants."
    )
    formatting_parser.add_argument(
        "--generation-manifest", required=True, type=Path, help="Phase 4 generation manifest."
    )
    formatting_parser.add_argument(
        "--transcript", required=True, type=Path, help="Matching Phase 2 transcript JSON."
    )
    formatting_parser.add_argument("--output-dir", type=Path, help="Formatted output directory.")
    formatting_parser.add_argument(
        "--vertical-mode",
        choices=("none", "center-crop", "blurred-background", "both"),
        default="both",
        help="9:16 framing mode (default: both).",
    )
    formatting_parser.add_argument(
        "--vertical-resolution", default="1080x1920", help="Even portrait WIDTHxHEIGHT."
    )
    formatting_parser.add_argument(
        "--quality", choices=("low", "medium", "high"), default="medium", help="H.264 quality."
    )
    formatting_parser.add_argument("--font-size", type=int, default=48, help="Subtitle font size.")
    formatting_parser.add_argument(
        "--placement", choices=("bottom", "center", "top"), default="bottom"
    )
    formatting_parser.add_argument("--outline", type=int, default=3, help="Subtitle outline width.")
    formatting_parser.add_argument(
        "--subtitle-background",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Draw a translucent subtitle background box.",
    )
    formatting_parser.add_argument(
        "--margin-vertical", type=int, default=120, help="Subtitle edge margin in pixels."
    )
    formatting_parser.add_argument(
        "--word-highlight",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Use large kinetic captions with the active word highlighted.",
    )
    formatting_parser.add_argument(
        "--highlight-color", default="#FFD400", help="Active-word color as a hex value."
    )
    formatting_parser.add_argument(
        "--words-per-caption", type=int, default=4, help="Words shown in each kinetic caption."
    )
    formatting_parser.add_argument(
        "--candidate-index", type=int, help="Format only this one-based candidate index."
    )
    formatting_parser.add_argument(
        "--overwrite", action="store_true", help="Replace selected formatted outputs."
    )

    web_parser = subparsers.add_parser("web", help="Launch the local Gradio interface.")
    web_parser.add_argument("--host", default="127.0.0.1", help="Local bind address.")
    web_parser.add_argument("--port", type=int, default=7860, help="Local server port.")
    web_parser.add_argument(
        "--no-browser", action="store_true", help="Do not open the interface automatically."
    )

    accounts_parser = subparsers.add_parser(
        "accounts", help="Connect, inspect, refresh, or disconnect social accounts."
    )
    account_subparsers = accounts_parser.add_subparsers(dest="account_command", required=True)
    connect_parser = account_subparsers.add_parser("connect", help="Open an official OAuth flow.")
    connect_parser.add_argument("platform", choices=("youtube", "tiktok", "instagram"))
    account_subparsers.add_parser("list", help="List connections without revealing tokens.")
    refresh_parser = account_subparsers.add_parser("refresh", help="Check and refresh a connection.")
    refresh_parser.add_argument("connection_id")
    disconnect_parser = account_subparsers.add_parser("disconnect", help="Revoke and remove a connection.")
    disconnect_parser.add_argument("connection_id")

    publish_parser = subparsers.add_parser("publish", help="Publish one explicitly approved clip.")
    publish_parser.add_argument("--video", required=True, type=Path)
    publish_parser.add_argument("--account", required=True, help="Connection ID from accounts list.")
    publish_parser.add_argument("--title", default="")
    publish_parser.add_argument("--description", default="")
    publish_parser.add_argument("--caption", default="")
    publish_parser.add_argument("--hashtags", nargs="*", default=[])
    publish_parser.add_argument("--privacy", default="private")
    publish_parser.add_argument("--share-to-feed", action=argparse.BooleanOptionalAction, default=True)
    publish_parser.add_argument(
        "--approve", action="store_true", help="Required final confirmation for immediate publication."
    )
    publish_parser.add_argument(
        "--allow-duplicate", action="store_true", help="Deliberately submit a previously recorded clip again."
    )

    schedule_parser = subparsers.add_parser(
        "schedule", help="Schedule, inspect, cancel, or process approved publications."
    )
    schedule_subparsers = schedule_parser.add_subparsers(dest="schedule_command", required=True)
    schedule_add = schedule_subparsers.add_parser("add", help="Schedule an approved clip.")
    schedule_add.add_argument("--video", required=True, type=Path)
    schedule_add.add_argument("--account", required=True)
    schedule_add.add_argument("--at", required=True, help="Local ISO date/time, for example 2026-10-01T18:00.")
    schedule_add.add_argument("--timezone", default="Africa/Lagos", help="IANA timezone name.")
    schedule_add.add_argument("--queue", default="default")
    schedule_add.add_argument("--title", default="")
    schedule_add.add_argument("--description", default="")
    schedule_add.add_argument("--caption", default="")
    schedule_add.add_argument("--hashtags", nargs="*", default=[])
    schedule_add.add_argument("--privacy", default="private")
    schedule_add.add_argument("--share-to-feed", action=argparse.BooleanOptionalAction, default=True)
    schedule_add.add_argument("--max-attempts", type=int, default=3)
    schedule_add.add_argument("--approve", action="store_true")
    schedule_subparsers.add_parser("list", help="List the content calendar and job states.")
    schedule_cancel = schedule_subparsers.add_parser("cancel", help="Cancel a pending job.")
    schedule_cancel.add_argument("job_id")
    schedule_subparsers.add_parser("run", help="Process all jobs that are due now.")
    schedule_frequency = schedule_subparsers.add_parser(
        "frequency", help="Set a queue's maximum publications per day."
    )
    schedule_frequency.add_argument("--platform", required=True, choices=("youtube", "tiktok", "instagram"))
    schedule_frequency.add_argument("--queue", default="default")
    schedule_frequency.add_argument("--per-day", required=True, type=int)

    cache_parser = subparsers.add_parser("cache", help="Inspect or safely prune generated caches.")
    cache_subparsers = cache_parser.add_subparsers(dest="cache_command", required=True)
    cache_subparsers.add_parser("status", help="Show cache file count and disk usage.")
    cache_prune = cache_subparsers.add_parser("prune", help="Remove cache files older than a limit.")
    cache_prune.add_argument("--older-than-days", type=float, default=30)
    cache_prune.add_argument(
        "--confirm", action="store_true", help="Actually delete files; omission performs a dry run."
    )

    suggest_parser = subparsers.add_parser("suggest-metadata", help="Generate editable metadata locally.")
    suggest_parser.add_argument("--platform", required=True, choices=("youtube", "tiktok", "instagram"))
    suggest_parser.add_argument("--context", required=True, help="Transcript excerpt or clip description.")
    return parser


def _default_output(settings: Settings, video: Path, suffix: str) -> Path:
    return settings.output_dir / f"{video.stem}{suffix}"


def _schedule_timestamp(value: str, timezone_name: str) -> float:
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            from zoneinfo import ZoneInfo

            parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
        return parsed.timestamp()
    except (ValueError, KeyError) as exc:
        raise InputValidationError(
            "Invalid schedule time or timezone. Use an ISO value such as 2026-10-01T18:00."
        ) from exc


def main(argv: Sequence[str] | None = None) -> int:
    settings = Settings.from_environment()
    ensure_media_tools(settings)
    configure_logging(settings.log_level)
    args = build_parser().parse_args(argv)
    try:
        if args.command == "inspect":
            print("Inspecting video...")
            metadata = inspect_video(args.video, settings.ffprobe_binary)
            print(json.dumps(metadata.to_dict(), indent=2))
        elif args.command == "extract-audio":
            destination = args.output or _default_output(settings, args.video, "_audio.wav")
            print("Extracting mono 16 kHz audio...")
            result = extract_audio(
                args.video,
                destination,
                overwrite=args.overwrite,
                ffmpeg_binary=settings.ffmpeg_binary,
                ffprobe_binary=settings.ffprobe_binary,
            )
            print(f"Audio saved to: {result}")
        elif args.command == "clip":
            destination = args.output or _default_output(settings, args.video, "_clip.mp4")
            print(f"Extracting clip from {args.start:.3f}s to {args.end:.3f}s...")
            result = extract_clip(
                args.video,
                args.start,
                args.end,
                destination,
                quality=args.quality,
                overwrite=args.overwrite,
                ffmpeg_binary=settings.ffmpeg_binary,
                ffprobe_binary=settings.ffprobe_binary,
            )
            print(f"Clip saved to: {result}")
        elif args.command == "transcribe":
            print(
                f"Preparing local transcription with model '{args.model}' on {args.device}. "
                "The first run may download the model..."
            )
            last_progress_bucket = -1

            def show_progress(count: int, current: float, total: float) -> None:
                nonlocal last_progress_bucket
                percent = min(100.0, current / total * 100) if total else 0.0
                bucket = int(percent // 5) * 5
                if count != 1 and bucket <= last_progress_bucket and current < total:
                    return
                last_progress_bucket = bucket
                print(f"  Transcribed {count} segment(s): {current:.1f}/{total:.1f}s ({percent:.0f}%)")

            run = transcribe_video(
                args.video,
                options=TranscriptionOptions(
                    model=args.model,
                    language=args.language,
                    device=args.device,
                    compute_type=args.compute_type,
                    word_timestamps=args.word_timestamps,
                ),
                cache_dir=settings.cache_dir,
                model_dir=settings.model_dir,
                use_cache=not args.no_cache,
                ffmpeg_binary=settings.ffmpeg_binary,
                ffprobe_binary=settings.ffprobe_binary,
                progress_callback=show_progress,
            )
            output_dir = args.output_dir or settings.output_dir / "transcripts"
            paths = export_transcript(
                run.transcript,
                output_dir,
                args.video.stem,
                args.formats,
                overwrite=args.overwrite,
            )
            source = "cache" if run.cache_hit else "local model"
            print(
                f"Transcription complete via {source}: {len(run.transcript.segments)} segment(s), "
                f"language={run.transcript.language}."
            )
            for path in paths:
                print(f"Transcript saved to: {path}")
        elif args.command == "analyze":
            transcript = load_transcript(args.transcript)
            model_name = args.model or settings.ollama_model
            client = OllamaClient(
                model=model_name,
                base_url=args.ollama_url or settings.ollama_base_url,
            )
            print(f"Checking local Ollama model '{model_name}'...")
            client.ensure_ready()
            selected_profile = (
                None if args.profile == "auto" else ContentProfile(args.profile)
            )
            print("Analyzing timestamped transcript windows...")

            def show_analysis_progress(current: int, total: int) -> None:
                print(f"  Analyzed window {current}/{total}", flush=True)

            analysis = analyze_transcript(
                transcript,
                client,
                model=model_name,
                profile=selected_profile,
                minimum_duration=args.min_duration,
                maximum_duration=args.max_duration,
                maximum_clips=args.max_clips,
                progress_callback=show_analysis_progress,
            )
            destination = args.output or (
                settings.output_dir / "analysis" / f"{args.transcript.stem}_candidates.json"
            )
            saved = save_analysis(analysis, destination, overwrite=args.overwrite)
            print(
                f"Analysis complete: profile={analysis.profile.value} "
                f"({analysis.profile_selection}), windows={analysis.windows_analyzed}, "
                f"failed_windows={len(analysis.failed_windows)}, "
                f"candidates={len(analysis.candidates)}."
            )
            for index, candidate in enumerate(analysis.candidates, start=1):
                print(
                    f"  {index}. {candidate.start:.3f}-{candidate.end:.3f}s "
                    f"({candidate.duration:.3f}s, rank {candidate.quality_score}/5): "
                    f"{candidate.reason}"
                )
            print(f"Candidate manifest saved to: {saved}")
        elif args.command == "analyze-multimodal":
            transcript = load_transcript(args.transcript) if args.transcript else None
            source_hash = transcript.source_sha256 if transcript else sha256_file(args.video)
            selected_profile = ContentProfile(args.profile)
            transcript_candidates = (
                load_transcript_candidates(
                    args.analysis,
                    expected_source_sha256=source_hash,
                    default_profile=selected_profile,
                )
                if args.analysis
                else ()
            )
            print(
                "Analyzing semantic audio events and representative video frames locally. "
                "The first run downloads the selected models..."
            )

            def show_multimodal_progress(stage: str, current: int, total: int) -> None:
                suffix = f" {current}/{total}" if total > 1 else ""
                print(f"  {stage}{suffix}", flush=True)

            result = analyze_multimodal(
                args.video,
                transcript=transcript,
                transcript_candidates=transcript_candidates,
                profile=selected_profile,
                minimum_duration=args.min_duration,
                maximum_duration=args.max_duration,
                maximum_clips=args.max_clips,
                frame_interval_seconds=args.frame_interval,
                audio_window_seconds=args.audio_window,
                audio_model=args.audio_model,
                visual_model=args.visual_model,
                cache_dir=settings.cache_dir / "multimodal",
                model_dir=settings.model_dir / "multimodal",
                ffmpeg_binary=settings.ffmpeg_binary,
                ffprobe_binary=settings.ffprobe_binary,
                progress_callback=show_multimodal_progress,
            )
            destination = args.output or (
                settings.output_dir / "analysis" / f"{args.video.stem}_multimodal.json"
            )
            saved = save_multimodal_analysis(result, destination, overwrite=args.overwrite)
            print(
                f"Multimodal analysis complete: audio_events={len(result.audio_events)}, "
                f"frames={len(result.visual_observations)}, candidates={len(result.candidates)}."
            )
            for index, candidate in enumerate(result.candidates, start=1):
                print(
                    f"  {index}. {candidate.start:.3f}-{candidate.end:.3f}s "
                    f"(evidence {candidate.multimodal_score:.2f}): {candidate.reason}"
                )
            print(f"Multimodal manifest saved to: {saved}")
        elif args.command == "generate-clips":
            resolution = parse_resolution(args.resolution)
            project_name = args.analysis.stem.removesuffix("_candidates")
            output_dir = args.output_dir or settings.output_dir / "clips" / project_name
            print("Generating verified MP4 clips...")

            def show_generation_progress(current: int, total: int, path: Path) -> None:
                print(f"  Generated {current}/{total}: {path}", flush=True)

            generation, manifest = generate_clips(
                args.analysis,
                output_dir,
                quality=args.quality,
                output_resolution=resolution,
                candidate_index=args.candidate_index,
                overwrite=args.overwrite,
                ffmpeg_binary=settings.ffmpeg_binary,
                ffprobe_binary=settings.ffprobe_binary,
                progress_callback=show_generation_progress,
            )
            print(f"Generation complete: {len(generation.clips)} clip record(s).")
            print(f"Generation manifest saved to: {manifest}")
        elif args.command == "format-clips":
            resolution = parse_resolution(args.vertical_resolution)
            if resolution is None:
                raise InputValidationError("Vertical resolution cannot be 'source'.")
            output_dir = args.output_dir or args.generation_manifest.parent / "formatted"
            style = SubtitleStyle(
                font_size=args.font_size,
                placement=args.placement,
                outline=args.outline,
                background=args.subtitle_background,
                margin_vertical=args.margin_vertical,
                word_highlight=args.word_highlight,
                highlight_color=args.highlight_color,
                words_per_caption=args.words_per_caption,
            )
            print("Generating subtitles and verified social-video variants...")

            def show_formatting_progress(current: int, total: int, path: Path) -> None:
                print(f"  Formatted {current}/{total}: {path}", flush=True)

            result, manifest = format_clips(
                args.generation_manifest,
                args.transcript,
                output_dir,
                vertical_mode=args.vertical_mode,
                vertical_resolution=resolution,
                subtitle_style=style,
                quality=args.quality,
                candidate_index=args.candidate_index,
                overwrite=args.overwrite,
                ffmpeg_binary=settings.ffmpeg_binary,
                ffprobe_binary=settings.ffprobe_binary,
                progress_callback=show_formatting_progress,
            )
            print(f"Formatting complete: {len(result.clips)} clip record(s).")
            print(f"Formatting manifest saved to: {manifest}")
        elif args.command == "web":
            from .web_app import launch_app

            print(f"Starting local interface at http://{args.host}:{args.port}")
            launch_app(
                host=args.host,
                port=args.port,
                inbrowser=not args.no_browser,
                settings=settings,
            )
        elif args.command == "accounts":
            store = AccountStore(settings.account_store_dir)
            if args.account_command == "connect":
                print(f"Opening the official {args.platform.title()} authorization page...")
                account = connect_account(
                    args.platform,
                    store,
                    callback_host=settings.oauth_callback_host,
                    callback_port=settings.oauth_callback_port,
                )
                print(f"Connected {account.platform}: {account.display_name} ({account.connection_id})")
            elif args.account_command == "list":
                accounts = store.list()
                if not accounts:
                    print("No social accounts are connected.")
                for account in accounts:
                    print(
                        f"{account.connection_id}  {account.platform}  {account.display_name}  "
                        f"status={account_status(account)}  scopes={','.join(account.scopes)}"
                    )
            else:
                account = next(
                    (item for item in store.list() if item.connection_id == args.connection_id), None
                )
                if account is None:
                    raise InputValidationError(f"Unknown connection: {args.connection_id}")
                if args.account_command == "refresh":
                    account = refresh_account(account, store)
                    print(f"{account.connection_id}: {account.status}")
                    if account.last_error:
                        print(f"Reason: {account.last_error}")
                else:
                    disconnect_account(account, store)
                    print(f"Disconnected {account.platform}: {account.display_name}")
        elif args.command == "suggest-metadata":
            client = OllamaClient(model=settings.ollama_model, base_url=settings.ollama_base_url)
            client.ensure_ready()
            suggestion = suggest_metadata(client, transcript_text=args.context, platform=args.platform)
            print(json.dumps({
                "title": suggestion.title,
                "description": suggestion.description,
                "caption": suggestion.caption,
                "hashtags": suggestion.hashtags,
            }, indent=2))
        elif args.command == "schedule":
            schedule_store = ScheduleStore(settings.output_dir / "schedule.json")
            account_store = AccountStore(settings.account_store_dir)
            if args.schedule_command == "add":
                account = next(
                    (item for item in account_store.list() if item.connection_id == args.account),
                    None,
                )
                if account is None:
                    raise InputValidationError(f"Unknown connection: {args.account}")
                job = schedule_publication(
                    args.video,
                    account,
                    PublicationMetadata(
                        title=args.title,
                        description=args.description,
                        caption=args.caption,
                        hashtags=args.hashtags,
                        privacy=args.privacy,
                        share_to_feed=args.share_to_feed,
                    ),
                    scheduled_for=_schedule_timestamp(args.at, args.timezone),
                    timezone_name=args.timezone,
                    queue_name=args.queue,
                    approved=args.approve,
                    store=schedule_store,
                    ffprobe_binary=settings.ffprobe_binary,
                    max_attempts=args.max_attempts,
                )
                print(json.dumps(job.to_dict(), indent=2))
            elif args.schedule_command == "list":
                jobs = schedule_store.list_jobs()
                if not jobs:
                    print("No publications are scheduled.")
                for job in jobs:
                    when = datetime.fromtimestamp(job.scheduled_for).astimezone().isoformat(timespec="minutes")
                    print(
                        f"{job.job_id}  {when}  {job.platform}  {job.queue_name}  "
                        f"state={job.state}  attempts={job.attempts}/{job.max_attempts}"
                    )
            elif args.schedule_command == "cancel":
                job = schedule_store.cancel(args.job_id)
                print(f"Cancelled {job.job_id}.")
            elif args.schedule_command == "frequency":
                policy = schedule_store.set_policy(args.platform, args.queue, args.per_day)
                print(
                    f"{policy.platform}/{policy.queue_name}: "
                    f"{policy.max_per_day} publication(s) per day"
                )
            else:
                completed = run_due_jobs(
                    schedule_store,
                    account_store,
                    PublicationLedger(settings.output_dir / "publications.json"),
                    ffprobe_binary=settings.ffprobe_binary,
                )
                print(f"Processed {len(completed)} due job(s).")
                for job in completed:
                    print(f"{job.job_id}: {job.state}{f' ({job.last_error})' if job.last_error else ''}")
        elif args.command == "cache":
            if args.cache_command == "status":
                stats = cache_stats(settings.cache_dir)
                print(json.dumps(stats.to_dict(), indent=2))
            else:
                candidates, total = prune_cache(
                    settings.cache_dir,
                    older_than_days=args.older_than_days,
                    confirm=args.confirm,
                )
                action = "Deleted" if args.confirm else "Would delete"
                print(f"{action} {len(candidates)} cache file(s), {total} byte(s).")
                if not args.confirm:
                    print("Dry run only. Add --confirm to remove these files.")
        elif args.command == "publish":
            store = AccountStore(settings.account_store_dir)
            account = next((item for item in store.list() if item.connection_id == args.account), None)
            if account is None:
                raise InputValidationError(f"Unknown connection: {args.account}")

            def show_publish_progress(fraction: float, message: str) -> None:
                print(f"  {fraction * 100:.0f}% {message}", flush=True)

            result = publish_video(
                args.video,
                account,
                PublicationMetadata(
                    title=args.title,
                    description=args.description,
                    caption=args.caption,
                    hashtags=args.hashtags,
                    privacy=args.privacy,
                    share_to_feed=args.share_to_feed,
                ),
                approved=args.approve,
                account_store=store,
                ledger=PublicationLedger(settings.output_dir / "publications.json"),
                ffprobe_binary=settings.ffprobe_binary,
                allow_duplicate=args.allow_duplicate,
                progress=show_publish_progress,
            )
            print(json.dumps(result.to_dict(), indent=2))
        return 0
    except VideoClipperError as exc:
        LOGGER.error("operation=%s error=%s", args.command, exc)
        print(f"Error: {exc}")
        return 2
    except KeyboardInterrupt:
        print("Transcription interrupted; no incomplete transcript was cached.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
