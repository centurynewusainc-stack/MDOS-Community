from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import aliased

from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.document import Document
from app.models.email_source import EmailMessage, EmailSource
from app.models.ingestion import DataSource, IngestionJob
from app.models.memory import Memory
from app.models.organization_settings import OrganizationSettings
from app.models.reminder_source import ReminderSource
from app.schemas.continuity import MemoryPipelineStatus
from app.services.ai_capability_service import resolve_ai_capability
from app.services.document_access import document_access_condition


def derive_pipeline_block(
    *,
    source_count: int,
    parse_pending_count: int,
    index_pending_count: int,
    analysis_pending_count: int,
    candidate_count: int,
    confirmed_count: int,
    failed_count: int,
    ai_reason: str,
) -> tuple[str | None, str | None]:
    if failed_count:
        return "pipeline_failed", "review_failures"
    if source_count == 0:
        return "no_source", "connect_source"
    if parse_pending_count:
        return "parse_pending", "wait_for_parse"
    if index_pending_count:
        return "index_pending", "wait_for_index"
    if analysis_pending_count:
        return "analysis_pending", "wait_for_analysis"
    if ai_reason != "ready":
        return ai_reason, "open_ai_settings" if ai_reason.endswith("disabled") else "retry_later"
    if candidate_count:
        return "candidate_review", "review_candidates"
    if confirmed_count:
        return None, None
    return "no_memory_yet", "refresh_sources"


async def _count(db, statement) -> int:
    value = await db.scalar(statement)
    return int(value or 0)


def _source_count_statements(organization_id: UUID, user_id: UUID, visible_document):
    """Return every source family that can contribute work-secretary evidence."""

    return (
        select(func.count()).select_from(Document).where(
            visible_document,
            Document.deleted_at.is_(None),
        ),
        select(func.count()).select_from(DataSource).where(
            DataSource.organization_id == organization_id,
            DataSource.enabled.is_(True),
        ),
        select(func.count()).select_from(EmailSource).where(
            EmailSource.organization_id == organization_id,
            EmailSource.created_by == user_id,
            EmailSource.status == "connected",
        ),
        select(func.count()).select_from(CalendarSource).where(
            CalendarSource.organization_id == organization_id,
            CalendarSource.created_by == user_id,
            CalendarSource.status == "connected",
        ),
        select(func.count()).select_from(ReminderSource).where(
            ReminderSource.organization_id == organization_id,
            ReminderSource.created_by == user_id,
            ReminderSource.status == "connected",
        ),
    )


def _document_processing_operation(operation: str):
    """Match the durable job type and its operation payload independently."""

    return and_(
        IngestionJob.job_kind == "document_process",
        IngestionJob.result.op("->>")("operation") == operation,
    )


def _memory_extraction_jobs(statuses: tuple[str, ...]):
    return and_(
        IngestionJob.job_kind == "memory_extract",
        IngestionJob.status.in_(statuses),
    )


def _latest_failed_memory_jobs():
    newer = aliased(IngestionJob)
    newer_attempt_exists = exists(
        select(1).where(
            newer.organization_id == IngestionJob.organization_id,
            newer.document_id == IngestionJob.document_id,
            newer.job_kind == "memory_extract",
            or_(
                newer.created_at > IngestionJob.created_at,
                and_(
                    newer.created_at == IngestionJob.created_at,
                    newer.attempt > IngestionJob.attempt,
                ),
            ),
        )
    )
    return and_(
        _memory_extraction_jobs(("failed",)),
        IngestionJob.document_id.is_not(None),
        ~newer_attempt_exists,
    )


async def load_memory_pipeline_status(
    db,
    organization_id: UUID,
    user_id: UUID,
    role,
) -> MemoryPipelineStatus:
    visible_document = document_access_condition(organization_id, user_id, role)
    source_count = sum(
        [
            await _count(db, statement)
            for statement in _source_count_statements(
                organization_id,
                user_id,
                visible_document,
            )
        ]
    )

    job_scope = and_(
        IngestionJob.organization_id == organization_id,
        or_(
            IngestionJob.requested_by == user_id,
            IngestionJob.document_id.in_(select(Document.id).where(visible_document)),
        ),
    )
    parse_pending_count = await _count(
        db,
        select(func.count()).select_from(IngestionJob).where(
            job_scope,
            _document_processing_operation("parse_and_index"),
            IngestionJob.status.in_(("queued", "running")),
        ),
    )
    failed_jobs = await _count(
        db,
        select(func.count()).select_from(IngestionJob).where(
            job_scope,
            IngestionJob.job_kind == "document_process",
            IngestionJob.status == "failed",
        ),
    )
    parse_failed_count = await _count(
        db,
        select(func.count()).select_from(IngestionJob).where(
            job_scope,
            _document_processing_operation("parse_and_index"),
            IngestionJob.status == "failed",
            IngestionJob.result.op("->>")("error_code") == "document_parse_failed",
        ),
    )
    index_failed_count = max(failed_jobs - parse_failed_count, 0)
    index_pending_count = await _count(
        db,
        select(func.count()).select_from(Document).where(
            visible_document,
            Document.deleted_at.is_(None),
            Document.content.is_not(None),
            Document.is_processed.is_(False),
        ),
    )

    email_analysis_scope = and_(
        EmailSource.organization_id == organization_id,
        EmailSource.created_by == user_id,
        EmailSource.analysis_enabled.is_(True),
        EmailMessage.content_status == "available",
        EmailMessage.is_deleted.is_(False),
    )
    calendar_analysis_scope = and_(
        CalendarSource.organization_id == organization_id,
        CalendarSource.created_by == user_id,
        CalendarSource.analysis_enabled.is_(True),
        CalendarEvent.content_status == "available",
        CalendarEvent.is_deleted.is_(False),
    )
    document_analysis_pending_count = await _count(
        db,
        select(func.count()).select_from(IngestionJob).where(
            job_scope,
            _memory_extraction_jobs(("queued", "running")),
        ),
    )
    analysis_pending_count = document_analysis_pending_count + sum(
        [
            await _count(
                db,
                select(func.count()).select_from(EmailMessage).join(
                    EmailSource, EmailSource.id == EmailMessage.email_source_id
                ).where(email_analysis_scope, EmailMessage.analysis_status == "not_requested"),
            ),
            await _count(
                db,
                select(func.count()).select_from(CalendarEvent).join(
                    CalendarSource, CalendarSource.id == CalendarEvent.calendar_source_id
                ).where(calendar_analysis_scope, CalendarEvent.analysis_status == "not_requested"),
            ),
        ]
    )
    document_analysis_failed_count = await _count(
        db,
        select(func.count()).select_from(IngestionJob).where(
            job_scope,
            _latest_failed_memory_jobs(),
        ),
    )
    analysis_failed_count = document_analysis_failed_count + sum(
        [
            await _count(
                db,
                select(func.count()).select_from(EmailMessage).join(
                    EmailSource, EmailSource.id == EmailMessage.email_source_id
                ).where(email_analysis_scope, EmailMessage.analysis_status == "failed"),
            ),
            await _count(
                db,
                select(func.count()).select_from(CalendarEvent).join(
                    CalendarSource, CalendarSource.id == CalendarEvent.calendar_source_id
                ).where(calendar_analysis_scope, CalendarEvent.analysis_status == "failed"),
            ),
        ]
    )

    memory_scope = and_(
        Memory.organization_id == organization_id,
        or_(
            and_(Memory.document_id.is_(None), Memory.created_by == user_id),
            visible_document,
        ),
    )
    candidate_count = await _count(
        db,
        select(func.count()).select_from(Memory).outerjoin(
            Document, Document.id == Memory.document_id
        ).where(memory_scope, Memory.status == "candidate"),
    )
    confirmed_count = await _count(
        db,
        select(func.count()).select_from(Memory).outerjoin(
            Document, Document.id == Memory.document_id
        ).where(memory_scope, Memory.status == "confirmed"),
    )

    settings = await db.scalar(
        select(OrganizationSettings).where(
            OrganizationSettings.organization_id == organization_id
        )
    )
    ai_reason = resolve_ai_capability(settings, provider_health=None).reason
    failed_count = parse_failed_count + index_failed_count + analysis_failed_count
    blocking_reason, recovery_action = derive_pipeline_block(
        source_count=source_count,
        parse_pending_count=parse_pending_count,
        index_pending_count=index_pending_count,
        analysis_pending_count=analysis_pending_count,
        candidate_count=candidate_count,
        confirmed_count=confirmed_count,
        failed_count=failed_count,
        ai_reason=ai_reason,
    )
    return MemoryPipelineStatus(
        source_count=source_count,
        parse_pending_count=parse_pending_count,
        index_pending_count=index_pending_count,
        analysis_pending_count=analysis_pending_count,
        candidate_count=candidate_count,
        confirmed_count=confirmed_count,
        parse_failed_count=parse_failed_count,
        index_failed_count=index_failed_count,
        analysis_failed_count=analysis_failed_count,
        failed_count=failed_count,
        blocking_reason=blocking_reason,
        recovery_action=recovery_action,
        ai_reason=ai_reason,
        checked_at=datetime.now(timezone.utc),
        last_activity_at=None,
    )
