"""Read-only email persistence, thread state, and current-ACL reads."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, literal, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.continuity_base import RemoteBlob, RemoteChange, RemoteEmail
from app.models.continuity import (
    ContinuityAccount,
    ContinuitySyncJob,
    EmailAttachment,
    EmailThreadState,
)
from app.models.document import Document
from app.models.email_source import EmailMessage, EmailSource
from app.schemas.email import (
    EmailAttachmentResponse,
    EmailMessageDetail,
    EmailMessagePage,
    EmailMessageSummary,
    EmailThreadDetail,
    EmailThreadMessage,
)
from app.services.continuity_document_ingestion import (
    DEFAULT_ATTACHMENT_MAX_SIZE_BYTES,
    ContinuityDocumentCommand,
    ingest_continuity_attachment,
    soft_delete_continuity_document,
    upsert_continuity_document,
)
from app.services.continuity_normalization import (
    normalize_email,
    participant_scope_allows,
)
from app.services.document_access import document_access_condition
from app.services.document_processor import SUPPORTED_DOCUMENT_EXTENSIONS


AttachmentLoader = Callable[[str, str], Awaitable[bytes | RemoteBlob]]
BeforeCommit = Callable[[], Awaitable[None]]
MAX_EMAIL_PAGE_SIZE = 100


class EmailEvidenceNotFound(LookupError):
    """The requested source is absent or outside current owner/ACL scope."""


@dataclass(frozen=True)
class EmailChangeContext:
    account: ContinuityAccount
    source: EmailSource
    job: ContinuitySyncJob
    owner_id: UUID
    attachment_loader: AttachmentLoader | None = None
    before_commit: BeforeCommit | None = None


@dataclass(frozen=True)
class EmailChangeResult:
    status: str
    message: EmailMessage | None = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _reset_analysis_state(message: EmailMessage) -> None:
    message.analysis_status = "not_requested"
    message.analysis_error_code = None
    message.analyzed_at = None


def _parse_provider_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _mailbox(value: str | None) -> str | None:
    normalized = str(value or "").strip().casefold()
    return normalized or None


def _participant_addresses(participants: tuple) -> list[str]:
    return [address for item in participants if (address := _mailbox(item.email))]


def derive_email_direction(remote: RemoteEmail, primary_email: str | None) -> str | None:
    own = _mailbox(primary_email)
    sender = remote.sender or remote.from_recipient
    sender_email = _mailbox(sender.email if sender else None)
    recipients = set(_participant_addresses((*remote.to_recipients, *remote.cc_recipients)))
    if not own or not sender_email or not recipients:
        return None
    if sender_email == own:
        return "self" if not (recipients - {own}) else "outbound"
    if own and own in recipients:
        return "inbound"
    return None


_NON_ACTIONABLE = re.compile(
    r"\b(newsletter|fyi|receipt|no[ -]?reply|automated?|unsubscribe|bulk)\b|仅供参考|收据|自动",
    re.IGNORECASE,
)
_REQUEST = re.compile(
    r"\b(please|could you|can you|would you|need you|action required)\b|请|能否|麻烦|需要你",
    re.IGNORECASE,
)
_COMMITMENT = re.compile(
    r"\b(i|we)\s*(?:will|'ll)\b|\b(promise|committed)\b|我会|我们会|承诺|将于",
    re.IGNORECASE,
)


def derive_actionable_signal(subject: str | None, body: str | None, direction: str | None) -> str:
    """Return an auditable, conservative signal without AI inference."""

    if direction not in {"inbound", "outbound", "self"}:
        return "uncertain"
    text = f"{subject or ''}\n{body or ''}".strip()
    if _NON_ACTIONABLE.search(text):
        return "none"
    if _REQUEST.search(text):
        return "request"
    if _COMMITMENT.search(text):
        return "commitment"
    return "none"


async def _run_before_commit(context: EmailChangeContext) -> None:
    if context.before_commit is not None:
        await context.before_commit()


def _safe_web_url(value: str | None) -> str | None:
    if not value:
        return None
    parsed = urlsplit(value)
    return value if parsed.scheme.casefold() in {"http", "https"} and parsed.netloc else None


def _validate_context(context: EmailChangeContext) -> None:
    if (
        context.account.organization_id != context.source.organization_id
        or context.account.id != context.source.continuity_account_id
        or context.account.created_by != context.owner_id
        or context.source.created_by != context.owner_id
        or context.job.organization_id != context.account.organization_id
        or context.job.account_id != context.account.id
        or context.job.source_kind != "email"
        or context.job.source_id != context.source.id
    ):
        raise ValueError("email_change_context_mismatch")


async def _message_by_provider_identity(
    db: AsyncSession, *, context: EmailChangeContext, provider_message_id: str
) -> EmailMessage | None:
    return (
        await db.execute(
            select(EmailMessage)
            .join(EmailSource, EmailMessage.email_source_id == EmailSource.id)
            .join(
                ContinuityAccount,
                EmailSource.continuity_account_id == ContinuityAccount.id,
            )
            .where(
                EmailMessage.email_source_id == context.source.id,
                EmailMessage.provider_message_id == provider_message_id,
                EmailSource.organization_id == context.account.organization_id,
                EmailSource.created_by == context.owner_id,
                EmailSource.continuity_account_id == context.account.id,
                ContinuityAccount.organization_id
                == context.account.organization_id,
                ContinuityAccount.created_by == context.owner_id,
            )
            .with_for_update(of=EmailMessage)
        )
    ).scalar_one_or_none()


def _document_command(
    *, context: EmailChangeContext, message: EmailMessage, title: str, markdown: str, content_hash: str
) -> ContinuityDocumentCommand:
    def link(document_id: UUID) -> None:
        message.document_id = document_id

    return ContinuityDocumentCommand(
        organization_id=context.account.organization_id,
        owner_id=context.owner_id,
        source_type="email",
        continuity_account_id=context.account.id,
        continuity_source_id=context.source.id,
        source_record_id=message.id,
        provider=context.account.provider,
        provider_external_id=message.provider_message_id,
        title=title,
        markdown=markdown,
        content_hash=content_hash,
        link_document=link,
        source_id=str(context.source.id),
        source_thread_id=message.conversation_id,
        occurred_at=(message.received_at or message.sent_at).isoformat()
        if (message.received_at or message.sent_at)
        else None,
        source_location=message.web_url,
    )


async def _upsert_attachment_metadata(
    db: AsyncSession,
    *,
    context: EmailChangeContext,
    message: EmailMessage,
    normalized_attachments: tuple,
) -> tuple[tuple[EmailAttachment, ...], bool]:
    current = list(
        (
            await db.execute(
                select(EmailAttachment).where(EmailAttachment.email_message_id == message.id)
            )
        ).scalars().all()
    )
    by_provider_id = {row.provider_attachment_id: row for row in current}
    current_ids = {item.provider_attachment_id for item in normalized_attachments}
    changed = False
    for row in current:
        if row.provider_attachment_id not in current_ids and row.status != "removed":
            await _remove_attachment(db, context=context, attachment=row)
            changed = True
    rows: list[EmailAttachment] = []
    for metadata in normalized_attachments:
        row = by_provider_id.get(metadata.provider_attachment_id)
        row_changed = False
        if row is None:
            row = EmailAttachment(
                email_message_id=message.id,
                provider_attachment_id=metadata.provider_attachment_id,
                status="pending",
            )
            db.add(row)
            changed = True
            row_changed = True
        else:
            metadata_changed = (
                row.name,
                row.mime_type,
                row.size_bytes,
                row.is_inline,
            ) != (
                metadata.name,
                metadata.content_type,
                metadata.size_bytes,
                metadata.is_inline,
            )
            if metadata_changed and row.document_id is not None:
                await _remove_attachment(db, context=context, attachment=row)
            changed = changed or metadata_changed
            row_changed = metadata_changed
        if row.status == "removed" or row_changed:
            row.status = "pending"
            row.last_error_code = None
        row.name = metadata.name
        row.mime_type = metadata.content_type
        row.size_bytes = metadata.size_bytes
        row.is_inline = metadata.is_inline
        rows.append(row)
    await db.flush()
    return tuple(rows), changed


def _attachment_document_command(
    *, context: EmailChangeContext, attachment: EmailAttachment
) -> ContinuityDocumentCommand:
    return ContinuityDocumentCommand(
        organization_id=context.account.organization_id,
        owner_id=context.owner_id,
        source_type="email_attachment",
        continuity_account_id=context.account.id,
        continuity_source_id=context.source.id,
        source_record_id=attachment.id,
        provider=context.account.provider,
        provider_external_id=attachment.provider_attachment_id,
        title=attachment.name or "",
        markdown="# removed attachment\n",
        content_hash="0" * 64,
        link_document=lambda document_id: setattr(
            attachment, "document_id", document_id
        ),
    )


async def _remove_attachment(
    db: AsyncSession,
    *,
    context: EmailChangeContext,
    attachment: EmailAttachment,
    reason: str = "provider_removed",
) -> None:
    if attachment.document_id is not None:
        await soft_delete_continuity_document(
            db,
            command=_attachment_document_command(context=context, attachment=attachment),
            before_commit=context.before_commit,
        )
    attachment.status = "removed"
    attachment.last_error_code = reason


async def exclude_email_change(
    db: AsyncSession, *, change: RemoteChange, context: EmailChangeContext
) -> EmailChangeResult:
    """Remove current email evidence after metadata-only scope rejection."""

    _validate_context(context)
    if not change.locator:
        raise ValueError("email_provider_locator_required")
    remote = change.record
    if not isinstance(remote, RemoteEmail):
        raise ValueError("email_scope_metadata_required")
    if remote.id != change.locator:
        raise ValueError("email_record_identity_mismatch")
    if remote.body_content is not None or remote.body_content_type is not None or remote.attachments:
        raise ValueError("email_scope_metadata_required")
    try:
        message = await _message_by_provider_identity(
            db,
            context=context,
            provider_message_id=change.locator,
        )
        if message is None:
            return EmailChangeResult(status="unchanged")

        # Check the active lease before mutating in-memory state or invoking a
        # Task 7 command that may commit independently.
        await _run_before_commit(context)
        attachments = list(
            (
                await db.execute(
                    select(EmailAttachment).where(
                        EmailAttachment.email_message_id == message.id
                    )
                )
            ).scalars().all()
        )
        for attachment in attachments:
            await _remove_attachment(
                db,
                context=context,
                attachment=attachment,
                reason="scope_excluded",
            )
        if message.content_status != "scope_excluded":
            message.scope_excluded_at = _utcnow()
        message.content_status = "scope_excluded"
        _reset_analysis_state(message)
        if message.document_id is not None:
            await soft_delete_continuity_document(
                db,
                command=_document_command(
                    context=context,
                    message=message,
                    title=message.subject or "",
                    markdown="# scope excluded\n",
                    content_hash="0" * 64,
                ),
                before_commit=context.before_commit,
            )
        if message.conversation_id:
            await rebuild_email_thread_state(
                db,
                email_source_id=context.source.id,
                conversation_id=message.conversation_id,
            )
        await _run_before_commit(context)
        await db.commit()
        return EmailChangeResult(status="scope_excluded", message=message)
    except BaseException:
        await db.rollback()
        raise


async def mark_email_inaccessible(
    db: AsyncSession,
    *,
    provider_message_id: str,
    provider_locator: str,
    provider_version: str | None,
    provider_updated_at: datetime | None = None,
    context: EmailChangeContext,
) -> EmailChangeResult:
    """Invalidate current evidence without converting temporary loss to deletion."""

    _validate_context(context)
    if not provider_message_id or not provider_locator:
        raise ValueError("email_provider_identity_required")
    try:
        message = await _message_by_provider_identity(
            db,
            context=context,
            provider_message_id=provider_message_id,
        )
        if message is None:
            await _run_before_commit(context)
            await db.commit()
            return EmailChangeResult(status="unchanged")
        attachments = list(
            (
                await db.execute(
                    select(EmailAttachment).where(
                        EmailAttachment.email_message_id == message.id
                    )
                )
            ).scalars().all()
        )
        for attachment in attachments:
            await _remove_attachment(
                db,
                context=context,
                attachment=attachment,
                reason="record_unavailable",
            )
        message.change_key = provider_version or message.change_key
        message.provider_etag = provider_version or message.provider_etag
        if provider_updated_at is not None and (
            message.provider_updated_at is None
            or provider_updated_at > message.provider_updated_at
        ):
            message.provider_updated_at = provider_updated_at
        message.content_status = "content_unavailable"
        message.scope_excluded_at = None
        message.is_deleted = False
        message.deleted_at = None
        _reset_analysis_state(message)
        if message.document_id is not None:
            await soft_delete_continuity_document(
                db,
                command=_document_command(
                    context=context,
                    message=message,
                    title=message.subject or "",
                    markdown="# email evidence unavailable\n",
                    content_hash="0" * 64,
                ),
                before_commit=context.before_commit,
            )
        if message.conversation_id:
            await rebuild_email_thread_state(
                db,
                email_source_id=context.source.id,
                conversation_id=message.conversation_id,
            )
        await _run_before_commit(context)
        await db.commit()
        return EmailChangeResult(status="unavailable", message=message)
    except BaseException:
        await db.rollback()
        raise


async def _ingest_attachments(
    db: AsyncSession,
    *,
    context: EmailChangeContext,
    message: EmailMessage,
    attachments: tuple[EmailAttachment, ...],
) -> None:
    if context.attachment_loader is None:
        return
    placeholder = "# attachment\n"
    from hashlib import sha256

    for attachment in attachments:
        if attachment.status == "completed" and attachment.document_id is not None:
            continue
        extension = Path(attachment.name or "").suffix.casefold()
        if extension not in SUPPORTED_DOCUMENT_EXTENSIONS:
            attachment.status = "unsupported"
            attachment.last_error_code = "unsupported"
            continue
        if (
            attachment.size_bytes is not None
            and attachment.size_bytes > DEFAULT_ATTACHMENT_MAX_SIZE_BYTES
        ):
            attachment.status = "oversized"
            attachment.last_error_code = "oversized"
            continue
        loaded = await context.attachment_loader(
            message.provider_message_id, attachment.provider_attachment_id
        )
        content = loaded.content if isinstance(loaded, RemoteBlob) else loaded

        def link(document_id: UUID, row: EmailAttachment = attachment) -> None:
            row.document_id = document_id

        command = ContinuityDocumentCommand(
            organization_id=context.account.organization_id,
            owner_id=context.owner_id,
            source_type="email_attachment",
            continuity_account_id=context.account.id,
            continuity_source_id=context.source.id,
            source_record_id=attachment.id,
            provider=context.account.provider,
            provider_external_id=attachment.provider_attachment_id,
            title=attachment.name or "",
            markdown=placeholder,
            content_hash=sha256(placeholder.encode("utf-8")).hexdigest(),
            link_document=link,
        )
        await ingest_continuity_attachment(
            db,
            command=command,
            attachment=attachment,
            content=content,
            before_commit=context.before_commit,
        )


async def apply_email_change(
    db: AsyncSession,
    *,
    change: RemoteChange,
    context: EmailChangeContext,
    provider_updated_at: datetime | None = None,
) -> EmailChangeResult:
    """Apply one provider change without using Message-ID as sync identity."""

    _validate_context(context)
    if not change.locator:
        raise ValueError("email_provider_locator_required")
    try:
        if change.change_type == "deleted":
            message = await _message_by_provider_identity(
                db, context=context, provider_message_id=change.locator
            )
            if message is None:
                return EmailChangeResult(status="unchanged")
            attachments = list(
                (
                    await db.execute(
                        select(EmailAttachment).where(
                            EmailAttachment.email_message_id == message.id
                        )
                    )
                ).scalars().all()
            )
            for attachment in attachments:
                await _remove_attachment(
                    db,
                    context=context,
                    attachment=attachment,
                )
            if not message.is_deleted:
                message.deleted_at = _utcnow()
            message.is_deleted = True
            message.content_status = "deleted"
            if provider_updated_at is not None and (
                message.provider_updated_at is None
                or provider_updated_at > message.provider_updated_at
            ):
                message.provider_updated_at = provider_updated_at
            message.scope_excluded_at = None
            _reset_analysis_state(message)
            if message.document_id is not None:
                command = _document_command(
                    context=context,
                    message=message,
                    title=message.subject or "",
                    markdown="# deleted\n",
                    content_hash="0" * 64,
                )
                await soft_delete_continuity_document(
                    db, command=command, before_commit=context.before_commit
                )
            if message.conversation_id:
                await rebuild_email_thread_state(
                    db,
                    email_source_id=context.source.id,
                    conversation_id=message.conversation_id,
                )
            await _run_before_commit(context)
            await db.commit()
            return EmailChangeResult(status="deleted", message=message)

        remote = change.record
        if not isinstance(remote, RemoteEmail):
            raise ValueError("email_remote_record_required")
        if not participant_scope_allows(
            remote,
            include_contacts=context.source.include_contacts or (),
            exclude_contacts=context.source.exclude_contacts or (),
            include_domains=context.source.include_domains or (),
            exclude_domains=context.source.exclude_domains or (),
        ):
            return EmailChangeResult(status="skipped_filtered")

        normalized = normalize_email(remote)
        message = await _message_by_provider_identity(
            db,
            context=context,
            provider_message_id=normalized.provider_message_id,
        )
        created = message is None
        if message is None:
            message = EmailMessage(
                email_source_id=context.source.id,
                provider_message_id=normalized.provider_message_id,
                message_id=remote.internet_message_id or f"provider:{normalized.provider_message_id}",
            )
            db.add(message)

        prior_hash = message.body_hash
        prior_folder = message.folder
        prior_content_status = message.content_status
        message.internet_message_id = remote.internet_message_id
        message.conversation_id = normalized.conversation_id
        message.change_key = change.change_version or remote.change_version
        message.provider_etag = remote.change_version or change.change_version
        message.web_url = _safe_web_url(remote.web_url)
        message.direction = derive_email_direction(remote, context.account.primary_email)
        message.actionable_signal = derive_actionable_signal(
            normalized.title, normalized.markdown, message.direction
        )
        message.body_hash = normalized.body_hash
        message.content_status = "available"
        message.scope_excluded_at = None
        remote_updated_at = _parse_provider_datetime(remote.last_modified_at)
        if remote_updated_at is not None and (
            message.provider_updated_at is None
            or remote_updated_at > message.provider_updated_at
        ):
            message.provider_updated_at = remote_updated_at
        message.is_deleted = False
        message.deleted_at = None
        message.subject = normalized.title
        sender = remote.sender or remote.from_recipient
        message.from_address = _mailbox(sender.email if sender else None)
        message.to_addresses = _participant_addresses(remote.to_recipients)
        message.cc_addresses = _participant_addresses(remote.cc_recipients)
        message.related_persons = [item.email for item in normalized.participants if item.email]
        message.sent_at = _parse_provider_datetime(remote.sent_at)
        message.received_at = _parse_provider_datetime(remote.received_at)
        message.has_attachments = bool(normalized.attachments)
        message.attachment_count = len(normalized.attachments)
        message.folder = context.source.name
        message.status = "synced"
        await db.flush()

        document_result = await upsert_continuity_document(
            db,
            command=_document_command(
                context=context,
                message=message,
                title=normalized.title,
                markdown=normalized.markdown,
                content_hash=normalized.body_hash,
            ),
            before_commit=context.before_commit,
        )
        if (
            created
            or prior_hash != normalized.body_hash
            or prior_content_status != "available"
            or document_result.changed
        ):
            _reset_analysis_state(message)
        attachments, attachments_changed = await _upsert_attachment_metadata(
            db,
            context=context,
            message=message,
            normalized_attachments=normalized.attachments,
        )
        await _ingest_attachments(
            db, context=context, message=message, attachments=attachments
        )
        await rebuild_email_thread_state(
            db,
            email_source_id=context.source.id,
            conversation_id=normalized.conversation_id,
        )
        await _run_before_commit(context)
        await db.commit()
        changed = bool(
            created
            or prior_hash != normalized.body_hash
            or prior_folder != context.source.name
            or prior_content_status != "available"
            or document_result.changed
            or attachments_changed
        )
        return EmailChangeResult(
            status="created" if created else ("updated" if changed else "unchanged"),
            message=message,
        )
    except BaseException:
        await db.rollback()
        raise


async def _load_current_thread_messages(
    db: AsyncSession, *, email_source_id: UUID, conversation_id: str
) -> list[EmailMessage]:
    result = await db.execute(
        select(EmailMessage)
        .where(
            EmailMessage.email_source_id == email_source_id,
            EmailMessage.conversation_id == conversation_id,
            EmailMessage.is_deleted.is_(False),
            EmailMessage.content_status == "available",
        )
        .order_by(EmailMessage.sent_at.asc().nulls_last(), EmailMessage.id.asc())
    )
    return list(result.scalars().all())


def _derive_awaiting_party(messages: list[EmailMessage]) -> str:
    if not messages:
        return "none"
    if any(
        message.sent_at is None
        or message.direction not in {"inbound", "outbound", "self"}
        or getattr(message, "actionable_signal", None)
        not in {"request", "commitment", "none"}
        for message in messages
    ):
        return "uncertain"
    actionable = [
        message
        for message in messages
        if message.actionable_signal in {"request", "commitment"}
    ]
    if not actionable:
        return "none"
    latest = actionable[-1]
    later = messages[messages.index(latest) + 1 :]
    if any(
        message.direction != latest.direction and message.direction != "self"
        for message in later
    ):
        return "none"
    if latest.direction == "inbound":
        return "self"
    if latest.direction == "outbound":
        return "other"
    return "none"


def _active_thread_source_statement(*, email_source_id: UUID):
    return select(
        exists(
            select(EmailSource.id)
            .join(
                ContinuityAccount,
                ContinuityAccount.id == EmailSource.continuity_account_id,
            )
            .where(
                EmailSource.id == email_source_id,
                EmailSource.status == "connected",
                EmailSource.sync_enabled.is_(True),
                ContinuityAccount.status == "connected",
            )
        )
    )


def _thread_state_insert_statement(
    *, email_source_id: UUID, conversation_id: str
):
    """Insert a cache identity only while its source/account are active.

    Task 6 owns the checkpoint row while applying a change. This statement does
    not lock EmailSource or ContinuityAccount, preserving checkpoint -> thread
    as the only additional lock order. The unique identity handles concurrent
    first writers; the locked reread below serializes their projection update.
    """

    active_source = exists(
        select(EmailSource.id)
        .join(
            ContinuityAccount,
            ContinuityAccount.id == EmailSource.continuity_account_id,
        )
        .where(
            EmailSource.id == email_source_id,
            EmailSource.status == "connected",
            EmailSource.sync_enabled.is_(True),
            ContinuityAccount.status == "connected",
        )
    )
    values = select(
        literal(uuid4()),
        literal(email_source_id),
        literal(conversation_id),
        literal("uncertain"),
        literal(0),
    ).where(active_source)
    return (
        insert(EmailThreadState)
        .from_select(
            (
                EmailThreadState.id,
                EmailThreadState.email_source_id,
                EmailThreadState.conversation_id,
                EmailThreadState.awaiting_party,
                EmailThreadState.status_version,
            ),
            values,
        )
        .on_conflict_do_nothing(
            constraint="uq_email_thread_states_conversation"
        )
    )


async def rebuild_email_thread_state(
    db: AsyncSession, *, email_source_id: UUID, conversation_id: str
) -> EmailThreadState:
    await db.execute(
        _thread_state_insert_statement(
            email_source_id=email_source_id,
            conversation_id=conversation_id,
        )
    )
    row = (
        await db.execute(
            select(EmailThreadState)
            .where(
                EmailThreadState.email_source_id == email_source_id,
                EmailThreadState.conversation_id == conversation_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise EmailEvidenceNotFound()
    # Disconnect may commit after the conditional insert but before this lock.
    # Recheck both local authorities after locking the cache row. If disconnect
    # commits later, its bounded thread cleanup waits for this row and wins.
    source_active = bool(
        (
            await db.execute(
                _active_thread_source_statement(email_source_id=email_source_id)
            )
        ).scalar()
    )
    messages = (
        await _load_current_thread_messages(
            db, email_source_id=email_source_id, conversation_id=conversation_id
        )
        if source_active
        else []
    )
    row.latest_message_id = messages[-1].id if messages else None
    row.latest_evidence_id = messages[-1].document_id if messages else None
    row.awaiting_party = _derive_awaiting_party(messages)
    if not messages:
        row.due_at = None
    row.status_version = int(row.status_version or 0) + 1
    await db.flush()
    return row


def _encode_cursor(message: EmailMessage) -> str:
    payload = {"sent_at": message.sent_at.isoformat() if message.sent_at else None, "id": str(message.id)}
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")


def _decode_cursor(value: str) -> tuple[datetime | None, UUID]:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        payload = json.loads(raw)
        sent_at = datetime.fromisoformat(payload["sent_at"]) if payload["sent_at"] else None
        return sent_at, UUID(payload["id"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError("invalid_email_cursor") from exc


def _summary(message, thread, document, source, account) -> EmailMessageSummary:
    return EmailMessageSummary(
        id=message.id,
        email_source_id=source.id,
        account_id=account.id,
        provider_message_id=message.provider_message_id,
        conversation_id=message.conversation_id,
        subject=message.subject,
        from_address=message.from_address,
        sent_at=message.sent_at,
        received_at=message.received_at,
        direction=message.direction,
        folder=message.folder,
        category=message.ai_category,
        awaiting_party=thread.awaiting_party if thread else None,
        evidence_status="available",
        web_url=message.web_url,
        document_id=document.id,
    )


def _attachment_response(
    attachment: EmailAttachment, document: Document | None
) -> EmailAttachmentResponse:
    metadata_visible = attachment.document_id is None or document is not None
    return EmailAttachmentResponse(
        id=attachment.id,
        provider_attachment_id=attachment.provider_attachment_id
        if metadata_visible
        else None,
        name=attachment.name if metadata_visible else None,
        mime_type=attachment.mime_type if metadata_visible else None,
        size_bytes=attachment.size_bytes if metadata_visible else None,
        is_inline=attachment.is_inline if metadata_visible else None,
        status=attachment.status if metadata_visible else "evidence_unavailable",
        document_id=attachment.document_id if document is not None else None,
        evidence_status="available" if metadata_visible else "evidence_unavailable",
    )


async def list_visible_email_messages(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    search: str | None = None,
    account_id: UUID | None = None,
    folder: str | None = None,
    category: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    awaiting: str | None = None,
    cursor: str | None = None,
    page_size: int = 50,
) -> EmailMessagePage:
    bounded = min(MAX_EMAIL_PAGE_SIZE, max(1, int(page_size)))
    statement = (
        select(EmailMessage, EmailThreadState, Document, EmailSource, ContinuityAccount)
        .join(EmailSource, EmailMessage.email_source_id == EmailSource.id)
        .join(ContinuityAccount, EmailSource.continuity_account_id == ContinuityAccount.id)
        .join(Document, EmailMessage.document_id == Document.id)
        .outerjoin(
            EmailThreadState,
            and_(
                EmailThreadState.email_source_id == EmailMessage.email_source_id,
                EmailThreadState.conversation_id == EmailMessage.conversation_id,
            ),
        )
        .where(
            EmailSource.organization_id == organization_id,
            EmailSource.created_by == user_id,
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id,
            EmailMessage.is_deleted.is_(False),
            EmailMessage.content_status == "available",
            Document.deleted_at.is_(None),
            document_access_condition(organization_id, user_id, role),
        )
    )
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        statement = statement.where(
            or_(
                EmailMessage.subject.ilike(pattern),
                EmailMessage.from_address.ilike(pattern),
                Document.content.ilike(pattern),
            )
        )
    if account_id is not None:
        statement = statement.where(ContinuityAccount.id == account_id)
    if folder:
        statement = statement.where(EmailMessage.folder == folder)
    if category:
        statement = statement.where(EmailMessage.ai_category == category)
    if date_from:
        statement = statement.where(EmailMessage.sent_at >= date_from)
    if date_to:
        statement = statement.where(EmailMessage.sent_at < date_to)
    if awaiting:
        statement = statement.where(EmailThreadState.awaiting_party == awaiting)
    if cursor:
        cursor_sent_at, cursor_id = _decode_cursor(cursor)
        if cursor_sent_at is None:
            statement = statement.where(EmailMessage.sent_at.is_(None), EmailMessage.id < cursor_id)
        else:
            statement = statement.where(
                or_(
                    EmailMessage.sent_at < cursor_sent_at,
                    and_(EmailMessage.sent_at == cursor_sent_at, EmailMessage.id < cursor_id),
                    EmailMessage.sent_at.is_(None),
                )
            )
    statement = statement.order_by(
        EmailMessage.sent_at.desc().nulls_last(), EmailMessage.id.desc()
    ).limit(bounded + 1)
    rows = list((await db.execute(statement)).all())
    visible = rows[:bounded]
    next_cursor = _encode_cursor(visible[-1][0]) if len(rows) > bounded else None
    return EmailMessagePage(
        items=tuple(_summary(*row) for row in visible),
        next_cursor=next_cursor,
        page_size=bounded,
    )


async def get_visible_email_message(
    db: AsyncSession,
    *,
    message_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> EmailMessageDetail:
    statement = (
        select(EmailMessage, EmailSource, ContinuityAccount, Document, EmailThreadState)
        .join(EmailSource, EmailMessage.email_source_id == EmailSource.id)
        .join(ContinuityAccount, EmailSource.continuity_account_id == ContinuityAccount.id)
        .join(Document, EmailMessage.document_id == Document.id)
        .outerjoin(
            EmailThreadState,
            and_(
                EmailThreadState.email_source_id == EmailMessage.email_source_id,
                EmailThreadState.conversation_id == EmailMessage.conversation_id,
            ),
        )
        .where(
            EmailMessage.id == message_id,
            EmailMessage.is_deleted.is_(False),
            EmailMessage.content_status == "available",
            EmailSource.organization_id == organization_id,
            EmailSource.created_by == user_id,
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id,
            Document.deleted_at.is_(None),
            document_access_condition(organization_id, user_id, role, document_id=EmailMessage.document_id),
        )
    )
    row = (await db.execute(statement)).one_or_none()
    if row is None:
        raise EmailEvidenceNotFound()
    message, source, account, document, thread = row
    attachments = list(
        (
            await db.execute(
                select(EmailAttachment, Document)
                .outerjoin(
                    Document,
                    and_(
                        EmailAttachment.document_id == Document.id,
                        Document.deleted_at.is_(None),
                        Document.organization_id == organization_id,
                        document_access_condition(
                            organization_id,
                            user_id,
                            role,
                            document_id=EmailAttachment.document_id,
                        ),
                    ),
                )
                .where(EmailAttachment.email_message_id == message.id)
                .order_by(EmailAttachment.created_at, EmailAttachment.id)
            )
        ).all()
    )
    summary = _summary(message, thread, document, source, account)
    return EmailMessageDetail(
        **summary.model_dump(),
        internet_message_id=message.internet_message_id,
        to_addresses=tuple(message.to_addresses or ()),
        cc_addresses=tuple(message.cc_addresses or ()),
        markdown=document.content or "",
        content_hash=document.content_hash or message.body_hash or "",
        attachments=tuple(
            _attachment_response(item, attachment_document)
            for item, attachment_document in attachments
        ),
    )


async def get_visible_email_thread(
    db: AsyncSession,
    *,
    email_source_id: UUID,
    conversation_id: str,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> EmailThreadDetail:
    boundary = (
        select(EmailThreadState, EmailSource, ContinuityAccount)
        .join(EmailSource, EmailThreadState.email_source_id == EmailSource.id)
        .join(ContinuityAccount, EmailSource.continuity_account_id == ContinuityAccount.id)
        .where(
            EmailThreadState.email_source_id == email_source_id,
            EmailThreadState.conversation_id == conversation_id,
            EmailSource.organization_id == organization_id,
            EmailSource.created_by == user_id,
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id,
        )
    )
    boundary_row = (await db.execute(boundary)).one_or_none()
    if boundary_row is None:
        raise EmailEvidenceNotFound()
    state, _source, _account = boundary_row
    document_acl = document_access_condition(organization_id, user_id, role)
    statement = (
        select(EmailMessage, Document)
        .outerjoin(
            Document,
            and_(
                EmailMessage.document_id == Document.id,
                Document.deleted_at.is_(None),
                document_acl,
            ),
        )
        .where(
            EmailMessage.email_source_id == email_source_id,
            EmailMessage.conversation_id == conversation_id,
            EmailMessage.is_deleted.is_(False),
            EmailMessage.content_status == "available",
        )
        .order_by(EmailMessage.sent_at.asc().nulls_last(), EmailMessage.id.asc())
    )
    rows = list((await db.execute(statement)).all())
    if not rows:
        # Thread state is cached derived metadata, never independent evidence.
        # Once every source row is deleted/excluded, returning its cached
        # awaiting/latest fields would leak state after disconnect.
        raise EmailEvidenceNotFound()
    return EmailThreadDetail(
        email_source_id=email_source_id,
        conversation_id=conversation_id,
        awaiting_party=state.awaiting_party,
        latest_message_id=state.latest_message_id,
        messages=tuple(
            EmailThreadMessage(
                id=message.id,
                provider_message_id=message.provider_message_id,
                subject=message.subject,
                from_address=message.from_address,
                sent_at=message.sent_at,
                direction=message.direction,
                evidence_status="available" if document is not None else "evidence_unavailable",
                markdown=document.content if document is not None else None,
                document_id=document.id if document is not None else None,
            )
            for message, document in rows
        ),
    )
