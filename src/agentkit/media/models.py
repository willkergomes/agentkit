"""Domain-agnostic data models for agentkit.media."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

MediaKind = Literal["image", "video", "audio", "document"]

DEFAULT_MEDIA_EXTENSIONS: Mapping[str, tuple[str, MediaKind]] = {
    ".jpg": ("image/jpeg", "image"),
    ".jpeg": ("image/jpeg", "image"),
    ".png": ("image/png", "image"),
    ".webp": ("image/webp", "image"),
    ".gif": ("image/gif", "image"),
    ".mp4": ("video/mp4", "video"),
    ".mov": ("video/quicktime", "video"),
    ".webm": ("video/webm", "video"),
    ".mp3": ("audio/mpeg", "audio"),
    ".wav": ("audio/wav", "audio"),
    ".m4a": ("audio/mp4", "audio"),
    ".pdf": ("application/pdf", "document"),
}


def _parse_iso_utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


@dataclass(frozen=True)
class MediaAsset:
    """Discovered media file descriptor with content hash."""

    rel_path: str
    abs_path: Path
    sha256: str
    mime_type: str
    kind: MediaKind
    size_bytes: int


@dataclass(frozen=True)
class MediaCacheEntry:
    """Cached analysis record keyed by (rel_path, sha256, analyzer_fingerprint)."""

    rel_path: str
    sha256: str
    mime_type: str
    kind: MediaKind
    size_bytes: int
    analyzer_fingerprint: str
    analysis: Mapping[str, Any]
    indexed_at_utc: datetime

    def to_dict(self) -> dict[str, Any]:
        ts = (
            self.indexed_at_utc.replace(tzinfo=UTC)
            if self.indexed_at_utc.tzinfo is None
            else self.indexed_at_utc.astimezone(UTC)
        )
        return {
            "rel_path": self.rel_path,
            "sha256": self.sha256,
            "mime_type": self.mime_type,
            "kind": self.kind,
            "size_bytes": self.size_bytes,
            "analyzer_fingerprint": self.analyzer_fingerprint,
            "analysis": dict(self.analysis),
            "indexed_at_utc": ts.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MediaCacheEntry:
        return cls(
            rel_path=str(data["rel_path"]),
            sha256=str(data["sha256"]),
            mime_type=str(data["mime_type"]),
            kind=data["kind"],
            size_bytes=int(data["size_bytes"]),
            analyzer_fingerprint=str(data["analyzer_fingerprint"]),
            analysis=dict(data.get("analysis") or {}),
            indexed_at_utc=_parse_iso_utc(str(data["indexed_at_utc"])),
        )


@dataclass(frozen=True)
class MediaIndexConfig:
    """Configuration for MediaPreIndexer."""

    extensions: Mapping[str, tuple[str, MediaKind]] = field(
        default_factory=lambda: dict(DEFAULT_MEDIA_EXTENSIONS)
    )
    force: bool = False
    concurrency: int = 1
    hash_chunk_bytes: int = 65_536
    analyzer_fingerprint: str = "default"

    def __post_init__(self) -> None:
        if self.concurrency < 1:
            raise ValueError(f"concurrency must be >= 1, got {self.concurrency}")
        if self.hash_chunk_bytes < 1:
            raise ValueError(f"hash_chunk_bytes must be >= 1, got {self.hash_chunk_bytes}")
        if not self.analyzer_fingerprint or not self.analyzer_fingerprint.strip():
            raise ValueError("analyzer_fingerprint must be a non-empty string")


@dataclass(frozen=True)
class MediaIndexResult:
    """Summary returned by MediaPreIndexer.index_directory()."""

    total_files: int
    indexed_count: int
    cached_count: int
    failed_count: int
    entries: tuple[MediaCacheEntry, ...]
    failed_paths: tuple[tuple[str, str], ...]
