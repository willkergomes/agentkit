"""PEP 544 Protocol interfaces for strict module isolation in agentkit.media."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any, Protocol, runtime_checkable

from .models import MediaAsset, MediaCacheEntry


@runtime_checkable
class MediaAnalyzer(Protocol):
    """Contract for analyzing a single media asset into structured metadata."""

    def analyze(self, asset: MediaAsset) -> Mapping[str, Any]:
        ...


@runtime_checkable
class MediaCacheStore(Protocol):
    """Content-addressed cache store keyed by (rel_path, sha256, analyzer_fingerprint)."""

    def get(
        self,
        rel_path: str,
        sha256: str,
        *,
        analyzer_fingerprint: str,
    ) -> MediaCacheEntry | None:
        ...

    def put(self, entry: MediaCacheEntry) -> None:
        ...

    def list_entries(self) -> tuple[MediaCacheEntry, ...]:
        ...

    def prune_missing(self, valid_rel_paths: Collection[str]) -> int:
        ...
