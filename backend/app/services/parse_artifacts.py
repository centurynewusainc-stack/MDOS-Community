import hashlib
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ingestion import ParseArtifact
from app.services.document_processor import ParsedDocument


async def record_parse_artifact(
    db: AsyncSession,
    *,
    organization_id: UUID,
    document_id: UUID,
    parsed: ParsedDocument,
    source_file_id: UUID | None = None,
    ingestion_job_id: UUID | None = None,
) -> ParseArtifact:
    """Persist the canonical parser output before chunking and indexing."""

    artifact = ParseArtifact(
        organization_id=organization_id,
        document_id=document_id,
        source_file_id=source_file_id,
        ingestion_job_id=ingestion_job_id,
        status="completed",
        parser_name=parsed.parser_name,
        parser_version=parsed.parser_version,
        source_extension=parsed.source_extension,
        source_mime_type=parsed.source_mime_type,
        content_hash=hashlib.sha256(parsed.markdown.encode("utf-8")).hexdigest(),
        content=parsed.markdown,
        metadata_=parsed.metadata,
        warnings=list(parsed.warnings),
        quality_score=parsed.quality_score,
        duration_ms=parsed.duration_ms,
    )
    db.add(artifact)
    # Flush only the immutable artifact. A caller may be holding pending
    # Document edits whose pre-edit values are the index-promotion CAS fence.
    await db.flush([artifact])
    return artifact


async def record_failed_parse_artifact(
    db: AsyncSession,
    *,
    organization_id: UUID,
    document_id: UUID | None,
    source_file_id: UUID | None,
    ingestion_job_id: UUID | None,
    source_extension: str,
    content_hash: str,
    error: BaseException,
    duration_ms: int,
) -> ParseArtifact:
    """Persist a failed parser attempt without claiming it produced content."""

    artifact = ParseArtifact(
        organization_id=organization_id,
        document_id=document_id,
        source_file_id=source_file_id,
        ingestion_job_id=ingestion_job_id,
        status="failed",
        parser_name="unavailable",
        parser_version="unavailable",
        source_extension=source_extension,
        content_hash=content_hash,
        content="",
        metadata_=None,
        warnings=None,
        quality_score=0.0,
        duration_ms=duration_ms,
        error={"type": type(error).__name__, "message": str(error)[:500]},
    )
    db.add(artifact)
    await db.flush([artifact])
    return artifact
