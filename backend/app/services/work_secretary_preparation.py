from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from uuid import UUID

from sqlalchemy import select

from app.models.document import Document
from app.models.ingestion import IngestionJob
from app.schemas.work_secretary import (
    WorkSecretaryPreparationFailure,
    WorkSecretaryPreparationResponse,
)
from app.services.ai_policy import InvalidAIExecutionPolicy, load_ai_execution_policy
from app.services.document_access import document_access_condition
from app.services.document_processing import (
    document_processing_job_matches,
    ensure_document_processing_job,
)
from app.services.ingestion_service import enqueue_ingestion_job
from app.services.memory_extraction_service import (
    automatic_memory_extraction_enabled,
    ensure_memory_extraction_job,
    memory_extraction_failure_retryable,
    memory_extraction_job_matches,
)
from app.services.memory_pipeline_status import load_memory_pipeline_status


@dataclass(frozen=True)
class PreparationPlan:
    index_document_ids: tuple[UUID, ...]
    analysis_document_ids: tuple[UUID, ...]
    index_active_count: int
    index_failed_count: int
    analysis_active_count: int
    analysis_failed_count: int
    analysis_ready_count: int
    analysis_blocked_count: int


def plan_preparation(
    documents: list[Document],
    latest_jobs: dict[tuple[UUID, str], IngestionJob],
    *,
    ai_enabled: bool,
) -> PreparationPlan:
    index_ids: list[UUID] = []
    analysis_ids: list[UUID] = []
    index_active = 0
    index_failed = 0
    analysis_active = 0
    analysis_failed = 0
    analysis_ready = 0
    analysis_blocked = 0

    for document in documents:
        indexed = bool(document.is_processed and document.active_index_generation)
        if not indexed:
            job = latest_jobs.get((document.id, "document_process"))
            current = bool(job and document_processing_job_matches(document, job))
            if current and job.status in {"queued", "running"}:
                index_active += 1
            elif current and job.status == "failed":
                index_failed += 1
            else:
                index_ids.append(document.id)
            continue

        if not ai_enabled:
            analysis_blocked += 1
            continue
        job = latest_jobs.get((document.id, "memory_extract"))
        current = bool(job and memory_extraction_job_matches(document, job))
        if current and job.status in {"queued", "running"}:
            analysis_active += 1
        elif current and job.status == "failed":
            analysis_failed += 1
        elif current and job.status == "completed":
            analysis_ready += 1
        else:
            analysis_ids.append(document.id)

    return PreparationPlan(
        index_document_ids=tuple(index_ids),
        analysis_document_ids=tuple(analysis_ids),
        index_active_count=index_active,
        index_failed_count=index_failed,
        analysis_active_count=analysis_active,
        analysis_failed_count=analysis_failed,
        analysis_ready_count=analysis_ready,
        analysis_blocked_count=analysis_blocked,
    )


async def _load_preparation_inputs(
    db,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
) -> tuple[list[Document], dict[tuple[UUID, str], IngestionJob]]:
    documents = list(
        (
            await db.execute(
                select(Document)
                .where(
                    document_access_condition(organization_id, user_id, role),
                    Document.deleted_at.is_(None),
                    Document.content.is_not(None),
                )
                .order_by(Document.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    if not documents:
        return [], {}
    document_ids = [document.id for document in documents]
    jobs = list(
        (
            await db.execute(
                select(IngestionJob)
                .where(
                    IngestionJob.organization_id == organization_id,
                    IngestionJob.document_id.in_(document_ids),
                    IngestionJob.job_kind.in_(("document_process", "memory_extract")),
                )
                .order_by(
                    IngestionJob.created_at.desc(),
                    IngestionJob.attempt.desc(),
                )
            )
        )
        .scalars()
        .all()
    )
    latest: dict[tuple[UUID, str], IngestionJob] = {}
    for job in jobs:
        latest.setdefault((job.document_id, job.job_kind), job)
    return documents, latest


async def _ai_preparation_enabled(db, organization_id: UUID) -> bool:
    if not automatic_memory_extraction_enabled():
        return False
    try:
        return (await load_ai_execution_policy(db, organization_id)).mode != "disabled"
    except InvalidAIExecutionPolicy:
        return False


def _preparation_id(
    *,
    organization_id: UUID,
    user_id: UUID,
    documents: list[Document],
) -> str:
    payload = {
        "organization_id": str(organization_id),
        "user_id": str(user_id),
        "documents": sorted(
            (
                str(document.id),
                document.content_hash,
                document.version,
            )
            for document in documents
        ),
    }
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _preparation_failures(
    documents: list[Document],
    latest_jobs: dict[tuple[UUID, str], IngestionJob],
) -> list[WorkSecretaryPreparationFailure]:
    failures: list[WorkSecretaryPreparationFailure] = []
    for document in documents:
        for kind, stage, matcher in (
            ("document_process", "indexing", document_processing_job_matches),
            ("memory_extract", "analysis", memory_extraction_job_matches),
        ):
            job = latest_jobs.get((document.id, kind))
            if job is None or job.status != "failed" or not matcher(document, job):
                continue
            payload = dict(job.result or {})
            retryable = (
                memory_extraction_failure_retryable(job)
                if kind == "memory_extract"
                else job.attempt < job.max_attempts
            )
            failures.append(
                WorkSecretaryPreparationFailure(
                    document_id=document.id,
                    document_title=document.title,
                    stage=stage,
                    error_code=str(payload.get("error_code") or "processing_failed"),
                    retryable=retryable,
                )
            )
    return failures


async def _build_preparation_response(
    db,
    *,
    organization_id: UUID,
    user_id: UUID,
    documents: list[Document],
    latest_jobs: dict[tuple[UUID, str], IngestionJob],
    plan: PreparationPlan,
    scheduled_index_ids: list[UUID] | tuple[UUID, ...] = (),
    scheduled_analysis_ids: list[UUID] | tuple[UUID, ...] = (),
    role,
) -> WorkSecretaryPreparationResponse:
    pipeline = await load_memory_pipeline_status(
        db, organization_id, user_id, role
    )
    blockers: list[str] = []
    if not documents:
        blockers.append("no_documents")
    if plan.analysis_blocked_count:
        blockers.append("ai_disabled_or_invalid")
    if plan.index_failed_count:
        blockers.append("index_retry_required")
    if plan.analysis_failed_count:
        blockers.append("analysis_retry_required")

    if plan.index_failed_count or plan.analysis_failed_count:
        stage = "failed"
    elif scheduled_index_ids or plan.index_active_count or plan.index_document_ids:
        stage = "indexing"
    elif scheduled_analysis_ids or plan.analysis_active_count or plan.analysis_document_ids:
        stage = "analysis"
    elif pipeline.candidate_count:
        stage = "review_required"
    elif blockers:
        stage = "blocked"
    elif pipeline.confirmed_count:
        stage = "ready"
    else:
        blockers.append("no_confirmed_memory")
        stage = "blocked"

    return WorkSecretaryPreparationResponse(
        preparation_id=_preparation_id(
            organization_id=organization_id,
            user_id=user_id,
            documents=documents,
        ),
        stage=stage,
        document_count=len(documents),
        index_scheduled_count=len(scheduled_index_ids),
        index_active_count=plan.index_active_count,
        index_failed_count=plan.index_failed_count,
        analysis_scheduled_count=len(scheduled_analysis_ids),
        analysis_active_count=plan.analysis_active_count,
        analysis_failed_count=plan.analysis_failed_count,
        analysis_ready_count=plan.analysis_ready_count,
        review_required_count=pipeline.candidate_count,
        confirmed_memory_count=pipeline.confirmed_count,
        blockers=blockers,
        failures=_preparation_failures(documents, latest_jobs),
    )


async def inspect_work_secretary_preparation(
    db,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
) -> WorkSecretaryPreparationResponse:
    """Read the current preparation state without creating or retrying work."""

    documents, latest_jobs = await _load_preparation_inputs(
        db,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )
    plan = plan_preparation(
        documents,
        latest_jobs,
        ai_enabled=await _ai_preparation_enabled(db, organization_id),
    )
    return await _build_preparation_response(
        db,
        organization_id=organization_id,
        user_id=user_id,
        documents=documents,
        latest_jobs=latest_jobs,
        plan=plan,
        role=role,
    )


async def prepare_work_secretary(
    db,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    automatic: bool = False,
    max_new_jobs: int = 10,
) -> WorkSecretaryPreparationResponse:
    documents, latest_jobs = await _load_preparation_inputs(
        db,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )
    ai_enabled = await _ai_preparation_enabled(db, organization_id)
    if automatic:
        # Continuous inputs have their own source opt-in and identity checks.
        # Never bypass them by treating a canonical mail/event as a loose file.
        from app.models.email_source import EmailMessage
        from app.models.calendar_source import CalendarEvent
        from app.models.reminder_source import ReminderItem, ReminderSource
        from app.models.continuity import ContinuityAccount
        source_document_ids = set()
        for model in (EmailMessage, CalendarEvent, ReminderItem):
            source_document_ids.update((await db.execute(
                select(model.document_id).where(model.document_id.in_([item.id for item in documents]))
            )).scalars().all())
        # Reminder facts have no analysis status columns. Their opt-in documents
        # use the existing durable extraction jobs (including failure/retry state).
        permitted_reminders = set((await db.execute(
            select(ReminderItem.document_id).join(ReminderSource,
                ReminderSource.id == ReminderItem.reminder_source_id).join(ContinuityAccount,
                ContinuityAccount.id == ReminderSource.continuity_account_id).where(
                ReminderSource.organization_id == organization_id,
                ReminderSource.created_by == user_id, ReminderSource.analysis_enabled.is_(True),
                ReminderSource.sync_enabled.is_(True), ReminderSource.status == "connected",
                ContinuityAccount.status == "connected", ReminderItem.content_status.in_(("available", "completed")),
                ReminderItem.is_deleted.is_(False),
            )
        )).scalars().all())
        source_document_ids.difference_update(permitted_reminders)
        documents = [item for item in documents if item.id not in source_document_ids]
    plan = plan_preparation(documents, latest_jobs, ai_enabled=ai_enabled)
    documents_by_id = {document.id: document for document in documents}
    scheduled_index_ids: list[UUID] = []
    scheduled_analysis_ids: list[UUID] = []

    for document_id in plan.index_document_ids:
        if automatic and len(scheduled_index_ids) >= max_new_jobs:
            break
        job, created = await ensure_document_processing_job(
            db,
            document=documents_by_id[document_id],
            organization_id=organization_id,
            requested_by=user_id,
            operation="index",
            preserve_folder=True,
            preserve_tags=True,
            preserve_summary=True,
        )
        if created:
            if automatic:
                job.result = {**(job.result or {}), "automatic_local_only": True,
                              "automatic_reminder": document_id in permitted_reminders}
            scheduled_index_ids.append(job.id)

    for document_id in plan.analysis_document_ids:
        if automatic and len(scheduled_index_ids) + len(scheduled_analysis_ids) >= max_new_jobs:
            break
        job, created = await ensure_memory_extraction_job(
            db,
            document=documents_by_id[document_id],
            organization_id=organization_id,
            requested_by=user_id,
        )
        if created:
            if automatic:
                job.result = {**(job.result or {}), "automatic_local_only": True,
                              "automatic_reminder": document_id in permitted_reminders}
            scheduled_analysis_ids.append(job.id)

    if scheduled_index_ids or scheduled_analysis_ids:
        await db.commit()
    for job_id in (*scheduled_index_ids, *scheduled_analysis_ids):
        enqueue_ingestion_job(job_id)

    return await _build_preparation_response(
        db,
        organization_id=organization_id,
        user_id=user_id,
        documents=documents,
        latest_jobs=latest_jobs,
        plan=plan,
        scheduled_index_ids=scheduled_index_ids,
        scheduled_analysis_ids=scheduled_analysis_ids,
        role=role,
    )
