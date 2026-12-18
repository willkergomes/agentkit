"""Content-addressed MediaCacheStore backends: SQLite WAL and atomic JSON (Lesson 7)."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

from .models import MediaCacheEntry

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS media_cache (
    rel_path             TEXT NOT NULL,
    sha256               TEXT NOT NULL,
    analyzer_fingerprint TEXT NOT NULL,
    mime_type            TEXT NOT NULL,
    kind                 TEXT NOT NULL,
    size_bytes           INTEGER NOT NULL,
    analysis_json        TEXT NOT NULL,
    indexed_at_utc       TEXT NOT NULL,
    PRIMARY KEY (rel_path, sha256, analyzer_fingerprint)
);
"""


def _entry_key(rel_path: str, sha256: str, analyzer_fingerprint: str) -> str:
    return json.dumps([rel_path, sha256, analyzer_fingerprint], separators=(",", ":"))


def _format_utc(dt: datetime) -> str:
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return aware.isoformat()


class SQLiteMediaCacheStore:
    """Thread-safe, process-safe SQLite WAL media cache with O(1) per-asset upsert."""

    def __init__(self, db_path: str | Path, *, busy_timeout_ms: int = 5000) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.db_path,
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)};")
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.executescript(_SCHEMA_SQL)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _begin_immediate(self) -> None:
        self._conn.execute("BEGIN IMMEDIATE;")

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> MediaCacheEntry:
        return MediaCacheEntry.from_dict(
            {
                "rel_path": row["rel_path"],
                "sha256": row["sha256"],
                "analyzer_fingerprint": row["analyzer_fingerprint"],
                "mime_type": row["mime_type"],
                "kind": row["kind"],
                "size_bytes": row["size_bytes"],
                "analysis": json.loads(str(row["analysis_json"])),
                "indexed_at_utc": row["indexed_at_utc"],
            }
        )

    def get(
        self,
        rel_path: str,
        sha256: str,
        *,
        analyzer_fingerprint: str,
    ) -> MediaCacheEntry | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT rel_path, sha256, analyzer_fingerprint, mime_type,
                       kind, size_bytes, analysis_json, indexed_at_utc
                FROM media_cache
                WHERE rel_path = ? AND sha256 = ? AND analyzer_fingerprint = ?;
                """,
                (rel_path, sha256, analyzer_fingerprint),
            ).fetchone()
        return self._row_to_entry(row) if row is not None else None

    def put(self, entry: MediaCacheEntry) -> None:
        analysis_json = json.dumps(dict(entry.analysis), ensure_ascii=False)
        indexed_iso = _format_utc(entry.indexed_at_utc)
        with self._lock:
            self._begin_immediate()
            try:
                self._conn.execute(
                    """
                    INSERT INTO media_cache (
                        rel_path, sha256, analyzer_fingerprint, mime_type,
                        kind, size_bytes, analysis_json, indexed_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(rel_path, sha256, analyzer_fingerprint) DO UPDATE SET
                        mime_type = excluded.mime_type,
                        kind = excluded.kind,
                        size_bytes = excluded.size_bytes,
                        analysis_json = excluded.analysis_json,
                        indexed_at_utc = excluded.indexed_at_utc;
                    """,
                    (
                        entry.rel_path,
                        entry.sha256,
                        entry.analyzer_fingerprint,
                        entry.mime_type,
                        entry.kind,
                        entry.size_bytes,
                        analysis_json,
                        indexed_iso,
                    ),
                )
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def list_entries(self) -> tuple[MediaCacheEntry, ...]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT rel_path, sha256, analyzer_fingerprint, mime_type,
                       kind, size_bytes, analysis_json, indexed_at_utc
                FROM media_cache
                ORDER BY rel_path ASC, sha256 ASC, analyzer_fingerprint ASC;
                """
            ).fetchall()
        return tuple(self._row_to_entry(r) for r in rows)

    def prune_missing(self, valid_rel_paths: Collection[str]) -> int:
        valid = tuple(set(valid_rel_paths))
        with self._lock:
            self._begin_immediate()
            try:
                if not valid:
                    cur = self._conn.execute("DELETE FROM media_cache;")
                else:
                    placeholders = ",".join("?" for _ in valid)
                    cur = self._conn.execute(
                        f"DELETE FROM media_cache WHERE rel_path NOT IN ({placeholders});",
                        valid,
                    )
                self._conn.execute("COMMIT;")
                return cur.rowcount
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise


class AtomicJsonMediaCacheStore:
    """Single-file JSON media cache persisted via atomic tmp + fsync + os.replace writes."""

    def __init__(self, json_path: str | Path) -> None:
        self.json_path = Path(json_path)
        self._lock = threading.RLock()
        self._entries: dict[str, MediaCacheEntry] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self.json_path.exists():
                self._entries = {}
                return
            raw = json.loads(self.json_path.read_text(encoding="utf-8"))
            items = raw.get("entries", []) if isinstance(raw, dict) else []
            loaded: dict[str, MediaCacheEntry] = {}
            for item in items:
                entry = MediaCacheEntry.from_dict(item)
                key = _entry_key(entry.rel_path, entry.sha256, entry.analyzer_fingerprint)
                loaded[key] = entry
            self._entries = loaded

    def _flush_atomic(self) -> None:
        self.json_path.parent.mkdir(parents=True, exist_ok=True)
        sorted_entries = sorted(
            self._entries.values(),
            key=lambda e: (e.rel_path, e.sha256, e.analyzer_fingerprint),
        )
        payload = {
            "version": 1,
            "entries": [e.to_dict() for e in sorted_entries],
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
        tmp_path = self.json_path.parent / f"{self.json_path.stem}.{uuid.uuid4().hex}.tmp"
        try:
            with tmp_path.open("w", encoding="utf-8") as handle:
                handle.write(serialized)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.json_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink()
            raise

    def get(
        self,
        rel_path: str,
        sha256: str,
        *,
        analyzer_fingerprint: str,
    ) -> MediaCacheEntry | None:
        key = _entry_key(rel_path, sha256, analyzer_fingerprint)
        with self._lock:
            return self._entries.get(key)

    def put(self, entry: MediaCacheEntry) -> None:
        key = _entry_key(entry.rel_path, entry.sha256, entry.analyzer_fingerprint)
        with self._lock:
            self._entries[key] = entry
            self._flush_atomic()

    def list_entries(self) -> tuple[MediaCacheEntry, ...]:
        with self._lock:
            return tuple(
                sorted(
                    self._entries.values(),
                    key=lambda e: (e.rel_path, e.sha256, e.analyzer_fingerprint),
                )
            )

    def prune_missing(self, valid_rel_paths: Collection[str]) -> int:
        valid = set(valid_rel_paths)
        with self._lock:
            before = len(self._entries)
            if not valid:
                self._entries.clear()
            else:
                self._entries = {
                    k: v for k, v in self._entries.items() if v.rel_path in valid
                }
            removed = before - len(self._entries)
            if removed > 0:
                self._flush_atomic()
            return removed
