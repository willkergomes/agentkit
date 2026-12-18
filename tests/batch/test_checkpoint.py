"""Offline unit tests for SQLiteCheckpointStore and RunFingerprint."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agentkit.batch import (
    CheckpointStore,
    RunFingerprint,
    SQLiteCheckpointStore,
    hash_text,
)


def test_run_fingerprint_digest_is_canonical_and_sensitive() -> None:
    fp1 = RunFingerprint(
        mode="live",
        model="gemini-fast",
        prompt_hash=hash_text("prompt-v1"),
        schema_version="1.0",
        extra={"b": "2", "a": "1"},
    )
    fp2 = RunFingerprint(
        mode="live",
        model="gemini-fast",
        prompt_hash=hash_text("prompt-v1"),
        schema_version="1.0",
        extra={"a": "1", "b": "2"},
    )
    fp_other = RunFingerprint(
        mode="deterministic",
        model="gemini-fast",
        prompt_hash=hash_text("prompt-v1"),
        schema_version="1.0",
    )
    assert fp1.digest == fp2.digest
    assert fp1.digest != fp_other.digest


def test_checkpoint_wal_persistence_scoping_and_clear(tmp_path: Path) -> None:
    db_file = tmp_path / "ckpt.sqlite"
    with SQLiteCheckpointStore(db_file) as store:
        assert isinstance(store, CheckpointStore)
        mode = store._conn.execute("PRAGMA journal_mode;").fetchone()[0]
        assert str(mode).lower() == "wal"

        store.save_item("fp-1", "item-a", {"score": 10})
        store.save_item("fp-1", "item-b", {"score": 20})
        store.save_item("fp-2", "item-a", {"score": 99})
        # Upsert existing item
        store.save_item("fp-1", "item-a", {"score": 11})

    with SQLiteCheckpointStore(db_file) as reopened:
        assert reopened.get_stored_fingerprints() == frozenset({"fp-1", "fp-2"})
        assert reopened.load_completed("fp-1") == {
            "item-a": {"score": 11},
            "item-b": {"score": 20},
        }
        assert reopened.load_completed("fp-2") == {"item-a": {"score": 99}}
        assert reopened.load_completed("fp-missing") == {}

        deleted_fp1 = reopened.clear("fp-1")
        assert deleted_fp1 == 2
        assert reopened.get_stored_fingerprints() == frozenset({"fp-2"})

        deleted_all = reopened.clear()
        assert deleted_all == 1
        assert reopened.get_stored_fingerprints() == frozenset()


def test_checkpoint_concurrent_writes(tmp_path: Path) -> None:
    db_file = tmp_path / "concurrent.sqlite"
    with SQLiteCheckpointStore(db_file) as store:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(
                pool.map(
                    lambda i: store.save_item("fp-c", f"item-{i}", {"idx": i}),
                    range(40),
                )
            )
        completed = store.load_completed("fp-c")
        assert len(completed) == 40
        assert completed["item-39"] == {"idx": 39}
