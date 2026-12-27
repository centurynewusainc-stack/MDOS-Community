"""Persist read-only continuity records as private, source-linked evidence."""

from __future__ import annotations

import hashlib
import io
import logging
import tempfile
import unicodedata
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.continuity import ContinuityAccount, EmailAttachment
from app.models.document import Document, DocumentVersion
from app.models.email_source import EmailMessage, EmailSource
from app.models.ingestion import ParseArtifact
from app.models.reminder_source import ReminderItem, ReminderSource
from app.services.document_index import (
    DocumentIndexRefresh,
    capture_document_index_expectation,
    cleanup_invalidated_index,
    commit_promoted_index,
    invalidate_document_index,
    promote_document_index,
    refresh_document_index,
)
from app.services.document_processor import (
    SUPPORTED_DOCUMENT_EXTENSIONS,
    ParsedDocument,
    process_document_artifact,
)
from app.services.parse_artifacts import record_parse_artifact


DEFAULT_ATTACHMENT_MAX_SIZE_BYTES = 25 * 1024 * 1024
BeforeCommit = Callable[[], Awaitable[None]]
logger = logging.getLogger(__name__)


async def _run_before_commit(before_commit: BeforeCommit | None) -> None:
    if before_commit is not None:
        await before_commit()

_MIME_BY_EXTENSION = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


@dataclass(frozen=True)
class ContinuityDocumentCommand:
    organization_id: UUID
    owner_id: UUID
    source_type: str
    continuity_account_id: UUID
    continuity_source_id: UUID
    source_record_id: UUID
    provider: str
    provider_external_id: str
    title: str
    markdown: str
    content_hash: str
    link_document: Callable[[UUID], None]
    visibility: str | None = None
    allowed_user_ids: tuple[str, ...] | None = None
    source_id: str | None = None
    source_thread_id: str | None = None
    occurred_at: str | None = None
    source_location: str | None = None


@dataclass(frozen=True)
class ContinuityDocumentResult:
    document: Document
    changed: bool
    parse_artifact: ParseArtifact | None = None
    index_refresh: DocumentIndexRefresh | None = None


@dataclass(frozen=True)
class ContinuityAttachmentResult:
    status: str
    document_result: ContinuityDocumentResult | None = None


class UnsupportedContinuitySourceType(ValueError):
    """The command does not identify one of the locked Stage E source rows."""


class ContinuitySourceNotFound(ValueError):
    """The source row was not found inside the command's tenant/account scope."""


def _source_tags(command: ContinuityDocumentCommand) -> dict:
    return {
        "source_read_only": True,
        "source_kind": command.source_type,
        "source_id": command.source_id or str(command.continuity_source_id),
        "source_item_id": command.provider_external_id,
        "source_thread_id": command.source_thread_id,
        "occurred_at": command.occurred_at,
        "source_location": command.source_location,
        "content_hash": command.content_hash,
        "source_type": command.source_type,
        "continuity_account_id": str(command.continuity_account_id),
        "continuity_source_id": str(command.continuity_source_id),
        "source_record_id": str(command.source_record_id),
        "provider": command.provider,
        "provider_external_id": command.provider_external_id,
    }


def _full_source_title(command: ContinuityDocumentCommand) -> str:
    return str(command.title or "").replace("\x00", "�")


def _document_title(command: ContinuityDocumentCommand) -> str:
    normalized = unicodedata.normalize("NFC", _full_source_title(command))
    return (normalized or "（无标题）")[:500]


def _source_metadata(command: ContinuityDocumentCommand) -> dict:
    return {
        **_source_tags(command),
        "source_title": _full_source_title(command),
    }


async def _lock_source_record(
    db: AsyncSession,
    command: ContinuityDocumentCommand,
):
    if command.source_type == "email":
        statement = (
            select(EmailMessage)
            .join(EmailSource, EmailMessage.email_source_id == EmailSource.id)
            .join(
                ContinuityAccount,
                EmailSource.continuity_account_id == ContinuityAccount.id,
            )
            .where(
                EmailMessage.id == command.source_record_id,
                EmailMessage.email_source_id == command.continuity_source_id,
                EmailMessage.provider_message_id == command.provider_external_id,
                EmailSource.organization_id == command.organization_id,
                EmailSource.continuity_account_id == command.continuity_account_id,
                ContinuityAccount.organization_id == command.organization_id,
                ContinuityAccount.created_by == command.owner_id,
                ContinuityAccount.provider == command.provider,
            )
            .with_for_update(of=EmailMessage)
        )
    elif command.source_type == "calendar":
        statement = (
            select(CalendarEvent)
            .join(CalendarSource, CalendarEvent.calendar_source_id == CalendarSource.id)
            .join(
                ContinuityAccount,
                CalendarSource.continuity_account_id == ContinuityAccount.id,
            )
            .where(
                CalendarEvent.id == command.source_record_id,
                CalendarEvent.calendar_source_id == command.continuity_source_id,
                CalendarEvent.external_id == command.provider_external_id,
                CalendarSource.organization_id == command.organization_id,
                CalendarSource.continuity_account_id == command.continuity_account_id,
                ContinuityAccount.organization_id == command.organization_id,
                ContinuityAccount.created_by == command.owner_id,
                ContinuityAccount.provider == command.provider,
            )
            .with_for_update(of=CalendarEvent)
        )
    elif command.source_type == "email_attachment":
        statement = (
            select(EmailAttachment)
            .join(EmailMessage, EmailAttachment.email_message_id == EmailMessage.id)
            .join(EmailSource, EmailMessage.email_source_id == EmailSource.id)
            .join(
                ContinuityAccount,
                EmailSource.continuity_account_id == ContinuityAccount.id,
            )
            .where(
                EmailAttachment.id == command.source_record_id,
                EmailAttachment.provider_attachment_id == command.provider_external_id,
                EmailMessage.email_source_id == command.continuity_source_id,
                EmailSource.organization_id == command.organization_id,
                EmailSource.continuity_account_id == command.continuity_account_id,
                ContinuityAccount.organization_id == command.organization_id,
                ContinuityAccount.created_by == command.owner_id,
                ContinuityAccount.provider == command.provider,
            )
            .with_for_update(of=EmailAttachment)
        )
    elif command.source_type == "reminder":
        statement = (
            select(ReminderItem)
            .join(
                ReminderSource,
                ReminderItem.reminder_source_id == ReminderSource.id,
            )
            .join(
                ContinuityAccount,
                ReminderSource.continuity_account_id == ContinuityAccount.id,
            )
            .where(
                ReminderItem.id == command.source_record_id,
                ReminderItem.reminder_source_id == command.continuity_source_id,
                ReminderItem.provider_item_id == command.provider_external_id,
                ReminderSource.organization_id == command.organization_id,
                ReminderSource.created_by == command.owner_id,
                ReminderSource.continuity_account_id
                == command.continuity_account_id,
                ContinuityAccount.organization_id == command.organization_id,
                ContinuityAccount.created_by == command.owner_id,
                ContinuityAccount.provider == command.provider,
            )
            .with_for_update(of=ReminderItem)
        )
    else:
        raise UnsupportedContinuitySourceType(
            f"unsupported continuity source type: {command.source_type}"
        )

    result = await db.execute(statement.execution_options(populate_existing=True))
    source_record = result.scalar_one_or_none()
    if source_record is None:
        raise ContinuitySourceNotFound("continuity source row not found")
    return source_record


def _document_identity_conditions(command: ContinuityDocumentCommand) -> tuple:
    tags = _source_tags(command)
    return (
        Document.organization_id == command.organization_id,
        Document.tags["source_read_only"].as_boolean().is_(True),
        Document.tags["source_type"].as_string() == tags["source_type"],
        Document.tags["continuity_account_id"].as_string()
        == tags["continuity_account_id"],
        Document.tags["continuity_source_id"].as_string()
        == tags["continuity_source_id"],
        Document.tags["source_record_id"].as_string() == tags["source_record_id"],
        Document.tags["provider"].as_string() == tags["provider"],
        Document.tags["provider_external_id"].as_string()
        == tags["provider_external_id"],
    )


async def _find_source_document(
    db: AsyncSession,
    command: ContinuityDocumentCommand,
    source_record,
) -> Document | None:
    linked_document_id = getattr(source_record, "document_id", None)
    if linked_document_id is not None:
        linked_result = await db.execute(
            select(Document)
            .where(
                Document.id == linked_document_id,
                *_document_identity_conditions(command),
            )
            .limit(1)
            .execution_options(populate_existing=True)
        )
        linked_document = linked_result.scalar_one_or_none()
        if linked_document is not None:
            return linked_document

    result = await db.execute(
        select(Document)
        .where(*_document_identity_conditions(command))
        .order_by(Document.created_at)
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


def _validate_command(command: ContinuityDocumentCommand) -> None:
    if not command.markdown.strip():
        raise ValueError("continuity markdown must not be empty")
    actual_hash = hashlib.sha256(command.markdown.encode("utf-8")).hexdigest()
    if command.content_hash != actual_hash:
        raise ValueError("continuity content hash does not match markdown")
    if command.visibility is not None and command.visibility not in {
        "private",
        "organization",
    }:
        raise ValueError("continuity document visibility is invalid")


def _source_acl_changed(
    document: Document,
    command: ContinuityDocumentCommand,
) -> bool:
    return (
        command.visibility is not None
        and document.visibility != command.visibility
    ) or (
        command.allowed_user_ids is not None
        and _canonical_allowed_user_ids(document.allowed_user_ids)
        != _canonical_allowed_user_ids(command.allowed_user_ids)
    )


def _canonical_allowed_user_ids(values) -> list[str]:
    return sorted({str(value) for value in (values or ())})


def _parse_artifact(
    command: ContinuityDocumentCommand,
    parsed_document: ParsedDocument | None,
) -> ParsedDocument:
    parsed = parsed_document or ParsedDocument(
        markdown=command.markdown,
        parser_name="mdos_continuity_normalizer",
        parser_version="1",
        source_extension=".md",
        mime_type="text/markdown",
    )
    if parsed.markdown != command.markdown:
        raise ValueError("parsed document content does not match canonical markdown")
    if not parsed.parser_name or not parsed.parser_version or not parsed.source_extension:
        raise ValueError("parsed document provenance is incomplete")
    return replace(
        parsed,
        metadata={
            **dict(parsed.metadata or {}),
            **_source_metadata(command),
        },
    )


async def _rollback_preserving_error(db: AsyncSession) -> None:
    try:
        await db.rollback()
    except BaseException as exc:
        logger.warning(
            "continuity_ingestion_rollback_failed error=%s",
            type(exc).__name__,
        )


async def upsert_continuity_document(
    db: AsyncSession,
    *,
    command: ContinuityDocumentCommand,
    parsed_document: ParsedDocument | None = None,
    api_key: str | None = None,
    before_commit: BeforeCommit | None = None,
) -> ContinuityDocumentResult:
    """Create or version one source-identity document and atomically link it."""

    _validate_command(command)
    parsed = _parse_artifact(command, parsed_document)
    try:
        source_record = await _lock_source_record(db, command)
        return await _upsert_locked_continuity_document(
            db,
            command=command,
            source_record=source_record,
            parsed=parsed,
            api_key=api_key,
            before_commit=before_commit,
        )
    except BaseException:
        await _rollback_preserving_error(db)
        raise


async def _upsert_locked_continuity_document(
    db: AsyncSession,
    *,
    command: ContinuityDocumentCommand,
    source_record,
    parsed: ParsedDocument,
    api_key: str | None,
    before_commit: BeforeCommit | None = None,
) -> ContinuityDocumentResult:
    """Upsert using a source row already locked by the current transaction."""

    document = await _find_source_document(db, command, source_record)
    if (
        document is not None
        and document.deleted_at is None
        and document.content_hash == command.content_hash
        and document.active_index_generation is not None
        and not bool((document.tags or {}).get("evidence_invalidated"))
        and not _source_acl_changed(document, command)
    ):
        await _run_before_commit(before_commit)
        source_record.document_id = document.id
        command.link_document(document.id)
        await db.commit()
        return ContinuityDocumentResult(document=document, changed=False)

    if document is None:
        document = Document(
            id=uuid4(),
            organization_id=command.organization_id,
            uploaded_by=command.owner_id,
            visibility=command.visibility or "private",
            allowed_user_ids=_canonical_allowed_user_ids(command.allowed_user_ids),
            title=_document_title(command),
            file_type="md",
            file_size=len(command.markdown.encode("utf-8")),
            content=command.markdown,
            content_hash=command.content_hash,
            tags=_source_tags(command),
            version=1,
            chunk_count=0,
            is_processed=False,
        )
        db.add(document)
        await db.flush([document])
        expected = capture_document_index_expectation(document)
    else:
        expected = capture_document_index_expectation(document)
        db.add(DocumentVersion(
            document_id=document.id,
            version=document.version,
            title=document.title,
            content=document.content,
            file_size=document.file_size,
            created_by=command.owner_id,
            note="continuity_source_update",
        ))
        document.title = _document_title(command)
        if command.visibility is not None:
            document.visibility = command.visibility
        if command.allowed_user_ids is not None:
            document.allowed_user_ids = _canonical_allowed_user_ids(
                command.allowed_user_ids
            )
        document.content = command.markdown
        document.content_hash = command.content_hash
        document.file_size = len(command.markdown.encode("utf-8"))
        document.version += 1
        locked = bool((document.tags or {}).get("locked"))
        document.tags = {
            **_source_tags(command),
            **({"locked": True} if locked else {}),
        }
        document.deleted_at = None
        document.deleted_by = None
        document.deletion_reason = None
        document.is_processed = False

    artifact = await record_parse_artifact(
        db,
        organization_id=command.organization_id,
        document_id=document.id,
        parsed=parsed,
    )
    staged = await refresh_document_index(
        db,
        document,
        expected=expected,
        api_key=api_key,
    )
    await promote_document_index(db, document, staged)

    async def link_and_commit() -> None:
        await _run_before_commit(before_commit)
        source_record.document_id = document.id
        command.link_document(document.id)
        await db.commit()

    await commit_promoted_index(
        db,
        staged,
        commit_operation=link_and_commit,
    )

    return ContinuityDocumentResult(
        document=document,
        changed=True,
        parse_artifact=artifact,
        index_refresh=staged,
    )


async def soft_delete_continuity_document(
    db: AsyncSession,
    *,
    command: ContinuityDocumentCommand,
    before_commit: BeforeCommit | None = None,
) -> bool:
    """Invalidate provider-deleted evidence without removing confirmed content."""

    prior_generation: UUID | None = None
    document_id: UUID | None = None
    try:
        source_record = await _lock_source_record(db, command)
        document = await _find_source_document(db, command, source_record)
        if document is None:
            await _run_before_commit(before_commit)
            await db.commit()
            return False
        document_id = document.id
        if document.deleted_at is None:
            document.deleted_at = datetime.now(timezone.utc)
            document.deleted_by = command.owner_id
            document.deletion_reason = "provider_deleted"
        document.tags = {
            **(document.tags or _source_tags(command)),
            "evidence_invalidated": True,
        }
        prior_generation = invalidate_document_index(document)
        await _run_before_commit(before_commit)
        await db.commit()
    except BaseException:
        await _rollback_preserving_error(db)
        raise
    if document_id is not None:
        await cleanup_invalidated_index(document_id, prior_generation)
    return True


def _normalized_mime(value: str | None) -> str | None:
    if value is None:
        return None
    return value.partition(";")[0].strip().casefold() or None


def _looks_like_type(content: bytes, extension: str) -> bool:
    if extension in {".md", ".markdown", ".txt"}:
        if b"\x00" in content:
            return False
        for encoding in ("utf-8", "gb18030"):
            try:
                content.decode(encoding)
                return True
            except UnicodeDecodeError:
                continue
        return False
    if extension == ".pdf":
        return content.startswith(b"%PDF-")
    if extension == ".doc":
        return content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    if extension in {".docx", ".xlsx", ".pptx"}:
        return content.startswith(b"PK\x03\x04")
    return False


def _is_encrypted(content: bytes, extension: str) -> bool:
    if extension == ".pdf":
        return b"/Encrypt" in content
    if extension in {".doc", ".docx", ".xlsx", ".pptx"} and content.startswith(
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    ):
        return (
            "EncryptionInfo".encode("utf-16le") in content
            and "EncryptedPackage".encode("utf-16le") in content
        )
    if extension in {".docx", ".xlsx", ".pptx"}:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                return any(info.flag_bits & 0x1 for info in archive.infolist())
        except (OSError, zipfile.BadZipFile):
            return False
    return False


async def _attachment_failure(
    db: AsyncSession,
    attachment: EmailAttachment,
    status: str,
    before_commit: BeforeCommit | None = None,
) -> ContinuityAttachmentResult:
    await _run_before_commit(before_commit)
    attachment.status = status
    attachment.last_error_code = status
    await db.commit()
    return ContinuityAttachmentResult(status=status)


def _caller_attachment_matches_locked(
    caller: EmailAttachment | None,
    locked: EmailAttachment,
) -> bool:
    if caller is None:
        return True
    return all(
        getattr(caller, field, None) == getattr(locked, field, None)
        for field in ("id", "provider_attachment_id", "email_message_id")
    )


async def ingest_continuity_attachment(
    db: AsyncSession,
    *,
    command: ContinuityDocumentCommand,
    attachment: EmailAttachment | None = None,
    content: bytes,
    max_size_bytes: int = DEFAULT_ATTACHMENT_MAX_SIZE_BYTES,
    api_key: str | None = None,
    before_commit: BeforeCommit | None = None,
) -> ContinuityAttachmentResult:
    """Parse bytes only under the tenant-bound lock for their persisted source row."""

    temporary_path: Path | None = None
    try:
        if command.source_type != "email_attachment":
            raise UnsupportedContinuitySourceType(
                "attachment ingestion requires email_attachment source type"
            )
        locked_attachment = await _lock_source_record(db, command)
        if not _caller_attachment_matches_locked(attachment, locked_attachment):
            raise ContinuitySourceNotFound("caller attachment does not match locked source")

        if not isinstance(content, bytes) or not content:
            return await _attachment_failure(db, locked_attachment, "parse_failed", before_commit)
        if (
            max_size_bytes <= 0
            or len(content) > max_size_bytes
            or (
                locked_attachment.size_bytes is not None
                and locked_attachment.size_bytes > max_size_bytes
            )
        ):
            return await _attachment_failure(db, locked_attachment, "oversized", before_commit)
        if (
            locked_attachment.size_bytes is not None
            and locked_attachment.size_bytes != len(content)
        ):
            return await _attachment_failure(db, locked_attachment, "parse_failed", before_commit)

        extension = Path(locked_attachment.name or "").suffix.casefold()
        if extension not in SUPPORTED_DOCUMENT_EXTENSIONS:
            return await _attachment_failure(db, locked_attachment, "unsupported", before_commit)
        declared_mime = _normalized_mime(locked_attachment.mime_type)
        expected_mime = _MIME_BY_EXTENSION[extension]
        if declared_mime is not None and declared_mime != expected_mime:
            return await _attachment_failure(db, locked_attachment, "unsupported", before_commit)
        if _is_encrypted(content, extension):
            return await _attachment_failure(db, locked_attachment, "encrypted", before_commit)
        if not _looks_like_type(content, extension):
            return await _attachment_failure(db, locked_attachment, "unsupported", before_commit)

        with tempfile.NamedTemporaryFile(
            prefix="mdos-continuity-",
            suffix=extension,
            delete=False,
        ) as temporary:
            temporary.write(content)
            temporary_path = Path(temporary.name)

        try:
            parsed = await process_document_artifact(
                str(temporary_path),
                extension,
                source_mime_type=declared_mime or expected_mime,
            )
        except Exception:
            return await _attachment_failure(db, locked_attachment, "parse_failed", before_commit)
        markdown = parsed.markdown
        if not markdown.strip():
            return await _attachment_failure(db, locked_attachment, "parse_failed", before_commit)
        content_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()

        def link_attachment(document_id: UUID) -> None:
            locked_attachment.document_id = document_id
            locked_attachment.content_hash = content_hash
            locked_attachment.status = "completed"
            locked_attachment.last_error_code = None

        attachment_command = replace(
            command,
            title=locked_attachment.name or "",
            markdown=markdown,
            content_hash=content_hash,
            link_document=link_attachment,
        )
        try:
            _validate_command(attachment_command)
            validated_parse = _parse_artifact(attachment_command, parsed)
        except ValueError:
            return await _attachment_failure(db, locked_attachment, "parse_failed", before_commit)
        document_result = await _upsert_locked_continuity_document(
            db,
            command=attachment_command,
            source_record=locked_attachment,
            parsed=validated_parse,
            api_key=api_key,
            before_commit=before_commit,
        )
        return ContinuityAttachmentResult(
            status="completed",
            document_result=document_result,
        )
    except BaseException:
        await _rollback_preserving_error(db)
        raise
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
