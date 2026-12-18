"""ACID SQLite WAL fingerprint-scoped CheckpointStore (Lesson 6)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Self

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS checkpoints (
    run_fingerprint TEXT NOT NULL,
    item_id         TEXT NOT NULL,
    result_json     TEXT NOT NULL,
    updated_epoch   REAL NOT NULL,
    PRIMARY KEY (run_fingerprint, item_id)
);
"""


class FingerprintMismatchError(ValueError):
    """Raised when stored checkpoints do not match the expected run fingerprint."""

    def __init__(self, expected: str, found: frozenset[str]) -> None:
        self.expected = expected
        self.found = found
        found_str = ", ".join(sorted(found)) if found else "<none>"
        super().__init__(
            f"Checkpoint fingerprint mismatch: expected {expected!r}, found [{found_str}]"
        )


class SQLiteCheckpointStore:
    """Thread-safe and process-safe SQLite WAL checkpoint store keyed by run_fingerprint."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        busy_timeout_ms: int = 5000,
    ) -> None:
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

    def load_completed(self, fingerprint: str) -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT item_id, result_json
                FROM checkpoints
                WHERE run_fingerprint = ?;
                """,
                (fingerprint,),
            ).fetchall()
        completed: dict[str, dict[str, Any]] = {}
        for row in rows:
            parsed = json.loads(str(row["result_json"]))
            completed[str(row["item_id"])] = parsed if isinstance(parsed, dict) else {"value": parsed}
        return completed

    def save_item(self, fingerprint: str, item_id: str, result: Mapping[str, Any]) -> None:
        payload = json.dumps(dict(result), ensure_ascii=False)
        now_epoch = time.time()
        with self._lock:
            self._begin_immediate()
            try:
                self._conn.execute(
                    """
                    INSERT INTO checkpoints (
                        run_fingerprint, item_id, result_json, updated_epoch
                    ) VALUES (?, ?, ?, ?)
                    ON CONFLICT(run_fingerprint, item_id) DO UPDATE SET
                        result_json = excluded.result_json,
                        updated_epoch = excluded.updated_epoch;
                    """,
                    (fingerprint, item_id, payload, now_epoch),
                )
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def get_stored_fingerprints(self) -> frozenset[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT run_fingerprint FROM checkpoints;"
            ).fetchall()
        return frozenset(str(row["run_fingerprint"]) for row in rows)

    def clear(self, fingerprint: str | None = None) -> int:
        with self._lock:
            self._begin_immediate()
            try:
                if fingerprint is None:
                    cur = self._conn.execute("DELETE FROM checkpoints;")
                else:
                    cur = self._conn.execute(
                        "DELETE FROM checkpoints WHERE run_fingerprint = ?;",
                        (fingerprint,),
                    )
                self._conn.execute("COMMIT;")
                return cur.rowcount
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise
