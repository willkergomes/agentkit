"""Offline unit tests for LRU media directory retention GC."""

from __future__ import annotations

import os
from pathlib import Path

from agentkit.media import prune_directory_lru


def test_prune_directory_lru_respects_suffixes_and_protected_names(tmp_path: Path) -> None:
    assert prune_directory_lru(tmp_path / "missing", max_files=2) == 0

    media_dir = tmp_path / "snaps"
    media_dir.mkdir()
    files: list[tuple[str, float]] = [
        ("f1.jpg", 100.0),
        ("f2_keep.jpg", 200.0),
        ("f3.jpg", 300.0),
        ("f4.jpg", 400.0),
        ("f5.jpg", 500.0),
        ("notes.txt", 50.0),
    ]
    for name, mtime in files:
        p = media_dir / name
        p.write_bytes(b"data")
        os.utime(p, (mtime, mtime))

    deleted = prune_directory_lru(
        media_dir,
        max_files=2,
        suffixes=(".jpg",),
        protected_names=("f2_keep",),  # stem match protects f2_keep.jpg
    )
    # 5 jpg files, max_files=2 -> need to delete 3: deletes f1, skips f2_keep, deletes f3, f4.
    assert deleted == 3
    remaining = sorted(p.name for p in media_dir.iterdir())
    assert remaining == ["f2_keep.jpg", "f5.jpg", "notes.txt"]
