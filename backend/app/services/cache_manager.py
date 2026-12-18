from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any
import boto3
from pydantic import BaseModel

from app.config.settings import Settings

CACHE_TTL_SECONDS: dict[str, int] = {
    "domain_intel": 24 * 3600,
    "registry_darpan": 24 * 3600,
    "web_crosslink": 3600,
    "tavily_discovery": 3600,
}


class CacheEntry(BaseModel):
    cache_key: str
    evidence_type: str
    source: str
    original_retrieved_at: datetime
    created_at: datetime
    expires_at: datetime
    status: str
    cached: bool = True
    evidence_id: str
    payload: dict[str, Any]


class CacheManager:
    """SQLite (local) / DynamoDB (AWS) TTL evidence cache. Never introduces Redis."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.use_dynamo = settings.storage_backend.lower() == "dynamodb"
        if self.use_dynamo:
            self._table = boto3.resource("dynamodb", region_name=settings.aws_region).Table(
                settings.dynamodb_table_name
            )
        else:
            Path(settings.sqlite_db_path).parent.mkdir(parents=True, exist_ok=True)
            self._init_sqlite()

    def _init_sqlite(self) -> None:
        with sqlite3.connect(self.settings.sqlite_db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS evidence_cache (
                    cache_key TEXT PRIMARY KEY,
                    expires_at TEXT NOT NULL,
                    entry_json TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def get(self, cache_key: str) -> tuple[CacheEntry | None, bool]:
        """Return (entry, is_expired). Never hides expiration or treats stale cache as live."""
        raw_json: str | None = None
        try:
            if self.use_dynamo:
                resp = self._table.get_item(Key={"investigation_id": f"cache:{cache_key}"})
                item = resp.get("Item")
                if item:
                    raw_json = item.get("payload_json")
            else:
                with sqlite3.connect(self.settings.sqlite_db_path) as conn:
                    row = conn.execute(
                        "SELECT entry_json FROM evidence_cache WHERE cache_key = ?",
                        (cache_key,),
                    ).fetchone()
                    if row:
                        raw_json = row[0]
        except Exception:
            return None, False

        if not raw_json:
            return None, False

        try:
            entry = CacheEntry.model_validate_json(raw_json)
        except Exception:
            return None, False

        now = datetime.now(timezone.utc)
        expires = entry.expires_at if entry.expires_at.tzinfo else entry.expires_at.replace(tzinfo=timezone.utc)
        return entry, now >= expires

    def set(
        self,
        *,
        cache_key: str,
        evidence_type: str,
        source: str,
        original_retrieved_at: datetime,
        status: str,
        evidence_id: str,
        payload: dict[str, Any],
    ) -> CacheEntry:
        now = datetime.now(timezone.utc)
        ttl = CACHE_TTL_SECONDS.get(evidence_type, 3600)
        entry = CacheEntry(
            cache_key=cache_key,
            evidence_type=evidence_type,
            source=source,
            original_retrieved_at=original_retrieved_at,
            created_at=now,
            expires_at=now + timedelta(seconds=ttl),
            status=status,
            cached=True,
            evidence_id=evidence_id,
            payload=payload,
        )
        raw_json = entry.model_dump_json()
        try:
            if self.use_dynamo:
                self._table.put_item(
                    Item={
                        "investigation_id": f"cache:{cache_key}",
                        "created_at": now.isoformat(),
                        "expires_at": entry.expires_at.isoformat(),
                        "payload_json": raw_json,
                    }
                )
            else:
                with sqlite3.connect(self.settings.sqlite_db_path) as conn:
                    conn.execute(
                        """
                        INSERT INTO evidence_cache (cache_key, expires_at, entry_json)
                        VALUES (?, ?, ?)
                        ON CONFLICT(cache_key) DO UPDATE SET
                            expires_at = excluded.expires_at,
                            entry_json = excluded.entry_json
                        """,
                        (cache_key, entry.expires_at.isoformat(), raw_json),
                    )
                    conn.commit()
        except Exception:
            pass
        return entry
