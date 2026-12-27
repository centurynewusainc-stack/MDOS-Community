from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import and_, cast, or_
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql.elements import ColumnElement

from app.models.decision import Decision
from app.services.document_access import can_bypass_document_acl


def decision_is_accessible(decision: Any, user_id: UUID, role: Any) -> bool:
    if can_bypass_document_acl(role):
        return True
    allowed_user_ids = {
        str(value) for value in (getattr(decision, "allowed_user_ids", None) or [])
    }
    return (
        getattr(decision, "visibility", None) == "organization"
        or str(getattr(decision, "created_by", "")) == str(user_id)
        or str(user_id) in allowed_user_ids
    )


def can_manage_decision(decision: Any, user_id: UUID, role: Any) -> bool:
    return can_bypass_document_acl(role) or str(
        getattr(decision, "created_by", "")
    ) == str(user_id)


def decision_access_condition(
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    *,
    decision_id: UUID | None = None,
) -> ColumnElement[bool]:
    restrictions: list[ColumnElement[bool]] = [
        Decision.organization_id == organization_id,
    ]
    if not can_bypass_document_acl(role):
        restrictions.append(
            or_(
                Decision.visibility == "organization",
                Decision.created_by == user_id,
                cast(Decision.allowed_user_ids, JSONB).contains([str(user_id)]),
            )
        )
    if decision_id is not None:
        restrictions.append(Decision.id == decision_id)
    return and_(*restrictions)
