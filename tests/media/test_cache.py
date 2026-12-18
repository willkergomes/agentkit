"""Offline unit tests for SQLiteMediaCacheStore and AtomicJsonMediaCacheStore."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentkit.media import (
    AtomicJsonMediaCacheStore,
    MediaCacheEntry,
    MediaCacheStore,
    SQLiteMediaCacheStore,
)


def _entry(
    rel_path: str = "sub/a.png",
    sha256: str = "abc123",
    fp: str = "model-v1",
    caption: str = "a photo",
) -> MediaCacheEntry:
    return MediaCacheEntry(
        rel_path=rel_path,
        sha256=sha256,
        mime_type="image/png",
        kind="image",
        size_bytes=1234,
        analyzer_fingerprint=fp,
        analysis={"caption": caption},
        indexed_at_utc=datetime(2026, 6, 15, 12, 0, tzinfo=UTC),
    )


@pytest.fixture(params=["sqlite", "json"])
def cache_factory(
    request: pytest.FixtureRequest, tmp_path: Path
) -> Iterator[tuple[str, Path, type[SQLiteMediaCacheStore | AtomicJsonMediaCacheStore]]]:
    kind: str = request.param
    if kind == "sqlite":
        yield kind, tmp_path / "media.sqlite", SQLiteMediaCacheStore
    else:
        yield kind, tmp_path / "media_cache.json", AtomicJsonMediaCacheStore


def test_put_get_reopen_invalidation_and_prune(
    cache_factory: tuple[
        str, Path, type[SQLiteMediaCacheStore | AtomicJsonMediaCacheStore]
    ],
) -> None:
    kind, path, cls = cache_factory
    store = cls(path)
    try:
        assert isinstance(store, MediaCacheStore)
        e1 = _entry("b.png", "sha-b", "fp-1", "b")
        e2 = _entry("a.png", "sha-a", "fp-1", "a")
        store.put(e1)
        store.put(e2)

        assert store.get("a.png", "sha-a", analyzer_fingerprint="fp-1") == e2
        # Cache miss on changed sha256 or analyzer_fingerprint.
        assert store.get("a.png", "sha-CHANGED", analyzer_fingerprint="fp-1") is None
        assert store.get("a.png", "sha-a", analyzer_fingerprint="fp-2") is None
        assert [e.rel_path for e in store.list_entries()] == ["a.png", "b.png"]
    finally:
        if isinstance(store, SQLiteMediaCacheStore):
            store.close()

    if kind == "json":
        assert list(path.parent.glob("*.tmp")) == []

    reopened = cls(path)
    try:
        assert reopened.get("b.png", "sha-b", analyzer_fingerprint="fp-1") is not None
        removed = reopened.prune_missing(["a.png"])
        assert removed == 1
        assert [e.rel_path for e in reopened.list_entries()] == ["a.png"]

        removed_all = reopened.prune_missing([])
        assert removed_all == 1
        assert reopened.list_entries() == ()
    finally:
        if isinstance(reopened, SQLiteMediaCacheStore):
            reopened.close()


def test_sqlite_wal_mode_and_concurrent_puts(tmp_path: Path) -> None:
    db_file = tmp_path / "concurrent_media.sqlite"
    with SQLiteMediaCacheStore(db_file) as store:
        mode = store._conn.execute("PRAGMA journal_mode;").fetchone()[0]
        assert str(mode).lower() == "wal"

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(
                pool.map(
                    lambda i: store.put(_entry(f"img_{i:02d}.png", f"sha-{i}", "fp-1", f"c{i}")),
                    range(30),
                )
            )
        assert len(store.list_entries()) == 30
