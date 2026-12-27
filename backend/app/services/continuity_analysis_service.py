"""Evidence-backed, explicitly requested analysis for Stage E sources."""

from __future__ import annotations

import logging
import traceback
from hashlib import sha256
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import UUID, uuid4

import httpx

from sqlalchemy import String, and_, cast, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.continuity import ContinuityAccount, ContinuityThread
from app.models.document import Document
from app.models.email_source import EmailMessage, EmailSource
from app.models.memory import Memory
from app.models.organization import OrganizationMember
from app.models.reminder_source import ReminderItem, ReminderSource
from app.services.ai_policy import (
    AIProviderError,
    AIProviderRequestFailed,
    CloudExportForbidden,
    effective_document_content_policy,
    load_ai_execution_policy,
    require_cloud_export_allowed,
)
from app.services.ai_service import AIService
from app.services.continuity_thread_service import ensure_analysis_continuity_candidate
from app.services.document_access import document_access_condition
from app.services.memory_extraction_service import (
    MemoryExtractionDocumentNotFound,
    MemoryExtractionSource,
    memory_extraction_source_from_document,
    persist_memory_extraction_draft,
    prepare_memory_extraction,
)

logger = logging.getLogger("mdos.continuity_analysis")

_RETRY_METADATA_KEY = "continuity_analysis_retry"
_RETRY_DELAYS = (60, 300)  # Initial attempt plus at most two automatic retries.
_ANALYSIS_LEASE_KEY = "continuity_analysis_lease"
_ANALYSIS_LEASE_SECONDS = 1800


def _retry_identity(kind: str, target: Any) -> str:
    doc = target.document
    identity = (kind, target.record.id, _record_identity(kind, target.record),
                doc.id, doc.version, doc.content_hash, doc.active_index_generation)
    return sha256(repr(identity).encode("utf-8")).hexdigest()


def _retry_state(document: Any) -> dict:
    metadata = getattr(document, "metadata_", None)
    state = metadata.get(_RETRY_METADATA_KEY) if isinstance(metadata, dict) else None
    return state if isinstance(state, dict) else {}


def _automatic_analysis_due(kind: str, target: Any) -> bool:
    status = getattr(target.record, "analysis_status", "not_requested")
    if status == "not_requested":
        return True
    state = _retry_state(target.document)
    if (status != "failed"
            or target.record.analysis_error_code != "analysis_provider_failed"
            or type(state.get("attempts")) is not int
            or state["attempts"] not in (1, 2)
            or state.get("identity") != _retry_identity(kind, target)):
        return False
    try:
        due = datetime.fromisoformat(state["next_attempt_at"])
        return due.tzinfo is not None and due <= datetime.now(timezone.utc)
    except (KeyError, TypeError, ValueError):
        return False


def automatic_analysis_selection(model: Any, *, now: datetime):
    """Filter due failures in SQL so exhausted rows cannot starve fresh work.

    JSON text comparisons never cast untrusted metadata to numbers/timestamps;
    the analyzer revalidates its typed state and exact evidence identity.
    """
    state = Document.metadata_[_RETRY_METADATA_KEY]
    return or_(model.analysis_status == "not_requested", and_(
        model.analysis_status == "failed",
        model.analysis_error_code == "analysis_provider_failed",
        cast(state["attempts"].as_string(), String).in_(("1", "2")),
        state["next_attempt_at"].as_string() <= now.isoformat(),
    ))


def _recoverable_provider_failure(exc: BaseException) -> bool:
    # Provider wrappers preserve __cause__. Do not classify by private error
    # messages or retry generic model/configuration/evidence-validation errors.
    for _ in range(8):
        if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError)):
            return True
        if isinstance(exc, httpx.HTTPStatusError):
            return exc.response.status_code in {429, 502, 503, 504}
        if not isinstance(exc, AIProviderError) or exc.__cause__ is None:
            return False
        exc = exc.__cause__
    return False


def _update_retry_state(target: Any, *, kind: str, recoverable: bool, reserved: bool = False) -> None:
    metadata = dict(getattr(target.document, "metadata_", None) or {})
    previous = _retry_state(target.document)
    metadata.pop(_RETRY_METADATA_KEY, None)
    if recoverable:
        identity = _retry_identity(kind, target)
        prior_attempts = previous.get("attempts", 0)
        if reserved and (previous.get("identity") != identity
                or type(prior_attempts) is not int or prior_attempts not in (1, 2, 3)):
            raise ContinuityAnalysisConflict("analysis_retry_state_changed")
        if ((not reserved and getattr(target.record, "analysis_status", None) == "not_requested")
                or previous.get("identity") != identity or type(prior_attempts) is not int):
            prior_attempts = 0
        attempts = min(max(prior_attempts, 0) + (0 if reserved else 1), 3)
        metadata[_RETRY_METADATA_KEY] = {
            "identity": identity,
            "attempts": attempts,
            "next_attempt_at": (
                (datetime.now(timezone.utc) + timedelta(seconds=_RETRY_DELAYS[attempts - 1])).isoformat()
                if attempts <= len(_RETRY_DELAYS) else None
            ),
        }
    target.document.metadata_ = metadata


def _log_unexpected_analysis_error(
    *, source_kind: str, phase: str, record_id: UUID, exc: BaseException
) -> None:
    """Preserve legacy diagnostics except for private reminder source failures."""

    legacy_events = {
        "status": "continuity_analysis_status_failed source=%s",
        "policy": "continuity_analysis_policy_failed source=%s",
        "provider": "continuity_analysis_failed source=%s",
        "persist": "continuity_analysis_persist_failed source=%s",
    }
    if source_kind != "reminder":
        logger.exception(legacy_events[phase], record_id)
        return
    frames = traceback.extract_tb(exc.__traceback__)
    if frames:
        frame = frames[-1]
        callsite = f"{Path(frame.filename).name}:{frame.name}:{frame.lineno}"
    else:
        callsite = "unknown:unknown:0"
    logger.error(
        "continuity_reminder_analysis_failed phase=%s source=%s "
        "exception_type=%s callsite=%s",
        phase,
        record_id,
        type(exc).__name__,
        callsite,
    )


class ContinuityAnalysisNotFound(LookupError):
    """The source is missing or outside the caller's tenant and ACL."""


class ContinuityAnalysisConflict(RuntimeError):
    """The source exists but is no longer the captured evidence identity."""


@dataclass(frozen=True)
class AnalysisTarget:
    record: EmailMessage | CalendarEvent | Any
    document: Document
    account: ContinuityAccount | Any
    owner_membership: OrganizationMember | Any
    source: Any | None = None


@dataclass(frozen=True)
class AnalysisSnapshot:
    source_kind: str
    record_id: UUID
    organization_id: UUID
    creator_id: UUID
    role: Any
    document: MemoryExtractionSource
    record_identity: tuple[Any, ...]
    title: str
    occurred_at: datetime | None
    lease_owner: str | None = None


@dataclass(frozen=True)
class ContinuityAnalysisResult:
    status: str
    memories: tuple[Memory | Any, ...] = ()
    error_code: str | None = None
    continuity_thread_id: UUID | None = None


TargetLoader = Callable[..., Awaitable[AnalysisTarget]]


def analysis_target_is_available(
    *, record: Any, document: Any, account: Any, source: Any | None = None
) -> bool:
    return bool(
        getattr(account, "status", None) == "connected"
        and (
            source is None
            or (
                getattr(source, "status", None) == "connected"
                and bool(getattr(source, "sync_enabled", False))
                and bool(getattr(source, "source_read_only", True))
            )
        )
        and getattr(document, "deleted_at", None) is None
        and not bool(getattr(record, "is_deleted", False))
        and getattr(record, "content_status", None) in {"available", "completed"}
        and bool(getattr(record, "source_read_only", True))
        and getattr(record, "document_id", None) == getattr(document, "id", None)
    )


def _unavailable_code(target: AnalysisTarget) -> str:
    if getattr(target.account, "status", None) != "connected":
        return "account_disconnected"
    if target.source is not None and (
        getattr(target.source, "status", None) != "connected"
        or not bool(getattr(target.source, "sync_enabled", False))
        or not bool(getattr(target.source, "source_read_only", True))
    ):
        return "source_unavailable"
    if getattr(target.document, "deleted_at", None) is not None or bool(
        getattr(target.record, "is_deleted", False)
    ):
        return "source_deleted"
    if getattr(target.record, "content_status", None) != "available":
        return "source_content_unavailable"
    return "source_document_unavailable"


def _record_identity(kind: str, record: Any) -> tuple[Any, ...]:
    common = (
        getattr(record, "document_id", None), getattr(record, "content_status", None),
        bool(getattr(record, "is_deleted", False)), getattr(record, "deleted_at", None),
        getattr(record, "scope_excluded_at", None), getattr(record, "provider_etag", None),
        getattr(record, "provider_updated_at", None),
    )
    if kind == "email":
        specific = (
            getattr(record, "body_hash", None),
            getattr(record, "change_key", None),
        )
    elif kind == "reminder":
        specific = (
            getattr(record, "reminder_source_id", None),
            getattr(record, "provider_item_id", None),
            getattr(record, "provider_version", None),
            getattr(record, "content_hash", None),
            getattr(record, "generation", None),
            bool(getattr(record, "source_read_only", False)),
            bool(getattr(record, "is_completed", False)),
        )
    else:
        specific = (getattr(record, "status", None),)
    return common + specific


def _safe_reminder_extraction_source(
    source: MemoryExtractionSource,
    record: Any,
) -> MemoryExtractionSource:
    """Remove the opaque native locator while retaining normalized Markdown."""

    marker = "\n## 来源定位符\n"
    safe_content = source.content
    if marker in safe_content:
        safe_content = safe_content.split(marker, 1)[0].rstrip() + "\n"
    locator = getattr(record, "provider_locator", None)
    if isinstance(locator, str) and locator and locator in safe_content:
        raise ContinuityAnalysisConflict("analysis_source_unsafe")
    return MemoryExtractionSource(
        id=source.id,
        organization_id=source.organization_id,
        title=source.title,
        content=safe_content,
        version=source.version,
        # Persistence is fenced by the full current Document identity. The
        # safe content is a prefix-only analysis projection, not a new source.
        content_hash=source.content_hash,
        active_index_generation=source.active_index_generation,
    )


def _snapshot_target(kind: str, target: AnalysisTarget, role: Any) -> AnalysisSnapshot:
    record = target.record
    document = memory_extraction_source_from_document(target.document)
    if (
        document.version < 1
        or document.active_index_generation is None
        or document.content_hash
        != sha256(document.content.encode("utf-8")).hexdigest()
    ):
        raise ContinuityAnalysisConflict("analysis_source_changed")
    if kind == "reminder":
        document = _safe_reminder_extraction_source(document, record)
    return AnalysisSnapshot(
        source_kind=kind, record_id=record.id,
        organization_id=target.document.organization_id,
        creator_id=target.account.created_by, role=role,
        document=document,
        record_identity=_record_identity(kind, record),
        title=(
            getattr(record, "subject", None)
            or getattr(record, "title", None)
            or target.document.title
        ),
        occurred_at=(getattr(record, "received_at", None) or getattr(record, "sent_at", None)
                     or getattr(record, "start_time", None)
                     or getattr(record, "due_at", None)
                     or getattr(record, "provider_updated_at", None)
                     or getattr(record, "provider_created_at", None)
                     or getattr(record, "completed_at", None)),
    )


async def _load_email_target(db: AsyncSession, *, message_id: UUID,
                             organization_id: UUID, user_id: UUID, role: Any,
                             for_update: bool = False) -> AnalysisTarget:
    statement = (
        select(EmailMessage, Document, ContinuityAccount, OrganizationMember, EmailSource)
        .join(EmailSource, EmailMessage.email_source_id == EmailSource.id)
        .join(ContinuityAccount, EmailSource.continuity_account_id == ContinuityAccount.id)
        .join(Document, Document.id == EmailMessage.document_id)
        .join(OrganizationMember,
              (OrganizationMember.organization_id == ContinuityAccount.organization_id)
              & (OrganizationMember.user_id == ContinuityAccount.created_by))
        .where(
            EmailMessage.id == message_id, EmailSource.organization_id == organization_id,
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id, Document.deleted_at.is_(None),
            document_access_condition(organization_id, user_id, role,
                                      document_id=EmailMessage.document_id),
        )
    )
    if for_update:
        statement = statement.with_for_update(
            of=(EmailMessage, Document, ContinuityAccount, OrganizationMember, EmailSource)
        ).execution_options(populate_existing=True)
    row = (await db.execute(statement)).one_or_none()
    if row is None:
        raise ContinuityAnalysisNotFound("analysis_source_not_found")
    return AnalysisTarget(*row)


async def _load_calendar_target(db: AsyncSession, *, event_id: UUID,
                                organization_id: UUID, user_id: UUID, role: Any,
                                for_update: bool = False) -> AnalysisTarget:
    statement = (
        select(CalendarEvent, Document, ContinuityAccount, OrganizationMember, CalendarSource)
        .join(CalendarSource, CalendarEvent.calendar_source_id == CalendarSource.id)
        .join(ContinuityAccount, CalendarSource.continuity_account_id == ContinuityAccount.id)
        .join(Document, Document.id == CalendarEvent.document_id)
        .join(OrganizationMember,
              (OrganizationMember.organization_id == ContinuityAccount.organization_id)
              & (OrganizationMember.user_id == ContinuityAccount.created_by))
        .where(
            CalendarEvent.id == event_id, CalendarSource.organization_id == organization_id,
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id, Document.deleted_at.is_(None),
            document_access_condition(organization_id, user_id, role,
                                      document_id=CalendarEvent.document_id),
        )
    )
    if for_update:
        statement = statement.with_for_update(
            of=(CalendarEvent, Document, ContinuityAccount, OrganizationMember, CalendarSource)
        ).execution_options(populate_existing=True)
    row = (await db.execute(statement)).one_or_none()
    if row is None:
        raise ContinuityAnalysisNotFound("analysis_source_not_found")
    return AnalysisTarget(*row)


async def _load_reminder_target(
    db: AsyncSession,
    *,
    reminder_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    for_update: bool = False,
) -> AnalysisTarget:
    tags = cast(Document.tags, JSONB)
    statement = (
        select(
            ReminderItem,
            Document,
            ContinuityAccount,
            OrganizationMember,
            ReminderSource,
        )
        .join(ReminderSource, ReminderItem.reminder_source_id == ReminderSource.id)
        .join(
            ContinuityAccount,
            ReminderSource.continuity_account_id == ContinuityAccount.id,
        )
        .join(Document, Document.id == ReminderItem.document_id)
        .join(
            OrganizationMember,
            (OrganizationMember.organization_id == ContinuityAccount.organization_id)
            & (OrganizationMember.user_id == ContinuityAccount.created_by),
        )
        .where(
            ReminderItem.id == reminder_id,
            ReminderItem.is_deleted.is_(False),
            ReminderItem.content_status.in_(("available", "completed")),
            ReminderItem.source_read_only.is_(True),
            ReminderSource.organization_id == organization_id,
            ReminderSource.created_by == user_id,
            ReminderSource.status == "connected",
            ReminderSource.sync_enabled.is_(True),
            ReminderSource.source_read_only.is_(True),
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id,
            ContinuityAccount.status == "connected",
            Document.deleted_at.is_(None),
            Document.active_index_generation.is_not(None),
            Document.content_hash == ReminderItem.content_hash,
            Document.organization_id == ReminderSource.organization_id,
            Document.uploaded_by == ReminderSource.created_by,
            tags.contains({"source_read_only": True}),
            tags["source_type"].as_string() == "reminder",
            tags["continuity_account_id"].as_string()
            == cast(ContinuityAccount.id, String),
            tags["continuity_source_id"].as_string()
            == cast(ReminderSource.id, String),
            tags["source_record_id"].as_string()
            == cast(ReminderItem.id, String),
            tags["provider"].as_string() == ContinuityAccount.provider,
            tags["provider_external_id"].as_string()
            == ReminderItem.provider_item_id,
            document_access_condition(
                organization_id,
                user_id,
                role,
                document_id=ReminderItem.document_id,
            ),
        )
    )
    if for_update:
        statement = statement.with_for_update(
            of=(
                ReminderItem,
                Document,
                ContinuityAccount,
                OrganizationMember,
                ReminderSource,
            )
        )
    row = (await db.execute(statement)).one_or_none()
    if row is None:
        raise ContinuityAnalysisNotFound("analysis_source_not_found")
    return AnalysisTarget(*row)


def _set_status(record: Any, status: str, error_code: str | None = None) -> None:
    # Reminder rows intentionally have no writable analysis lifecycle columns.
    # Their external completion state remains an immutable source fact.
    if hasattr(record, "analysis_status"):
        record.analysis_status = status
    if hasattr(record, "analysis_error_code"):
        record.analysis_error_code = error_code
    if hasattr(record, "analyzed_at"):
        record.analyzed_at = datetime.now(timezone.utc)


def _target_matches_snapshot(target: AnalysisTarget, snapshot: AnalysisSnapshot) -> bool:
    doc = target.document
    return bool(
        analysis_target_is_available(
            record=target.record,
            document=doc,
            account=target.account,
            source=target.source,
        )
        and _record_identity(snapshot.source_kind, target.record) == snapshot.record_identity
        and doc.id == snapshot.document.id
        and doc.organization_id == snapshot.document.organization_id
        and doc.version == snapshot.document.version
        and doc.content_hash == snapshot.document.content_hash
        and doc.active_index_generation == snapshot.document.active_index_generation
    )


async def _final_target(db: AsyncSession, *, snapshot: AnalysisSnapshot,
                        loader: TargetLoader) -> AnalysisTarget:
    id_names = {
        "email": "message_id",
        "calendar": "event_id",
        "reminder": "reminder_id",
    }
    id_name = id_names.get(snapshot.source_kind)
    if id_name is None:
        raise ContinuityAnalysisConflict("analysis_source_changed")
    try:
        target = await loader(db, **{
            id_name: snapshot.record_id, "organization_id": snapshot.organization_id,
            "user_id": snapshot.creator_id, "role": snapshot.role, "for_update": True,
        })
    except ContinuityAnalysisNotFound:
        await db.rollback()
        raise ContinuityAnalysisConflict("analysis_source_changed") from None
    if not _target_matches_snapshot(target, snapshot):
        await db.rollback()
        raise ContinuityAnalysisConflict("analysis_source_changed")
    if snapshot.lease_owner is not None:
        lease = (target.document.metadata_ or {}).get(_ANALYSIS_LEASE_KEY, {})
        if (not isinstance(lease, dict) or lease.get("owner") != snapshot.lease_owner
                or lease.get("expires_at", 0) <= datetime.now(timezone.utc).timestamp()):
            await db.rollback()
            raise ContinuityAnalysisConflict("analysis_lease_lost")
    return target


def _clear_analysis_lease(target: AnalysisTarget) -> None:
    metadata = dict(target.document.metadata_ or {})
    metadata.pop(_ANALYSIS_LEASE_KEY, None)
    target.document.metadata_ = metadata


async def _claim_analysis(db, *, snapshot: AnalysisSnapshot, loader: TargetLoader,
                          automatic: bool) -> AnalysisSnapshot:
    """Reserve one attempt under the existing document lock, then release it.

    The lease fences every final write; expiry permits recovery after process
    interruption without letting the late original caller replace newer work.
    """
    target = await _final_target(db, snapshot=snapshot, loader=loader)
    metadata = dict(target.document.metadata_ or {})
    lease = metadata.get(_ANALYSIS_LEASE_KEY, {})
    now = datetime.now(timezone.utc)
    identity = _retry_identity(snapshot.source_kind, target)
    if (isinstance(lease, dict) and lease.get("identity") == identity
            and lease.get("expires_at", 0) > now.timestamp()):
        await db.rollback()
        raise ContinuityAnalysisConflict("analysis_in_progress")
    if automatic:
        if not bool(getattr(target.source, "analysis_enabled", False)):
            await db.rollback()
            raise ContinuityAnalysisConflict("analysis_permission_changed")
        if not _automatic_analysis_due(snapshot.source_kind, target):
            await db.rollback()
            raise ContinuityAnalysisConflict("analysis_retry_not_due")
        # Consume before I/O so crashes and overlapping requests cannot grant
        # unlimited attempts. A timed-out lease keeps its attempt consumed.
        _update_retry_state(target, kind=snapshot.source_kind, recoverable=True)
        _set_status(target.record, "failed", "analysis_provider_failed")
        metadata = dict(target.document.metadata_ or {})
    owner = str(uuid4())
    metadata[_ANALYSIS_LEASE_KEY] = {"owner": owner, "identity": identity,
        "expires_at": (now + timedelta(seconds=_ANALYSIS_LEASE_SECONDS)).timestamp()}
    target.document.metadata_ = metadata
    await db.commit()
    return replace(snapshot, lease_owner=owner)


async def _record_status_if_current(db: AsyncSession, *, snapshot: AnalysisSnapshot,
                                    loader: TargetLoader, status: str,
                                    error_code: str | None = None,
                                    automatic: bool = False,
                                    recoverable: bool = False) -> ContinuityAnalysisResult:
    try:
        target = await _final_target(db, snapshot=snapshot, loader=loader)
        lease = (target.document.metadata_ or {}).get(_ANALYSIS_LEASE_KEY, {})
        if snapshot.lease_owner is None and isinstance(lease, dict) and (
            lease.get("expires_at", 0) > datetime.now(timezone.utc).timestamp()
        ):
            await db.rollback()
            raise ContinuityAnalysisConflict("analysis_in_progress")
        if automatic and not bool(getattr(target.source, "analysis_enabled", False)):
            await db.rollback()
            raise ContinuityAnalysisConflict("analysis_permission_changed")
        if snapshot.source_kind in {"email", "calendar"}:
            _update_retry_state(target, kind=snapshot.source_kind, recoverable=automatic and recoverable,
                                reserved=automatic and snapshot.lease_owner is not None)
        if snapshot.lease_owner is not None:
            _clear_analysis_lease(target)
        _set_status(target.record, status, error_code)
        await db.commit()
    except ContinuityAnalysisConflict:
        raise
    except Exception as exc:
        await db.rollback()
        _log_unexpected_analysis_error(
            source_kind=snapshot.source_kind,
            phase="status",
            record_id=snapshot.record_id,
            exc=exc,
        )
        return ContinuityAnalysisResult(status="failed", error_code="analysis_failed")
    return ContinuityAnalysisResult(status=status, error_code=error_code)


async def _analyze_target(db: AsyncSession, *, source_kind: str, target: AnalysisTarget,
                          role: Any, loader: TargetLoader, automatic: bool = False) -> ContinuityAnalysisResult:
    if automatic and not bool(getattr(target.source, "analysis_enabled", False)):
        await db.rollback()
        return ContinuityAnalysisResult(status="not_requested")
    if not analysis_target_is_available(
        record=target.record,
        document=target.document,
        account=target.account,
        source=target.source,
    ):
        unavailable_code = _unavailable_code(target)
        await db.rollback()
        raise ContinuityAnalysisConflict(unavailable_code)
    if automatic and not _automatic_analysis_due(source_kind, target):
        state = _retry_state(target.document)
        if state and state.get("identity") != _retry_identity(source_kind, target):
            # Retire an old revision's grant under the existing evidence lock.
            # Otherwise an obsolete failed row could remain first in the queue.
            snapshot = _snapshot_target(source_kind, target, role)
            return await _record_status_if_current(
                db, snapshot=snapshot, loader=loader, status="failed",
                error_code="analysis_source_changed", automatic=True)
        result = ContinuityAnalysisResult(status=target.record.analysis_status,
                                         error_code=target.record.analysis_error_code)
        await db.rollback()
        return result
    record_id = target.record.id
    try:
        snapshot = _snapshot_target(source_kind, target, role)
        policy = await load_ai_execution_policy(db, snapshot.organization_id)
        content_policy = await effective_document_content_policy(db, target.document)
    except ContinuityAnalysisConflict:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        _log_unexpected_analysis_error(
            source_kind=source_kind,
            phase="policy",
            record_id=record_id,
            exc=exc,
        )
        return ContinuityAnalysisResult(status="failed", error_code="analysis_failed")
    await db.rollback()  # no transaction, and especially no row lock, spans provider I/O

    if automatic and policy.mode != "local":
        return ContinuityAnalysisResult(status="not_requested")

    if policy.mode == "disabled":
        return await _record_status_if_current(db, snapshot=snapshot, loader=loader,
                                               status="ai_disabled")
    try:
        require_cloud_export_allowed(content_policy, mode=policy)
    except CloudExportForbidden:
        return await _record_status_if_current(
            db, snapshot=snapshot, loader=loader, status="content_policy_blocked",
            error_code="cloud_export_forbidden")

    try:
        if source_kind in {"email", "calendar"}:
            snapshot = await _claim_analysis(db, snapshot=snapshot, loader=loader, automatic=automatic)
    except BaseException:
        await db.rollback()
        raise

    try:
        draft = await prepare_memory_extraction(
            source=snapshot.document,
            execution_policy=policy,
            ai_service=AIService(),
            unexpected_error_policy=(
                "caller_sanitized" if source_kind == "reminder" else "default"
            ),
        )
    except (AIProviderError, AIProviderRequestFailed) as exc:
        return await _record_status_if_current(
            db, snapshot=snapshot, loader=loader, status="failed",
            error_code="analysis_provider_failed", automatic=automatic,
            recoverable=_recoverable_provider_failure(exc))
    except Exception as exc:
        await db.rollback()
        _log_unexpected_analysis_error(
            source_kind=source_kind,
            phase="provider",
            record_id=snapshot.record_id,
            exc=exc,
        )
        return await _record_status_if_current(
            db, snapshot=snapshot, loader=loader, status="failed",
            error_code="analysis_failed", automatic=automatic)

    try:
        current = await _final_target(db, snapshot=snapshot, loader=loader)
        if automatic and not bool(getattr(current.source, "analysis_enabled", False)):
            raise ContinuityAnalysisConflict("analysis_permission_changed")
        persisted = await persist_memory_extraction_draft(
            db, draft=draft, document=current.document,
            creator_id=snapshot.creator_id, commit=False)
        memories = persisted.memories
        if any(memory.status != "candidate" for memory in memories):
            raise ContinuityAnalysisConflict("analysis_candidate_boundary_violated")
        thread: ContinuityThread | None = await ensure_analysis_continuity_candidate(
            db, organization_id=snapshot.organization_id, creator_id=snapshot.creator_id,
            title=snapshot.title, source_kind=source_kind,
            source_record_id=snapshot.record_id, document=current.document,
            occurred_at=snapshot.occurred_at, memories=memories)
        if source_kind in {"email", "calendar"}:
            _update_retry_state(current, kind=source_kind, recoverable=False)
            _clear_analysis_lease(current)
        _set_status(current.record, "completed")
        await db.commit()
    except ContinuityAnalysisConflict:
        await db.rollback()
        raise
    except (MemoryExtractionDocumentNotFound, ValueError):
        await db.rollback()
        raise ContinuityAnalysisConflict("analysis_source_changed") from None
    except Exception as exc:
        await db.rollback()
        _log_unexpected_analysis_error(
            source_kind=source_kind,
            phase="persist",
            record_id=snapshot.record_id,
            exc=exc,
        )
        return ContinuityAnalysisResult(status="failed", error_code="analysis_failed")
    return ContinuityAnalysisResult(
        status="completed", memories=memories,
        continuity_thread_id=thread.id if thread is not None else None)


async def analyze_email_message(db: AsyncSession, *, message_id: UUID,
                                organization_id: UUID, user_id: UUID,
                                role: Any, automatic: bool = False) -> ContinuityAnalysisResult:
    try:
        target = await _load_email_target(
            db, message_id=message_id, organization_id=organization_id,
            user_id=user_id, role=role)
    except Exception:
        await db.rollback()
        raise
    return await _analyze_target(db, source_kind="email", target=target,
                                 role=role, loader=_load_email_target, automatic=automatic)


async def analyze_calendar_event(db: AsyncSession, *, event_id: UUID,
                                 organization_id: UUID, user_id: UUID,
                                 role: Any, automatic: bool = False) -> ContinuityAnalysisResult:
    try:
        target = await _load_calendar_target(
            db, event_id=event_id, organization_id=organization_id,
            user_id=user_id, role=role)
    except Exception:
        await db.rollback()
        raise
    return await _analyze_target(db, source_kind="calendar", target=target,
                                 role=role, loader=_load_calendar_target, automatic=automatic)


async def analyze_reminder_item(
    db: AsyncSession,
    *,
    reminder_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    automatic: bool = False,
) -> ContinuityAnalysisResult:
    """Analyze one current read-only reminder without exposing its locator."""

    try:
        target = await _load_reminder_target(
            db,
            reminder_id=reminder_id,
            organization_id=organization_id,
            user_id=user_id,
            role=role,
        )
    except Exception:
        await db.rollback()
        raise
    return await _analyze_target(
        db,
        source_kind="reminder",
        target=target,
        role=role,
        loader=_load_reminder_target,
        automatic=automatic,
    )
