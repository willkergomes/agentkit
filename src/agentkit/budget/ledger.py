"""SQLite WAL durable QuotaLedger, CalibrationStore, reservations, and breaker persistence."""

from __future__ import annotations

import math
import sqlite3
import threading
import uuid
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import (
    AccountProfile,
    ActualUsage,
    BreakerStatus,
    CalibrationStats,
    CallSpec,
    CircuitState,
    ErrorKind,
    HeaderMode,
    RateLimitSnapshot,
    ThinkingLevel,
    TokenEstimate,
    UsageSnapshot,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS call_events (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id             TEXT NOT NULL,
    provider               TEXT NOT NULL,
    account_id             TEXT NOT NULL,
    model                  TEXT NOT NULL,
    task_type              TEXT NOT NULL,
    thinking_level         TEXT NOT NULL,
    est_input_tokens       INTEGER NOT NULL,
    est_cached_tokens      INTEGER NOT NULL,
    est_output_p50         INTEGER NOT NULL,
    est_output_p90         INTEGER NOT NULL,
    est_thinking_p90       INTEGER NOT NULL,
    est_cost_usd           REAL NOT NULL,
    actual_input_tokens    INTEGER NOT NULL,
    actual_cached_tokens   INTEGER NOT NULL,
    actual_output_tokens   INTEGER NOT NULL,
    actual_thinking_tokens INTEGER NOT NULL,
    actual_cost_usd        REAL NOT NULL,
    latency_ms             INTEGER NOT NULL,
    ts_epoch               REAL NOT NULL,
    quota_group_id         TEXT
);
CREATE INDEX IF NOT EXISTS idx_call_events_profile_ts
    ON call_events (profile_id, ts_epoch);
CREATE INDEX IF NOT EXISTS idx_call_events_calib
    ON call_events (provider, model, task_type, thinking_level, id DESC);

CREATE TABLE IF NOT EXISTS reservations (
    reservation_id    TEXT PRIMARY KEY,
    profile_id        TEXT NOT NULL,
    reserved_tokens   INTEGER NOT NULL,
    reserved_cost_usd REAL NOT NULL,
    created_epoch     REAL NOT NULL,
    expires_epoch     REAL NOT NULL,
    quota_group_id    TEXT
);
CREATE INDEX IF NOT EXISTS idx_reservations_profile_exp
    ON reservations (profile_id, expires_epoch);

CREATE TABLE IF NOT EXISTS calibration_stats (
    provider            TEXT NOT NULL,
    model               TEXT NOT NULL,
    task_type           TEXT NOT NULL,
    thinking_level      TEXT NOT NULL,
    sample_count        INTEGER NOT NULL,
    input_ratio_ewma    REAL NOT NULL,
    output_tokens_p50   INTEGER NOT NULL,
    output_tokens_p90   INTEGER NOT NULL,
    thinking_tokens_p50 INTEGER NOT NULL,
    thinking_tokens_p90 INTEGER NOT NULL,
    updated_epoch       REAL NOT NULL,
    PRIMARY KEY (provider, model, task_type, thinking_level)
);

CREATE TABLE IF NOT EXISTS circuit_breakers (
    profile_id         TEXT PRIMARY KEY,
    state              TEXT NOT NULL,
    failure_count      INTEGER NOT NULL,
    last_error_kind    TEXT,
    opened_until_epoch REAL,
    reason             TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS header_snapshots (
    profile_id     TEXT PRIMARY KEY,
    remaining_rpm  INTEGER,
    remaining_tpm  INTEGER,
    remaining_rpd  INTEGER,
    remaining_tpd  INTEGER,
    reset_at_epoch REAL,
    observed_epoch REAL NOT NULL
);
"""


def _nth_sunday(year: int, month: int, n: int) -> int:
    """Return day-of-month of the nth Sunday (1-indexed) in the given month."""
    first = datetime(year, month, 1)
    offset = (6 - first.weekday()) % 7
    return 1 + offset + (n - 1) * 7


class _USPacificTZ(tzinfo):
    """Stdlib US Pacific DST fallback used on Windows when tzdata is not installed."""

    def _is_dst(self, dt: datetime | None) -> bool:
        if dt is None:
            return False
        local_naive = dt.replace(tzinfo=None)
        year = local_naive.year
        # US DST rule (since 2007): 2nd Sunday of March 02:00 -> 1st Sunday of November 02:00.
        start = datetime(year, 3, _nth_sunday(year, 3, 2), 2, 0)
        end = datetime(year, 11, _nth_sunday(year, 11, 1), 2, 0)
        ambiguous_start = end - timedelta(hours=1)
        if ambiguous_start <= local_naive < end:
            # PEP 495: fold=0 is PDT (-7), fold=1 is PST (-8).
            return dt.fold == 0
        return start <= local_naive < ambiguous_start

    def utcoffset(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return timedelta(hours=-8)
        return timedelta(hours=-7 if self._is_dst(dt) else -8)

    def dst(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return timedelta(0)
        return timedelta(hours=1 if self._is_dst(dt) else 0)

    def tzname(self, dt: datetime | None) -> str:
        return "PDT" if self._is_dst(dt) else "PST"

    def fromutc(self, dt: datetime) -> datetime:
        year = dt.year
        # DST starts 2nd Sunday of March 10:00 UTC (02:00 PST).
        dst_start_utc = datetime(year, 3, _nth_sunday(year, 3, 2), 10, 0, tzinfo=UTC)
        # DST ends 1st Sunday of November 09:00 UTC (02:00 PDT).
        dst_end_utc = datetime(year, 11, _nth_sunday(year, 11, 1), 9, 0, tzinfo=UTC)
        aware = dt.replace(tzinfo=UTC)
        if dst_start_utc <= aware < dst_end_utc:
            return (aware + timedelta(hours=-7)).replace(tzinfo=self, fold=0)
        # Mark fold=1 for the repeated 01:00-02:00 local hour right after DST ends.
        fold = 1 if dst_end_utc <= aware < dst_end_utc + timedelta(hours=1) else 0
        return (aware + timedelta(hours=-8)).replace(tzinfo=self, fold=fold)


_US_PACIFIC_FALLBACK = _USPacificTZ()


def resolve_timezone(tz_name: str) -> tzinfo:
    """Resolve an IANA timezone name with a Windows-safe US/Pacific stdlib fallback."""
    normalized = (tz_name or "UTC").strip()
    if normalized.upper() in ("UTC", "Z", "ETC/UTC"):
        return UTC
    try:
        return ZoneInfo(normalized)
    except ZoneInfoNotFoundError as exc:
        if normalized in ("America/Los_Angeles", "US/Pacific"):
            return _US_PACIFIC_FALLBACK
        raise ValueError(
            f"Timezone {normalized!r} is unavailable. Install optional extra 'agentkit[tzdata]' "
            "or use 'UTC' / 'America/Los_Angeles'."
        ) from exc


def daily_window_start_utc(profile: AccountProfile, now_utc: datetime) -> datetime:
    """Return the UTC start of the profile's active daily quota window."""
    now = now_utc.astimezone(UTC)
    if profile.daily_window_mode == "rolling_24h":
        return now - timedelta(hours=24)
    tz = resolve_timezone(profile.quota_reset_tz)
    local_now = now.astimezone(tz)
    local_start = datetime(local_now.year, local_now.month, local_now.day, 0, 0, 0, tzinfo=tz)
    return local_start.astimezone(UTC)


def next_daily_reset_utc(profile: AccountProfile, now_utc: datetime) -> datetime:
    """Return the next UTC timestamp when the profile's daily quota resets."""
    now = now_utc.astimezone(UTC)
    if profile.daily_window_mode == "rolling_24h":
        return now + timedelta(hours=24)
    tz = resolve_timezone(profile.quota_reset_tz)
    local_now = now.astimezone(tz)
    next_date = local_now.date() + timedelta(days=1)
    local_next = datetime(next_date.year, next_date.month, next_date.day, 0, 0, 0, tzinfo=tz)
    return local_next.astimezone(UTC)


def month_window_start_utc(profile: AccountProfile, now_utc: datetime) -> datetime:
    """Return the UTC start of the profile's current calendar month."""
    tz = resolve_timezone(profile.quota_reset_tz)
    local_now = now_utc.astimezone(tz)
    local_start = datetime(local_now.year, local_now.month, 1, 0, 0, 0, tzinfo=tz)
    return local_start.astimezone(UTC)


def _percentile(values: list[int], q: float) -> int:
    """Compute linear-interpolated percentile (0.0 <= q <= 1.0) in pure stdlib."""
    if not values:
        return 0
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return s[lo]
    frac = pos - lo
    return round(s[lo] + (s[hi] - s[lo]) * frac)


class SQLiteQuotaLedger:
    """Thread-safe and multi-process-safe SQLite WAL QuotaLedger & CalibrationStore."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        ewma_alpha: float = 0.25,
        calibration_window: int = 200,
        busy_timeout_ms: int = 5000,
        header_mode: HeaderMode = "conservative",
        header_ttl_sec: float = 90.0,
    ) -> None:
        if not (0.0 < ewma_alpha <= 1.0):
            raise ValueError(f"ewma_alpha must be in (0.0, 1.0], got {ewma_alpha}")
        if calibration_window <= 0:
            raise ValueError(f"calibration_window must be positive, got {calibration_window}")

        self.db_path = str(db_path)
        self.ewma_alpha = ewma_alpha
        self.calibration_window = calibration_window
        self.header_mode = header_mode
        self.header_ttl_sec = header_ttl_sec

        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.db_path,
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=None,  # Explicit BEGIN IMMEDIATE / COMMIT control
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)};")
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.executescript(_SCHEMA_SQL)
            self._ensure_schema_migrations()

    def _ensure_schema_migrations(self) -> None:
        """Idempotently migrate pre-v0.4.0 DBs lacking quota_group_id columns."""
        for table in ("call_events", "reservations"):
            cols = {
                str(row["name"])
                for row in self._conn.execute(f"PRAGMA table_info({table});").fetchall()
            }
            if "quota_group_id" not in cols:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN quota_group_id TEXT;")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_call_events_group_ts "
            "ON call_events (quota_group_id, ts_epoch);"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_reservations_group_exp "
            "ON reservations (quota_group_id, expires_epoch);"
        )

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

    def _cleanup_expired_reservations(self, now_epoch: float) -> None:
        self._conn.execute("DELETE FROM reservations WHERE expires_epoch <= ?;", (now_epoch,))

    def get_usage(
        self,
        profile: AccountProfile,
        *,
        now_utc: datetime | None = None,
    ) -> UsageSnapshot:
        now = now_utc.astimezone(UTC) if now_utc else datetime.now(UTC)
        now_epoch = now.timestamp()
        minute_start = now_epoch - 60.0
        day_start = daily_window_start_utc(profile, now).timestamp()
        month_start = month_window_start_utc(profile, now).timestamp()

        scope_col = "quota_group_id" if profile.quota_group_id else "profile_id"
        scope_val = profile.quota_group_id if profile.quota_group_id else profile.profile_id

        with self._lock:
            min_row = self._conn.execute(
                f"""
                SELECT
                    COUNT(*) AS reqs,
                    COALESCE(SUM(actual_input_tokens + actual_cached_tokens
                                 + actual_output_tokens + actual_thinking_tokens), 0) AS toks,
                    MIN(ts_epoch) AS oldest_ts
                FROM call_events
                WHERE {scope_col} = ? AND ts_epoch >= ?;
                """,
                (scope_val, minute_start),
            ).fetchone()

            day_row = self._conn.execute(
                f"""
                SELECT
                    COUNT(*) AS reqs,
                    COALESCE(SUM(actual_input_tokens + actual_cached_tokens
                                 + actual_output_tokens + actual_thinking_tokens), 0) AS toks,
                    COALESCE(SUM(actual_cost_usd), 0.0) AS spend
                FROM call_events
                WHERE {scope_col} = ? AND ts_epoch >= ?;
                """,
                (scope_val, day_start),
            ).fetchone()

            month_row = self._conn.execute(
                f"""
                SELECT COALESCE(SUM(actual_cost_usd), 0.0) AS spend
                FROM call_events
                WHERE {scope_col} = ? AND ts_epoch >= ?;
                """,
                (scope_val, month_start),
            ).fetchone()

            res_row = self._conn.execute(
                f"""
                SELECT
                    COUNT(*) AS reqs,
                    COALESCE(SUM(reserved_tokens), 0) AS toks,
                    COALESCE(SUM(reserved_cost_usd), 0.0) AS cost
                FROM reservations
                WHERE {scope_col} = ? AND expires_epoch > ?;
                """,
                (scope_val, now_epoch),
            ).fetchone()

            hdr_rpm = hdr_tpm = hdr_rpd = hdr_tpd = None
            hdr_reset: float | None = None
            if self.header_mode != "ignore":
                hdr_row = self._conn.execute(
                    """
                    SELECT remaining_rpm, remaining_tpm, remaining_rpd, remaining_tpd,
                           reset_at_epoch, observed_epoch
                    FROM header_snapshots
                    WHERE profile_id = ?;
                    """,
                    (profile.profile_id,),
                ).fetchone()
                if hdr_row is not None:
                    reset_epoch = hdr_row["reset_at_epoch"]
                    observed_epoch = hdr_row["observed_epoch"]
                    not_expired = (
                        (reset_epoch is not None and reset_epoch > now_epoch)
                        or (reset_epoch is None and (now_epoch - observed_epoch) <= self.header_ttl_sec)
                    )
                    if not_expired:
                        hdr_rpm = hdr_row["remaining_rpm"]
                        hdr_tpm = hdr_row["remaining_tpm"]
                        hdr_rpd = hdr_row["remaining_rpd"]
                        hdr_tpd = hdr_row["remaining_tpd"]
                        hdr_reset = reset_epoch

        return UsageSnapshot(
            profile_id=profile.profile_id,
            requests_last_minute=int(min_row["reqs"]),
            tokens_last_minute=int(min_row["toks"]),
            requests_today=int(day_row["reqs"]),
            tokens_today=int(day_row["toks"]),
            spend_today_usd=float(day_row["spend"]),
            spend_month_usd=float(month_row["spend"]),
            reserved_requests_minute=int(res_row["reqs"]),
            reserved_tokens_minute=int(res_row["toks"]),
            reserved_cost_usd=float(res_row["cost"]),
            oldest_minute_event_epoch=(
                float(min_row["oldest_ts"]) if min_row["oldest_ts"] is not None else None
            ),
            header_remaining_rpm=hdr_rpm,
            header_remaining_tpm=hdr_tpm,
            header_remaining_rpd=hdr_rpd,
            header_remaining_tpd=hdr_tpd,
            header_reset_at_epoch=hdr_reset,
        )

    def reserve(
        self,
        profile: AccountProfile,
        estimate: TokenEstimate,
        *,
        ttl_sec: float = 120.0,
        now_utc: datetime | None = None,
    ) -> str:
        now_epoch = self._to_epoch(now_utc)
        reservation_id = uuid.uuid4().hex
        expires_epoch = now_epoch + max(1.0, ttl_sec)
        with self._lock:
            self._begin_immediate()
            try:
                self._cleanup_expired_reservations(now_epoch)
                self._conn.execute(
                    """
                    INSERT INTO reservations (
                        reservation_id, profile_id, reserved_tokens,
                        reserved_cost_usd, created_epoch, expires_epoch, quota_group_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        reservation_id,
                        profile.profile_id,
                        estimate.worst_case_total_tokens,
                        estimate.estimated_cost_usd,
                        now_epoch,
                        expires_epoch,
                        profile.quota_group_id,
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
                    "DELETE FROM reservations WHERE reservation_id = ?;",
                    (reservation_id,),
                )
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def record_call(
        self,
        profile: AccountProfile,
        spec: CallSpec,
        estimate: TokenEstimate,
        usage: ActualUsage,
        *,
        rate_limits: RateLimitSnapshot | None = None,
        reservation_id: str | None = None,
    ) -> None:
        ts_epoch = self._to_epoch(usage.timestamp_utc)
        with self._lock:
            self._begin_immediate()
            try:
                if reservation_id:
                    self._conn.execute(
                        "DELETE FROM reservations WHERE reservation_id = ?;",
                        (reservation_id,),
                    )
                self._conn.execute(
                    """
                    INSERT INTO call_events (
                        profile_id, provider, account_id, model, task_type, thinking_level,
                        est_input_tokens, est_cached_tokens, est_output_p50, est_output_p90,
                        est_thinking_p90, est_cost_usd,
                        actual_input_tokens, actual_cached_tokens, actual_output_tokens,
                        actual_thinking_tokens, actual_cost_usd, latency_ms, ts_epoch,
                        quota_group_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        profile.profile_id,
                        profile.provider,
                        profile.account_id,
                        profile.model,
                        spec.task_type,
                        spec.thinking_level,
                        estimate.input_tokens,
                        estimate.cached_input_tokens,
                        estimate.output_tokens_p50,
                        estimate.output_tokens_p90,
                        estimate.thinking_tokens_p90,
                        estimate.estimated_cost_usd,
                        usage.input_tokens,
                        usage.cached_input_tokens,
                        usage.output_tokens,
                        usage.thinking_tokens,
                        usage.cost_usd,
                        usage.latency_ms,
                        ts_epoch,
                        profile.quota_group_id,
                    ),
                )
                self._update_calibration_locked(
                    provider=profile.provider,
                    model=profile.model,
                    task_type=spec.task_type,
                    thinking_level=spec.thinking_level,
                    est_total_input=estimate.raw_total_input_tokens,
                    actual_total_input=usage.input_tokens + usage.cached_input_tokens,
                    updated_epoch=ts_epoch,
                )
                if rate_limits is not None and self.header_mode != "ignore":
                    self._upsert_headers_locked(profile.profile_id, rate_limits, ts_epoch)
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def _update_calibration_locked(
        self,
        *,
        provider: str,
        model: str,
        task_type: str,
        thinking_level: ThinkingLevel,
        est_total_input: int,
        actual_total_input: int,
        updated_epoch: float,
    ) -> None:
        rows = self._conn.execute(
            """
            SELECT actual_output_tokens, actual_thinking_tokens
            FROM call_events
            WHERE provider = ? AND model = ? AND task_type = ? AND thinking_level = ?
            ORDER BY id DESC
            LIMIT ?;
            """,
            (provider, model, task_type, thinking_level, self.calibration_window),
        ).fetchall()

        outputs = [int(r["actual_output_tokens"]) for r in rows]
        thinkings = [int(r["actual_thinking_tokens"]) for r in rows]
        out_p50 = _percentile(outputs, 0.50)
        out_p90 = _percentile(outputs, 0.90)
        think_p50 = _percentile(thinkings, 0.50)
        think_p90 = _percentile(thinkings, 0.90)

        prev = self._conn.execute(
            """
            SELECT sample_count, input_ratio_ewma
            FROM calibration_stats
            WHERE provider = ? AND model = ? AND task_type = ? AND thinking_level = ?;
            """,
            (provider, model, task_type, thinking_level),
        ).fetchone()

        sample_count = (int(prev["sample_count"]) + 1) if prev is not None else 1
        prev_ewma = float(prev["input_ratio_ewma"]) if prev is not None else 1.0

        if est_total_input > 0 and actual_total_input > 0:
            obs_ratio = actual_total_input / float(est_total_input)
            if prev is None:
                new_ewma = obs_ratio
            else:
                new_ewma = (1.0 - self.ewma_alpha) * prev_ewma + self.ewma_alpha * obs_ratio
        else:
            new_ewma = prev_ewma

        self._conn.execute(
            """
            INSERT INTO calibration_stats (
                provider, model, task_type, thinking_level, sample_count,
                input_ratio_ewma, output_tokens_p50, output_tokens_p90,
                thinking_tokens_p50, thinking_tokens_p90, updated_epoch
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider, model, task_type, thinking_level) DO UPDATE SET
                sample_count = excluded.sample_count,
                input_ratio_ewma = excluded.input_ratio_ewma,
                output_tokens_p50 = excluded.output_tokens_p50,
                output_tokens_p90 = excluded.output_tokens_p90,
                thinking_tokens_p50 = excluded.thinking_tokens_p50,
                thinking_tokens_p90 = excluded.thinking_tokens_p90,
                updated_epoch = excluded.updated_epoch;
            """,
            (
                provider,
                model,
                task_type,
                thinking_level,
                sample_count,
                new_ewma,
                out_p50,
                out_p90,
                think_p50,
                think_p90,
                updated_epoch,
            ),
        )

    def get_calibration(
        self,
        provider: str,
        model: str,
        task_type: str,
        thinking_level: ThinkingLevel,
    ) -> CalibrationStats | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT provider, model, task_type, thinking_level, sample_count,
                       input_ratio_ewma, output_tokens_p50, output_tokens_p90,
                       thinking_tokens_p50, thinking_tokens_p90
                FROM calibration_stats
                WHERE provider = ? AND model = ? AND task_type = ? AND thinking_level = ?;
                """,
                (provider, model, task_type, thinking_level),
            ).fetchone()
        if row is None:
            return None
        return CalibrationStats(
            provider=str(row["provider"]),
            model=str(row["model"]),
            task_type=str(row["task_type"]),
            thinking_level=row["thinking_level"],
            sample_count=int(row["sample_count"]),
            input_ratio_ewma=float(row["input_ratio_ewma"]),
            output_tokens_p50=int(row["output_tokens_p50"]),
            output_tokens_p90=int(row["output_tokens_p90"]),
            thinking_tokens_p50=int(row["thinking_tokens_p50"]),
            thinking_tokens_p90=int(row["thinking_tokens_p90"]),
        )

    def _upsert_headers_locked(
        self,
        profile_id: str,
        rate_limits: RateLimitSnapshot,
        observed_epoch: float,
    ) -> None:
        if (
            rate_limits.remaining_requests_minute is None
            and rate_limits.remaining_tokens_minute is None
            and rate_limits.remaining_requests_day is None
            and rate_limits.remaining_tokens_day is None
            and rate_limits.reset_at_utc is None
        ):
            return
        reset_epoch = (
            self._to_epoch(rate_limits.reset_at_utc)
            if rate_limits.reset_at_utc is not None
            else (
                observed_epoch + rate_limits.retry_after_sec
                if rate_limits.retry_after_sec is not None
                else None
            )
        )
        self._conn.execute(
            """
            INSERT INTO header_snapshots (
                profile_id, remaining_rpm, remaining_tpm, remaining_rpd,
                remaining_tpd, reset_at_epoch, observed_epoch
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(profile_id) DO UPDATE SET
                remaining_rpm = excluded.remaining_rpm,
                remaining_tpm = excluded.remaining_tpm,
                remaining_rpd = excluded.remaining_rpd,
                remaining_tpd = excluded.remaining_tpd,
                reset_at_epoch = excluded.reset_at_epoch,
                observed_epoch = excluded.observed_epoch;
            """,
            (
                profile_id,
                rate_limits.remaining_requests_minute,
                rate_limits.remaining_tokens_minute,
                rate_limits.remaining_requests_day,
                rate_limits.remaining_tokens_day,
                reset_epoch,
                observed_epoch,
            ),
        )

    def reconcile_headers(
        self,
        profile: AccountProfile,
        rate_limits: RateLimitSnapshot,
        *,
        now_utc: datetime | None = None,
    ) -> None:
        if self.header_mode == "ignore":
            return
        now_epoch = self._to_epoch(now_utc)
        with self._lock:
            self._begin_immediate()
            try:
                self._upsert_headers_locked(profile.profile_id, rate_limits, now_epoch)
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def get_breaker(self, profile_id: str) -> BreakerStatus | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT profile_id, state, failure_count, last_error_kind,
                       opened_until_epoch, reason
                FROM circuit_breakers
                WHERE profile_id = ?;
                """,
                (profile_id,),
            ).fetchone()
        if row is None:
            return None
        opened_until = (
            datetime.fromtimestamp(float(row["opened_until_epoch"]), tz=UTC)
            if row["opened_until_epoch"] is not None
            else None
        )
        last_kind = ErrorKind(row["last_error_kind"]) if row["last_error_kind"] else None
        return BreakerStatus(
            profile_id=str(row["profile_id"]),
            state=CircuitState(row["state"]),
            failure_count=int(row["failure_count"]),
            last_error_kind=last_kind,
            opened_until_utc=opened_until,
            reason=str(row["reason"]),
        )

    def save_breaker(self, status: BreakerStatus) -> None:
        opened_epoch = (
            self._to_epoch(status.opened_until_utc)
            if status.opened_until_utc is not None
            else None
        )
        with self._lock:
            self._begin_immediate()
            try:
                self._conn.execute(
                    """
                    INSERT INTO circuit_breakers (
                        profile_id, state, failure_count, last_error_kind,
                        opened_until_epoch, reason
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(profile_id) DO UPDATE SET
                        state = excluded.state,
                        failure_count = excluded.failure_count,
                        last_error_kind = excluded.last_error_kind,
                        opened_until_epoch = excluded.opened_until_epoch,
                        reason = excluded.reason;
                    """,
                    (
                        status.profile_id,
                        status.state.value,
                        status.failure_count,
                        status.last_error_kind.value if status.last_error_kind else None,
                        opened_epoch,
                        status.reason,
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
                    "DELETE FROM call_events WHERE ts_epoch < ?;",
                    (cutoff,),
                )
                self._cleanup_expired_reservations(now_epoch)
                self._conn.execute(
                    """
                    DELETE FROM header_snapshots
                    WHERE (reset_at_epoch IS NOT NULL AND reset_at_epoch <= ?)
                       OR (reset_at_epoch IS NULL AND observed_epoch < ?);
                    """,
                    (now_epoch, now_epoch - self.header_ttl_sec),
                )
                self._conn.execute("COMMIT;")
                return cur.rowcount
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise
