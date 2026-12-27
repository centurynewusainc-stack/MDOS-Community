from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.models.document import Document, DocumentChunk
from app.services.ai_policy import effective_document_content_policy
from app.services.document_access import document_access_condition, document_is_accessible


def message_context_provenance(message: Any) -> list[dict] | None:
    metadata = getattr(message, "metadata_", None)
    if not isinstance(metadata, dict) or "context_provenance" not in metadata:
        return None
    provenance = metadata["context_provenance"]
    return provenance if isinstance(provenance, list) else None


async def revalidate_context_provenance(
    db: Any,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    provenance: Any,
) -> list[dict]:
    validated: list[dict] = []
    if not isinstance(provenance, list):
        return validated
    for source in provenance:
        if not isinstance(source, dict):
            continue
        try:
            document_id = UUID(str(source.get("document_id")))
            chunk_id = UUID(str(source.get("chunk_id")))
        except (TypeError, ValueError):
            continue
        result = await db.execute(
            select(Document, DocumentChunk)
            .join(DocumentChunk, DocumentChunk.document_id == Document.id)
            .where(
                document_access_condition(
                    organization_id,
                    user_id,
                    role,
                    document_id=document_id,
                ),
                Document.deleted_at.is_(None),
                DocumentChunk.id == chunk_id,
            )
        )
        pair = result.one_or_none()
        if pair is None:
            continue
        document, chunk = pair
        if not document_is_accessible(document, user_id, role):
            continue
        if document.active_index_generation != chunk.index_generation:
            continue
        validated.append({
            **source,
            "document_title": document.title,
            "chunk_index": chunk.chunk_index,
            "chunk_content": chunk.content[:500],
            "ai_content_policy": await effective_document_content_policy(
                db,
                document,
            ),
        })
    return validated
