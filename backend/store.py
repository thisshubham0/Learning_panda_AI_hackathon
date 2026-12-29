"""Store factory returning FirestoreStore on Cloud Run or SQLiteCache locally."""

from __future__ import annotations

from typing import Union

from backend.cache import SQLiteCache
from backend.config import Settings

StoreType = Union[SQLiteCache, "FirestoreStore"]  # type: ignore[name-defined]


def create_store(settings: Settings):
    """Use Firestore when FIRESTORE_DATABASE_ID is configured; otherwise SQLite."""
    if settings.firestore_database_id:
        from backend.firestore_store import FirestoreStore

        return FirestoreStore(
            project_id=settings.firestore_project_id,
            database_id=settings.firestore_database_id,
            ttl_hours=settings.cache_ttl_hours,
        )
    return SQLiteCache(settings.cache_db_path, ttl_hours=settings.cache_ttl_hours)
