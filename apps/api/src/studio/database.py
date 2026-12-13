"""Shared database and Redis clients plus transaction-safe audit writes."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine

from studio.settings import DATABASE_URL, REDIS_URL

engine: Engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
)
redis_client: Redis[str] = Redis.from_url(
    REDIS_URL,
    decode_responses=True,
    socket_connect_timeout=2,
    socket_timeout=2,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def write_audit_event(
    connection: Connection,
    *,
    event_type: str,
    entity_type: str,
    entity_id: UUID | None,
    actor_id: UUID | None,
    workspace_id: UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    connection.execute(
        text(
            """INSERT INTO audit_events
               (id, workspace_id, actor_id, event_type, entity_type, entity_id, details, created_at)
               VALUES (:id, :workspace_id, :actor_id, :event_type, :entity_type, :entity_id,
                       CAST(:details AS JSONB), :created_at)"""
        ),
        {
            "id": uuid4(),
            "workspace_id": workspace_id,
            "actor_id": actor_id,
            "event_type": event_type,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "details": json.dumps(details or {}, separators=(",", ":")),
            "created_at": utc_now(),
        },
    )

