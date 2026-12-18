"""Offline unit tests for compute_file_sha256, discover_media_assets, and MediaPreIndexer."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentkit.media import (
    MediaAsset,
    MediaIndexConfig,
    MediaPreIndexer,
    SQLiteMediaCacheStore,
    compute_file_sha256,
    discover_media_assets,
)


class _FakeAnalyzer:
    def __init__(self, fail_names: set[str] | None = None) -> None:
        self.fail_names = fail_names or set()
        self.calls: list[str] = []

    def analyze(self, asset: MediaAsset) -> Mapping[str, Any]:
        self.calls.append(asset.rel_path)
        if asset.rel_path in self.fail_names:
            raise RuntimeError(f"failed on {asset.rel_path}")
        return {"summary": f"analyzed:{asset.rel_path}", "size": asset.size_bytes}


def test_compute_file_sha256_streaming(tmp_path: Path) -> None:
    data = b"agentkit streaming sha256 payload " * 10
    target = tmp_path / "sample.bin"
    target.write_bytes(data)

    expected = hashlib.sha256(data).hexdigest()
    assert compute_file_sha256(target, chunk_bytes=8) == expected


def test_discover_media_assets_filters_sorts_and_handles_missing(tmp_path: Path) -> None:
    assert discover_media_assets(tmp_path / "does_not_exist") == []

    media_dir = tmp_path / "media"
    (media_dir / "nested").mkdir(parents=True)
    (media_dir / "nested" / "b.PNG").write_bytes(b"img-b")
    (media_dir / "a.jpg").write_bytes(b"img-a")
    (media_dir / "ignore.txt").write_text("skip me", encoding="utf-8")

    assets = discover_media_assets(media_dir)
    assert [a.rel_path for a in assets] == ["a.jpg", "nested/b.PNG"]
    assert assets[0].kind == "image" and assets[0].mime_type == "image/jpeg"
    assert assets[1].kind == "image" and assets[1].mime_type == "image/png"


def test_idempotent_indexing_invalidation_and_force(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    f1 = media_dir / "one.jpg"
    f2 = media_dir / "two.png"
    f3 = media_dir / "three.pdf"
    f1.write_bytes(b"111")
    f2.write_bytes(b"222")
    f3.write_bytes(b"333")

    now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    with SQLiteMediaCacheStore(tmp_path / "cache.sqlite") as store:
        # Run 1: indexes all 3.
        a1 = _FakeAnalyzer()
        r1 = MediaPreIndexer(
            analyzer=a1,
            cache_store=store,
            config=MediaIndexConfig(analyzer_fingerprint="v1"),
            clock=lambda: now,
        ).index_directory(media_dir)
        assert (r1.total_files, r1.indexed_count, r1.cached_count, r1.failed_count) == (3, 3, 0, 0)
        assert len(a1.calls) == 3

        # Run 2: all 3 hit cache (0 analyzer calls).
        a2 = _FakeAnalyzer()
        r2 = MediaPreIndexer(
            analyzer=a2,
            cache_store=store,
            config=MediaIndexConfig(analyzer_fingerprint="v1"),
            clock=lambda: now,
        ).index_directory(media_dir)
        assert (r2.indexed_count, r2.cached_count) == (0, 3)
        assert a2.calls == []

        # Modify 1 file's bytes -> Run 3 re-indexes only that 1 file.
        f2.write_bytes(b"222-modified")
        a3 = _FakeAnalyzer()
        r3 = MediaPreIndexer(
            analyzer=a3,
            cache_store=store,
            config=MediaIndexConfig(analyzer_fingerprint="v1"),
            clock=lambda: now,
        ).index_directory(media_dir)
        assert (r3.indexed_count, r3.cached_count) == (1, 2)
        assert a3.calls == ["two.png"]

        # Changing analyzer_fingerprint re-indexes all 3.
        a4 = _FakeAnalyzer()
        r4 = MediaPreIndexer(
            analyzer=a4,
            cache_store=store,
            config=MediaIndexConfig(analyzer_fingerprint="v2"),
            clock=lambda: now,
        ).index_directory(media_dir)
        assert (r4.indexed_count, r4.cached_count) == (3, 0)
        assert len(a4.calls) == 3

        # force=True re-indexes even on cache hit.
        a5 = _FakeAnalyzer()
        r5 = MediaPreIndexer(
            analyzer=a5,
            cache_store=store,
            config=MediaIndexConfig(analyzer_fingerprint="v2", force=True),
            clock=lambda: now,
        ).index_directory(media_dir)
        assert (r5.indexed_count, r5.cached_count) == (3, 0)
        assert len(a5.calls) == 3


def test_failure_isolation_and_concurrent_indexing(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    for name in ("a.jpg", "b.jpg", "c.jpg"):
        (media_dir / name).write_bytes(name.encode("utf-8"))

    with SQLiteMediaCacheStore(tmp_path / "iso.sqlite") as store:
        res = MediaPreIndexer(
            analyzer=_FakeAnalyzer(fail_names={"b.jpg"}),
            cache_store=store,
        ).index_directory(media_dir)
        assert res.total_files == 3
        assert res.indexed_count == 2
        assert res.failed_count == 1
        assert [p for p, _ in res.failed_paths] == ["b.jpg"]
        assert [e.rel_path for e in res.entries] == ["a.jpg", "c.jpg"]

    # Concurrent indexing across 10 files.
    bulk_dir = tmp_path / "bulk"
    bulk_dir.mkdir()
    for i in range(10):
        (bulk_dir / f"f_{i:02d}.png").write_bytes(f"data-{i}".encode())

    with SQLiteMediaCacheStore(tmp_path / "bulk.sqlite") as store:
        res_bulk = MediaPreIndexer(
            analyzer=_FakeAnalyzer(),
            cache_store=store,
            config=MediaIndexConfig(concurrency=4),
        ).index_directory(bulk_dir)
        assert res_bulk.total_files == 10
        assert res_bulk.indexed_count == 10
        assert res_bulk.failed_count == 0
        assert len(store.list_entries()) == 10
