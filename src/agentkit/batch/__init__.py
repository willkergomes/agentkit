"""agentkit.batch: BatchRunner, fingerprint checkpointing (SQLite WAL), and FlightRecorder."""

from .checkpoint import FingerprintMismatchError, SQLiteCheckpointStore
from .models import (
    BatchConfig,
    BatchItem,
    BatchResult,
    FingerprintMismatchPolicy,
    ItemOutcome,
    ItemStatus,
    ItemTrace,
    RunFingerprint,
    TraceEvent,
    TraceEventKind,
    TraceStatus,
    hash_text,
)
from .protocols import CheckpointStore, ItemProcessor, TraceRecorder, TraceStore
from .recorder import FileTraceStore, FlightRecorder
from .runner import BatchRunner

__all__ = [
    "BatchConfig",
    "BatchItem",
    "BatchResult",
    "BatchRunner",
    "CheckpointStore",
    "FileTraceStore",
    "FingerprintMismatchError",
    "FingerprintMismatchPolicy",
    "FlightRecorder",
    "ItemOutcome",
    "ItemProcessor",
    "ItemStatus",
    "ItemTrace",
    "RunFingerprint",
    "SQLiteCheckpointStore",
    "TraceEvent",
    "TraceEventKind",
    "TraceRecorder",
    "TraceStatus",
    "TraceStore",
    "hash_text",
]
