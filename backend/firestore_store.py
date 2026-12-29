"""Server-side Firestore store matching the SQLiteCache interface for Cloud Run."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from google.cloud import firestore


def _hash_key(prefix: str, value: str) -> str:
    norm = " ".join(value.strip().lower().split())
    return hashlib.sha256(f"{prefix}:{norm}".encode("utf-8")).hexdigest()


class FirestoreStore:
    """Persistent cache and Human Review queue backed by named Firestore Enterprise DB."""

    def __init__(self, project_id: str, database_id: str, ttl_hours: int = 24) -> None:
        self.project_id = project_id
        self.database_id = database_id
        self.ttl_seconds = ttl_hours * 3600
        self._client = firestore.Client(project=project_id, database=database_id)
        self._cache_col = self._client.collection("kv_cache")
        self._review_col = self._client.collection("review_queue")

    def get(self, namespace: str, raw_key: str) -> Any | None:
        key = _hash_key(namespace, raw_key)
        doc = self._cache_col.document(key).get()
        if not doc.exists:
            return None
        row = doc.to_dict() or {}
        if time.time() - float(row.get("created_at", 0)) > self.ttl_seconds:
            self._cache_col.document(key).delete()
            return None
        return json.loads(row.get("payload_json", "null"))

    def set(self, namespace: str, raw_key: str, payload: Any) -> None:
        if len(namespace) > 64:
            raise ValueError("Cache namespace exceeds 64 characters.")
        encoded = json.dumps(payload, ensure_ascii=False)
        if len(encoded) > 500_000:
            raise ValueError("Cached payload exceeds 500,000 characters.")
        key = _hash_key(namespace, raw_key)
        self._cache_col.document(key).set(
            {
                "namespace": namespace,
                "payload_json": encoded,
                "created_at": time.time(),
            }
        )

    def enqueue_review(self, run_id: str, claim_id: str, claim_payload: dict[str, Any]) -> str:
        item_id = f"{run_id}:{claim_id}"
        if len(run_id) > 64 or len(claim_id) > 64 or len(item_id) > 128:
            raise ValueError("Review identifier exceeds length bounds.")
        encoded = json.dumps(claim_payload, ensure_ascii=False)
        if len(encoded) > 500_000:
            raise ValueError("Review payload exceeds 500,000 characters.")
        now = time.time()
        ref = self._review_col.document(item_id)
        existing = ref.get()
        if existing.exists:
            ref.update(
                {
                    "claim_json": encoded,
                    "updated_at": now,
                }
            )
        else:
            ref.set(
                {
                    "id": item_id,
                    "run_id": run_id,
                    "claim_id": claim_id,
                    "claim_json": encoded,
                    "status": "pending",
                    "reviewer_verdict": None,
                    "note": "",
                    "created_at": now,
                    "updated_at": now,
                }
            )
        return item_id

    def list_reviews(self, status: str | None = None) -> list[dict[str, Any]]:
        query = self._review_col
        if status:
            query = query.where("status", "==", status)
        docs = list(query.stream())
        items: list[dict[str, Any]] = []
        for doc in docs:
            r = doc.to_dict() or {}
            items.append(
                {
                    "id": r["id"],
                    "run_id": r["run_id"],
                    "claim_id": r["claim_id"],
                    "claim": json.loads(r.get("claim_json", "{}")),
                    "status": r.get("status", "pending"),
                    "reviewer_verdict": r.get("reviewer_verdict"),
                    "note": r.get("note", ""),
                    "created_at": r.get("created_at", 0.0),
                    "updated_at": r.get("updated_at", 0.0),
                }
            )
        items.sort(key=lambda x: x["created_at"], reverse=True)
        return items

    def update_review(
        self,
        item_id: str,
        action: str,
        reviewer_verdict: str | None = None,
        note: str = "",
    ) -> dict[str, Any] | None:
        if action not in ("accept", "override"):
            raise ValueError(f"Unsupported review action: {action!r}")
        if reviewer_verdict is not None and len(reviewer_verdict) > 64:
            raise ValueError("reviewer_verdict exceeds 64 characters.")
        if len(note) > 500:
            raise ValueError("note exceeds 500 characters.")
        ref = self._review_col.document(item_id)
        doc = ref.get()
        if not doc.exists:
            return None
        status = "accepted" if action == "accept" else "overridden"
        now = time.time()
        ref.update(
            {
                "status": status,
                "reviewer_verdict": reviewer_verdict,
                "note": note,
                "updated_at": now,
            }
        )
        r = ref.get().to_dict() or {}
        return {
            "id": r["id"],
            "run_id": r["run_id"],
            "claim_id": r["claim_id"],
            "claim": json.loads(r.get("claim_json", "{}")),
            "status": r.get("status", status),
            "reviewer_verdict": r.get("reviewer_verdict"),
            "note": r.get("note", ""),
            "created_at": r.get("created_at", 0.0),
            "updated_at": r.get("updated_at", now),
        }
