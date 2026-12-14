"""Content-addressed audio and transcript cache support."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .transcript_models import Transcript


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class CacheKey:
    source_sha256: str
    model: str
    language: str | None
    word_timestamps: bool
    device: str
    compute_type: str

    @property
    def digest(self) -> str:
        serialized = json.dumps(
            {
                "schema": 1,
                "source_sha256": self.source_sha256,
                "model": self.model,
                "language": self.language,
                "word_timestamps": self.word_timestamps,
                "device": self.device,
                "compute_type": self.compute_type,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class TranscriptCache:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def transcript_path(self, key: CacheKey) -> Path:
        return self.root / "transcripts" / f"{key.digest}.json"

    def audio_path(self, source_sha256: str) -> Path:
        return self.root / "audio" / f"{source_sha256}.wav"

    def load(self, key: CacheKey) -> Transcript | None:
        path = self.transcript_path(key)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            transcript = Transcript.from_dict(payload)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return None
        if transcript.source_sha256 != key.source_sha256:
            return None
        return transcript

    def save(self, key: CacheKey, transcript: Transcript) -> Path:
        path = self.transcript_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(transcript.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(path)
        return path

