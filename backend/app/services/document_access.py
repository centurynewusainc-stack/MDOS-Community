from __future__ import annotations

from typing import Any
from uuid import UUID

from qdrant_client.models import FieldCondition, Filter, MatchValue
from sqlalchemy import and_, cast, or_
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql.elements import ColumnElement

from app.models.document import Document


def _role_value(role: Any) -> str:
    value = getattr(role, "value", role)
    return str(value or "").lower()


def can_bypass_document_acl(role: Any) -> bool:
    """Only organization owners and admins bypass per-document visibility."""

    return _role_value(role) in {"owner", "admin"}


def document_is_accessible(document: Any, user_id: UUID, role: Any) -> bool:
    """Mirror the SQL/Qdrant rule for defense-in-depth result validation."""

    if can_bypass_document_acl(role):
        return True
    allowed_user_ids = {
        str(value) for value in (getattr(document, "allowed_user_ids", None) or [])
    }
    return (
        getattr(document, "visibility", None) == "organization"
        or str(getattr(document, "uploaded_by", "")) == str(user_id)
        or str(user_id) in allowed_user_ids
    )


def document_access_condition(
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    *,
    document_id: UUID | None = None,
    folder_id: UUID | None = None,
    project_id: UUID | None = None,
    department: str | None = None,
) -> ColumnElement[bool]:
    """Build the canonical SQL document-access predicate.

    The organization predicate is unconditional. Optional scopes are joined
    with ``AND`` so a caller can narrow access but cannot widen it.
    """

    restrictions: list[ColumnElement[bool]] = [
        Document.organization_id == organization_id,
    ]
    if not can_bypass_document_acl(role):
        restrictions.append(or_(
            Document.visibility == "organization",
            Document.uploaded_by == user_id,
            cast(Document.allowed_user_ids, JSONB).contains([str(user_id)]),
        ))
    if document_id is not None:
        restrictions.append(Document.id == document_id)
    if folder_id is not None:
        restrictions.append(Document.folder_id == folder_id)
    if project_id is not None:
        restrictions.append(Document.project_id == project_id)
    if department is not None:
        restrictions.append(Document.department == department)
    return and_(*restrictions)


def vector_access_filter(
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    *,
    document_id: UUID | None = None,
    folder_id: UUID | None = None,
    project_id: UUID | None = None,
    department: str | None = None,
) -> Filter:
    """Build the Qdrant equivalent of :func:`document_access_condition`."""

    must: list[FieldCondition | Filter] = [
        FieldCondition(
            key="org_id",
            match=MatchValue(value=str(organization_id)),
        )
    ]
    for key, value in (
        ("doc_id", document_id),
        ("folder_id", folder_id),
        ("project_id", project_id),
        ("department", department),
    ):
        if value is not None:
            must.append(FieldCondition(
                key=key,
                match=MatchValue(value=str(value)),
            ))

    should = None
    if not can_bypass_document_acl(role):
        should = [
            FieldCondition(
                key="visibility",
                match=MatchValue(value="organization"),
            ),
            FieldCondition(
                key="uploaded_by",
                match=MatchValue(value=str(user_id)),
            ),
            FieldCondition(
                key="allowed_user_ids",
                match=MatchValue(value=str(user_id)),
            ),
        ]
    return Filter(must=must, should=should)
