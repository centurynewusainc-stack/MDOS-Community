from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import secrets
import threading
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from app.config import settings
from app.models.audit import KnowledgeAuditEvent
from app.models.decision import DecisionEvidence
from app.models.document import Document
from app.models.ingestion import DataSource, IngestionJob, SourceFile
from app.models.memory import MemoryEvidence
from app.services.document_index import invalidate_document_index
from app.services.desktop_root_registry import (
    DesktopRootRegistry,
    DesktopRootRegistryError,
)
from app.services.document_processor import supported_extensions
from app.services.local_source import scan_local_source
from app.services.local_source_policy import LocalSourcePolicy, LocalSourcePolicyError


class DesktopSourceLifecycleError(RuntimeError):
    pass


@dataclass(frozen=True)
class RevokeConfirmation:
    source_id: UUID
    retention_mode: str
    state_digest: str
    expires_at: datetime


class RevokeConfirmationStore:
    def __init__(self, *, ttl_seconds: int = 600):
        self.ttl_seconds = ttl_seconds
        self._records: dict[str, RevokeConfirmation] = {}
        self._lock = threading.Lock()

    def issue(
        self,
        *,
        source_id: UUID,
        retention_mode: str,
        state_digest: str,
        now: datetime | None = None,
    ) -> tuple[str, datetime]:
        current = now or datetime.now(timezone.utc)
        expires_at = current + timedelta(seconds=self.ttl_seconds)
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._records[token] = RevokeConfirmation(
                source_id=source_id,
                retention_mode=retention_mode,
                state_digest=state_digest,
                expires_at=expires_at,
            )
        return token, expires_at

    def consume(
        self,
        token: str,
        *,
        source_id: UUID,
        retention_mode: str,
        state_digest: str,
        now: datetime | None = None,
    ) -> None:
        current = now or datetime.now(timezone.utc)
        with self._lock:
            record = self._records.pop(token, None)
        if (
            record is None
            or record.expires_at <= current
            or record.source_id != source_id
            or record.retention_mode != retention_mode
            or not secrets.compare_digest(record.state_digest, state_digest)
        ):
            raise DesktopSourceLifecycleError(
                "desktop source revoke confirmation is invalid or expired"
            )


@dataclass(frozen=True)
class RevokeDocumentDisposition:
    eligible: bool
    reason: str


@dataclass(frozen=True)
class DesktopRevokeSnapshot:
    source: DataSource
    source_file_count: int
    documents: tuple[Document, ...]
    eligible_documents: tuple[Document, ...]
    retained_counts: dict[str, int]
    active_jobs: int
    state_digest: str


_REVOKE_CONFIRMATIONS = RevokeConfirmationStore()
_USER_CURATION_AUDIT_ACTIONS = (
    "document.updated",
    "document.locked",
    "document.unlocked",
)


def classify_revoke_document(
    document: Any,
    *,
    source_id: UUID,
    source_ids: set[UUID],
    evidence_count: int,
    user_edit_count: int = 0,
) -> RevokeDocumentDisposition:
    tags = document.tags if isinstance(getattr(document, "tags", None), dict) else {}
    if getattr(document, "deleted_at", None) is not None:
        return RevokeDocumentDisposition(False, "other")
    if getattr(document, "merged_into_id", None) is not None:
        return RevokeDocumentDisposition(False, "merged")
    if len(source_ids) != 1 or source_id not in source_ids:
        return RevokeDocumentDisposition(False, "multi_source")
    if evidence_count:
        return RevokeDocumentDisposition(False, "evidence_linked")
    if user_edit_count or bool(tags.get("locked")):
        return RevokeDocumentDisposition(False, "user_modified")
    if tags.get("source_read_only") is not True or tags.get("source_id") != str(source_id):
        return RevokeDocumentDisposition(False, "user_modified")
    return RevokeDocumentDisposition(True, "eligible")


def _validated_patterns(patterns: list[str], *, name: str) -> list[str]:
    if len(patterns) > 64:
        raise DesktopSourceLifecycleError(f"{name} contains too many patterns")
    normalized: list[str] = []
    for pattern in patterns:
        if (
            not isinstance(pattern, str)
            or not pattern
            or len(pattern) > 256
            or any(ord(character) < 32 or ord(character) == 127 for character in pattern)
        ):
            raise DesktopSourceLifecycleError(f"{name} contains an invalid pattern")
        normalized.append(pattern)
    return normalized


def _canonical_candidate(candidate_path: Path) -> Path:
    try:
        policy = LocalSourcePolicy(
            profile="desktop",
            authorized_roots=[candidate_path],
            legacy_enabled=True,
        )
        return policy.authorize(candidate_path)
    except LocalSourcePolicyError as exc:
        raise DesktopSourceLifecycleError("desktop source root is unsafe") from exc


def desktop_display_path(path: Path) -> str:
    home = Path.home().resolve()
    try:
        relative = path.relative_to(home)
    except ValueError:
        return f"…/{path.name}"
    parts = relative.parts
    if not parts:
        return "~"
    if len(parts) == 1:
        return f"~/{parts[0]}"
    return f"~/…/{parts[-1]}"


def desktop_source_summary(source: DataSource) -> dict[str, Any]:
    config = source.connection_config if isinstance(source.connection_config, dict) else {}
    display_path = config.get("display_path")
    if not isinstance(display_path, str) or not display_path.startswith(("~/", "…/")):
        display_path = f"…/{Path(str(source.root_path)).name}"
    return {
        "id": source.id,
        "name": source.name,
        "display_path": display_path,
        "enabled": source.enabled,
        "status": source.status,
        "read_only": source.read_only,
        "sync_mode": source.sync_mode,
        "ai_content_policy": source.ai_content_policy,
    }


async def preview_desktop_root(
    candidate_path: Path,
    *,
    include_patterns: list[str],
    exclude_patterns: list[str],
) -> dict[str, Any]:
    includes = _validated_patterns(include_patterns, name="include_patterns")
    excludes = _validated_patterns(exclude_patterns, name="exclude_patterns")
    canonical = _canonical_candidate(candidate_path)
    policy = LocalSourcePolicy(
        profile="desktop",
        authorized_roots=[canonical],
        legacy_enabled=True,
    )
    diagnostics = []
    files = await asyncio.to_thread(
        scan_local_source,
        str(canonical),
        includes,
        excludes,
        limit=5_000,
        traversal_entry_budget=50_000,
        diagnostics=diagnostics,
        policy=policy,
        truncate_on_limit=True,
    )
    diagnostic_reasons = {item.reason for item in diagnostics}
    return {
        "display_path": desktop_display_path(canonical),
        "supported_extensions": sorted(supported_extensions()),
        "excluded_patterns": excludes,
        "total": len(files),
        "new_count": len(files),
        "changed_count": 0,
        "unchanged_count": 0,
        "moved_count": 0,
        "missing_count": 0,
        "collision_count": 0,
        "warning_count": len(diagnostics),
        "incomplete": bool(diagnostics),
        "limit_reached": "file_limit_exceeded" in diagnostic_reasons,
        "traversal_limit_reached": "traversal_limit_exceeded" in diagnostic_reasons,
        "items": [
            {
                "relative_path": item.relative_path,
                "historical_path": None,
                "size_bytes": item.size_bytes,
                "status": "new",
            }
            for item in files
        ],
    }


def validate_desktop_source_authorization(
    source: Any,
    *,
    registry: DesktopRootRegistry | None = None,
) -> Path:
    connection_config = getattr(source, "connection_config", None)
    raw_authorization_id = (
        connection_config.get("desktop_authorization_id")
        if isinstance(connection_config, dict)
        else None
    )
    try:
        authorization_id = UUID(str(raw_authorization_id))
    except (TypeError, ValueError) as exc:
        raise DesktopSourceLifecycleError(
            "desktop source authorization is missing"
        ) from exc
    target_registry = registry or DesktopRootRegistry()
    try:
        authorized_path = target_registry.resolve(authorization_id)
    except DesktopRootRegistryError as exc:
        raise DesktopSourceLifecycleError(
            "desktop source authorization is unavailable"
        ) from exc
    try:
        source_path = Path(str(source.root_path)).resolve(strict=True)
    except OSError as exc:
        raise DesktopSourceLifecycleError("desktop source root is unavailable") from exc
    if source_path != authorized_path:
        raise DesktopSourceLifecycleError("desktop source authorization does not match")
    return authorized_path


async def register_desktop_source(
    db,
    *,
    workspace: Any,
    registry: DesktopRootRegistry | None,
    candidate_path: Path,
    name: str,
    include_patterns: list[str],
    exclude_patterns: list[str],
    ai_content_policy: str,
) -> DataSource:
    normalized_name = str(name).strip()
    if not normalized_name or len(normalized_name) > 255:
        raise DesktopSourceLifecycleError("desktop source name is invalid")
    if ai_content_policy not in {"local_only", "allow_cloud"}:
        raise DesktopSourceLifecycleError("desktop source AI policy is invalid")
    includes = _validated_patterns(include_patterns, name="include_patterns")
    excludes = _validated_patterns(exclude_patterns, name="exclude_patterns")
    canonical = _canonical_candidate(candidate_path)
    target_registry = registry or DesktopRootRegistry()
    was_active = canonical in target_registry.active_roots()
    authorization = target_registry.authorize(canonical)
    existing = (
        await db.execute(
            select(DataSource).where(
                DataSource.organization_id == workspace.organization.id,
                DataSource.kind == "local_directory",
                DataSource.root_path == str(canonical),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.name = normalized_name
        existing.include_patterns = includes
        existing.exclude_patterns = excludes
        existing.ai_content_policy = ai_content_policy
        existing.sync_mode = "local_only"
        existing.read_only = True
        existing.enabled = True
        existing.status = "ready"
        existing.auto_sync = False
        existing.next_sync_at = None
        existing.connection_config = {
            "desktop_authorization_id": str(authorization.authorization_id),
            "display_path": desktop_display_path(canonical),
        }
        try:
            await db.commit()
            await db.refresh(existing)
        except BaseException:
            await db.rollback()
            if not was_active:
                try:
                    target_registry.revoke(authorization.authorization_id)
                except DesktopRootRegistryError:
                    pass
            raise
        return existing

    source = DataSource(
        organization_id=workspace.organization.id,
        created_by=workspace.user.id,
        name=normalized_name,
        kind="local_directory",
        root_path=str(canonical),
        device_id=settings.LOCAL_DEVICE_ID,
        sync_mode="local_only",
        ai_content_policy=ai_content_policy,
        include_patterns=includes,
        exclude_patterns=excludes,
        read_only=True,
        enabled=True,
        status="ready",
        connection_config={
            "desktop_authorization_id": str(authorization.authorization_id),
            "display_path": desktop_display_path(canonical),
        },
        auto_sync=False,
    )
    db.add(source)
    try:
        await db.flush()
        await db.commit()
        await db.refresh(source)
    except BaseException:
        await db.rollback()
        if not was_active:
            try:
                target_registry.revoke(authorization.authorization_id)
            except DesktopRootRegistryError:
                pass
        raise
    return source


async def _get_desktop_source(
    db,
    *,
    source_id: UUID,
    organization_id: UUID,
    for_update: bool,
) -> DataSource:
    statement = select(DataSource).where(
        DataSource.id == source_id,
        DataSource.organization_id == organization_id,
        DataSource.kind == "local_directory",
    )
    if for_update:
        statement = statement.with_for_update()
    source = (await db.execute(statement)).scalar_one_or_none()
    if source is None:
        raise DesktopSourceLifecycleError("desktop source was not found")
    return source


async def _active_job_count(db, *, source_id: UUID) -> int:
    result = await db.execute(
        select(func.count(IngestionJob.id)).where(
            IngestionJob.source_id == source_id,
            IngestionJob.status.in_(("queued", "running")),
        )
    )
    return int(result.scalar_one() or 0)


async def set_desktop_source_enabled(
    db,
    *,
    organization_id: UUID,
    source_id: UUID,
    enabled: bool,
    registry: DesktopRootRegistry | None = None,
) -> DataSource:
    source = await _get_desktop_source(
        db,
        source_id=source_id,
        organization_id=organization_id,
        for_update=True,
    )
    active_jobs = await _active_job_count(db, source_id=source.id)
    if enabled:
        validate_desktop_source_authorization(source, registry=registry)
        source.enabled = True
        source.status = "ready"
    else:
        source.enabled = False
        source.auto_sync = False
        source.next_sync_at = None
        source.status = "pausing" if active_jobs else "paused"
    await db.commit()
    await db.refresh(source)
    return source


def _snapshot_digest(
    *,
    source: DataSource,
    source_files: list[SourceFile],
    documents: list[Document],
    source_ids_by_document: dict[UUID, set[UUID]],
    evidence_by_document: dict[UUID, int],
    user_edits_by_document: dict[UUID, int],
    active_jobs: int,
) -> str:
    payload = {
        "source": {
            "id": str(source.id),
            "enabled": bool(source.enabled),
            "status": source.status,
            "updated_at": (
                source.updated_at.isoformat()
                if getattr(source, "updated_at", None) is not None
                else None
            ),
            "authorization_id": (
                source.connection_config or {}
            ).get("desktop_authorization_id"),
        },
        "active_jobs": active_jobs,
        "source_files": sorted(
            (
                str(item.id),
                str(item.document_id) if item.document_id else None,
                item.status,
                item.content_hash,
            )
            for item in source_files
        ),
        "documents": sorted(
            (
                str(document.id),
                document.version,
                document.content_hash,
                document.deleted_at.isoformat() if document.deleted_at else None,
                str(document.merged_into_id) if document.merged_into_id else None,
                sorted(
                    str(value)
                    for value in source_ids_by_document.get(document.id, set())
                ),
                evidence_by_document.get(document.id, 0),
                user_edits_by_document.get(document.id, 0),
                str(getattr(document, "project_id", None) or ""),
                str(getattr(document, "folder_id", None) or ""),
                getattr(document, "summary", None),
                getattr(document, "visibility", None),
                sorted(
                    str(value)
                    for value in (
                        getattr(document, "allowed_user_ids", None) or []
                    )
                ),
                getattr(document, "ai_content_policy", None),
                document.tags or {},
                (
                    document.updated_at.isoformat()
                    if getattr(document, "updated_at", None) is not None
                    else None
                ),
            )
            for document in documents
        ),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


async def load_desktop_revoke_snapshot(
    db,
    *,
    organization_id: UUID,
    source_id: UUID,
    for_update: bool = False,
) -> DesktopRevokeSnapshot:
    source = await _get_desktop_source(
        db,
        source_id=source_id,
        organization_id=organization_id,
        for_update=for_update,
    )
    source_files = list(
        (
            await db.execute(select(SourceFile).where(SourceFile.source_id == source.id))
        )
        .scalars()
        .all()
    )
    document_ids = sorted(
        {item.document_id for item in source_files if item.document_id is not None},
        key=str,
    )
    if document_ids:
        document_statement = (
            select(Document)
            .where(
                Document.id.in_(document_ids),
                Document.organization_id == organization_id,
            )
            .order_by(Document.id)
        )
        if for_update:
            document_statement = document_statement.with_for_update()
        documents = list(
            (await db.execute(document_statement)).scalars().all()
        )
    else:
        documents = []
    scoped_document_ids = [document.id for document in documents]
    source_ids_by_document: dict[UUID, set[UUID]] = {
        document_id: set() for document_id in scoped_document_ids
    }
    evidence_by_document: dict[UUID, int] = {
        document_id: 0 for document_id in scoped_document_ids
    }
    user_edits_by_document: dict[UUID, int] = {
        document_id: 0 for document_id in scoped_document_ids
    }
    if scoped_document_ids:
        mapping_rows = (
            await db.execute(
                select(SourceFile.document_id, SourceFile.source_id).where(
                    SourceFile.document_id.in_(scoped_document_ids)
                )
            )
        ).all()
        for document_id, mapped_source_id in mapping_rows:
            source_ids_by_document.setdefault(document_id, set()).add(mapped_source_id)
        memory_rows = (
            await db.execute(
                select(MemoryEvidence.document_id, func.count(MemoryEvidence.id))
                .where(MemoryEvidence.document_id.in_(scoped_document_ids))
                .group_by(MemoryEvidence.document_id)
            )
        ).all()
        decision_rows = (
            await db.execute(
                select(DecisionEvidence.document_id, func.count(DecisionEvidence.id))
                .where(
                    DecisionEvidence.document_id.in_(scoped_document_ids),
                    DecisionEvidence.detached_at.is_(None),
                )
                .group_by(DecisionEvidence.document_id)
            )
        ).all()
        for document_id, count in (*memory_rows, *decision_rows):
            evidence_by_document[document_id] = (
                evidence_by_document.get(document_id, 0) + int(count or 0)
            )
        user_edit_rows = (
            await db.execute(
                select(
                    KnowledgeAuditEvent.document_id,
                    func.count(KnowledgeAuditEvent.id),
                )
                .where(
                    KnowledgeAuditEvent.organization_id == organization_id,
                    KnowledgeAuditEvent.document_id.in_(scoped_document_ids),
                    KnowledgeAuditEvent.action.in_(_USER_CURATION_AUDIT_ACTIONS),
                )
                .group_by(KnowledgeAuditEvent.document_id)
            )
        ).all()
        for document_id, count in user_edit_rows:
            user_edits_by_document[document_id] = int(count or 0)

    eligible: list[Document] = []
    retained_counts = {
        "user_modified": 0,
        "merged": 0,
        "multi_source": 0,
        "evidence_linked": 0,
        "other": 0,
    }
    for document in documents:
        disposition = classify_revoke_document(
            document,
            source_id=source.id,
            source_ids=source_ids_by_document.get(document.id, set()),
            evidence_count=evidence_by_document.get(document.id, 0),
            user_edit_count=user_edits_by_document.get(document.id, 0),
        )
        if disposition.eligible:
            eligible.append(document)
        else:
            retained_counts[disposition.reason] += 1

    active_jobs = await _active_job_count(db, source_id=source.id)
    return DesktopRevokeSnapshot(
        source=source,
        source_file_count=len(source_files),
        documents=tuple(documents),
        eligible_documents=tuple(eligible),
        retained_counts=retained_counts,
        active_jobs=active_jobs,
        state_digest=_snapshot_digest(
            source=source,
            source_files=source_files,
            documents=documents,
            source_ids_by_document=source_ids_by_document,
            evidence_by_document=evidence_by_document,
            user_edits_by_document=user_edits_by_document,
            active_jobs=active_jobs,
        ),
    )


async def preview_desktop_source_revoke(
    db,
    *,
    organization_id: UUID,
    source_id: UUID,
    retention_mode: str,
    confirmation_store: RevokeConfirmationStore | None = None,
) -> dict[str, Any]:
    if retention_mode not in {"keep_imported", "delete_imported"}:
        raise DesktopSourceLifecycleError("desktop source retention mode is invalid")
    snapshot = await load_desktop_revoke_snapshot(
        db,
        organization_id=organization_id,
        source_id=source_id,
    )
    store = confirmation_store or _REVOKE_CONFIRMATIONS
    token, expires_at = store.issue(
        source_id=source_id,
        retention_mode=retention_mode,
        state_digest=snapshot.state_digest,
    )
    retained_documents = len(snapshot.documents) - len(snapshot.eligible_documents)
    return {
        "source_id": source_id,
        "retention_mode": retention_mode,
        "source_files": snapshot.source_file_count,
        "eligible_documents": (
            len(snapshot.eligible_documents)
            if retention_mode == "delete_imported"
            else 0
        ),
        "retained_documents": (
            retained_documents
            if retention_mode == "delete_imported"
            else len(snapshot.documents)
        ),
        "retained_user_modified": snapshot.retained_counts["user_modified"],
        "retained_merged": snapshot.retained_counts["merged"],
        "retained_multi_source": snapshot.retained_counts["multi_source"],
        "retained_evidence_linked": snapshot.retained_counts["evidence_linked"],
        "active_jobs": snapshot.active_jobs,
        "confirmation_token": token,
        "expires_at": expires_at,
    }


async def revoke_desktop_source(
    db,
    *,
    organization_id: UUID,
    actor_id: UUID,
    source_id: UUID,
    retention_mode: str,
    confirmation_token: str,
    registry: DesktopRootRegistry | None = None,
    confirmation_store: RevokeConfirmationStore | None = None,
) -> tuple[DataSource, tuple[tuple[UUID, UUID], ...]]:
    if retention_mode not in {"keep_imported", "delete_imported"}:
        raise DesktopSourceLifecycleError("desktop source retention mode is invalid")
    snapshot = await load_desktop_revoke_snapshot(
        db,
        organization_id=organization_id,
        source_id=source_id,
        for_update=True,
    )
    if snapshot.active_jobs:
        raise DesktopSourceLifecycleError(
            "desktop source has an active ingestion job"
        )
    store = confirmation_store or _REVOKE_CONFIRMATIONS
    store.consume(
        confirmation_token,
        source_id=source_id,
        retention_mode=retention_mode,
        state_digest=snapshot.state_digest,
    )
    config = (
        snapshot.source.connection_config
        if isinstance(snapshot.source.connection_config, dict)
        else {}
    )
    try:
        authorization_id = UUID(str(config.get("desktop_authorization_id")))
    except (TypeError, ValueError) as exc:
        raise DesktopSourceLifecycleError(
            "desktop source authorization is missing"
        ) from exc
    target_registry = registry or DesktopRootRegistry()
    try:
        target_registry.revoke(authorization_id)
    except DesktopRootRegistryError as exc:
        raise DesktopSourceLifecycleError(
            "desktop source authorization could not be revoked"
        ) from exc

    cleanup_generations: list[tuple[UUID, UUID]] = []
    snapshot.source.enabled = False
    snapshot.source.auto_sync = False
    snapshot.source.next_sync_at = None
    snapshot.source.status = "revoked"
    snapshot.source.last_error = None
    if retention_mode == "delete_imported":
        now = datetime.now(timezone.utc)
        for document in snapshot.eligible_documents:
            generation = invalidate_document_index(document)
            document.deleted_at = now
            document.deleted_by = actor_id
            document.deletion_reason = "desktop_source_revoked"
            if generation is not None:
                cleanup_generations.append((document.id, generation))
    try:
        await db.commit()
        await db.refresh(snapshot.source)
    except BaseException as exc:
        await db.rollback()
        raise DesktopSourceLifecycleError(
            "desktop authorization was revoked but database cleanup failed"
        ) from exc
    return snapshot.source, tuple(cleanup_generations)
