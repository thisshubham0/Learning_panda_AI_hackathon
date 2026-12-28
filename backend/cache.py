"""SQLite cache for retrieval queries, citation checks, and the Human Review queue."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


def _hash_key(prefix: str, value: str) -> str:
    norm = " ".join(value.strip().lower().split())
    return hashlib.sha256(f"{prefix}:{norm}".encode("utf-8")).hexdigest()


class SQLiteCache:
    """Thread-safe SQLite store with WAL mode and TTL expiry."""

    def __init__(self, db_path: str, ttl_hours: int = 24) -> None:
        self.db_path = db_path
        self.ttl_seconds = ttl_hours * 3600
        self._lock = threading.Lock()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kv_cache (
                    cache_key TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS review_queue (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    claim_id TEXT NOT NULL,
                    claim_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    reviewer_verdict TEXT,
                    note TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )

    def get(self, namespace: str, raw_key: str) -> Any | None:
        key = _hash_key(namespace, raw_key)
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, created_at FROM kv_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            if now - row["created_at"] > self.ttl_seconds:
                conn.execute("DELETE FROM kv_cache WHERE cache_key = ?", (key,))
                return None
            return json.loads(row["payload_json"])

    def set(self, namespace: str, raw_key: str, payload: Any) -> None:
        key = _hash_key(namespace, raw_key)
        now = time.time()
        data = json.dumps(payload, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kv_cache (cache_key, namespace, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at;
                """,
                (key, namespace, data, now),
            )

    def enqueue_review(self, run_id: str, claim_id: str, claim_payload: dict[str, Any]) -> str:
        item_id = f"{run_id}:{claim_id}"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO review_queue
                    (id, run_id, claim_id, claim_json, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'pending', ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    claim_json = excluded.claim_json,
                    updated_at = excluded.updated_at;
                """,
                (item_id, run_id, claim_id, json.dumps(claim_payload, ensure_ascii=False), now, now),
            )
        return item_id

    def list_reviews(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM review_queue WHERE status = ? ORDER BY created_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM review_queue ORDER BY created_at DESC"
                ).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            results.append(
                {
                    "id": r["id"],
                    "run_id": r["run_id"],
                    "claim_id": r["claim_id"],
                    "claim": json.loads(r["claim_json"]),
                    "status": r["status"],
                    "reviewer_verdict": r["reviewer_verdict"],
                    "note": r["note"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
            )
        return results

    def update_review(
        self,
        item_id: str,
        action: str,
        reviewer_verdict: str | None = None,
        note: str = "",
    ) -> dict[str, Any] | None:
        now = time.time()
        status = "accepted" if action == "accept" else "overridden"
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE review_queue
                SET status = ?, reviewer_verdict = ?, note = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, reviewer_verdict, note, now, item_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM review_queue WHERE id = ?", (item_id,)).fetchone()
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "claim_id": row["claim_id"],
            "claim": json.loads(row["claim_json"]),
            "status": row["status"],
            "reviewer_verdict": row["reviewer_verdict"],
            "note": row["note"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
