from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
from typing import Literal
from uuid import UUID

from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.ingestion import IngestionJob
from app.models.organization_settings import OrganizationSettings
from app.models.organization import OrganizationMember
from app.services.automatic_classification import classify_pending_document
from app.schemas.document import DocumentProcessingState
from app.services.ai_policy import (
    AIProviderError,
)
from app.services.document_classifier import classify_document
from app.services.document_index import (
    DocumentIndexExpectation,
    refresh_and_commit_document_index,
)
from app.services.memory_extraction_service import (
    automatic_memory_extraction_enabled,
    automatic_job_execution_options,
    schedule_memory_extraction,
)
from app.services.document_processor import DocumentProcessingError, process_document_artifact
from app.services.parse_artifacts import record_failed_parse_artifact, record_parse_artifact
from app.services.duplicate_service import content_hash


DocumentProcessingOperation = Literal["index", "parse_and_index"]

_PROCESSING_JOB_IDENTITY_FIELDS = (
    "operation",
    "preserve_folder",
    "preserve_tags",
    "preserve_summary",
    "expected_content_hash",
    "expected_version",
    "expected_title",
    "expected_active_generation",
)


def _document_processing_payload(
    *,
    document: Document,
    operation: DocumentProcessingOperation,
    preserve_folder: bool,
    preserve_tags: bool,
    preserve_summary: bool,
) -> dict:
    return {
        "operation": operation,
        "preserve_folder": preserve_folder,
        "preserve_tags": preserve_tags,
        "preserve_summary": preserve_summary,
        "expected_content_hash": document.content_hash,
        "expected_version": document.version,
        "expected_title": document.title,
        "expected_updated_at": (
            document.updated_at.isoformat()
            if document.updated_at is not None
            else None
        ),
        "expected_active_generation": (
            str(document.active_index_generation)
            if document.active_index_generation is not None
            else None
        ),
    }


async def _refresh_expired_processing_fields(db: AsyncSession, document: Document) -> None:
    """Load server-generated snapshot fields without committing caller changes.

    An UPDATE flush expires SQL-expression defaults such as updated_at even
    with expire_on_commit=False. Their implicit load is unsafe in async ORM.
    Refresh only expired payload/identity columns, preserving other user edits.
    """
    state = inspect(document, raiseerr=False)
    if state is None:
        return
    fields = sorted(state.expired_attributes.intersection({
        "id", "content_hash", "version", "title", "updated_at", "active_index_generation",
    }))
    if fields:
        await db.refresh(document, attribute_names=fields)


def _processing_payload_matches(existing: dict | None, expected: dict) -> bool:
    existing = existing or {}
    return all(
        existing.get(field) == expected.get(field)
        for field in _PROCESSING_JOB_IDENTITY_FIELDS
    )


def _matches_processing_job_identity(document: Document, payload: dict) -> bool:
    current_generation = (
        str(document.active_index_generation)
        if document.active_index_generation is not None
        else None
    )
    return (
        document.content_hash == payload.get("expected_content_hash")
        and document.version == payload.get("expected_version")
        and document.title == payload.get("expected_title")
        and current_generation == payload.get("expected_active_generation")
    )


def _matches_processing_snapshot(document: Document, payload: dict) -> bool:
    current_generation = (
        str(document.active_index_generation)
        if document.active_index_generation is not None
        else None
    )
    return (
        document.content_hash == payload.get("expected_content_hash")
        and document.version == payload.get("expected_version")
        and document.title == payload.get("expected_title")
        and (
            document.updated_at.isoformat() if document.updated_at is not None else None
        )
        == payload.get("expected_updated_at")
        and current_generation == payload.get("expected_active_generation")
    )


def document_processing_job_matches(document: Document, job: IngestionJob) -> bool:
    return _matches_processing_job_identity(document, dict(job.result or {}))


async def _embedding_key(db: AsyncSession, organization_id: UUID) -> str | None:
    return await db.scalar(
        select(OrganizationSettings.openai_api_key).where(
            OrganizationSettings.organization_id == organization_id
        )
    )


async def _schedule_document_memory(
    db: AsyncSession,
    *,
    document_id: UUID,
    organization_id: UUID,
    user_id: UUID,
) -> None:
    if automatic_memory_extraction_enabled():
        await schedule_memory_extraction(
            db, document_id, organization_id, user_id
        )


def document_processing_error_code(exc: BaseException) -> str:
    module_and_name = f"{type(exc).__module__}.{type(exc).__name__}".lower()
    if "qdrant" in module_and_name:
        return "qdrant_unavailable"
    if isinstance(exc, DocumentProcessingError):
        return "document_parse_failed"
    if isinstance(exc, AIProviderError):
        return "embedding_provider_unavailable"
    return "document_index_failed"


def _file_content_hash(path: str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


async def _parse_uploaded_document(
    db: AsyncSession,
    *,
    document: Document,
    job: IngestionJob,
    payload: dict,
) -> dict:
    if not document.file_path:
        raise DocumentProcessingError("stored upload artifact is unavailable")
    source_extension = str(payload.get("source_extension") or f".{document.file_type}")
    source_mime_type = payload.get("source_mime_type")
    started_at = datetime.now(timezone.utc)
    try:
        parsed = await process_document_artifact(
            document.file_path,
            source_extension,
            source_mime_type,
        )
        if not parsed.markdown.strip():
            raise DocumentProcessingError("document has no extractable text")
    except DocumentProcessingError as exc:
        duration_ms = max(
            0,
            int((datetime.now(timezone.utc) - started_at).total_seconds() * 1000),
        )
        await record_failed_parse_artifact(
            db,
            organization_id=document.organization_id,
            document_id=document.id,
            source_file_id=None,
            ingestion_job_id=job.id,
            source_extension=source_extension,
            content_hash=_file_content_hash(document.file_path),
            error=exc,
            duration_ms=duration_ms,
        )
        # The failed parse attempt and original file are canonical evidence.
        # Commit them before the runner records the retryable job failure.
        await db.commit()
        raise

    document.content = parsed.markdown
    document.content_hash = content_hash(parsed.markdown)
    document.is_processed = False
    await record_parse_artifact(
        db,
        organization_id=document.organization_id,
        document_id=document.id,
        ingestion_job_id=job.id,
        parsed=parsed,
    )

    # Parsed Markdown is canonical data. Commit it before any AI or vector
    # dependency so a derived failure can never erase a successful conversion.
    await db.commit()
    await db.refresh(document)
    return {
        **payload,
        "expected_content_hash": document.content_hash,
        "expected_version": document.version,
        "expected_title": document.title,
        "expected_updated_at": (
            document.updated_at.isoformat() if document.updated_at is not None else None
        ),
        "expected_active_generation": (
            str(document.active_index_generation)
            if document.active_index_generation is not None
            else None
        ),
    }


async def _classify_document_metadata(
    db: AsyncSession,
    *,
    document: Document,
    payload: dict,
) -> dict:
    """Best-effort derived metadata; canonical writes never depend on it."""

    org_id, user_id, doc_id = document.organization_id, document.uploaded_by, document.id
    preserve_folder = bool(payload.get("preserve_folder") or document.folder_id)
    member = await db.scalar(select(OrganizationMember).where(
        OrganizationMember.organization_id == org_id,
        OrganizationMember.user_id == user_id,
    ))
    role = member.role if member else None
    outcome = await classify_pending_document(
        db, org_id, user_id, role, doc_id,
        preserve_folder=preserve_folder,
        preserve_tags=bool(payload.get("preserve_tags")),
        preserve_summary=bool(payload.get("preserve_summary")),
        classifier=classify_document,
    )
    await db.refresh(document)
    stale = outcome["status"] == "stale" or not _matches_processing_job_identity(document, payload)
    return {
        **payload,
        "classification_error_code": "classification_provider_unavailable" if outcome["status"] == "failed" else None,
        "classification_stale": stale,
        "expected_updated_at": document.updated_at.isoformat() if document.updated_at else None,
    }


async def enqueue_document_processing_job(
    db: AsyncSession,
    *,
    document: Document,
    organization_id: UUID,
    requested_by: UUID,
    operation: DocumentProcessingOperation,
    preserve_folder: bool = False,
    preserve_tags: bool = False,
    preserve_summary: bool = False,
) -> IngestionJob:
    """Persist derived work in the same transaction as canonical content."""

    await _refresh_expired_processing_fields(db, document)
    payload = _document_processing_payload(
        document=document,
        operation=operation,
        preserve_folder=preserve_folder,
        preserve_tags=preserve_tags,
        preserve_summary=preserve_summary,
    )
    job = IngestionJob(
        organization_id=organization_id,
        document_id=document.id,
        job_kind="document_process",
        requested_by=requested_by,
        status="queued",
        discovered_count=1,
        result=payload,
    )
    db.add(job)
    await db.flush()
    return job


async def ensure_document_processing_job(
    db: AsyncSession,
    *,
    document: Document,
    organization_id: UUID,
    requested_by: UUID,
    operation: DocumentProcessingOperation,
    preserve_folder: bool = False,
    preserve_tags: bool = False,
    preserve_summary: bool = False,
) -> tuple[IngestionJob, bool]:
    """Reuse one active job for the exact canonical document snapshot."""

    await _refresh_expired_processing_fields(db, document)
    payload = _document_processing_payload(
        document=document,
        operation=operation,
        preserve_folder=preserve_folder,
        preserve_tags=preserve_tags,
        preserve_summary=preserve_summary,
    )
    active_jobs = (
        await db.execute(
            select(IngestionJob)
            .where(
                IngestionJob.organization_id == organization_id,
                IngestionJob.document_id == document.id,
                IngestionJob.job_kind == "document_process",
                IngestionJob.status.in_(("queued", "running")),
            )
            .order_by(IngestionJob.created_at.desc())
        )
    ).scalars().all()
    for job in active_jobs:
        if _processing_payload_matches(job.result, payload):
            return job, False

    job = await enqueue_document_processing_job(
        db,
        document=document,
        organization_id=organization_id,
        requested_by=requested_by,
        operation=operation,
        preserve_folder=preserve_folder,
        preserve_tags=preserve_tags,
        preserve_summary=preserve_summary,
    )
    return job, True


async def process_document_processing_job(
    db: AsyncSession,
    job: IngestionJob,
) -> dict:
    """Index exactly the canonical document revision captured by this job."""

    now = datetime.now(timezone.utc)
    document = await db.get(Document, job.document_id)
    if document is None or document.organization_id != job.organization_id:
        return {
            "status": "completed",
            "processed_count": 0,
            "skipped_count": 1,
            "failed_count": 0,
            "last_success_at": now,
            "completed_at": now,
            "result": {**(job.result or {}), "outcome": "missing"},
            "error_summary": None,
        }

    payload = dict(job.result or {})
    if payload.get("operation") == "parse_and_index":
        payload = await _parse_uploaded_document(
            db,
            document=document,
            job=job,
            payload=payload,
        )
    if not _matches_processing_snapshot(document, payload):
        return {
            "status": "completed",
            "processed_count": 0,
            "skipped_count": 1,
            "failed_count": 0,
            "last_success_at": now,
            "completed_at": now,
            "result": {**payload, "outcome": "stale"},
            "error_summary": None,
        }

    automatic_options = await automatic_job_execution_options(db, job, document, payload)
    requested_by = job.requested_by
    if not payload.get("automatic_local_only"):
        payload = await _classify_document_metadata(db, document=document, payload=payload)
    if payload.get("classification_stale") or not _matches_processing_snapshot(
        document, payload
    ):
        now = datetime.now(timezone.utc)
        return {
            "status": "completed",
            "processed_count": 0,
            "skipped_count": 1,
            "failed_count": 0,
            "last_success_at": now,
            "completed_at": now,
            "result": {**payload, "outcome": "stale"},
            "error_summary": None,
        }

    expectation = DocumentIndexExpectation(
        document_id=document.id,
        active_generation=(
            UUID(payload["expected_active_generation"])
            if payload.get("expected_active_generation")
            else None
        ),
        content_hash=payload.get("expected_content_hash"),
        version=payload.get("expected_version"),
    )
    await refresh_and_commit_document_index(
        db,
        document,
        expected=expectation,
        api_key=await _embedding_key(db, document.organization_id),
        **({"execution_policy": automatic_options["execution_policy"]} if automatic_options else {}),
    )
    if not automatic_options:
        await _schedule_document_memory(db, document_id=document.id,
            organization_id=document.organization_id, user_id=requested_by)
    # Automatic secretary jobs preserve all metadata and only index here.
    # The next coordinator pass creates an explicitly local-only extraction job,
    # rechecking source opt-in; never launch an untagged follow-up job.
    completed_at = datetime.now(timezone.utc)
    return {
        "status": "completed",
        "processed_count": 1,
        "skipped_count": 0,
        "failed_count": 0,
        "last_success_at": completed_at,
        "completed_at": completed_at,
        "result": {**payload, "outcome": "indexed", "error_code": None},
        "error_summary": None,
    }


def document_processing_state(
    document: Document,
    job: IngestionJob | None = None,
) -> DocumentProcessingState:
    if job is None:
        if document.active_index_generation is not None:
            return DocumentProcessingState(status="ready")
        if document.file_path and not document.content and not document.is_processed:
            return DocumentProcessingState(status="processing")
        if not document.content:
            return DocumentProcessingState(status="ready")
        return DocumentProcessingState(
            status="index_pending",
            error_code="index_not_scheduled",
            retryable=True,
        )

    error_code = (job.result or {}).get("error_code")
    if job.status in {"queued", "running"}:
        status = "processing"
    elif job.status == "completed":
        status = "ready"
    elif error_code == "document_parse_failed":
        status = "parse_failed"
    elif error_code == "qdrant_unavailable":
        status = "index_pending"
    else:
        status = "index_failed"
    return DocumentProcessingState(
        status=status,
        job_id=job.id,
        error_code=error_code,
        retryable=job.status == "failed" and job.attempt < job.max_attempts,
    )
