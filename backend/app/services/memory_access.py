"""Canonical access control for document-backed continuous memories."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import and_, exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models.document import Document
from app.models.memory import Memory, MemoryEvidence
from app.services.document_access import document_access_condition


class MemoryAccessDenied(LookupError):
    """The memory does not exist inside the caller's current evidence ACL."""


def memory_access_condition(
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> ColumnElement[bool]:
    """Require at least one current, accessible document evidence row."""

    accessible_evidence = exists(
        select(MemoryEvidence.id)
        .join(Document, Document.id == MemoryEvidence.document_id)
        .where(
            MemoryEvidence.memory_id == Memory.id,
            Document.deleted_at.is_(None),
            document_access_condition(organization_id, user_id, role),
        )
    )
    return and_(
        Memory.organization_id == organization_id,
        accessible_evidence,
    )


async def load_accessible_memory(
    db: AsyncSession,
    *,
    organization_id: UUID,
    memory_id: UUID,
    user_id: UUID,
    role: Any,
    for_update: bool = False,
) -> Memory | None:
    statement = select(Memory).where(
        Memory.id == memory_id,
        memory_access_condition(organization_id, user_id, role),
    )
    if for_update:
        statement = statement.with_for_update()
    result = await db.execute(statement)
    return result.scalar_one_or_none()
