"""Pure stdlib LRU garbage-collection helper for local media/snapshot directories."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path


def prune_directory_lru(
    directory: str | Path,
    *,
    max_files: int,
    suffixes: Collection[str] = (),
    protected_names: Collection[str] = (),
) -> int:
    """Delete oldest files exceeding max_files, skipping protected filenames or stems."""
    root = Path(directory)
    if not root.exists() or not root.is_dir():
        return 0

    suffix_set = {s.lower() for s in suffixes}
    protected: set[str] = set()
    for name in protected_names:
        p = Path(name)
        protected.add(p.name.lower())
        protected.add(p.stem.lower())

    candidates = [
        p
        for p in root.iterdir()
        if p.is_file() and (not suffix_set or p.suffix.lower() in suffix_set)
    ]
    cap = max(0, max_files)
    if len(candidates) <= cap:
        return 0

    candidates.sort(key=lambda p: (p.stat().st_mtime, p.name))
    to_remove = len(candidates) - cap
    deleted = 0

    for path in candidates:
        if deleted >= to_remove:
            break
        if path.name.lower() in protected or path.stem.lower() in protected:
            continue
        path.unlink()
        deleted += 1

    return deleted
