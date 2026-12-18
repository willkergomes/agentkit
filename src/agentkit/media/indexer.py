"""Streaming SHA-256 discovery and content-addressed MediaPreIndexer (Lesson 7)."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import (
    DEFAULT_MEDIA_EXTENSIONS,
    MediaAsset,
    MediaCacheEntry,
    MediaIndexConfig,
    MediaIndexResult,
    MediaKind,
)
from .protocols import MediaAnalyzer, MediaCacheStore

AnalyzerFn = Callable[[MediaAsset], Mapping[str, Any]]


def compute_file_sha256(path: Path, *, chunk_bytes: int = 65_536) -> str:
    """Compute SHA-256 hex digest of a file using bounded streaming reads."""
    if chunk_bytes < 1:
        raise ValueError(f"chunk_bytes must be >= 1, got {chunk_bytes}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_bytes)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def discover_media_assets(
    media_dir: str | Path,
    *,
    extensions: Mapping[str, tuple[str, MediaKind]] = DEFAULT_MEDIA_EXTENSIONS,
    hash_chunk_bytes: int = 65_536,
) -> list[MediaAsset]:
    """Recursively discover media files with POSIX rel_path and streaming SHA-256."""
    root = Path(media_dir)
    if not root.exists():
        return []

    ext_map = {k.lower(): v for k, v in extensions.items()}
    assets: list[MediaAsset] = []
    for file_path in sorted(p for p in root.rglob("*") if p.is_file()):
        meta = ext_map.get(file_path.suffix.lower())
        if meta is None:
            continue
        mime_type, kind = meta
        rel_path = file_path.relative_to(root).as_posix()
        sha256 = compute_file_sha256(file_path, chunk_bytes=hash_chunk_bytes)
        size_bytes = file_path.stat().st_size
        assets.append(
            MediaAsset(
                rel_path=rel_path,
                abs_path=file_path,
                sha256=sha256,
                mime_type=mime_type,
                kind=kind,
                size_bytes=size_bytes,
            )
        )
    assets.sort(key=lambda a: a.rel_path)
    return assets


class MediaPreIndexer:
    """Indexes media assets once per (rel_path, sha256, analyzer_fingerprint)."""

    def __init__(
        self,
        *,
        analyzer: MediaAnalyzer | AnalyzerFn,
        cache_store: MediaCacheStore,
        config: MediaIndexConfig | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.analyzer = analyzer
        self.cache_store = cache_store
        self.config = config or MediaIndexConfig()
        self._clock = clock or (lambda: datetime.now(UTC))

    def _now(self) -> datetime:
        dt = self._clock()
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)

    def _invoke_analyzer(self, asset: MediaAsset) -> Mapping[str, Any]:
        if isinstance(self.analyzer, MediaAnalyzer):
            return self.analyzer.analyze(asset)
        return self.analyzer(asset)

    def _process_miss(self, asset: MediaAsset) -> tuple[MediaCacheEntry | None, str | None]:
        try:
            analysis = self._invoke_analyzer(asset)
            entry = MediaCacheEntry(
                rel_path=asset.rel_path,
                sha256=asset.sha256,
                mime_type=asset.mime_type,
                kind=asset.kind,
                size_bytes=asset.size_bytes,
                analyzer_fingerprint=self.config.analyzer_fingerprint,
                analysis=dict(analysis),
                indexed_at_utc=self._now(),
            )
            self.cache_store.put(entry)
            return entry, None
        except Exception as exc:  # noqa: BLE001 — isolate per-asset failure
            return None, str(exc)

    def index_directory(
        self,
        media_dir: str | Path,
        *,
        limit: int | None = None,
    ) -> MediaIndexResult:
        assets = discover_media_assets(
            media_dir,
            extensions=self.config.extensions,
            hash_chunk_bytes=self.config.hash_chunk_bytes,
        )
        if limit is not None:
            assets = assets[: max(0, limit)]

        entries: list[MediaCacheEntry] = []
        misses: list[MediaAsset] = []
        failed: list[tuple[str, str]] = []
        cached_count = 0
        indexed_count = 0

        for asset in assets:
            if not self.config.force:
                cached = self.cache_store.get(
                    asset.rel_path,
                    asset.sha256,
                    analyzer_fingerprint=self.config.analyzer_fingerprint,
                )
                if cached is not None:
                    entries.append(cached)
                    cached_count += 1
                    continue
            misses.append(asset)

        if self.config.concurrency == 1 or len(misses) <= 1:
            for asset in misses:
                entry, err = self._process_miss(asset)
                if entry is not None:
                    entries.append(entry)
                    indexed_count += 1
                else:
                    failed.append((asset.rel_path, err or "Unknown analysis error"))
        else:
            with ThreadPoolExecutor(max_workers=self.config.concurrency) as pool:
                future_map = {
                    pool.submit(self._process_miss, asset): asset for asset in misses
                }
                for future in as_completed(future_map):
                    asset = future_map[future]
                    entry, err = future.result()
                    if entry is not None:
                        entries.append(entry)
                        indexed_count += 1
                    else:
                        failed.append((asset.rel_path, err or "Unknown analysis error"))

        entries.sort(key=lambda e: e.rel_path)
        failed.sort(key=lambda pair: pair[0])

        return MediaIndexResult(
            total_files=len(assets),
            indexed_count=indexed_count,
            cached_count=cached_count,
            failed_count=len(failed),
            entries=tuple(entries),
            failed_paths=tuple(failed),
        )
