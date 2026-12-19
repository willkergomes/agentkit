"""SQLite WAL durable per-actor quota store for ActorQuotaGuard."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

from .models import ActorUsageSnapshot, Modality

_ACTOR_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS actor_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id       TEXT NOT NULL,
    scope_id       TEXT,
    modality       TEXT NOT NULL,
    actual_tokens  INTEGER NOT NULL,
    actual_cost_usd REAL NOT NULL,
    ts_epoch       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_actor_events_actor_ts
    ON actor_events (actor_id, ts_epoch);
CREATE INDEX IF NOT EXISTS idx_actor_events_scope
    ON actor_events (actor_id, scope_id, modality);

CREATE TABLE IF NOT EXISTS actor_reservations (
    reservation_id    TEXT PRIMARY KEY,
    actor_id          TEXT NOT NULL,
    scope_id          TEXT,
    modality          TEXT NOT NULL,
    estimated_tokens  INTEGER NOT NULL,
    estimated_cost_usd REAL NOT NULL,
    created_epoch     REAL NOT NULL,
    expires_epoch     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_actor_res_actor_exp
    ON actor_reservations (actor_id, expires_epoch);
"""


class SQLiteActorQuotaStore:
    """Thread-safe and process-safe SQLite WAL ActorQuotaStore."""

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
            self._conn.executescript(_ACTOR_SCHEMA_SQL)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    @staticmethod
    def _to_epoch(dt: datetime | None) -> float:
        if dt is None:
            return datetime.now(UTC).timestamp()
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC).timestamp()
        return dt.astimezone(UTC).timestamp()

    def _begin_immediate(self) -> None:
        self._conn.execute("BEGIN IMMEDIATE;")

    def _cleanup_expired(self, now_epoch: float) -> None:
        self._conn.execute(
            "DELETE FROM actor_reservations WHERE expires_epoch <= ?;",
            (now_epoch,),
        )

    def get_usage(
        self,
        actor_id: str,
        *,
        scope_id: str | None,
        day_start_utc: datetime,
        now_utc: datetime,
    ) -> ActorUsageSnapshot:
        now_epoch = self._to_epoch(now_utc)
        minute_start = now_epoch - 60.0
        day_start = self._to_epoch(day_start_utc)

        with self._lock:
            min_row = self._conn.execute(
                """
                SELECT COUNT(*) AS reqs, MIN(ts_epoch) AS oldest_ts
                FROM actor_events
                WHERE actor_id = ? AND ts_epoch >= ?;
                """,
                (actor_id, minute_start),
            ).fetchone()

            day_row = self._conn.execute(
                """
                SELECT
                    SUM(CASE WHEN modality = 'text' THEN 1 ELSE 0 END) AS text_reqs,
                    SUM(CASE WHEN modality = 'multimodal' THEN 1 ELSE 0 END) AS mm_reqs,
                    COALESCE(SUM(actual_tokens), 0) AS toks,
                    COALESCE(SUM(actual_cost_usd), 0.0) AS spend
                FROM actor_events
                WHERE actor_id = ? AND ts_epoch >= ?;
                """,
                (actor_id, day_start),
            ).fetchone()

            mm_scope_count = 0
            res_mm_scope = 0
            if scope_id is not None:
                sc_row = self._conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM actor_events
                    WHERE actor_id = ? AND scope_id = ? AND modality = 'multimodal';
                    """,
                    (actor_id, scope_id),
                ).fetchone()
                mm_scope_count = int(sc_row["cnt"] or 0)

                rsc_row = self._conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM actor_reservations
                    WHERE actor_id = ? AND scope_id = ?
                      AND modality = 'multimodal' AND expires_epoch > ?;
                    """,
                    (actor_id, scope_id, now_epoch),
                ).fetchone()
                res_mm_scope = int(rsc_row["cnt"] or 0)

            res_row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS reqs,
                    SUM(CASE WHEN modality = 'text' THEN 1 ELSE 0 END) AS text_reqs,
                    SUM(CASE WHEN modality = 'multimodal' THEN 1 ELSE 0 END) AS mm_reqs,
                    COALESCE(SUM(estimated_tokens), 0) AS toks,
                    COALESCE(SUM(estimated_cost_usd), 0.0) AS cost
                FROM actor_reservations
                WHERE actor_id = ? AND expires_epoch > ?;
                """,
                (actor_id, now_epoch),
            ).fetchone()

        return ActorUsageSnapshot(
            actor_id=actor_id,
            requests_last_minute=int(min_row["reqs"] or 0),
            text_requests_today=int(day_row["text_reqs"] or 0),
            multimodal_requests_today=int(day_row["mm_reqs"] or 0),
            multimodal_requests_in_scope=mm_scope_count,
            tokens_today=int(day_row["toks"] or 0),
            spend_today_usd=float(day_row["spend"] or 0.0),
            reserved_requests_minute=int(res_row["reqs"] or 0),
            reserved_text_today=int(res_row["text_reqs"] or 0),
            reserved_multimodal_today=int(res_row["mm_reqs"] or 0),
            reserved_multimodal_in_scope=res_mm_scope,
            reserved_tokens_today=int(res_row["toks"] or 0),
            reserved_cost_usd=float(res_row["cost"] or 0.0),
            oldest_minute_event_epoch=(
                float(min_row["oldest_ts"]) if min_row["oldest_ts"] is not None else None
            ),
        )

    def reserve(
        self,
        actor_id: str,
        *,
        scope_id: str | None,
        modality: Modality,
        estimated_tokens: int,
        estimated_cost_usd: float,
        ttl_sec: float = 120.0,
        now_utc: datetime,
    ) -> str:
        now_epoch = self._to_epoch(now_utc)
        expires_epoch = now_epoch + max(1.0, ttl_sec)
        reservation_id = uuid.uuid4().hex
        with self._lock:
            self._begin_immediate()
            try:
                self._cleanup_expired(now_epoch)
                self._conn.execute(
                    """
                    INSERT INTO actor_reservations (
                        reservation_id, actor_id, scope_id, modality,
                        estimated_tokens, estimated_cost_usd, created_epoch, expires_epoch
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        reservation_id,
                        actor_id,
                        scope_id,
                        modality,
                        max(0, estimated_tokens),
                        max(0.0, estimated_cost_usd),
                        now_epoch,
                        expires_epoch,
                    ),
                )
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise
        return reservation_id

    def release_reservation(self, reservation_id: str) -> None:
        with self._lock:
            self._begin_immediate()
            try:
                self._conn.execute(
                    "DELETE FROM actor_reservations WHERE reservation_id = ?;",
                    (reservation_id,),
                )
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def record_usage(
        self,
        actor_id: str,
        *,
        scope_id: str | None,
        modality: Modality,
        actual_tokens: int,
        actual_cost_usd: float,
        reservation_id: str | None = None,
        timestamp_utc: datetime,
    ) -> None:
        ts_epoch = self._to_epoch(timestamp_utc)
        with self._lock:
            self._begin_immediate()
            try:
                if reservation_id:
                    self._conn.execute(
                        "DELETE FROM actor_reservations WHERE reservation_id = ?;",
                        (reservation_id,),
                    )
                self._conn.execute(
                    """
                    INSERT INTO actor_events (
                        actor_id, scope_id, modality, actual_tokens, actual_cost_usd, ts_epoch
                    ) VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (
                        actor_id,
                        scope_id,
                        modality,
                        max(0, actual_tokens),
                        max(0.0, actual_cost_usd),
                        ts_epoch,
                    ),
                )
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def prune(self, *, retain_days: int = 35, now_utc: datetime | None = None) -> int:
        now_epoch = self._to_epoch(now_utc)
        cutoff = now_epoch - (retain_days * 86_400.0)
        with self._lock:
            self._begin_immediate()
            try:
                cur = self._conn.execute(
                    "DELETE FROM actor_events WHERE ts_epoch < ?;",
                    (cutoff,),
                )
                self._cleanup_expired(now_epoch)
                self._conn.execute("COMMIT;")
                return cur.rowcount
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise
