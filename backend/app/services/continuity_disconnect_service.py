"""Tenant-bound Stage E disconnect, retention, and bounded cleanup.

Local synchronization authority is cleared atomically before any provider
revoke. Potentially large imported evidence is never materialized as one Python
graph: preview is aggregate-only and delete cleanup advances in deterministic,
idempotent database batches.

Global lock order is split by the local-authority commit: disconnect owns
account -> source -> checkpoint/job only until authority is disabled. Cleanup
then locks one derivative/source-record batch at a time and finally Documents.
Task 6 may already own checkpoint -> EmailThreadState; thread rebuild therefore
never locks account/source, and disconnect never holds authority locks while it
waits for EmailThreadState cleanup.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Literal
from uuid import UUID, uuid4

from sqlalchemy import distinct, exists, func, or_, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.connectors.continuity_registry import get_continuity_provider
from app.database import async_session
from app.models.audit import KnowledgeAuditEvent
from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.continuity import (
    ContinuityAccount,
    ContinuitySyncCheckpoint,
    ContinuitySyncJob,
    ContinuityThread,
    ContinuityThreadItem,
    EmailAttachment,
    EmailThreadState,
)
from app.models.daily_action import DailyAction, DailyActionEvidence
from app.models.decision import Decision, DecisionEvidence
from app.models.document import Document
from app.models.email_source import EmailMessage, EmailSource
from app.models.memory import Memory, MemoryEvidence
from app.models.reminder_source import ReminderItem, ReminderSource
from app.services.continuity_oauth_service import credential_payload
from app.services.document_index import invalidate_document_index


RetentionPolicy = Literal["keep_imported", "delete_imported"]
CleanupStatus = Literal["pending", "running", "completed", "failed"]
ProviderRevokeStatus = Literal[
    "pending", "completed", "unsupported", "failed", "needs_user_action"
]
_ACTIVE_JOB_STATUSES = ("queued", "running", "partial")
_FORCE_ROLES = frozenset({"owner", "admin"})
_DELETE_BATCH_SIZE = 256
_CLEANUP_LEASE_SECONDS = 300
_CLEANUP_RETRY_SECONDS = 60
_REVOKE_STALE_SECONDS = 300
MICROSOFT_AUTHORIZATION_MANAGEMENT_URL = "https://myaccount.microsoft.com/consent"

logger = logging.getLogger("mdos.continuity.disconnect")


class ContinuityDisconnectNotFound(LookupError):
    """Hide accounts outside the actor's management boundary."""


class ContinuityCleanupLeaseLost(RuntimeError):
    """A newer restart/manual worker owns this cleanup generation."""


class ContinuityDisconnectActorMissing(RuntimeError):
    """Fail closed rather than misattribute a destructive cleanup."""


@dataclass(frozen=True)
class DisconnectPreview:
    source_documents: int
    candidate_memories: int
    confirmed_memories: int
    actions: int
    decisions: int
    continuity_items: int
    active_jobs: int


@dataclass(frozen=True)
class DisconnectResult:
    status: Literal["disconnected"]
    policy: RetentionPolicy
    cleanup_status: CleanupStatus
    cleanup_error_code: str | None
    provider_revoke_status: ProviderRevokeStatus
    provider_revoke_error_code: str | None
    preview: DisconnectPreview


@dataclass(frozen=True)
class DisconnectCleanupClaim:
    account_id: UUID
    organization_id: UUID
    actor_id: UUID
    worker_id: str
    fence: int
    account: Any


Clock = Callable[[], datetime]
CleanupHeartbeat = Callable[[], Awaitable[None]]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _clock(*, clock: Clock | None, fixed: datetime | None) -> Clock:
    if clock is not None:
        return clock
    if fixed is not None:
        tick = 0

        def fixed_clock() -> datetime:
            nonlocal tick
            value = fixed + timedelta(microseconds=tick)
            tick += 1
            return value

        return fixed_clock
    return _utcnow


def disconnect_cleanup_retryable(
    account: ContinuityAccount, *, now: datetime | None = None
) -> bool:
    if (
        account.status != "disconnected"
        or account.disconnect_policy != "delete_imported"
    ):
        return False
    status = account.disconnect_cleanup_status
    if status in {"pending", "failed"}:
        return True
    if status != "running":
        return False
    lease_expires_at = getattr(account, "disconnect_cleanup_lease_expires_at", None)
    current = now or _utcnow()
    return lease_expires_at is None or lease_expires_at <= current


def provider_authorization_management_url(
    account: ContinuityAccount,
) -> str | None:
    if account.provider != "microsoft_graph":
        return None
    if account.provider_revoke_status not in {
        "unsupported",
        "failed",
        "needs_user_action",
    }:
        return None
    return MICROSOFT_AUTHORIZATION_MANAGEMENT_URL


def _role_value(role: Any) -> str:
    value = getattr(role, "value", role)
    return str(value or "").casefold()


def _disconnect_requester(account: ContinuityAccount) -> UUID:
    requester = getattr(account, "disconnect_requested_by", None)
    if requester is None:
        raise ContinuityDisconnectActorMissing("disconnect_requester_missing")
    return requester


def _active_job_status_predicate():
    # Keep the statement's parameter shape fixed and avoid an expanding IN bind,
    # even though the status set itself is small and static.
    return or_(
        *(ContinuitySyncJob.status == status for status in _ACTIVE_JOB_STATUSES)
    )


def _assert_can_manage(
    account: ContinuityAccount, *, actor_id: UUID, actor_role: Any
) -> None:
    if account.created_by != actor_id and _role_value(actor_role) not in _FORCE_ROLES:
        raise ContinuityDisconnectNotFound("continuity_account_not_found")


async def _load_account(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    actor_role: Any,
    for_update: bool,
) -> ContinuityAccount:
    statement = select(ContinuityAccount).where(
        ContinuityAccount.id == account_id,
        ContinuityAccount.organization_id == organization_id,
    )
    if for_update:
        statement = statement.with_for_update()
    account = (await db.execute(statement)).scalar_one_or_none()
    if account is None:
        raise ContinuityDisconnectNotFound("continuity_account_not_found")
    _assert_can_manage(account, actor_id=actor_id, actor_role=actor_role)
    return account


def _email_source_ids(*, account_id: UUID, organization_id: UUID):
    return select(EmailSource.id).where(
        EmailSource.continuity_account_id == account_id,
        EmailSource.organization_id == organization_id,
    )


def _calendar_source_ids(*, account_id: UUID, organization_id: UUID):
    return select(CalendarSource.id).where(
        CalendarSource.continuity_account_id == account_id,
        CalendarSource.organization_id == organization_id,
    )


def _reminder_source_ids(*, account_id: UUID, organization_id: UUID):
    return select(ReminderSource.id).where(
        ReminderSource.continuity_account_id == account_id,
        ReminderSource.organization_id == organization_id,
    )


def _source_document_rows(*, account_id: UUID, organization_id: UUID):
    """Return a server-side union of document identities for one account."""

    email_sources = _email_source_ids(
        account_id=account_id, organization_id=organization_id
    )
    calendar_sources = _calendar_source_ids(
        account_id=account_id, organization_id=organization_id
    )
    reminder_sources = _reminder_source_ids(
        account_id=account_id, organization_id=organization_id
    )
    message_ids = select(EmailMessage.id).where(
        EmailMessage.email_source_id.in_(email_sources)
    )
    return union_all(
        select(EmailMessage.document_id.label("document_id")).where(
            EmailMessage.email_source_id.in_(email_sources),
            EmailMessage.document_id.is_not(None),
        ),
        select(EmailAttachment.document_id.label("document_id")).where(
            EmailAttachment.email_message_id.in_(message_ids),
            EmailAttachment.document_id.is_not(None),
        ),
        select(CalendarEvent.document_id.label("document_id")).where(
            CalendarEvent.calendar_source_id.in_(calendar_sources),
            CalendarEvent.document_id.is_not(None),
        ),
        select(ReminderItem.document_id.label("document_id")).where(
            ReminderItem.reminder_source_id.in_(reminder_sources),
            ReminderItem.document_id.is_not(None),
        ),
    ).subquery("continuity_source_documents")


def _current_source_document_ids(*, account_id: UUID, organization_id: UUID):
    source_documents = _source_document_rows(
        account_id=account_id, organization_id=organization_id
    )
    return select(Document.id).where(
        Document.organization_id == organization_id,
        Document.deleted_at.is_(None),
        Document.id.in_(select(source_documents.c.document_id)),
    )


def _disconnect_preview_statement(*, account_id: UUID, organization_id: UUID):
    """Build one aggregate-only query whose parameters do not grow with data."""

    current_documents = _current_source_document_ids(
        account_id=account_id, organization_id=organization_id
    ).cte("current_continuity_documents")
    current_ids = select(current_documents.c.id)
    memory_counts = (
        select(
            func.count(distinct(Memory.id))
            .filter(Memory.status == "candidate")
            .label("candidate_memories"),
            func.count(distinct(Memory.id))
            .filter(Memory.status == "confirmed")
            .label("confirmed_memories"),
        )
        .select_from(Memory)
        .join(MemoryEvidence, MemoryEvidence.memory_id == Memory.id)
        .where(
            Memory.organization_id == organization_id,
            MemoryEvidence.document_id.in_(current_ids),
        )
        .subquery("continuity_memory_counts")
    )
    action_count = (
        select(func.count(distinct(DailyAction.id)))
        .select_from(DailyAction)
        .join(DailyActionEvidence, DailyActionEvidence.action_id == DailyAction.id)
        .join(
            MemoryEvidence,
            MemoryEvidence.id == DailyActionEvidence.memory_evidence_id,
        )
        .where(
            DailyAction.organization_id == organization_id,
            MemoryEvidence.document_id.in_(current_ids),
        )
        .scalar_subquery()
    )
    decision_count = (
        select(func.count(distinct(DecisionEvidence.decision_id)))
        .select_from(DecisionEvidence)
        .join(Decision, Decision.id == DecisionEvidence.decision_id)
        .outerjoin(
            MemoryEvidence,
            MemoryEvidence.id == DecisionEvidence.memory_evidence_id,
        )
        .where(
            Decision.organization_id == organization_id,
            DecisionEvidence.detached_at.is_(None),
            or_(
                DecisionEvidence.document_id.in_(current_ids),
                MemoryEvidence.document_id.in_(current_ids),
            ),
        )
        .scalar_subquery()
    )
    continuity_item_count = (
        select(func.count(distinct(ContinuityThreadItem.id)))
        .select_from(ContinuityThreadItem)
        .join(ContinuityThread, ContinuityThread.id == ContinuityThreadItem.thread_id)
        .where(
            ContinuityThread.organization_id == organization_id,
            ContinuityThreadItem.document_id.in_(current_ids),
        )
        .scalar_subquery()
    )
    active_job_count = (
        select(func.count(ContinuitySyncJob.id))
        .where(
            ContinuitySyncJob.account_id == account_id,
            ContinuitySyncJob.organization_id == organization_id,
            _active_job_status_predicate(),
        )
        .scalar_subquery()
    )
    return select(
        select(func.count()).select_from(current_documents).scalar_subquery().label(
            "source_documents"
        ),
        memory_counts.c.candidate_memories,
        memory_counts.c.confirmed_memories,
        action_count.label("actions"),
        decision_count.label("decisions"),
        continuity_item_count.label("continuity_items"),
        active_job_count.label("active_jobs"),
    )


def _preview_from_row(row: Any) -> DisconnectPreview:
    mapping = getattr(row, "_mapping", row)
    if not hasattr(mapping, "get"):
        keys = (
            "source_documents",
            "candidate_memories",
            "confirmed_memories",
            "actions",
            "decisions",
            "continuity_items",
            "active_jobs",
        )
        mapping = dict(zip(keys, row, strict=True))
    return DisconnectPreview(
        source_documents=int(mapping.get("source_documents") or 0),
        candidate_memories=int(mapping.get("candidate_memories") or 0),
        confirmed_memories=int(mapping.get("confirmed_memories") or 0),
        actions=int(mapping.get("actions") or 0),
        decisions=int(mapping.get("decisions") or 0),
        continuity_items=int(mapping.get("continuity_items") or 0),
        active_jobs=int(mapping.get("active_jobs") or 0),
    )


async def _load_preview(
    db: AsyncSession, *, account_id: UUID, organization_id: UUID
) -> DisconnectPreview:
    row = (
        await db.execute(
            _disconnect_preview_statement(
                account_id=account_id, organization_id=organization_id
            )
        )
    ).one()
    return _preview_from_row(row)


async def preview_continuity_disconnect(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    actor_role: Any,
) -> DisconnectPreview:
    await _load_account(
        db,
        account_id=account_id,
        organization_id=organization_id,
        actor_id=actor_id,
        actor_role=actor_role,
        for_update=False,
    )
    return await _load_preview(
        db, account_id=account_id, organization_id=organization_id
    )


def _refresh_token(account: ContinuityAccount) -> str | None:
    if not account.credential:
        return None
    try:
        value = credential_payload(account).get("refresh_token")
    except Exception:
        return None
    return value if isinstance(value, str) and value else None


def _local_authority_statements(
    *, account_id: UUID, organization_id: UUID, now: datetime
) -> tuple[Any, Any, Any, Any, Any]:
    """Clear all local sync authority without loading source content rows."""

    email = (
        update(EmailSource)
        .where(
            EmailSource.continuity_account_id == account_id,
            EmailSource.organization_id == organization_id,
        )
        .values(
            sync_enabled=False,
            auto_sync=False,
            next_sync_at=None,
            status="disconnected",
            sync_cursor=None,
            imap_credential=None,
            smtp_credential=None,
            last_error=None,
        )
        .execution_options(synchronize_session=False)
    )
    calendar = (
        update(CalendarSource)
        .where(
            CalendarSource.continuity_account_id == account_id,
            CalendarSource.organization_id == organization_id,
        )
        .values(
            sync_enabled=False,
            auto_sync=False,
            next_sync_at=None,
            status="disconnected",
            caldav_credential=None,
            oauth_token=None,
            oauth_refresh_token=None,
            oauth_expires_at=None,
            last_error=None,
        )
        .execution_options(synchronize_session=False)
    )
    reminder = (
        update(ReminderSource)
        .where(
            ReminderSource.continuity_account_id == account_id,
            ReminderSource.organization_id == organization_id,
        )
        .values(
            sync_enabled=False,
            auto_sync=False,
            next_sync_at=None,
            status="disconnected",
            last_error=None,
        )
        .execution_options(synchronize_session=False)
    )
    checkpoints = (
        update(ContinuitySyncCheckpoint)
        .where(ContinuitySyncCheckpoint.account_id == account_id)
        .values(
            cursor=None,
            cursor_version=func.coalesce(ContinuitySyncCheckpoint.cursor_version, 0) + 1,
            last_error_code="account_disconnected",
        )
        .execution_options(synchronize_session=False)
    )
    jobs = (
        update(ContinuitySyncJob)
        .where(
            ContinuitySyncJob.account_id == account_id,
            ContinuitySyncJob.organization_id == organization_id,
            _active_job_status_predicate(),
        )
        .values(
            status="cancelled",
            lease_owner=None,
            lease_expires_at=None,
            lease_fence=func.coalesce(ContinuitySyncJob.lease_fence, 0) + 1,
            completed_at=now,
            error_summary="account_disconnected",
        )
        .execution_options(synchronize_session=False)
    )
    return email, calendar, reminder, checkpoints, jobs


def _bounded_ids(model: Any, conditions: tuple[Any, ...], batch_size: int):
    return (
        select(model.id)
        .where(*conditions)
        .order_by(model.id.asc())
        .limit(batch_size)
        .with_for_update()
    )


def _delete_imported_update_statements(
    *,
    account_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    now: datetime,
    batch_size: int = _DELETE_BATCH_SIZE,
) -> tuple[Any, ...]:
    """Build bounded, convergent cleanup updates with current-state CAS."""

    source_documents = _source_document_rows(
        account_id=account_id, organization_id=organization_id
    )
    source_ids = select(source_documents.c.document_id)
    email_sources = _email_source_ids(
        account_id=account_id, organization_id=organization_id
    )
    calendar_sources = _calendar_source_ids(
        account_id=account_id, organization_id=organization_id
    )
    reminder_sources = _reminder_source_ids(
        account_id=account_id, organization_id=organization_id
    )
    account_message_ids = select(EmailMessage.id).where(
        EmailMessage.email_source_id.in_(email_sources)
    )

    memory_affected = exists(
        select(MemoryEvidence.id).where(
            MemoryEvidence.memory_id == Memory.id,
            MemoryEvidence.document_id.in_(source_ids),
        )
    )
    memory_non_source = exists(
        select(MemoryEvidence.id).where(
            MemoryEvidence.memory_id == Memory.id,
            MemoryEvidence.document_id.not_in(source_ids),
        )
    )
    memory_conditions = (
        Memory.organization_id == organization_id,
        Memory.status == "candidate",
        memory_affected,
        ~memory_non_source,
    )
    memories = (
        update(Memory)
        .where(
            Memory.id.in_(_bounded_ids(Memory, memory_conditions, batch_size)),
            *memory_conditions,
        )
        .values(status="revoked")
        .execution_options(synchronize_session=False)
    )

    action_affected = exists(
        select(DailyActionEvidence.id)
        .join(
            MemoryEvidence,
            MemoryEvidence.id == DailyActionEvidence.memory_evidence_id,
        )
        .where(
            DailyActionEvidence.action_id == DailyAction.id,
            MemoryEvidence.document_id.in_(source_ids),
        )
    )
    action_non_source = exists(
        select(DailyActionEvidence.id)
        .join(
            MemoryEvidence,
            MemoryEvidence.id == DailyActionEvidence.memory_evidence_id,
        )
        .where(
            DailyActionEvidence.action_id == DailyAction.id,
            MemoryEvidence.document_id.not_in(source_ids),
        )
    )
    action_conditions = (
        DailyAction.organization_id == organization_id,
        DailyAction.status == "pending",
        action_affected,
        ~action_non_source,
    )
    actions = (
        update(DailyAction)
        .where(
            DailyAction.id.in_(
                _bounded_ids(DailyAction, action_conditions, batch_size)
            ),
            *action_conditions,
        )
        .values(status="dismissed")
        .execution_options(synchronize_session=False)
    )

    decision_in_org = exists(
        select(Decision.id).where(
            Decision.id == DecisionEvidence.decision_id,
            Decision.organization_id == organization_id,
        )
    )
    decision_memory_source = exists(
        select(MemoryEvidence.id).where(
            MemoryEvidence.id == DecisionEvidence.memory_evidence_id,
            MemoryEvidence.document_id.in_(source_ids),
        )
    )
    decision_memory_non_source = exists(
        select(MemoryEvidence.id).where(
            MemoryEvidence.id == DecisionEvidence.memory_evidence_id,
            MemoryEvidence.document_id.not_in(source_ids),
        )
    )
    decision_direct_non_source = (
        DecisionEvidence.document_id.is_not(None)
        & DecisionEvidence.document_id.not_in(source_ids)
    )
    decision_conditions = (
        decision_in_org,
        DecisionEvidence.detached_at.is_(None),
        or_(
            DecisionEvidence.document_id.in_(source_ids),
            decision_memory_source,
        ),
        ~decision_direct_non_source,
        ~decision_memory_non_source,
    )
    decisions = (
        update(DecisionEvidence)
        .where(
            DecisionEvidence.id.in_(
                _bounded_ids(DecisionEvidence, decision_conditions, batch_size)
            ),
            *decision_conditions,
        )
        .values(detached_at=now, detached_by=actor_id)
        .execution_options(synchronize_session=False)
    )

    message_conditions = (
        EmailMessage.email_source_id.in_(email_sources),
        or_(
            EmailMessage.is_deleted.is_(False),
            EmailMessage.content_status != "deleted",
            EmailMessage.deleted_at.is_(None),
        ),
    )
    messages = (
        update(EmailMessage)
        .where(
            EmailMessage.id.in_(
                _bounded_ids(EmailMessage, message_conditions, batch_size)
            ),
            *message_conditions,
        )
        .values(
            is_deleted=True,
            deleted_at=func.coalesce(EmailMessage.deleted_at, now),
            content_status="deleted",
        )
        .execution_options(synchronize_session=False)
    )

    event_conditions = (
        CalendarEvent.calendar_source_id.in_(calendar_sources),
        or_(
            CalendarEvent.is_deleted.is_(False),
            CalendarEvent.content_status != "deleted",
            CalendarEvent.deleted_at.is_(None),
        ),
    )
    events = (
        update(CalendarEvent)
        .where(
            CalendarEvent.id.in_(
                _bounded_ids(CalendarEvent, event_conditions, batch_size)
            ),
            *event_conditions,
        )
        .values(
            is_deleted=True,
            deleted_at=func.coalesce(CalendarEvent.deleted_at, now),
            content_status="deleted",
        )
        .execution_options(synchronize_session=False)
    )

    reminder_conditions = (
        ReminderItem.reminder_source_id.in_(reminder_sources),
        or_(
            ReminderItem.is_deleted.is_(False),
            ReminderItem.content_status != "deleted",
            ReminderItem.deleted_at.is_(None),
        ),
    )
    reminders = (
        update(ReminderItem)
        .where(
            ReminderItem.id.in_(
                _bounded_ids(ReminderItem, reminder_conditions, batch_size)
            ),
            *reminder_conditions,
        )
        .values(
            is_deleted=True,
            deleted_at=func.coalesce(ReminderItem.deleted_at, now),
            content_status="deleted",
        )
        .execution_options(synchronize_session=False)
    )

    attachment_conditions = (
        EmailAttachment.email_message_id.in_(account_message_ids),
        or_(
            EmailAttachment.status != "removed",
            EmailAttachment.last_error_code.is_distinct_from(
                "account_disconnected"
            ),
        ),
    )
    attachments = (
        update(EmailAttachment)
        .where(
            EmailAttachment.id.in_(
                _bounded_ids(EmailAttachment, attachment_conditions, batch_size)
            ),
            *attachment_conditions,
        )
        .values(status="removed", last_error_code="account_disconnected")
        .execution_options(synchronize_session=False)
    )

    thread_conditions = (
        EmailThreadState.email_source_id.in_(email_sources),
        or_(
            EmailThreadState.latest_message_id.is_not(None),
            EmailThreadState.latest_evidence_id.is_not(None),
            EmailThreadState.awaiting_party != "none",
            EmailThreadState.due_at.is_not(None),
        ),
    )
    threads = (
        update(EmailThreadState)
        .where(
            EmailThreadState.id.in_(
                _bounded_ids(EmailThreadState, thread_conditions, batch_size)
            ),
            *thread_conditions,
        )
        .values(
            latest_message_id=None,
            latest_evidence_id=None,
            awaiting_party="none",
            due_at=None,
            status_version=func.coalesce(EmailThreadState.status_version, 0) + 1,
        )
        .execution_options(synchronize_session=False)
    )
    return (
        memories,
        actions,
        decisions,
        messages,
        events,
        reminders,
        attachments,
        threads,
    )


def _document_delete_batch_statement(
    *, account_id: UUID, organization_id: UUID, batch_size: int = _DELETE_BATCH_SIZE
):
    source_documents = _source_document_rows(
        account_id=account_id, organization_id=organization_id
    )
    needs_update = or_(
        Document.deleted_at.is_(None),
        Document.active_index_generation.is_not(None),
        func.coalesce(Document.chunk_count, 0) != 0,
        Document.is_processed.is_(True),
        Document.tags.is_(None),
        Document.tags["source_read_only"].as_boolean().is_not(True),
        Document.tags["evidence_invalidated"].as_boolean().is_not(True),
    )
    return (
        select(Document)
        .options(
            load_only(
                Document.id,
                Document.deleted_at,
                Document.deleted_by,
                Document.deletion_reason,
                Document.tags,
                Document.active_index_generation,
                Document.chunk_count,
                Document.is_processed,
            )
        )
        .where(
            Document.organization_id == organization_id,
            Document.id.in_(select(source_documents.c.document_id)),
            needs_update,
        )
        .order_by(Document.id.asc())
        .limit(batch_size)
        .with_for_update()
    )


async def _run_delete_imported_cleanup(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    now: datetime,
    batch_size: int = _DELETE_BATCH_SIZE,
    before_commit: CleanupHeartbeat | None = None,
) -> None:
    """Converge account evidence in bounded commits after authority is gone."""

    for statement in _delete_imported_update_statements(
        account_id=account_id,
        organization_id=organization_id,
        actor_id=actor_id,
        now=now,
        batch_size=batch_size,
    ):
        while True:
            result = await db.execute(statement)
            if before_commit is not None:
                await before_commit()
            await db.commit()
            # A partial batch is not a proof of convergence: a concurrent
            # human CAS transition may reduce rowcount after selection. Always
            # finish with a non-skipping zero sweep.
            if int(result.rowcount or 0) == 0:
                break

    while True:
        documents = list(
            (
                await db.execute(
                    _document_delete_batch_statement(
                        account_id=account_id,
                        organization_id=organization_id,
                        batch_size=batch_size,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not documents:
            break
        for document in documents:
            if document.deleted_at is None:
                document.deleted_at = now
                document.deleted_by = actor_id
                document.deletion_reason = "continuity_account_disconnected"
            invalidate_document_index(document)
            document.tags = {
                **(document.tags or {}),
                "source_read_only": True,
                "evidence_invalidated": True,
            }
        if before_commit is not None:
            await before_commit()
        await db.commit()


def _disconnect_cleanup_claim_statement(
    *,
    now: datetime,
    retry_before: datetime,
    account_id: UUID | None = None,
):
    claimable = or_(
        ContinuityAccount.disconnect_cleanup_status == "pending",
        (
            (ContinuityAccount.disconnect_cleanup_status == "failed")
            & or_(
                ContinuityAccount.disconnect_cleanup_heartbeat_at.is_(None),
                ContinuityAccount.disconnect_cleanup_heartbeat_at <= retry_before,
            )
        ),
        (
            (ContinuityAccount.disconnect_cleanup_status == "running")
            & or_(
                ContinuityAccount.disconnect_cleanup_lease_expires_at.is_(None),
                ContinuityAccount.disconnect_cleanup_lease_expires_at <= now,
            )
        ),
    )
    statement = (
        select(ContinuityAccount)
        .where(
            ContinuityAccount.status == "disconnected",
            ContinuityAccount.disconnect_policy == "delete_imported",
            claimable,
        )
        .order_by(
            ContinuityAccount.disconnected_at.asc().nullsfirst(),
            ContinuityAccount.id.asc(),
        )
        .limit(1)
        .with_for_update()
    )
    if account_id is not None:
        statement = statement.where(ContinuityAccount.id == account_id)
    return statement


def _account_cleanup_claimable(
    account: ContinuityAccount,
    *,
    now: datetime,
    retry_before: datetime,
    manual: bool,
) -> bool:
    if (
        account.status != "disconnected"
        or account.disconnect_policy != "delete_imported"
    ):
        return False
    status = account.disconnect_cleanup_status
    if status == "pending":
        return True
    if status == "failed":
        heartbeat = getattr(account, "disconnect_cleanup_heartbeat_at", None)
        return manual or heartbeat is None or heartbeat <= retry_before
    if status != "running":
        return False
    lease_expires = getattr(account, "disconnect_cleanup_lease_expires_at", None)
    return lease_expires is None or lease_expires <= now


def _claim_locked_cleanup_account(
    account: ContinuityAccount,
    *,
    worker_id: str,
    now: datetime,
    lease_seconds: int,
) -> DisconnectCleanupClaim:
    requester_id = _disconnect_requester(account)
    fence = int(getattr(account, "disconnect_cleanup_fence", 0) or 0) + 1
    account.disconnect_cleanup_status = "running"
    account.disconnect_cleanup_started_at = account.disconnect_cleanup_started_at or now
    account.disconnect_cleanup_completed_at = None
    account.disconnect_cleanup_error_code = None
    account.disconnect_cleanup_lease_owner = worker_id
    account.disconnect_cleanup_lease_expires_at = now + timedelta(
        seconds=max(30, lease_seconds)
    )
    account.disconnect_cleanup_heartbeat_at = now
    account.disconnect_cleanup_fence = fence
    return DisconnectCleanupClaim(
        account_id=account.id,
        organization_id=account.organization_id,
        actor_id=requester_id,
        worker_id=worker_id,
        fence=fence,
        account=account,
    )


async def claim_continuity_disconnect_cleanup(
    db: AsyncSession,
    *,
    worker_id: str,
    now: datetime,
    lease_seconds: int = _CLEANUP_LEASE_SECONDS,
    retry_seconds: int = _CLEANUP_RETRY_SECONDS,
    account_id: UUID | None = None,
    manual: bool = False,
) -> DisconnectCleanupClaim | None:
    retry_before = now - timedelta(seconds=max(1, retry_seconds))
    statement = _disconnect_cleanup_claim_statement(
        now=now,
        retry_before=retry_before,
        account_id=account_id,
    )
    account = (await db.execute(statement)).scalar_one_or_none()
    if account is None or not _account_cleanup_claimable(
        account,
        now=now,
        retry_before=retry_before,
        manual=manual,
    ):
        await db.rollback()
        return None
    claim = _claim_locked_cleanup_account(
        account,
        worker_id=worker_id,
        now=now,
        lease_seconds=lease_seconds,
    )
    await db.commit()
    return claim


async def _renew_continuity_disconnect_cleanup(
    db: AsyncSession,
    *,
    claim: DisconnectCleanupClaim,
    now: datetime,
    lease_seconds: int,
) -> None:
    expires_at = now + timedelta(seconds=max(30, lease_seconds))
    result = await db.execute(
        update(ContinuityAccount)
        .where(
            ContinuityAccount.id == claim.account_id,
            ContinuityAccount.organization_id == claim.organization_id,
            ContinuityAccount.status == "disconnected",
            ContinuityAccount.disconnect_cleanup_status == "running",
            ContinuityAccount.disconnect_cleanup_lease_owner == claim.worker_id,
            ContinuityAccount.disconnect_cleanup_fence == claim.fence,
            ContinuityAccount.disconnect_cleanup_lease_expires_at > now,
        )
        .values(
            disconnect_cleanup_heartbeat_at=now,
            disconnect_cleanup_lease_expires_at=expires_at,
        )
        .execution_options(synchronize_session=False)
    )
    if int(result.rowcount or 0) != 1:
        await db.rollback()
        raise ContinuityCleanupLeaseLost("disconnect_cleanup_lease_lost")
    claim.account.disconnect_cleanup_heartbeat_at = now
    claim.account.disconnect_cleanup_lease_expires_at = expires_at


async def _finish_continuity_disconnect_cleanup(
    db: AsyncSession,
    *,
    claim: DisconnectCleanupClaim,
    status: Literal["completed", "failed"],
    now: datetime,
) -> None:
    error_code = None if status == "completed" else "cleanup_failed"
    result = await db.execute(
        update(ContinuityAccount)
        .where(
            ContinuityAccount.id == claim.account_id,
            ContinuityAccount.organization_id == claim.organization_id,
            ContinuityAccount.disconnect_cleanup_status == "running",
            ContinuityAccount.disconnect_cleanup_lease_owner == claim.worker_id,
            ContinuityAccount.disconnect_cleanup_fence == claim.fence,
            ContinuityAccount.disconnect_cleanup_lease_expires_at > now,
        )
        .values(
            disconnect_cleanup_status=status,
            disconnect_cleanup_completed_at=now if status == "completed" else None,
            disconnect_cleanup_error_code=error_code,
            disconnect_cleanup_heartbeat_at=now,
            disconnect_cleanup_lease_owner=None,
            disconnect_cleanup_lease_expires_at=None,
        )
        .execution_options(synchronize_session=False)
    )
    if int(result.rowcount or 0) != 1:
        await db.rollback()
        raise ContinuityCleanupLeaseLost("disconnect_cleanup_lease_lost")
    account = claim.account
    account.disconnect_cleanup_status = status
    account.disconnect_cleanup_completed_at = now if status == "completed" else None
    account.disconnect_cleanup_error_code = error_code
    account.disconnect_cleanup_heartbeat_at = now
    account.disconnect_cleanup_lease_owner = None
    account.disconnect_cleanup_lease_expires_at = None
    db.add(
        _audit(
            account=account,
            actor_id=claim.actor_id,
            action=(
                "continuity_account.cleanup_completed"
                if status == "completed"
                else "continuity_account.cleanup_failed"
            ),
            payload={
                "policy": "delete_imported",
                "cleanup_status": status,
                **({"error_code": error_code} if error_code else {}),
            },
        )
    )
    await db.commit()


async def run_claimed_continuity_disconnect_cleanup(
    db: AsyncSession,
    *,
    claim: DisconnectCleanupClaim,
    clock: Clock = _utcnow,
    lease_seconds: int = _CLEANUP_LEASE_SECONDS,
) -> CleanupStatus:
    async def heartbeat() -> None:
        await _renew_continuity_disconnect_cleanup(
            db,
            claim=claim,
            now=clock(),
            lease_seconds=lease_seconds,
        )

    try:
        await _run_delete_imported_cleanup(
            db,
            account_id=claim.account_id,
            organization_id=claim.organization_id,
            actor_id=claim.actor_id,
            now=clock(),
            before_commit=heartbeat,
        )
    except asyncio.CancelledError:
        await db.rollback()
        # Keep the running lease intact. A restart can reclaim it only after the
        # bounded expiry, so cancellation never creates a concurrent cleanup.
        raise
    except ContinuityCleanupLeaseLost:
        raise
    except Exception:
        await db.rollback()
        await _finish_continuity_disconnect_cleanup(
            db,
            claim=claim,
            status="failed",
            now=clock(),
        )
        return "failed"
    await _finish_continuity_disconnect_cleanup(
        db,
        claim=claim,
        status="completed",
        now=clock(),
    )
    return "completed"


def _stale_pending_revoke_statement(*, stale_before: datetime):
    attempted_or_disconnected = func.coalesce(
        ContinuityAccount.provider_revoke_attempted_at,
        ContinuityAccount.disconnected_at,
        ContinuityAccount.created_at,
    )
    return (
        select(ContinuityAccount)
        .where(
            ContinuityAccount.status == "disconnected",
            ContinuityAccount.credential.is_(None),
            ContinuityAccount.provider_revoke_status == "pending",
            ContinuityAccount.disconnect_cleanup_status.in_(("completed", "failed")),
            attempted_or_disconnected <= stale_before,
        )
        .order_by(attempted_or_disconnected.asc(), ContinuityAccount.id.asc())
        .limit(1)
        .with_for_update()
    )


async def recover_stale_disconnect_revoke(
    db: AsyncSession,
    *,
    now: datetime,
    stale_seconds: int = _REVOKE_STALE_SECONDS,
) -> int:
    account = (
        await db.execute(
            _stale_pending_revoke_statement(
                stale_before=now - timedelta(seconds=max(1, stale_seconds))
            )
        )
    ).scalar_one_or_none()
    if account is None:
        await db.rollback()
        return 0
    # Credentials were deliberately destroyed before cleanup. After a restart
    # there is no secret to replay, so recovery must never fabricate remote
    # success or invoke the provider with an empty token.
    local_provider = account.provider == "macos_local"
    account.provider_revoke_status = (
        "unsupported" if local_provider else "needs_user_action"
    )
    account.provider_revoke_attempted_at = account.provider_revoke_attempted_at or now
    account.provider_revoke_completed_at = now
    account.provider_revoke_error_code = (
        None if local_provider else "revoke_requires_user_action"
    )
    requester_id = _disconnect_requester(account)
    db.add(
        _audit(
            account=account,
            actor_id=requester_id,
            action="continuity_account.provider_revoke",
            payload={
                "provider_revoke_status": account.provider_revoke_status,
                "error_code": account.provider_revoke_error_code,
            },
        )
    )
    await db.commit()
    return 1


async def resume_continuity_disconnect_cleanup(
    *,
    worker_id: str = "continuity-disconnect-recovery",
    max_accounts: int = 1,
    session_factory=async_session,
    clock: Clock = _utcnow,
) -> int:
    recovered = 0
    for _ in range(max(0, max_accounts)):
        async with session_factory() as db:
            claim = await claim_continuity_disconnect_cleanup(
                db,
                worker_id=worker_id,
                now=clock(),
            )
            if claim is None:
                break
            try:
                await run_claimed_continuity_disconnect_cleanup(
                    db,
                    claim=claim,
                    clock=clock,
                )
            except asyncio.CancelledError:
                raise
            except ContinuityCleanupLeaseLost:
                continue
            except Exception:
                logger.exception(
                    "continuity_disconnect_cleanup_recovery_failed account_id=%s",
                    claim.account_id,
                )
            recovered += 1
    async with session_factory() as db:
        recovered += await recover_stale_disconnect_revoke(db, now=clock())
    return recovered


async def continuity_disconnect_recovery_loop(
    *,
    poll_seconds: float = 30.0,
    session_factory=async_session,
) -> None:
    worker_id = f"continuity-disconnect-{uuid4()}"
    while True:
        try:
            recovered = await resume_continuity_disconnect_cleanup(
                worker_id=worker_id,
                max_accounts=1,
                session_factory=session_factory,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("continuity_disconnect_recovery_loop_failed")
            recovered = 0
        await asyncio.sleep(0 if recovered else max(0.1, poll_seconds))


def _audit(
    *, account: ContinuityAccount, actor_id: UUID, action: str, payload: dict[str, Any]
) -> KnowledgeAuditEvent:
    return KnowledgeAuditEvent(
        organization_id=account.organization_id,
        actor_id=actor_id,
        action=action,
        detail=None,
        payload={"account_id": str(account.id), **payload},
    )


async def _attempt_provider_revoke(
    db: AsyncSession,
    *,
    account: ContinuityAccount,
    actor_id: UUID,
    actor_role: Any,
    refresh_token: str | None,
    clock: Clock,
) -> None:
    account = await _load_account(
        db,
        account_id=account.id,
        organization_id=account.organization_id,
        actor_id=actor_id,
        actor_role=actor_role,
        for_update=True,
    )
    if account.provider_revoke_status != "pending":
        return
    requester_id = _disconnect_requester(account)
    attempted_at = clock()
    account.provider_revoke_attempted_at = attempted_at
    # This marker distinguishes a live request from a restart orphan. If the
    # process dies after this commit, the recovery loop waits for staleness and
    # then reports that a new user-managed provider action is required.
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        return

    revoke_status: ProviderRevokeStatus
    revoke_error_code: str | None = None
    if account.provider == "macos_local":
        revoke_status = "unsupported"
    elif refresh_token is None:
        revoke_status = "needs_user_action"
        revoke_error_code = "revoke_requires_user_action"
    else:
        try:
            provider = get_continuity_provider(account.provider)
            provider_result = await provider.revoke_if_supported(refresh_token)
            if not provider_result.supported:
                revoke_status = "unsupported"
            elif provider_result.revoked:
                revoke_status = "completed"
            else:
                revoke_status = "failed"
                revoke_error_code = "provider_revoke_failed"
        except Exception:
            revoke_status = "failed"
            revoke_error_code = "provider_revoke_failed"
    account = await _load_account(
        db,
        account_id=account.id,
        organization_id=account.organization_id,
        actor_id=actor_id,
        actor_role=actor_role,
        for_update=True,
    )
    if (
        account.provider_revoke_status != "pending"
        or account.provider_revoke_attempted_at != attempted_at
    ):
        return
    account.provider_revoke_status = revoke_status
    account.provider_revoke_completed_at = clock()
    account.provider_revoke_error_code = revoke_error_code
    db.add(
        _audit(
            account=account,
            actor_id=requester_id,
            action="continuity_account.provider_revoke",
            payload={
                "provider_revoke_status": revoke_status,
                "error_code": revoke_error_code,
            },
        )
    )
    try:
        await db.commit()
    except Exception:
        try:
            await db.rollback()
        except Exception:
            pass


async def disconnect_continuity_account(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    actor_role: Any,
    policy: RetentionPolicy,
    now: datetime | None = None,
    clock: Clock | None = None,
) -> DisconnectResult:
    if policy not in ("keep_imported", "delete_imported"):
        raise ValueError("invalid_retention_policy")
    lifecycle_clock = _clock(clock=clock, fixed=now)
    authority_time = lifecycle_clock()
    account = await _load_account(
        db,
        account_id=account_id,
        organization_id=organization_id,
        actor_id=actor_id,
        actor_role=actor_role,
        for_update=True,
    )
    if account.disconnect_policy is not None and account.disconnect_policy != policy:
        raise ValueError("disconnect_policy_conflict")
    preview = await _load_preview(
        db, account_id=account_id, organization_id=organization_id
    )
    first_lifecycle_write = account.disconnect_policy is None
    authority_needs_clearing = (
        account.status != "disconnected"
        or account.credential is not None
        or account.credential_expires_at is not None
    )
    refresh_token = _refresh_token(account) if authority_needs_clearing else None

    if first_lifecycle_write:
        account.disconnect_policy = policy
        account.disconnect_requested_by = actor_id
        account.disconnect_cleanup_status = (
            "pending" if policy == "delete_imported" else "completed"
        )
        account.disconnect_cleanup_started_at = (
            None if policy == "delete_imported" else authority_time
        )
        account.disconnect_cleanup_completed_at = (
            None if policy == "delete_imported" else authority_time
        )
        account.disconnect_cleanup_error_code = None
        account.disconnect_cleanup_lease_owner = None
        account.disconnect_cleanup_lease_expires_at = None
        account.disconnect_cleanup_heartbeat_at = None
        account.disconnect_cleanup_fence = int(
            getattr(account, "disconnect_cleanup_fence", 0) or 0
        )
        account.provider_revoke_status = "pending"
        account.provider_revoke_attempted_at = None
        account.provider_revoke_completed_at = None
        account.provider_revoke_error_code = None

    if first_lifecycle_write or authority_needs_clearing:
        account.credential = None
        account.credential_expires_at = None
        account.status = "disconnected"
        account.last_error_code = None
        account.disconnected_at = account.disconnected_at or authority_time
        if authority_needs_clearing:
            for statement in _local_authority_statements(
                account_id=account_id,
                organization_id=organization_id,
                now=authority_time,
            ):
                await db.execute(statement)
        db.add(
            _audit(
                account=account,
                actor_id=actor_id,
                action="continuity_account.disconnected",
                payload={
                    "policy": policy,
                    "source_documents": preview.source_documents,
                    "candidate_memories": preview.candidate_memories,
                    "confirmed_memories": preview.confirmed_memories,
                    "actions": preview.actions,
                    "decisions": preview.decisions,
                    "continuity_items": preview.continuity_items,
                    "cancelled_jobs": preview.active_jobs,
                    "cleanup_status": account.disconnect_cleanup_status,
                    "provider_revoke_status": account.provider_revoke_status,
                },
            )
        )
        await db.commit()

    cancelled = False
    try:
        if policy == "delete_imported" and account.disconnect_cleanup_status != "completed":
            # Re-lock after the authority commit. A live recovery worker keeps
            # its non-expired lease; a failed/pending/stale generation can be
            # manually reclaimed immediately under a new fence.
            account = await _load_account(
                db,
                account_id=account_id,
                organization_id=organization_id,
                actor_id=actor_id,
                actor_role=actor_role,
                for_update=True,
            )
            claim_time = lifecycle_clock()
            if _account_cleanup_claimable(
                account,
                now=claim_time,
                retry_before=claim_time,
                manual=True,
            ):
                claim = _claim_locked_cleanup_account(
                    account,
                    worker_id=f"disconnect-request-{uuid4()}",
                    now=claim_time,
                    lease_seconds=_CLEANUP_LEASE_SECONDS,
                )
                await db.commit()
                try:
                    await run_claimed_continuity_disconnect_cleanup(
                        db,
                        claim=claim,
                        clock=lifecycle_clock,
                    )
                except ContinuityCleanupLeaseLost:
                    await db.rollback()
    except asyncio.CancelledError:
        cancelled = True
        raise
    finally:
        if not cancelled:
            await _attempt_provider_revoke(
                db,
                account=account,
                actor_id=actor_id,
                actor_role=actor_role,
                refresh_token=refresh_token,
                clock=lifecycle_clock,
            )
    return DisconnectResult(
        status="disconnected",
        policy=policy,
        cleanup_status=account.disconnect_cleanup_status or "failed",
        cleanup_error_code=account.disconnect_cleanup_error_code,
        provider_revoke_status=account.provider_revoke_status or "failed",
        provider_revoke_error_code=account.provider_revoke_error_code,
        preview=preview,
    )
