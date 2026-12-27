import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentChunk
from app.models.ingestion import ParseArtifact
from app.services.document_structure import chunk_document
from app.services.ai_policy import (
    AIExecutionPolicy,
    effective_document_content_policy,
    load_ai_execution_policy,
    resolve_embedding_identity,
)


logger = logging.getLogger(__name__)


class DocumentIndexPromotionConflict(RuntimeError):
    """The document changed after this index generation was staged."""


@dataclass(frozen=True)
class DocumentIndexExpectation:
    document_id: uuid.UUID
    active_generation: uuid.UUID | None
    content_hash: str | None
    version: int


@dataclass(frozen=True)
class StagedDocumentChunk:
    id: uuid.UUID
    chunk_index: int
    content: str
    token_count: int
    metadata: dict


@dataclass(frozen=True)
class DocumentIndexRefresh:
    document_id: uuid.UUID
    generation: uuid.UUID
    prior_generation: uuid.UUID | None
    expected: DocumentIndexExpectation
    chunks: tuple[StagedDocumentChunk, ...]

    @property
    def chunk_count(self) -> int:
        return len(self.chunks)


def capture_document_index_expectation(document: Document) -> DocumentIndexExpectation:
    """Capture the SQL values a later promotion must still observe."""

    return DocumentIndexExpectation(
        document_id=document.id,
        active_generation=document.active_index_generation,
        content_hash=document.content_hash,
        version=document.version,
    )


def invalidate_document_index(document: Document) -> uuid.UUID | None:
    """Fence a soft-deleted document out of retrieval without remote I/O.

    The caller retains the returned generation for optional, asynchronous
    artifact cleanup.  Clearing the SQL-active generation is sufficient to
    make every existing chunk fail the canonical generation fence.
    """

    prior_generation = document.active_index_generation
    document.active_index_generation = None
    document.chunk_count = 0
    document.is_processed = False
    return prior_generation


async def refresh_document_index(
    db: AsyncSession,
    document: Document,
    *,
    expected: DocumentIndexExpectation,
    api_key: str | None = None,
    execution_policy: AIExecutionPolicy | None = None,
) -> DocumentIndexRefresh:
    """Stage one invisible Qdrant generation without mutating SQL index state."""

    if expected.document_id != document.id:
        raise ValueError("index expectation belongs to a different document")

    chunks = chunk_document(document.content or "", file_type=document.file_type)
    # A caller may have pending edits whose old SQL values are the CAS fence.
    # Reading provenance must never autoflush those edits ahead of promotion.
    with db.no_autoflush:
        artifact_result = await db.execute(
            select(ParseArtifact)
            .where(ParseArtifact.document_id == document.id)
            .order_by(ParseArtifact.created_at.desc())
            .limit(1)
        )
    artifact = artifact_result.scalar_one_or_none()
    if artifact and artifact.content != (document.content or ""):
        artifact = None
    parser_name = artifact.parser_name if artifact else (
        "native_markdown" if document.file_type.lower() in {"md", "markdown"} else "stored_text"
    )
    parser_version = artifact.parser_version if artifact else f"document-v{document.version}"
    # Policy lookups must not autoflush pending document edits ahead of the
    # generation CAS captured by ``expected``.
    with db.no_autoflush:
        if execution_policy is None:
            execution_policy = await load_ai_execution_policy(db, document.organization_id)
        content_policy = await effective_document_content_policy(db, document)
    embedding_identity = resolve_embedding_identity(execution_policy)
    embedding_provider = embedding_identity.provider
    embedding_model = embedding_identity.model
    generation = uuid.uuid4()
    provenance = {
        "chunk_schema_version": "2",
        "parse_artifact_id": str(artifact.id) if artifact else None,
        "parser_name": parser_name,
        "parser_version": parser_version,
        "parse_quality_score": artifact.quality_score if artifact else None,
        "parse_warnings": list(artifact.warnings or []) if artifact else [],
        "embedding_provider": embedding_provider,
        "embedding_model": embedding_model,
        "index_generation": str(generation),
        "visibility": document.visibility or "organization",
        "uploaded_by": str(document.uploaded_by),
        "allowed_user_ids": [str(value) for value in (document.allowed_user_ids or [])],
        "folder_id": str(document.folder_id) if document.folder_id else None,
        "project_id": str(document.project_id) if document.project_id else None,
        "department": document.department,
        "ai_content_policy": content_policy,
    }
    staged_chunks: list[StagedDocumentChunk] = []
    for chunk in chunks:
        chunk_id = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{document.id}:{generation}:{chunk['index']}",
        )
        chunk["id"] = str(chunk_id)
        staged_chunks.append(StagedDocumentChunk(
            id=chunk_id,
            chunk_index=chunk["index"],
            content=chunk["content"],
            token_count=chunk["token_count"],
            metadata={
                "heading": chunk.get("heading", ""),
                "heading_path": chunk.get("heading_path", []),
                "line_start": chunk.get("line_start"),
                "line_end": chunk.get("line_end"),
                "block_types": chunk.get("block_types", []),
                **provenance,
            },
        ))

    from app.services.rag_service import stage_document_index

    await asyncio.to_thread(
        stage_document_index,
        str(document.id),
        str(document.organization_id),
        document.title,
        document.content or "",
        generation=str(generation),
        api_key=api_key,
        file_type=document.file_type,
        chunks=chunks,
        provenance=provenance,
        execution_policy=execution_policy,
        content_policy=content_policy,
    )

    return DocumentIndexRefresh(
        document_id=document.id,
        generation=generation,
        prior_generation=expected.active_generation,
        expected=expected,
        chunks=tuple(staged_chunks),
    )


async def promote_document_index(
    db: AsyncSession,
    document: Document,
    staged: DocumentIndexRefresh,
) -> None:
    """CAS-promote staged vectors and replace SQL chunks in one transaction."""

    if staged.document_id != document.id or staged.expected.document_id != document.id:
        raise ValueError("staged index belongs to a different document")

    try:
        expectation = staged.expected
        result = await db.execute(
            update(Document)
            .where(
                Document.id == document.id,
                Document.active_index_generation.is_not_distinct_from(expectation.active_generation),
                Document.content_hash.is_not_distinct_from(expectation.content_hash),
                Document.version == expectation.version,
            )
            .values(
                active_index_generation=staged.generation,
                chunk_count=staged.chunk_count,
                is_processed=True,
            )
            .execution_options(autoflush=False, synchronize_session=False)
        )
        if result.rowcount != 1:
            await db.rollback()
            raise DocumentIndexPromotionConflict(
                f"document {document.id} changed while index generation was staged"
            )

        # The successful CAS holds the document row lock through commit. ORM edits
        # and chunk replacement can now flush without a newer writer interleaving.
        document.active_index_generation = staged.generation
        document.chunk_count = staged.chunk_count
        document.is_processed = True
        await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document.id))
        for chunk in staged.chunks:
            db.add(DocumentChunk(
                id=chunk.id,
                document_id=document.id,
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                token_count=chunk.token_count,
                embedding_id=str(chunk.id),
                index_generation=staged.generation,
                metadata_=chunk.metadata,
            ))
        await db.flush()
    except Exception:
        await cleanup_staged_index(staged)
        raise


async def cleanup_staged_index(staged: DocumentIndexRefresh) -> bool:
    """Best-effort cleanup for the exact generation that failed to promote."""

    try:
        from app.services.rag_service import cleanup_document_generation

        await asyncio.to_thread(
            cleanup_document_generation,
            str(staged.document_id),
            str(staged.generation),
        )
    except Exception as exc:
        logger.warning(
            "staged_index_generation_cleanup_failed document=%s generation=%s error=%s",
            staged.document_id,
            staged.generation,
            type(exc).__name__,
        )
        return False
    return True


async def cleanup_staged_index_if_inactive(staged: DocumentIndexRefresh) -> bool:
    """Delete staged vectors only after a fresh SQL read proves them inactive."""

    try:
        active_generation = await _read_document_active_generation(
            staged.document_id
        )
    except Exception as probe_exc:
        logger.warning(
            "index_commit_state_probe_failed document=%s generation=%s error=%s; preserving staged generation",
            staged.document_id,
            staged.generation,
            type(probe_exc).__name__,
        )
        return False
    if active_generation == staged.generation:
        logger.warning(
            "index_commit_failed_but_generation_active document=%s generation=%s; preserving staged generation",
            staged.document_id,
            staged.generation,
        )
        return False
    return await cleanup_staged_index(staged)


async def cleanup_promoted_index(staged: DocumentIndexRefresh) -> bool:
    """Best-effort exact-prior cleanup after a successful SQL commit."""

    if staged.prior_generation is None:
        return True
    try:
        from app.services.rag_service import cleanup_document_generation

        await asyncio.to_thread(
            cleanup_document_generation,
            str(staged.document_id),
            str(staged.prior_generation),
        )
    except Exception as exc:
        logger.warning(
            "prior_index_generation_cleanup_failed document=%s generation=%s error=%s",
            staged.document_id,
            staged.prior_generation,
            type(exc).__name__,
        )
        return False
    return True


async def cleanup_invalidated_index(
    document_id: uuid.UUID,
    prior_generation: uuid.UUID | None,
) -> bool:
    """Best-effort exact-generation cleanup after SQL invalidation commits."""

    if prior_generation is None:
        return True
    try:
        from app.services.rag_service import cleanup_document_generation

        await asyncio.to_thread(
            cleanup_document_generation,
            str(document_id),
            str(prior_generation),
        )
    except Exception as exc:
        logger.warning(
            "invalidated_index_generation_cleanup_failed document=%s generation=%s error=%s",
            document_id,
            prior_generation,
            type(exc).__name__,
        )
        return False
    return True


async def sync_document_access_payload(
    document: Document, *, include_classification: bool = False,
) -> None:
    """Synchronize ACL metadata for the document's SQL-active generation."""

    if document.active_index_generation is None:
        return
    from app.services.rag_service import update_document_access_payload

    await asyncio.to_thread(
        update_document_access_payload,
        str(document.id),
        str(document.active_index_generation),
        visibility=document.visibility or "organization",
        uploaded_by=str(document.uploaded_by),
        allowed_user_ids=[str(value) for value in (document.allowed_user_ids or [])],
        **({"classification_metadata": {
            "folder_id": str(document.folder_id) if document.folder_id else None,
            "ai_content_policy": document.ai_content_policy or "inherit",
            "title": document.title,
        }} if include_classification else {}),
    )


async def commit_promoted_index(
    db: AsyncSession,
    staged: DocumentIndexRefresh,
    *,
    commit_operation: Callable[[], Awaitable[None]] | None = None,
) -> bool:
    """Commit a completed promotion before deleting its exact prior vectors."""

    try:
        if commit_operation is None:
            await db.commit()
        else:
            await commit_operation()
    except Exception:
        try:
            await db.rollback()
        except Exception as rollback_exc:
            logger.warning(
                "index_commit_rollback_failed document=%s generation=%s error=%s",
                staged.document_id,
                staged.generation,
                type(rollback_exc).__name__,
            )
        await cleanup_staged_index_if_inactive(staged)
        raise
    return await cleanup_promoted_index(staged)


async def _read_document_active_generation(
    document_id: uuid.UUID,
) -> uuid.UUID | None:
    """Probe commit outcome from a fresh transaction on the primary database."""

    from app.database import async_session

    async with async_session() as probe:
        return await probe.scalar(
            select(Document.active_index_generation).where(Document.id == document_id)
        )


async def refresh_and_commit_document_index(
    db: AsyncSession,
    document: Document,
    *,
    expected: DocumentIndexExpectation,
    api_key: str | None = None,
    execution_policy: AIExecutionPolicy | None = None,
) -> DocumentIndexRefresh:
    """Run the universal stage/CAS/commit/exact-prior-cleanup protocol."""

    staged = await refresh_document_index(
        db,
        document,
        expected=expected,
        api_key=api_key,
        **({"execution_policy": execution_policy} if execution_policy is not None else {}),
    )
    await promote_document_index(db, document, staged)
    await commit_promoted_index(db, staged)
    return staged
