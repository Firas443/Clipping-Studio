"""Safe subprocess helpers for FFmpeg and FFprobe."""

from __future__ import annotations

import logging
import shutil
import subprocess
from collections.abc import Sequence

from .errors import DependencyNotFoundError, ProcessingError

LOGGER = logging.getLogger(__name__)


def require_executable(binary: str, display_name: str) -> str:
    """Resolve an executable name/path or raise an actionable error."""

    resolved = shutil.which(binary)
    if resolved is None:
        raise DependencyNotFoundError(
            f"{display_name} was not found. Install FFmpeg and ensure its bin directory "
            f"is on PATH, or set the corresponding {display_name.upper()}_BINARY environment variable."
        )
    return resolved


def run_command(command: Sequence[str], operation: str) -> subprocess.CompletedProcess[str]:
    """Run a media command without a shell and translate failures."""

    LOGGER.debug("operation=%s command=%r", operation, list(command))
    try:
        return subprocess.run(
            list(command),
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise DependencyNotFoundError(
            f"The executable for {operation} was not found: {command[0]}"
        ) from exc
    except subprocess.CalledProcessError as exc:
        details = (exc.stderr or exc.stdout or "No diagnostic output was produced.").strip()
        raise ProcessingError(f"{operation} failed: {details}") from exc

