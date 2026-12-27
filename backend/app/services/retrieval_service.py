from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from typing import Awaitable, Callable
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentChunk
from app.services.document_access import (
    document_access_condition,
    document_is_accessible,
    vector_access_filter,
)
from app.services.ai_policy import (
    AIProviderError,
    CloudExportForbidden,
    CONTENT_POLICY_BATCH_SIZE,
    effective_content_policy,
    effective_document_content_policy,
    effective_document_content_policies,
    load_ai_execution_policy,
    require_cloud_export_allowed,
)
from app.services.document_structure import chunk_document


def _terms(query: str) -> list[str]:
    raw = [part.lower() for part in re.findall(r"[a-zA-Z0-9_]{2,}|[\u4e00-\u9fff]{2,}", query)]
    terms: list[str] = []
    for part in raw:
        if len(part) <= 8:
            terms.append(part)
        else:
            terms.extend(part[index:index + 2] for index in range(0, min(len(part) - 1, 12), 2))
    return list(dict.fromkeys(terms))[:8]


def _score_text(query_terms: list[str], text: str) -> float:
    lowered = text.lower()
    if not query_terms:
        return 0.0
    hits = sum(lowered.count(term) for term in query_terms)
    return min(1.0, hits / max(1, len(query_terms)))


def _evidence(doc: Document, chunk: DocumentChunk | dict, score: float) -> dict:
    if isinstance(chunk, DocumentChunk):
        metadata = chunk.metadata_ or {}
        index = chunk.chunk_index
        content = chunk.content
        chunk_id = str(chunk.id)
        index_generation = chunk.index_generation
    else:
        metadata = chunk
        index = int(chunk.get("index", 0))
        content = str(chunk.get("content", ""))
        chunk_id = str(chunk.get("id") or "")
        index_generation = metadata.get("index_generation")
    return {
        "document_id": str(doc.id),
        "document_title": doc.title,
        "chunk_index": index,
        "chunk_id": chunk_id or None,
        "index_generation": (
            str(index_generation) if index_generation is not None else None
        ),
        "chunk_heading": metadata.get("heading", ""),
        "heading_path": metadata.get("heading_path", []),
        "chunk_content": content,
        "line_start": metadata.get("line_start"),
        "line_end": metadata.get("line_end"),
        "parser_name": metadata.get("parser_name"),
        "parser_version": metadata.get("parser_version"),
        "embedding_provider": metadata.get("embedding_provider"),
        "embedding_model": metadata.get("embedding_model"),
        "relevance_score": round(float(score), 4),
    }


def _generation_text(value: object | None) -> str | None:
    return str(value) if value is not None else None


async def validate_vector_results(
    db: AsyncSession,
    org_id: UUID,
    rows: list[dict],
    *,
    user_id: UUID,
    role: object,
) -> list[tuple[dict, Document, DocumentChunk]]:
    """Resolve vector hits against the currently promoted SQL generation."""

    validated: list[tuple[dict, Document, DocumentChunk]] = []
    for row in rows:
        try:
            document_id = UUID(str(row.get("doc_id")))
            chunk_id = UUID(str(row.get("chunk_id")))
        except (TypeError, ValueError):
            continue
        result = await db.execute(
            select(Document, DocumentChunk)
            .join(DocumentChunk, DocumentChunk.document_id == Document.id)
            .where(
                document_access_condition(org_id, user_id, role),
                Document.deleted_at.is_(None),
                Document.id == document_id,
                DocumentChunk.id == chunk_id,
            )
        )
        pair = result.one_or_none()
        if pair is None:
            continue
        document, chunk = pair
        if not document_is_accessible(document, user_id, role):
            continue
        vector_generation = _generation_text(row.get("index_generation"))
        if (
            vector_generation
            != _generation_text(document.active_index_generation)
            or vector_generation != _generation_text(chunk.index_generation)
        ):
            continue
        validated.append((row, document, chunk))
    return validated


async def active_vector_generation_batches(
    db: AsyncSession,
    org_id: UUID,
    *,
    user_id: UUID,
    role: object,
    document_id: UUID | None = None,
    folder_id: UUID | None = None,
    project_id: UUID | None = None,
    department: str | None = None,
):
    """Yield bounded SQL pages used as Qdrant generation read fences."""

    from app.services.rag_service import ACTIVE_GENERATION_FILTER_BATCH_SIZE

    cursor: UUID | None = None
    while True:
        statement = (
            select(Document.id, Document.active_index_generation)
            .where(
                document_access_condition(
                    org_id,
                    user_id,
                    role,
                    document_id=document_id,
                    folder_id=folder_id,
                    project_id=project_id,
                    department=department,
                ),
                Document.deleted_at.is_(None),
            )
            .order_by(Document.id)
            .limit(ACTIVE_GENERATION_FILTER_BATCH_SIZE)
        )
        if cursor is not None:
            statement = statement.where(Document.id > cursor)
        result = await db.execute(statement)
        rows = list(result.all())
        if not rows:
            return
        yield {
            str(document_id): _generation_text(generation)
            for document_id, generation in rows
        }
        if len(rows) < ACTIVE_GENERATION_FILTER_BATCH_SIZE:
            return
        cursor = rows[-1][0]


async def search_active_document_vectors(
    db: AsyncSession,
    org_id: UUID,
    query: str,
    top_k: int,
    api_key: str | None = None,
    *,
    user_id: UUID,
    role: object,
    document_id: UUID | None = None,
    folder_id: UUID | None = None,
    project_id: UUID | None = None,
    department: str | None = None,
    before_external: Callable[[], Awaitable[None]] | None = None,
) -> list[dict]:
    """Search bounded generation batches and merge their global score top-K."""

    from app.services.rag_service import get_embedding, search_documents

    execution_policy = await load_ai_execution_policy(db, org_id)
    scope_policy = "inherit"
    policy_cursor: UUID | None = None
    while True:
        policy_statement = (
            select(
                Document.id,
                Document.organization_id,
                Document.folder_id,
                Document.tags,
                Document.ai_content_policy,
            )
            .where(
                document_access_condition(
                    org_id,
                    user_id,
                    role,
                    document_id=document_id,
                    folder_id=folder_id,
                    project_id=project_id,
                    department=department,
                ),
                Document.deleted_at.is_(None),
            )
            .order_by(Document.id)
            .limit(CONTENT_POLICY_BATCH_SIZE)
        )
        if policy_cursor is not None:
            policy_statement = policy_statement.where(Document.id > policy_cursor)
        policy_result = await db.execute(policy_statement)
        policy_rows = list(policy_result.all())
        if not policy_rows:
            break
        policy_documents = [
            SimpleNamespace(
                id=item[0],
                organization_id=item[1],
                folder_id=item[2],
                tags=item[3],
                ai_content_policy=item[4],
            )
            for item in policy_rows
        ]
        policies = await effective_document_content_policies(
            db,
            policy_documents,
        )
        scope_policy = effective_content_policy(
            scope_policy,
            *policies.values(),
        )
        require_cloud_export_allowed(scope_policy, mode=execution_policy)
        if len(policy_rows) < CONTENT_POLICY_BATCH_SIZE:
            break
        policy_cursor = policy_rows[-1][0]

    best: dict[tuple[object, ...], dict] = {}
    if before_external is not None:
        await before_external()
    query_embedding = await asyncio.to_thread(
        get_embedding,
        query,
        execution_policy=execution_policy,
        content_policy=scope_policy,
    )
    access_filter = vector_access_filter(
        org_id,
        user_id,
        role,
        document_id=document_id,
        folder_id=folder_id,
        project_id=project_id,
        department=department,
    )
    async for active_generations in active_vector_generation_batches(
        db,
        org_id,
        user_id=user_id,
        role=role,
        document_id=document_id,
        folder_id=folder_id,
        project_id=project_id,
        department=department,
    ):
        if before_external is not None:
            await before_external()
        batch_rows = await asyncio.to_thread(
            search_documents,
            query,
            str(org_id),
            top_k,
            api_key,
            active_generations=active_generations,
            query_embedding=query_embedding,
            access_filter=access_filter,
            execution_policy=execution_policy,
        )
        for row in batch_rows:
            key = (
                row.get("chunk_id"),
                row.get("doc_id"),
                row.get("chunk_index"),
                row.get("index_generation"),
            )
            current = best.get(key)
            if current is None or float(row.get("score", 0.0)) > float(current.get("score", 0.0)):
                best[key] = row
    return sorted(
        best.values(),
        key=lambda row: float(row.get("score", 0.0)),
        reverse=True,
    )[:top_k]


async def retrieve_evidence(
    db: AsyncSession,
    org_id: UUID,
    query: str,
    *,
    document_id: UUID | None = None,
    top_k: int = 5,
    api_key: str | None = None,
    user_id: UUID,
    role: object,
    folder_id: UUID | None = None,
    project_id: UUID | None = None,
    department: str | None = None,
    before_external: Callable[[], Awaitable[None]] | None = None,
) -> list[dict]:
    terms = _terms(query)
    content_policy_cache: dict[UUID, str] = {}

    async def evidence_for(
        document: Document,
        chunk: DocumentChunk | dict,
        score: float,
    ) -> dict:
        if document.id not in content_policy_cache:
            content_policy_cache[document.id] = await effective_document_content_policy(
                db,
                document,
            )
        item = _evidence(document, chunk, score)
        item["ai_content_policy"] = content_policy_cache[document.id]
        return item

    if document_id:
        result = await db.execute(
            select(Document).where(
                document_access_condition(
                    org_id,
                    user_id,
                    role,
                    document_id=document_id,
                    folder_id=folder_id,
                    project_id=project_id,
                    department=department,
                ),
                Document.deleted_at.is_(None),
            )
        )
        doc = result.scalar_one_or_none()
        if not doc:
            return []
        chunk_result = await db.execute(
            select(DocumentChunk)
            .join(Document, DocumentChunk.document_id == Document.id)
            .where(
                Document.id == doc.id,
                DocumentChunk.index_generation.is_not_distinct_from(
                    Document.active_index_generation
                ),
            )
            .order_by(DocumentChunk.chunk_index)
        )
        chunks = list(chunk_result.scalars().all())
        if not chunks and doc.content:
            generated = chunk_document(doc.content, file_type=doc.file_type)
            ranked = sorted(generated, key=lambda item: _score_text(terms, item["content"]), reverse=True)
            evidence = [
                await evidence_for(doc, item, _score_text(terms, item["content"]))
                for item in ranked[:top_k]
            ]
        else:
            ranked = sorted(chunks, key=lambda item: _score_text(terms, item.content), reverse=True)
            evidence = [
                await evidence_for(doc, item, _score_text(terms, item.content))
                for item in ranked[:top_k]
            ]
    else:
        vector_rows: list[dict] = []
        try:
            vector_rows = await search_active_document_vectors(
                db,
                org_id,
                query,
                max(top_k * 2, 8),
                api_key,
                user_id=user_id,
                role=role,
                folder_id=folder_id,
                project_id=project_id,
                department=department,
                **({"before_external":before_external} if before_external is not None else {}),
            )
        except AIProviderError:
            raise
        except CloudExportForbidden:
            raise
        except Exception:
            vector_rows = []

        evidence = []
        seen: set[tuple[str, int]] = set()
        validated_rows = await validate_vector_results(
            db,
            org_id,
            vector_rows,
            user_id=user_id,
            role=role,
        )
        for row, document, chunk in validated_rows:
            key = (str(document.id), chunk.chunk_index)
            if key in seen:
                continue
            evidence.append(
                await evidence_for(document, chunk, row.get("score", 0.0))
            )
            seen.add(key)
            if len(evidence) >= top_k:
                break

        if len(evidence) < top_k and terms:
            conditions = [DocumentChunk.content.ilike(f"%{term}%") for term in terms]
            result = await db.execute(
                select(Document, DocumentChunk)
                .join(DocumentChunk, DocumentChunk.document_id == Document.id)
                .where(
                    document_access_condition(
                        org_id,
                        user_id,
                        role,
                        folder_id=folder_id,
                        project_id=project_id,
                        department=department,
                    ),
                    Document.deleted_at.is_(None),
                    or_(*conditions),
                )
                .limit(max(top_k * 4, 20))
            )
            lexical = sorted(
                result.all(), key=lambda pair: _score_text(terms, pair[1].content), reverse=True
            )
            for doc, chunk in lexical:
                key = (str(doc.id), chunk.chunk_index)
                if key not in seen:
                    evidence.append(
                        await evidence_for(
                            doc,
                            chunk,
                            _score_text(terms, chunk.content),
                        )
                    )
                    seen.add(key)
                if len(evidence) >= top_k:
                    break

    for index, item in enumerate(evidence, 1):
        item["citation_id"] = f"S{index}"
    return evidence


def cited_evidence(content: str, evidence: list[dict]) -> list[dict]:
    allowed = {item["citation_id"]: item for item in evidence}
    cited_ids = list(dict.fromkeys(re.findall(r"\[(S\d+)\]", content)))
    return [allowed[citation_id] for citation_id in cited_ids if citation_id in allowed]
