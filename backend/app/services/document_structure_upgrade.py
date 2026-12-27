from collections import defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentChunk
from app.models.ingestion import ParseArtifact


def structure_status(chunks: list[DocumentChunk]) -> str:
    if not chunks:
        return "empty"
    if all((chunk.metadata_ or {}).get("chunk_schema_version") == "2" for chunk in chunks):
        return "ready"
    return "legacy"


def upgrade_item(
    document: Document,
    chunks: list[DocumentChunk],
    has_matching_artifact: bool,
) -> dict:
    status = structure_status(chunks)
    return {
        "document_id": document.id,
        "title": document.title,
        "file_type": document.file_type,
        "version": document.version,
        "status": status,
        "current_chunk_count": len(chunks),
        "has_parse_artifact": has_matching_artifact,
        "provenance_after_upgrade": "parse_artifact" if has_matching_artifact else "legacy_content",
        "locked": bool((document.tags or {}).get("locked")),
        "source_read_only": bool((document.tags or {}).get("source_read_only")),
    }


async def build_structure_upgrade_plan(
    db: AsyncSession,
    org_id: UUID,
    *,
    access_condition=None,
) -> dict:
    document_scope = (
        access_condition
        if access_condition is not None
        else Document.organization_id == org_id
    )
    documents = list((await db.scalars(
        select(Document)
        .where(document_scope, Document.deleted_at.is_(None))
        .order_by(Document.updated_at.desc())
    )).all())
    if not documents:
        return {
            "total_documents": 0,
            "ready_count": 0,
            "legacy_count": 0,
            "empty_count": 0,
            "upgradeable_count": 0,
            "items": [],
        }

    document_ids = [document.id for document in documents]
    chunks_by_document: dict[UUID, list[DocumentChunk]] = defaultdict(list)
    for chunk in (await db.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.document_id.in_(document_ids))
        .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
    )).all():
        chunks_by_document[chunk.document_id].append(chunk)

    matching_artifacts: set[UUID] = set()
    artifacts = list((await db.scalars(
        select(ParseArtifact)
        .where(ParseArtifact.organization_id == org_id, ParseArtifact.document_id.in_(document_ids))
        .order_by(ParseArtifact.document_id, ParseArtifact.created_at.desc())
    )).all())
    documents_by_id = {document.id: document for document in documents}
    for artifact in artifacts:
        document = documents_by_id.get(artifact.document_id)
        if document and artifact.content == (document.content or ""):
            matching_artifacts.add(document.id)

    items = [
        upgrade_item(
            document,
            chunks_by_document.get(document.id, []),
            document.id in matching_artifacts,
        )
        for document in documents
    ]
    return {
        "total_documents": len(items),
        "ready_count": sum(1 for item in items if item["status"] == "ready"),
        "legacy_count": sum(1 for item in items if item["status"] == "legacy"),
        "empty_count": sum(1 for item in items if item["status"] == "empty"),
        "upgradeable_count": sum(1 for item in items if item["status"] != "ready"),
        "items": items,
    }
