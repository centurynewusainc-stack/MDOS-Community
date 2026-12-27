"""
RAG Service: Document chunking, embedding, vector storage, and retrieval.

Embedding strategy:
1. If an OpenAI-compatible API key is available (global OPENAI_API_KEY or an
   org-provided key), use the configured embedding model via HTTP.
2. Otherwise fall back to a deterministic local hashing-based embedding
   (character n-gram bag-of-hashes), so retrieval is meaningful even without
   external API keys.
"""
import hashlib
import logging
import math
import re
import uuid
from typing import Optional

import httpx
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchAny,
    MatchValue,
    PointStruct,
    VectorParams,
)

from app.config import settings
from app.services.document_structure import chunk_document
from app.services.ai_policy import (
    AIProviderRequestFailed,
    AIProviderUnavailable,
    AIExecutionPolicy,
    require_cloud_export_allowed,
    resolve_ai_execution_policy,
    resolve_embedding_identity,
)

qdrant_client = QdrantClient(
    url=settings.QDRANT_URL,
    trust_env=settings.QDRANT_TRUST_ENV,
    check_compatibility=settings.QDRANT_CHECK_COMPATIBILITY,
)

COLLECTION_NAME = settings.QDRANT_COLLECTION
LEGACY_COLLECTION_NAME = "mdos_knowledge"
ACTIVE_GENERATION_FILTER_BATCH_SIZE = 128
logger = logging.getLogger(__name__)


def ensure_collection():
    collections = qdrant_client.get_collections().collections
    names = {c.name for c in collections}
    if COLLECTION_NAME not in names:
        qdrant_client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(size=settings.EMBEDDING_DIMENSION, distance=Distance.COSINE),
        )


def _local_embedding(text: str, dim: int = 1536) -> list[float]:
    """Deterministic hashing-based bag-of-ngrams embedding (no external deps)."""
    tokens = re.findall(r"[a-zA-Z0-9\u4e00-\u9fff]+", text.lower())
    vec = [0.0] * dim
    has_cjk = False
    grams: list[str] = []
    for tok in tokens:
        if any("\u4e00" <= c <= "\u9fff" for c in tok):
            has_cjk = True
            if len(tok) == 1:
                grams.append(tok)
            else:
                for i in range(len(tok) - 1):
                    grams.append(tok[i : i + 2])
        else:
            grams.append(tok)
    for g in grams:
        h = hashlib.md5(g.encode("utf-8")).digest()
        idx = int.from_bytes(h[:4], "big") % dim
        sign = 1.0 if h[4] % 2 == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def get_embedding(
    text: str,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    *,
    execution_policy: AIExecutionPolicy | None = None,
    content_policy: str = "inherit",
) -> list[float]:
    """Get one embedding without changing providers inside an enabled mode."""
    policy = execution_policy or resolve_ai_execution_policy(None)
    identity = resolve_embedding_identity(policy, model)
    if identity.provider == "local_hash":
        return _local_embedding(text, settings.EMBEDDING_DIMENSION)

    require_cloud_export_allowed(content_policy, mode=policy)
    if (
        not policy.base_url
        or not policy.model
        or (policy.mode == "mdos_cloud" and not policy.api_key)
    ):
        raise AIProviderUnavailable("AI embedding provider is not configured")

    headers = {"Content-Type": "application/json"}
    if policy.api_key:
        headers["Authorization"] = f"Bearer {policy.api_key}"
    try:
        request = {
            "headers": headers,
            "json": {
                "input": text,
                "model": identity.model,
            },
        }
        if policy.mode == "local":
            with httpx.Client(
                timeout=30.0,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = client.post(
                    f"{policy.base_url}/embeddings",
                    **request,
                )
        else:
            response = httpx.post(
                f"{policy.base_url}/embeddings",
                timeout=30.0,
                follow_redirects=False,
                **request,
            )
        response.raise_for_status()
        vector = response.json()["data"][0]["embedding"]
        if not isinstance(vector, list) or not vector:
            raise ValueError("embedding response is empty")
        return vector
    except Exception as exc:
        raise AIProviderRequestFailed(
            f"{identity.provider} embedding request failed for model {identity.model}"
        ) from exc


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 0, file_type: str = "md") -> list[dict]:
    """Compatibility wrapper around the structure-aware chunker.

    ``overlap`` is retained for callers but intentionally unused: traceable
    structural chunks avoid duplicated evidence and inflated retrieval scores.
    """
    return chunk_document(text, file_type=file_type, target_chars=chunk_size, max_chars=max(chunk_size + 600, 1800))


def index_document(
    doc_id: str,
    org_id: str,
    title: str,
    content: str,
    *,
    generation: str,
    api_key: Optional[str] = None,
    file_type: str = "md",
    chunks: list[dict] | None = None,
    provenance: dict | None = None,
    execution_policy: AIExecutionPolicy | None = None,
    content_policy: str = "inherit",
):
    """Index one generation into Qdrant with generation-specific point IDs."""
    if not generation:
        raise ValueError("index generation is required")
    ensure_collection()

    chunks = chunks if chunks is not None else chunk_text(content, file_type=file_type)
    policy = execution_policy or resolve_ai_execution_policy(None)
    embedding_identity = resolve_embedding_identity(policy)
    provenance = {
        **(provenance or {}),
        "embedding_provider": embedding_identity.provider,
        "embedding_model": embedding_identity.model,
    }
    points = []

    for chunk in chunks:
        embedding = get_embedding(
            chunk["content"],
            model=embedding_identity.model,
            execution_policy=policy,
            content_policy=content_policy,
        )
        point_id = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"{doc_id}:{generation}:{chunk['index']}")
        )
        points.append(
            PointStruct(
                id=point_id,
                vector=embedding,
                payload={
                    **provenance,
                    "doc_id": doc_id,
                    "org_id": str(org_id),
                    "title": title,
                    "chunk_index": chunk["index"],
                    "heading": chunk.get("heading", ""),
                    "content": chunk["content"],
                    "token_count": chunk["token_count"],
                    "heading_path": chunk.get("heading_path", []),
                    "line_start": chunk.get("line_start"),
                    "line_end": chunk.get("line_end"),
                    "block_types": chunk.get("block_types", []),
                    "chunk_id": point_id,
                    "index_generation": generation,
                },
            )
        )

    if points:
        try:
            qdrant_client.upsert(collection_name=COLLECTION_NAME, points=points)
        except Exception:
            try:
                cleanup_document_generation(doc_id, generation)
            except Exception as cleanup_exc:
                logger.warning(
                    "partial_index_generation_cleanup_failed document=%s generation=%s error=%s",
                    doc_id,
                    generation,
                    type(cleanup_exc).__name__,
                )
            raise

    return len(chunks)


def stage_document_index(
    doc_id: str,
    org_id: str,
    title: str,
    content: str,
    *,
    generation: str,
    api_key: Optional[str] = None,
    file_type: str = "md",
    chunks: list[dict] | None = None,
    provenance: dict | None = None,
    execution_policy: AIExecutionPolicy | None = None,
    content_policy: str = "inherit",
) -> int:
    """Write one invisible generation; SQL promotion makes it readable later."""

    if not generation:
        raise ValueError("index generation is required")
    return index_document(
        doc_id,
        org_id,
        title,
        content,
        api_key=api_key,
        file_type=file_type,
        chunks=chunks,
        provenance=provenance,
        generation=generation,
        execution_policy=execution_policy,
        content_policy=content_policy,
    )


def cleanup_document_generation(doc_id: str, generation: str) -> None:
    """Delete only one generation explicitly captured before SQL promotion."""

    if not generation:
        return
    ensure_collection()
    qdrant_client.delete(
        collection_name=COLLECTION_NAME,
        points_selector=FilterSelector(
            filter=Filter(
                must=[
                    FieldCondition(key="doc_id", match=MatchValue(value=doc_id)),
                    FieldCondition(
                        key="index_generation",
                        match=MatchValue(value=generation),
                    ),
                ]
            )
        ),
    )


def update_document_access_payload(
    doc_id: str,
    generation: str,
    *,
    visibility: str,
    uploaded_by: str,
    allowed_user_ids: list[str],
    client: QdrantClient | None = None,
    collection_name: str | None = None,
    classification_metadata: dict | None = None,
) -> None:
    """Update ACL fields on exactly one active vector generation."""

    if not generation:
        return
    target_client = client or qdrant_client
    target_collection = collection_name or COLLECTION_NAME
    if client is None:
        ensure_collection()
    target_client.set_payload(
        collection_name=target_collection,
        payload={
            "visibility": visibility,
            "uploaded_by": uploaded_by,
            "allowed_user_ids": allowed_user_ids,
            **{key: value for key, value in (classification_metadata or {}).items()
               if key in {"folder_id", "ai_content_policy", "title"}},
        },
        points=Filter(
            must=[
                FieldCondition(key="doc_id", match=MatchValue(value=doc_id)),
                FieldCondition(
                    key="index_generation",
                    match=MatchValue(value=generation),
                ),
            ]
        ),
    )


def replace_document_index(
    doc_id: str,
    org_id: str,
    title: str,
    content: str,
    api_key: Optional[str] = None,
    file_type: str = "md",
    chunks: list[dict] | None = None,
    provenance: dict | None = None,
    execution_policy: AIExecutionPolicy | None = None,
    content_policy: str = "inherit",
):
    """Compatibility entry point that stages a fresh, non-destructive generation."""
    chunks = chunks if chunks is not None else chunk_text(content, file_type=file_type)
    return stage_document_index(
        doc_id,
        org_id,
        title,
        content,
        generation=str(uuid.uuid4()),
        api_key=api_key,
        file_type=file_type,
        chunks=chunks,
        provenance=provenance,
        execution_policy=execution_policy,
        content_policy=content_policy,
    )


def search_documents(
    query: str,
    org_id: str,
    top_k: int = 5,
    api_key: Optional[str] = None,
    *,
    active_generations: dict[str, str | None] | None = None,
    query_embedding: list[float] | None = None,
    access_filter: Filter | None = None,
    execution_policy: AIExecutionPolicy | None = None,
) -> list[dict]:
    """Search relevant chunks, optionally fencing ranking to SQL-active generations."""
    if active_generations is not None and not active_generations:
        return []
    if (
        active_generations is not None
        and len(active_generations) > ACTIVE_GENERATION_FILTER_BATCH_SIZE
    ):
        raise ValueError(
            "active generation filter exceeds the bounded Qdrant batch size"
        )
    ensure_collection()

    if query_embedding is None:
        query_embedding = get_embedding(
            query,
            execution_policy=execution_policy,
            content_policy="allow_cloud",
        )

    access_filter = access_filter or Filter(
        must=[FieldCondition(key="org_id", match=MatchValue(value=str(org_id)))]
    )
    generation_filter: Filter
    if active_generations is None:
        generation_filter = access_filter
    else:
        current_generations = sorted({
            generation for generation in active_generations.values()
            if generation is not None
        })
        legacy_documents = sorted(
            document_id for document_id, generation in active_generations.items()
            if generation is None
        )
        active_branches: list[FieldCondition | Filter] = []
        if current_generations:
            # Opaque generations are unique per refresh. SQL validation below
            # remains authoritative if Qdrant contains malformed payloads.
            active_branches.append(FieldCondition(
                key="index_generation",
                match=MatchAny(any=current_generations),
            ))
        if legacy_documents:
            active_branches.append(Filter(must=[
                FieldCondition(key="doc_id", match=MatchAny(any=legacy_documents)),
                FieldCondition(key="index_generation", is_null=True),
            ]))
        generation_filter = Filter(
            must=[
                *(access_filter.must or []),
                Filter(should=active_branches),
            ],
            should=access_filter.should,
        )

    response = qdrant_client.query_points(
        collection_name=COLLECTION_NAME,
        query=query_embedding,
        query_filter=generation_filter,
        limit=top_k,
    )
    results = response.points

    return [
        {
            "doc_id": r.payload.get("doc_id"),
            "title": r.payload.get("title"),
            "heading": r.payload.get("heading", ""),
            "content": r.payload.get("content"),
            "chunk_index": r.payload.get("chunk_index"),
            "line_start": r.payload.get("line_start"),
            "line_end": r.payload.get("line_end"),
            "heading_path": r.payload.get("heading_path", []),
            "chunk_id": r.payload.get("chunk_id") or str(r.id),
            "parser_name": r.payload.get("parser_name"),
            "parser_version": r.payload.get("parser_version"),
            "embedding_provider": r.payload.get("embedding_provider"),
            "embedding_model": r.payload.get("embedding_model"),
            "index_generation": r.payload.get("index_generation"),
            "score": r.score,
        }
        for r in results
    ]


def delete_document(doc_id: str):
    """Delete all chunks of a document."""
    ensure_collection()

    qdrant_client.delete(
        collection_name=COLLECTION_NAME,
        points_selector=FilterSelector(
            filter=Filter(must=[FieldCondition(key="doc_id", match=MatchValue(value=doc_id))])
        ),
    )
