"""Server-owned snapshot identities shared by generation and its consumers."""
from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import aliased

from app.models.daily_action import DailyAction


def action_family_key(action) -> str | None:
    metadata = getattr(action, "score_explanation", None) or {}
    return metadata.get("family_source_key") or getattr(action, "source_key", None)


def action_family_expression(entity=DailyAction):
    return func.coalesce(entity.score_explanation["family_source_key"].as_string(), entity.source_key)


def normalized_snapshot_value(value):
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
    if isinstance(value, (UUID, date)):
        return str(value)
    raise TypeError(f"Unsupported snapshot value: {type(value).__name__}")


def candidate_snapshot_fingerprint(candidate) -> str:
    values = asdict(candidate)
    values["memory_ids"] = sorted(str(value) for value in candidate.memory_ids)
    values["evidence"] = sorted(values["evidence"], key=lambda value: str(value["evidence_id"]))
    payload = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=normalized_snapshot_value)
    return sha256(payload.encode()).hexdigest()


def candidate_revision_key(candidate, predecessor_id) -> str:
    return sha256(f"daily-action-revision:{candidate.source_key}:{predecessor_id}:{candidate_snapshot_fingerprint(candidate)}".encode()).hexdigest()


def action_order_key(action):
    created = getattr(action, "created_at", None) or datetime.min.replace(tzinfo=timezone.utc)
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (getattr(action, "action_date", None) or date.min, created, str(action.id))


def latest_action_condition(entity=DailyAction):
    newer = aliased(DailyAction)
    created = func.coalesce(entity.created_at, datetime.min)
    newer_created = func.coalesce(newer.created_at, datetime.min)
    return or_(action_family_expression(entity).is_(None), ~exists(select(newer.id).where(
        newer.organization_id == entity.organization_id,
        newer.user_id == entity.user_id,
        action_family_expression(newer) == action_family_expression(entity),
        or_(newer.action_date > entity.action_date,
            and_(newer.action_date == entity.action_date, newer_created > created),
            and_(newer.action_date == entity.action_date, newer_created == created, newer.id > entity.id)),
    )))


async def lock_action_generation(db, organization_id, user_id):
    """Serialize a user's generation and commands, including the first snapshot.

    PostgreSQL transaction locks span processes. SQLite fixtures use their own
    write serialization; this branch does not claim equivalent concurrency.
    """
    get_bind = getattr(db, "get_bind", None)
    if get_bind is None or get_bind().dialect.name != "postgresql":
        return
    key = int.from_bytes(sha256(f"daily-actions:{organization_id}:{user_id}".encode()).digest()[:8], "big", signed=True)
    await db.execute(select(func.pg_advisory_xact_lock(key)))
