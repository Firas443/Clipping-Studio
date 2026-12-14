"""Inspect and safely prune generated cache files without touching model weights."""

from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .errors import InputValidationError


@dataclass(frozen=True, slots=True)
class CacheStats:
    root: str
    files: int
    bytes: int
    oldest_modified_at: float | None
    newest_modified_at: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe_root(root: str | Path) -> Path:
    resolved = Path(root).expanduser().resolve()
    forbidden = {Path(resolved.anchor).resolve(), Path.home().resolve()}
    if resolved in forbidden or len(resolved.parts) < 3:
        raise InputValidationError(f"Refusing to manage an unsafe cache root: {resolved}")
    return resolved


def cache_stats(root: str | Path) -> CacheStats:
    resolved = _safe_root(root)
    files = [path for path in resolved.rglob("*") if path.is_file()] if resolved.exists() else []
    modified = [path.stat().st_mtime for path in files]
    return CacheStats(
        root=str(resolved),
        files=len(files),
        bytes=sum(path.stat().st_size for path in files),
        oldest_modified_at=min(modified) if modified else None,
        newest_modified_at=max(modified) if modified else None,
    )


def prune_cache(
    root: str | Path,
    *,
    older_than_days: float,
    confirm: bool,
    now: float | None = None,
) -> tuple[list[Path], int]:
    """Delete old cache files only after explicit confirmation; never delete model weights."""

    if older_than_days < 0:
        raise InputValidationError("Cache retention days cannot be negative.")
    resolved = _safe_root(root)
    if not resolved.exists():
        return [], 0
    cutoff = (time.time() if now is None else now) - older_than_days * 86400
    candidates = [
        path.resolve()
        for path in resolved.rglob("*")
        if path.is_file() and path.stat().st_mtime < cutoff
    ]
    for path in candidates:
        if os.path.commonpath((str(resolved), str(path))) != str(resolved):
            raise InputValidationError(f"Cache candidate escaped the configured root: {path}")
    total = sum(path.stat().st_size for path in candidates)
    if not confirm:
        return candidates, total
    for path in candidates:
        path.unlink(missing_ok=True)
    directories = sorted(
        (path for path in resolved.rglob("*") if path.is_dir()),
        key=lambda path: len(path.parts),
        reverse=True,
    )
    for directory in directories:
        try:
            directory.rmdir()
        except OSError:
            pass
    return candidates, total

