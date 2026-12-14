"""Environment-based application settings."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path


def _env_flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings that may be overridden with environment variables."""

    ffmpeg_binary: str = "ffmpeg"
    ffprobe_binary: str = "ffprobe"
    output_dir: Path = Path("output")
    cache_dir: Path = Path(".cache")
    model_dir: Path = Path("models")
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:4b"
    log_level: str = "INFO"
    oauth_callback_host: str = "127.0.0.1"
    oauth_callback_port: int = 8765
    account_store_dir: Path = Path(".account-store")
    social_enabled: bool = True
    campaign_inbox_dir: Path = Path("campaigns/inbox")

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls(
            ffmpeg_binary=os.getenv("FFMPEG_BINARY", "ffmpeg"),
            ffprobe_binary=os.getenv("FFPROBE_BINARY", "ffprobe"),
            output_dir=Path(os.getenv("VIDEO_CLIPPER_OUTPUT_DIR", "output")),
            cache_dir=Path(os.getenv("VIDEO_CLIPPER_CACHE_DIR", ".cache")),
            model_dir=Path(os.getenv("VIDEO_CLIPPER_MODEL_DIR", "models")),
            ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/"),
            ollama_model=os.getenv("OLLAMA_MODEL", "qwen3:4b"),
            log_level=os.getenv("VIDEO_CLIPPER_LOG_LEVEL", "INFO").upper(),
            oauth_callback_host=os.getenv("VIDEO_CLIPPER_OAUTH_HOST", "127.0.0.1"),
            oauth_callback_port=int(os.getenv("VIDEO_CLIPPER_OAUTH_PORT", "8765")),
            account_store_dir=Path(os.getenv("VIDEO_CLIPPER_ACCOUNT_STORE_DIR", ".account-store")),
            social_enabled=_env_flag("VIDEO_CLIPPER_SOCIAL_ENABLED", True),
            campaign_inbox_dir=Path(
                os.getenv("VIDEO_CLIPPER_CAMPAIGN_INBOX", "campaigns/inbox")
            ),
        )


def ensure_media_tools(settings: Settings) -> None:
    """Provide a portable FFmpeg fallback when system executables are unavailable."""
    if shutil.which(settings.ffmpeg_binary) and shutil.which(settings.ffprobe_binary):
        return
    # Respect explicit custom paths: a typo should be reported rather than silently
    # downloading and using a different binary.
    if settings.ffmpeg_binary != "ffmpeg" or settings.ffprobe_binary != "ffprobe":
        return
    try:
        import static_ffmpeg

        static_ffmpeg.add_paths(weak=True)
    except (ImportError, OSError, RuntimeError):
        # The normal validation layer will provide the actionable missing-tool error.
        return
