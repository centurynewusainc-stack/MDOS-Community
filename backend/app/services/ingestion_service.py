from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import tempfile
import time
from dataclasses import dataclass, field
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import advisory_lock_session, async_session
from app.config import DeploymentProfile, settings
from app.connectors.base import CloudDriveConnector
from app.connectors.registry import get_connector
from app.models.document import Document, DocumentVersion, Folder
from app.models.ingestion import DataSource, IngestionJob, ParseArtifact, SourceFile
from app.models.organization_settings import OrganizationSettings
from app.services.document_classifier import classify_document
from app.services.automatic_classification import (
    classification_metadata_values,
    classification_protection_reason,
    classification_snapshot,
)
from app.services.ai_policy import (
    AIProviderError,
    CloudExportForbidden,
    InvalidAIExecutionPolicy,
    effective_content_policy,
    effective_document_content_policy,
    load_ai_execution_policy,
)
from app.services.document_index import (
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
from app.services.document_processing import (
    document_processing_error_code,
    ensure_document_processing_job,
)
from app.services.memory_extraction_service import (
    automatic_memory_extraction_enabled,
    schedule_memory_extraction,
)
from app.services.local_source import (
    CachedFileHash,
    LocalFile,
    LocalSourceError,
    scan_local_source,
    title_from_text,
    verified_local_snapshot,
)
from app.services.local_source_policy import PolicyDiagnostic
from app.services.parse_artifacts import record_failed_parse_artifact, record_parse_artifact

logger = logging.getLogger("mdos.ingestion")
_running_jobs: set[UUID] = set()
_background_tasks: set[asyncio.Task] = set()
JOB_LEASE_SECONDS = 600


class LeaseLostError(RuntimeError):
    """A different worker owns this durable job; stop before mutating content."""


def _advisory_key(value: UUID) -> int:
    """A stable signed 64-bit PostgreSQL advisory-lock key."""

    return int.from_bytes(hashlib.sha256(value.bytes).digest()[:8], "big", signed=True)


@dataclass
class AdvisoryJobLock:
    """Session-level fence held on an independent connection for one whole job."""

    session: AsyncSession | None = None
    acquired: bool = False
    postgres: bool = False
    acquired_keys: list[int] = field(default_factory=list)

    async def acquire(self, *, job_id: UUID, source_id: UUID | None) -> bool:
        self.session = advisory_lock_session()
        bind = self.session.get_bind()
        self.postgres = bind.dialect.name == "postgresql"
        if not self.postgres:
            # Fakes/SQLite cannot implement session-level PostgreSQL locks.
            self.acquired = True
            return True
        keys = [_advisory_key(job_id)] + ([_advisory_key(source_id)] if source_id else [])
        try:
            for key in keys:
                held = (await self.session.execute(
                    text("select pg_try_advisory_lock(:key)"),
                    {"key": key},
                )).scalar_one()
                if not held:
                    await self.close()
                    return False
                self.acquired_keys.append(key)
        except BaseException:
            await self.close(invalidate=True)
            raise
        self.acquired = True
        return True

    async def close(self, *, invalidate: bool = False) -> None:
        session = self.session
        if session is not None and self.postgres and not invalidate:
            try:
                for key in reversed(self.acquired_keys):
                    released = (await session.execute(
                        text("select pg_advisory_unlock(:key)"),
                        {"key": key},
                    )).scalar_one()
                    if not released:
                        raise RuntimeError("PostgreSQL advisory lock was not owned")
            except BaseException as exc:
                invalidate = True
                logger.error(
                    "advisory_lock_release_failed error=%s",
                    type(exc).__name__,
                )
        if session is not None and invalidate:
            try:
                await session.invalidate()
            except BaseException as exc:
                logger.error(
                    "advisory_lock_invalidate_failed error=%s",
                    type(exc).__name__,
                )
        if session is not None:
            try:
                await session.close()
            except BaseException as exc:
                logger.error(
                    "advisory_lock_session_close_failed error=%s",
                    type(exc).__name__,
                )
        self.session = None
        self.acquired = False
        self.acquired_keys.clear()


async def _commit_if_owned(db: AsyncSession, lease: "LeaseGuard | None") -> None:
    if lease is None:
        await db.commit()
        return
    if (
        not lease.active
        or lease.failure is not None
        or not lease.advisory_lock
        or not lease.advisory_lock.acquired
    ):
        raise LeaseLostError("摄取任务租约已失效")
    result = await db.execute(
        update(IngestionJob)
        .where(
            IngestionJob.id == lease.job_id,
            IngestionJob.status == "running",
            IngestionJob.lease_owner == lease.lease_owner,
        )
        .values(
            lease_expires_at=datetime.now(timezone.utc)
            + timedelta(seconds=JOB_LEASE_SECONDS)
        )
    )
    if result.rowcount != 1:
        lease.active = False
        await db.rollback()
        raise LeaseLostError("摄取任务租约已由其他 worker 接管")
    await db.commit()


async def _schedule_ingested_document_memory(
    db: AsyncSession,
    *,
    document_id: UUID,
    organization_id: UUID,
    user_id: UUID,
) -> None:
    """Schedule the optional side effect after the caller's durable commit."""

    if automatic_memory_extraction_enabled():
        await schedule_memory_extraction(
            db, document_id, organization_id, user_id
        )


async def renew_ingestion_lease(*, job_id: UUID, lease_owner: str) -> bool:
    """Renew only the still-running lease owned by this opaque worker token."""

    async with async_session() as lease_db:
        result = await lease_db.execute(
            update(IngestionJob)
            .where(
                IngestionJob.id == job_id,
                IngestionJob.status == "running",
                IngestionJob.lease_owner == lease_owner,
            )
            .values(lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=JOB_LEASE_SECONDS))
        )
        if result.rowcount != 1:
            await lease_db.rollback()
            return False
        await lease_db.commit()
    return True


@dataclass
class LeaseGuard:
    job_id: UUID
    lease_owner: str
    active: bool = True
    advisory_lock: AdvisoryJobLock | None = None
    failure: BaseException | None = None
    _task: asyncio.Task | None = None

    async def ensure(self) -> None:
        if (
            not self.active
            or self.failure is not None
            or self.advisory_lock is None
            or not self.advisory_lock.acquired
            or not await renew_ingestion_lease(job_id=self.job_id, lease_owner=self.lease_owner)
        ):
            self.active = False
            raise LeaseLostError("摄取任务租约已由其他 worker 接管")

    def start(self) -> None:
        async def heartbeat() -> None:
            while self.active:
                await asyncio.sleep(max(0.01, JOB_LEASE_SECONDS / 3))
                try:
                    await self.ensure()
                except BaseException as exc:
                    self.failure = exc
                    self.active = False
                    return
        self._task = asyncio.create_task(heartbeat())

    async def stop(self) -> None:
        self.active = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass


async def _finalize_job_if_owned(*, job_id: UUID, lease_owner: str, values: dict) -> bool:
    """Final status is a CAS too, so a stale worker cannot overwrite a takeover."""

    async with async_session() as lease_db:
        result = await lease_db.execute(
            update(IngestionJob)
            .where(
                IngestionJob.id == job_id,
                IngestionJob.status == "running",
                IngestionJob.lease_owner == lease_owner,
            )
            .values(**values, lease_owner=None, lease_expires_at=None)
        )
        if result.rowcount != 1:
            await lease_db.rollback()
            return False
        await lease_db.commit()
    return True


@dataclass(frozen=True)
class IncrementalPlan:
    to_parse: list[str]
    missing: list[str]
    delete_source_files: bool = False
    copy_source_files: bool = False


@dataclass
class LocalIdentityPlan:
    planned_moves: dict[SourceFile, str]
    collision_paths: set[str]
    collision_mappings: set[SourceFile]


def plan_local_identities(
    *,
    previous: dict[str, SourceFile],
    discovered: list[LocalFile],
) -> LocalIdentityPlan:
    """Plan strict one-to-one inode moves without mutating persisted rows."""

    identity_index: dict[tuple[int, int], list[SourceFile]] = {}
    for mapping in previous.values():
        if (
            mapping.status == "active"
            and mapping.local_device is not None
            and mapping.local_inode is not None
        ):
            identity_index.setdefault(
                (mapping.local_device, mapping.local_inode), []
            ).append(mapping)

    discovered_identity_index: dict[tuple[int, int], list[LocalFile]] = {}
    files_without_identity: list[LocalFile] = []
    for file in discovered:
        if file._device is not None and file._inode is not None:
            discovered_identity_index.setdefault(
                (file._device, file._inode), []
            ).append(file)
        else:
            files_without_identity.append(file)

    collision_paths: set[str] = set()
    collision_mappings: set[SourceFile] = set()
    identity_candidates: list[LocalFile] = []
    for identity, discovered_group in discovered_identity_index.items():
        if len(discovered_group) != 1:
            collision_paths.update(file.relative_path for file in discovered_group)
            collision_mappings.update(identity_index.get(identity, []))
            continue
        identity_candidates.extend(discovered_group)
    identity_candidates.extend(files_without_identity)

    planned_moves: dict[SourceFile, str] = {}
    for file in identity_candidates:
        candidates = (
            identity_index.get((file._device, file._inode), [])
            if file._device is not None and file._inode is not None
            else [
                mapping for mapping in previous.values()
                if mapping.status == "active"
                and mapping.local_device is None
                and mapping.local_inode is None
                and mapping.content_hash == file.content_hash
            ]
        )
        if len(candidates) == 1:
            planned_moves[candidates[0]] = file.relative_path
        elif len(candidates) > 1:
            collision_paths.add(file.relative_path)
            collision_mappings.update(candidates)

    while True:
        moving = set(planned_moves)
        invalid_moves: list[tuple[SourceFile, SourceFile, str]] = []
        for moving_mapping, target_path in planned_moves.items():
            target = previous.get(target_path)
            if target is not None and target not in moving and target.status != "missing":
                invalid_moves.append((moving_mapping, target, target_path))
        if not invalid_moves:
            break
        for moving_mapping, target, target_path in invalid_moves:
            collision_paths.add(target_path)
            collision_mappings.update({moving_mapping, target})
            planned_moves.pop(moving_mapping, None)

    return LocalIdentityPlan(planned_moves, collision_paths, collision_mappings)


def diagnostic_protects(relative_path: str, diagnostic: PolicyDiagnostic) -> bool:
    if diagnostic.reason == "diagnostics_suppressed" or diagnostic.relative_path in {"", "."}:
        return True
    locator = diagnostic.relative_path.rstrip("/")
    return relative_path == locator or relative_path.startswith(f"{locator}/")


@dataclass(frozen=True)
class RetryIdentity:
    root_job_id: UUID | str
    attempt: int


def resumable_statuses() -> set[str]:
    """Only unfinished persisted jobs may be picked up after a restart."""

    return {"queued", "running"}


def is_stale_running_job(job: IngestionJob, now: datetime) -> bool:
    """A live lease is never reset merely because the process restarted."""

    return job.status == "running" and (
        job.lease_expires_at is None or job.lease_expires_at <= now
    )


def retry_identity(*, job_id: UUID | str, root_job_id: UUID | str | None, attempt: int) -> RetryIdentity:
    """Keep an immutable retry lineage instead of overwriting a past attempt."""

    return RetryIdentity(root_job_id=root_job_id or job_id, attempt=attempt + 1)


def retry_job_fields(*, previous: IngestionJob) -> dict:
    """Fields for an immutable retry record; callers persist a new job."""

    identity = retry_identity(
        job_id=previous.id,
        root_job_id=previous.root_job_id,
        attempt=previous.attempt,
    )
    return {
        "organization_id": previous.organization_id,
        "source_id": previous.source_id,
        "document_id": getattr(previous, "document_id", None),
        "job_kind": getattr(previous, "job_kind", "source_sync"),
        "requested_by": previous.requested_by,
        "retry_of_id": previous.id,
        "root_job_id": identity.root_job_id,
        "attempt": identity.attempt,
        "max_attempts": previous.max_attempts,
        "status": "queued",
        "result": dict(getattr(previous, "result", None) or {}),
    }


def build_incremental_plan(
    *,
    previous: dict[str, SourceFile],
    discovered: list[LocalFile],
) -> IncrementalPlan:
    """Select changed inputs while preserving the source tree untouched."""

    found = {file.relative_path for file in discovered}
    return IncrementalPlan(
        to_parse=[
            file.relative_path
            for file in discovered
            if getattr(file, "read_error", None) is None
            and (file.relative_path not in previous or previous[file.relative_path].content_hash != file.content_hash)
        ],
        missing=sorted(set(previous) - found),
    )


def local_document_tags(*, source_id: UUID, relative_path: str) -> dict:
    """Store only the source-relative locator, never a host filesystem path."""

    return {
        "source_read_only": True,
        "source_id": str(source_id),
        "source_path": relative_path,
    }


def enqueue_ingestion_job(job_id: UUID) -> None:
    task = asyncio.create_task(run_ingestion_job(job_id))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def resume_incomplete_jobs(
    *,
    source_kind: str | None = None,
    device_id: str | None = None,
    job_kind: str | None = None,
) -> int:
    """Recover queued work plus expired leases, scoped to the owning connector."""

    now = datetime.now(timezone.utc)
    async with async_session() as db:
        query = select(IngestionJob).where(
            IngestionJob.status.in_(resumable_statuses())
        )
        if job_kind is not None:
            query = query.where(IngestionJob.job_kind == job_kind)
        if source_kind is not None:
            query = query.join(
                DataSource,
                IngestionJob.source_id == DataSource.id,
            ).where(DataSource.kind == source_kind)
        if device_id is not None:
            if source_kind is None:
                query = query.join(
                    DataSource,
                    IngestionJob.source_id == DataSource.id,
                )
            query = query.where(DataSource.device_id == device_id)
        query = query.with_for_update(skip_locked=True)
        candidates = list((await db.execute(query)).scalars().all())
        jobs = [job for job in candidates if job.status == "queued" or is_stale_running_job(job, now)]
        job_ids = [job.id for job in jobs]
        if job_ids:
            await db.execute(
                IngestionJob.__table__.update()
                .where(IngestionJob.id.in_(job_ids))
                .values(status="queued", lease_owner=None, lease_expires_at=None)
            )
            await db.commit()
    for job_id in job_ids:
        enqueue_ingestion_job(job_id)
    return len(job_ids)


async def schedule_due_cloud_sources() -> int:
    now = datetime.now(timezone.utc)
    job_ids: list[UUID] = []
    async with async_session() as db:
        result = await db.execute(
            select(DataSource)
            .where(
                DataSource.kind == "microsoft_graph",
                DataSource.enabled.is_(True),
                DataSource.auto_sync.is_(True),
                (DataSource.next_sync_at.is_(None) | (DataSource.next_sync_at <= now)),
            )
            .order_by(DataSource.next_sync_at.asc().nullsfirst())
            .limit(20)
            .with_for_update(skip_locked=True)
        )
        for source in result.scalars().all():
            running_result = await db.execute(
                select(IngestionJob.id).where(
                    IngestionJob.source_id == source.id,
                    IngestionJob.status.in_(["queued", "running"]),
                )
            )
            if running_result.scalar_one_or_none():
                continue
            job = IngestionJob(
                organization_id=source.organization_id,
                source_id=source.id,
                requested_by=source.created_by,
                status="queued",
            )
            db.add(job)
            await db.flush()
            job_ids.append(job.id)
            source.next_sync_at = now + timedelta(minutes=max(15, source.sync_interval_minutes))
        await db.commit()
    for job_id in job_ids:
        enqueue_ingestion_job(job_id)
    return len(job_ids)


async def cloud_sync_scheduler_loop() -> None:
    while True:
        try:
            scheduled = await schedule_due_cloud_sources()
            if scheduled:
                logger.info("scheduled_cloud_ingestion_jobs count=%d", scheduled)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("cloud_sync_scheduler_failed")
        await asyncio.sleep(60)


async def preview_source(db: AsyncSession, source: DataSource) -> dict:
    if (
        settings.DEPLOYMENT_PROFILE == DeploymentProfile.DESKTOP
        and settings.ENABLE_DESKTOP_RUNTIME
        and source.kind == "local_directory"
    ):
        from app.services.desktop_source_lifecycle import (
            DesktopSourceLifecycleError,
            validate_desktop_source_authorization,
        )

        try:
            validate_desktop_source_authorization(source)
        except DesktopSourceLifecycleError as exc:
            raise LocalSourceError(
                "desktop source authorization is unavailable"
            ) from exc
    diagnostics: list[PolicyDiagnostic] = []
    files = await asyncio.to_thread(
        scan_local_source,
        source.root_path,
        source.include_patterns,
        source.exclude_patterns,
        diagnostics=diagnostics,
    )
    result = await db.execute(select(SourceFile).where(SourceFile.source_id == source.id))
    known = {item.relative_path: item for item in result.scalars().all()}
    identity_plan = plan_local_identities(previous=known, discovered=files)
    moved_to = {
        target_path: mapping
        for mapping, target_path in identity_plan.planned_moves.items()
        if mapping.relative_path != target_path
    }
    rows = []
    counts = {
        "new": 0,
        "changed": 0,
        "unchanged": 0,
        "moved": 0,
        "missing": 0,
        "identity_collision": 0,
    }
    seen: set[str] = set()
    for file in files:
        seen.add(file.relative_path)
        previous = known.get(file.relative_path)
        historical_path = previous.historical_path if previous else None
        if file.relative_path in identity_plan.collision_paths:
            status = "identity_collision"
        elif file.relative_path in moved_to:
            status = "moved"
            historical_path = moved_to[file.relative_path].relative_path
        else:
            status = (
                "new"
                if previous is None
                else (
                    "unchanged"
                    if previous.content_hash == file.content_hash
                    else "changed"
                )
            )
        counts[status] += 1
        rows.append({
            "relative_path": file.relative_path,
            "historical_path": historical_path,
            "size_bytes": file.size_bytes,
            "status": status,
        })

    moving_mappings = set(identity_plan.planned_moves)
    for relative_path, mapping in known.items():
        if (
            mapping.status == "active"
            and relative_path not in seen
            and mapping not in moving_mappings
            and mapping not in identity_plan.collision_mappings
            and not any(diagnostic_protects(relative_path, item) for item in diagnostics)
        ):
            counts["missing"] += 1
            rows.append({
                "relative_path": relative_path,
                "historical_path": mapping.historical_path,
                "size_bytes": mapping.size_bytes,
                "status": "missing",
            })
    return {
        "source_id": source.id,
        "total": len(rows),
        "new_count": counts["new"],
        "changed_count": counts["changed"],
        "unchanged_count": counts["unchanged"],
        "moved_count": counts["moved"],
        "missing_count": counts["missing"],
        "collision_count": counts["identity_collision"],
        "warning_count": len(diagnostics),
        "incomplete": bool(diagnostics),
        "items": rows,
    }


async def _embedding_key(db: AsyncSession, org_id: UUID) -> str | None:
    result = await db.execute(
        select(OrganizationSettings.openai_api_key).where(OrganizationSettings.organization_id == org_id)
    )
    return result.scalar_one_or_none()


async def classify_ingested_document(
    db: AsyncSession,
    source: DataSource,
    document: Document | None,
    title: str,
    content: str,
    folders: list[dict],
    *,
    new_document: bool = False,
    commit_before_io=None,
) -> dict:
    tags = dict(document.tags or {}) if document is not None else {}
    if new_document:
        tags.pop("source_read_only", None)
    if classification_protection_reason(tags):
        return {"_automatic_skip": True}
    source_policy = effective_content_policy(
        source.ai_content_policy,
        "local_only" if source.sync_mode == "local_only" else "inherit",
    )
    document_policy = (
        await effective_document_content_policy(db, document)
        if document is not None
        else "inherit"
    )
    policy = await load_ai_execution_policy(db, source.organization_id)
    content_policy = effective_content_policy(source_policy, document_policy)
    if commit_before_io is not None:
        # The ingestion owner commits its own canonical work; never release its
        # lease using an unguarded commit. AsyncSession uses expire_on_commit=False.
        await commit_before_io()
        source_snapshot = deepcopy({name: getattr(source, name, None) for name in (
            "id", "organization_id", "enabled", "ai_content_policy", "sync_mode",
            "updated_at", "connection_config", "created_by",
        )})
        document_snapshot = classification_snapshot(document) if document is not None else None
    try:
        if policy.mode == "disabled":
            result = {"classification_review_reason": "AI 已禁用，请启用后重试分类"}
        else:
            result = await classify_document(title, content, folders, execution_policy=policy, content_policy=content_policy)
    except AIProviderError:
        result = {"classification_review_reason": "AI 分类未完成，请检查服务与内容策略后重试"}
    if commit_before_io is not None:
        source = await db.scalar(select(DataSource).where(DataSource.id == source_snapshot["id"], DataSource.organization_id == source_snapshot["organization_id"]).with_for_update().execution_options(populate_existing=True))
        if source is None or not source.enabled or any(getattr(source, name, None) != value for name, value in source_snapshot.items()):
            raise RuntimeError("分类期间来源或授权已变化，旧结果未写入")
        if document_snapshot is not None:
            document = await db.scalar(select(Document).where(Document.id == document_snapshot["id"], Document.organization_id == source.organization_id).with_for_update().execution_options(populate_existing=True))
            if document is None or classification_snapshot(document) != document_snapshot:
                raise RuntimeError("分类期间文档或人工设置已变化，旧结果未写入")
        current_folders = list((await db.scalars(select(Folder).where(Folder.organization_id == source.organization_id, Folder.parent_id.is_(None)).order_by(Folder.sort_order).with_for_update().execution_options(populate_existing=True))).all())
        folder_values = [{"id": str(folder.id), "name": folder.name, "ai_content_policy": folder.ai_content_policy} for folder in current_folders]
        current_policy = await load_ai_execution_policy(db, source.organization_id)
        current_document_policy = await effective_document_content_policy(db, document) if document is not None else "inherit"
        if folder_values != folders or current_policy != policy or effective_content_policy(source_policy, current_document_policy) != content_policy:
            raise RuntimeError("分类期间目录或内容策略已变化，旧结果未写入")
    return {**result, "_automatic_ai_mode": policy.mode, "_automatic_content_policy": content_policy}


def apply_ingested_classification(document: Document, classification: dict, folders: list[dict], *, new_document: bool) -> None:
    """Only initial ingestion may classify a read-only mirror; never its source."""
    if classification.get("_automatic_skip"):
        return
    original_tags = dict(document.tags or {})
    eligible_tags = dict(original_tags)
    if new_document:
        eligible_tags.pop("source_read_only", None)
    values = classification_metadata_values(eligible_tags, classification, folders, ai_mode=classification.get("_automatic_ai_mode", "disabled"))
    if not values:
        return
    if original_tags.get("source_read_only"):
        values["tags"]["source_read_only"] = True
    if "folder_id" in values:
        folder = next(item for item in folders if str(item["id"]) == str(values["folder_id"]))
        document.ai_content_policy = effective_content_policy(document.ai_content_policy, classification.get("_automatic_content_policy", "inherit"), folder.get("ai_content_policy", "inherit"))
    for key, value in values.items():
        setattr(document, key, value)


async def cloud_access_context(
    db: AsyncSession,
    source: DataSource,
    *,
    lease: LeaseGuard | None = None,
) -> tuple[CloudDriveConnector, str, str]:
    connector = get_connector(source.kind)
    if not connector.configured:
        raise RuntimeError("云盘连接器服务端配置不完整")
    if not source.credential:
        raise RuntimeError("云盘授权凭据不存在，请重新连接")
    try:
        credential = json.loads(source.credential)
    except (TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("云盘授权凭据损坏，请重新连接") from exc
    access_token = credential.get("access_token")
    refresh_token = credential.get("refresh_token")
    expires_at = source.credential_expires_at
    now = datetime.now(timezone.utc)
    if not access_token or not expires_at or expires_at <= now + timedelta(seconds=60):
        if not refresh_token:
            raise RuntimeError("云盘授权已过期且无法刷新，请重新连接")
        tokens = await connector.refresh_tokens(refresh_token)
        access_token = tokens.access_token
        source.credential = json.dumps(
            {
                "access_token": tokens.access_token,
                "refresh_token": tokens.refresh_token or refresh_token,
                "scope": tokens.scope,
                "token_type": tokens.token_type,
            }
        )
        source.credential_expires_at = now + timedelta(seconds=tokens.expires_in)
        await _commit_if_owned(db, lease)
    drive_id = (source.connection_config or {}).get("drive_id")
    if not drive_id:
        raise RuntimeError("云盘缺少 drive_id，请重新连接")
    return connector, access_token, drive_id


async def _sync_cloud_job(
    db: AsyncSession, job: IngestionJob, source: DataSource, *, lease: LeaseGuard | None = None
) -> dict:
    job_id = job.id
    source_id = source.id
    started = datetime.now(timezone.utc)
    source.status = "syncing"
    source.last_error = None
    await _commit_if_owned(db, lease)

    connector, access_token, drive_id = await cloud_access_context(
        db,
        source,
        lease=lease,
    )
    changes = await connector.list_changes(access_token, drive_id, source.sync_cursor)
    relevant_items = [item for item in changes.items if item.deleted or not item.folder]
    job.discovered_count = len(relevant_items)
    folder_result = await db.execute(
        select(Folder)
        .where(Folder.organization_id == source.organization_id, Folder.parent_id.is_(None))
        .order_by(Folder.sort_order)
    )
    folders = [
        {
            "id": str(folder.id),
            "name": folder.name,
            "ai_content_policy": folder.ai_content_policy,
        }
        for folder in folder_result.scalars().all()
    ]
    embedding_key = await _embedding_key(db, source.organization_id)
    failures: list[dict] = []
    blocked_locked: list[dict] = []
    deleted_count = 0
    max_bytes = settings.UPLOAD_MAX_FILE_MB * 1024 * 1024

    for item in relevant_items:
        if lease is not None:
            await lease.ensure()
        mapping_result = await db.execute(
            select(SourceFile).where(
                SourceFile.source_id == source.id,
                SourceFile.remote_item_id == item.id,
            )
        )
        mapping = mapping_result.scalar_one_or_none()
        if item.deleted:
            if mapping:
                mapping.status = "missing"
                mapping.last_seen_at = datetime.now(timezone.utc)
            deleted_count += 1
            job.skipped_count += 1
            continue
        extension = Path(item.name).suffix.lower()
        if extension not in SUPPORTED_DOCUMENT_EXTENSIONS:
            job.skipped_count += 1
            continue
        if mapping and mapping.remote_etag == item.etag and mapping.status == "active":
            mapping.relative_path = item.relative_path
            mapping.last_seen_at = datetime.now(timezone.utc)
            job.skipped_count += 1
            continue
        if mapping is None:
            mapping = SourceFile(
                source_id=source.id,
                relative_path=item.relative_path,
                remote_item_id=item.id,
                remote_etag=item.etag,
                content_hash=item.remote_hash or item.etag or item.id,
                size_bytes=item.size_bytes,
                status="discovered",
                last_seen_at=datetime.now(timezone.utc),
            )
            db.add(mapping)
            await _commit_if_owned(db, lease)
        doc = await db.get(Document, mapping.document_id) if mapping.document_id else None
        if doc and doc.deleted_at is not None:
            mapping.status = "blocked_deleted"
            job.skipped_count += 1
            continue
        if doc and (doc.tags or {}).get("locked"):
            mapping.status = "blocked_locked"
            blocked_locked.append({"remote_item_id": item.id, "path": item.relative_path})
            job.skipped_count += 1
            continue
        mapping.last_attempt_at = datetime.now(timezone.utc)
        await _commit_if_owned(db, lease)
        temp_path: Path | None = None
        try:
            if item.size_bytes > max_bytes:
                raise RuntimeError(f"云盘文件超过 {settings.UPLOAD_MAX_FILE_MB} MB 限制")
            raw = await connector.download_file(access_token, drive_id, item.id)
            if len(raw) > max_bytes:
                raise RuntimeError(f"云盘文件超过 {settings.UPLOAD_MAX_FILE_MB} MB 限制")
            content_hash = hashlib.sha256(raw).hexdigest()
            with tempfile.NamedTemporaryFile(suffix=extension, delete=False) as handle:
                handle.write(raw)
                temp_path = Path(handle.name)
            parsed = await process_document_artifact(str(temp_path), extension, item.mime_type)
            content = parsed.markdown
            title = title_from_text(item.relative_path, content)
            if lease is not None:
                await lease.ensure()
            classification = await classify_ingested_document(
                db,
                source,
                doc,
                title,
                content,
                folders,
                new_document=doc is None,
                commit_before_io=lambda: _commit_if_owned(db, lease),
            )
            new_document = doc is None
            index_expected = capture_document_index_expectation(doc) if doc else None
            if doc:
                db.add(
                    DocumentVersion(
                        document_id=doc.id,
                        version=doc.version,
                        title=doc.title,
                        content=doc.content,
                        file_size=doc.file_size,
                        created_by=job.requested_by,
                        note=f"云盘同步前快照：{item.relative_path}",
                    )
                )
                doc.version += 1
                doc.title = title
                doc.content = content
                doc.file_size = len(raw)
                doc.content_hash = content_hash
            else:
                doc = Document(
                    organization_id=source.organization_id,
                    uploaded_by=job.requested_by,
                    title=title,
                    file_type=extension.lstrip("."),
                    file_size=len(raw),
                    content=content,
                    content_hash=content_hash,
                    is_processed=False,
                )
                db.add(doc)
                await db.flush()
                index_expected = capture_document_index_expectation(doc)
            apply_ingested_classification(doc, classification, folders, new_document=new_document)
            doc.tags = {
                **(doc.tags or {}),
                "source_read_only": True,
                "source_id": str(source.id),
                "source_provider": source.kind,
                "source_path": item.relative_path,
                "source_remote_item_id": item.id,
            }
            mapping.document_id = doc.id
            mapping.relative_path = item.relative_path
            mapping.remote_etag = item.etag
            mapping.content_hash = content_hash
            mapping.size_bytes = len(raw)
            mapping.status = "active"
            mapping.last_seen_at = datetime.now(timezone.utc)
            mapping.last_success_at = datetime.now(timezone.utc)
            mapping.last_error = None
            await record_parse_artifact(
                db,
                organization_id=source.organization_id,
                document_id=doc.id,
                source_file_id=mapping.id,
                ingestion_job_id=job.id,
                parsed=parsed,
            )
            if lease is not None:
                await lease.ensure()
            index_receipt = await refresh_document_index(
                db,
                doc,
                expected=index_expected,
                api_key=embedding_key,
            )
            if lease is not None:
                await lease.ensure()
            await promote_document_index(db, doc, index_receipt)
            if lease is not None:
                await lease.ensure()
            job.processed_count += 1
            await commit_promoted_index(
                db,
                index_receipt,
                commit_operation=lambda: _commit_if_owned(db, lease),
            )
            if lease is not None:
                await lease.ensure()
            await _schedule_ingested_document_memory(
                db,
                document_id=doc.id,
                organization_id=source.organization_id,
                user_id=job.requested_by,
            )
        except LeaseLostError:
            await db.rollback()
            raise
        except Exception as exc:
            await db.rollback()
            job = await db.get(IngestionJob, job_id)
            source = await db.get(DataSource, source_id)
            job.failed_count += 1
            failures.append({"remote_item_id": item.id, "path": item.relative_path, "error": type(exc).__name__})
            failed_result = await db.execute(
                select(SourceFile).where(
                    SourceFile.source_id == source_id,
                    SourceFile.remote_item_id == item.id,
                )
            )
            failed_mapping = failed_result.scalar_one_or_none()
            if failed_mapping:
                failed_mapping.status = "error"
                failed_mapping.failure_count += 1
                failed_mapping.last_error = {
                    "type": type(exc).__name__,
                    "message": str(exc)[:500],
                    "job_id": str(job.id),
                    "occurred_at": datetime.now(timezone.utc).isoformat(),
                }
            logger.exception("cloud_file_ingestion_failed job=%s remote_item=%s", job.id, item.id)
        finally:
            if temp_path:
                temp_path.unlink(missing_ok=True)

    finished = datetime.now(timezone.utc)
    cursor_advanced = not failures and not blocked_locked
    if cursor_advanced:
        source.sync_cursor = changes.cursor
    status = "completed_with_errors" if failures else "completed"
    result = {
        "failures": failures,
        "blocked_locked": blocked_locked,
        "deleted": deleted_count,
        "cursor_advanced": cursor_advanced,
    }
    error_summary = f"{len(failures)} 个云盘文件处理失败" if failures else None
    source.status = "warning" if failures or blocked_locked else "ready"
    source.last_scan_at = finished
    if source.auto_sync:
        source.next_sync_at = finished + timedelta(minutes=max(15, source.sync_interval_minutes))
    source.last_error = error_summary or (
        f"{len(blocked_locked)} 个锁定文档保留待同步，解锁后可再次同步"
        if blocked_locked
        else None
    )
    await _commit_if_owned(db, lease)
    return {
        "status": status,
        "last_success_at": finished if status == "completed" else None,
        "completed_at": finished,
        "duration_ms": max(0, int((finished - started).total_seconds() * 1000)),
        "result": result,
        "error_summary": error_summary,
    }


async def _sync_local_job(
    db: AsyncSession, job: IngestionJob, source: DataSource, *, lease: LeaseGuard | None = None
) -> dict:
    job_id = job.id
    source_id = source.id
    now = datetime.now(timezone.utc)
    source.status = "scanning"
    source.last_error = None
    await _commit_if_owned(db, lease)

    mapping_result = await db.execute(select(SourceFile).where(SourceFile.source_id == source.id))
    mappings = {item.relative_path: item for item in mapping_result.scalars().all()}
    persisted_hashes = {
        relative_path: CachedFileHash(
            size_bytes=mapping.size_bytes,
            modified_ns=mapping.modified_ns,
            content_hash=mapping.content_hash,
        )
        for relative_path, mapping in mappings.items()
        if mapping.status == "active"
    }
    diagnostics: list[PolicyDiagnostic] = []
    files = await asyncio.to_thread(
        scan_local_source,
        source.root_path,
        source.include_patterns,
        source.exclude_patterns,
        persisted_hashes=persisted_hashes,
        diagnostics=diagnostics,
    )
    job.discovered_count = len(files)

    # Resolve the complete inode ownership graph first.  Two-phase temporary
    # locators make swaps/cycles atomic without ever attaching content to the
    # path's former document.
    if lease is not None:
        await lease.ensure()
    identity_plan = plan_local_identities(previous=mappings, discovered=files)
    planned_moves = identity_plan.planned_moves
    identity_collisions = identity_plan.collision_paths
    identity_collision_mappings = identity_plan.collision_mappings
    if lease is not None:
        await lease.ensure()

    moving = set(planned_moves)
    for target_path in planned_moves.values():
        target = mappings.get(target_path)
        if target is not None and target not in moving:
            if target.status != "missing":
                raise RuntimeError("invalid move plan retained an active target")
            target.historical_path = target.relative_path
            target.relative_path = f".retired/{target.id}"
            target.status = "retired"
    moved_mappings = [mapping for mapping, target in planned_moves.items() if mapping.relative_path != target]
    if moved_mappings:
        for mapping in moved_mappings:
            mapping.relative_path = f".moving/{mapping.id}"
        await db.flush()
        for mapping, target_path in planned_moves.items():
            mapping.relative_path = target_path
            mapping.historical_path = None
        await db.flush()
    mappings = {mapping.relative_path: mapping for mapping in mappings.values() if mapping.status != "retired"}
    document_ids = [item.document_id for item in mappings.values() if item.document_id]
    document_result = await db.execute(select(Document).where(Document.id.in_(document_ids))) if document_ids else None
    documents = {doc.id: doc for doc in document_result.scalars().all()} if document_result else {}
    for mapping in moved_mappings:
        if mapping.document_id and mapping.document_id in documents:
            document = documents[mapping.document_id]
            document.tags = {
                **(document.tags or {}),
                **local_document_tags(source_id=source.id, relative_path=mapping.relative_path),
            }
    folder_result = await db.execute(
        select(Folder).where(Folder.organization_id == source.organization_id, Folder.parent_id.is_(None)).order_by(Folder.sort_order)
    )
    folders = [
        {
            "id": str(folder.id),
            "name": folder.name,
            "ai_content_policy": folder.ai_content_policy,
        }
        for folder in folder_result.scalars().all()
    ]
    embedding_key = await _embedding_key(db, source.organization_id)
    seen: set[str] = set()
    failures: list[dict] = []
    index_pending: list[dict] = []
    deferred_processing_job_ids: list[UUID] = []

    for diagnostic in diagnostics:
        protected = [mapping for path, mapping in mappings.items() if diagnostic_protects(path, diagnostic)]
        for mapping in protected:
            mapping.failure_count += 1
            mapping.last_error = {
                "type": "LocalSourceDiagnostic",
                "reason": diagnostic.reason,
                "job_id": str(job.id),
                "occurred_at": now.isoformat(),
            }
            mapping.last_attempt_at = now
        job.failed_count += 1
        # The scanner locator is used solely for internal matching. Results
        # deliberately expose no local path, even source-relative.
        failures.append({"path": "[redacted]", "error": diagnostic.reason})
    plan = build_incremental_plan(previous=mappings, discovered=files)
    to_parse = set(plan.to_parse)

    for file in files:
        seen.add(file.relative_path)
        mapping = mappings.get(file.relative_path)
        if file.relative_path in identity_collisions:
            job.failed_count += 1
            failures.append({"path": file.relative_path, "error": "identity_collision"})
            continue
        if file.relative_path not in to_parse and mapping and mapping.status == "active":
            mapping.last_seen_at = now
            mapping.modified_ns = file.modified_ns
            mapping.local_device = file._device
            mapping.local_inode = file._inode
            job.skipped_count += 1
            continue
        if mapping is None:
            mapping = SourceFile(
                source_id=source.id,
                relative_path=file.relative_path,
                content_hash=file.content_hash,
                size_bytes=file.size_bytes,
                modified_ns=file.modified_ns,
                local_device=file._device,
                local_inode=file._inode,
                status="discovered",
                last_seen_at=now,
            )
            db.add(mapping)
            mappings[file.relative_path] = mapping
            await _commit_if_owned(db, lease)
        doc = documents.get(mapping.document_id) if mapping.document_id else None
        if doc and doc.deleted_at is not None:
            mapping.status = "blocked_deleted"
            mapping.last_seen_at = now
            job.skipped_count += 1
            continue
        if doc and (doc.tags or {}).get("locked"):
            mapping.status = "blocked_locked"
            mapping.last_seen_at = now
            job.skipped_count += 1
            continue
        mapping.last_attempt_at = datetime.now(timezone.utc)
        await _commit_if_owned(db, lease)
        try:
            resumed_parse = await _load_committed_local_parse(
                db,
                job=job,
                mapping=mapping,
                document=doc,
                file=file,
            )
            if resumed_parse is None:
                parse_started = time.perf_counter()
                try:
                    parsed = await _parse_verified_local_file(file)
                except Exception as parse_error:
                    await record_failed_parse_artifact(
                        db,
                        organization_id=source.organization_id,
                        document_id=doc.id if doc is not None else None,
                        source_file_id=mapping.id,
                        ingestion_job_id=job.id,
                        source_extension=Path(file.relative_path).suffix.lower(),
                        content_hash=file.content_hash,
                        error=parse_error,
                        duration_ms=max(0, int((time.perf_counter() - parse_started) * 1000)),
                    )
                    await _commit_if_owned(db, lease)
                    raise
            else:
                parsed = resumed_parse
            content = parsed.markdown
            title = title_from_text(file.relative_path, content)
            if lease is not None:
                await lease.ensure()
            existing_document = doc is not None
            if not existing_document:
                doc = Document(
                    organization_id=source.organization_id,
                    uploaded_by=job.requested_by,
                    title=title,
                    file_type=Path(file.relative_path).suffix.lower().lstrip("."),
                    file_size=file.size_bytes,
                    content=content,
                    content_hash=file.content_hash,
                    is_processed=False,
                    tags=local_document_tags(source_id=source.id, relative_path=file.relative_path),
                )
                db.add(doc)
                await db.flush()
                mapping.document_id = doc.id
            if resumed_parse is None:
                await record_parse_artifact(
                    db,
                    organization_id=source.organization_id,
                    document_id=doc.id,
                    source_file_id=mapping.id,
                    ingestion_job_id=job.id,
                    parsed=parsed,
                )
                await _commit_if_owned(db, lease)
            if lease is not None:
                await lease.ensure()
            classification = await classify_ingested_document(
                db,
                source,
                doc,
                title,
                content,
                folders,
                new_document=not existing_document,
                commit_before_io=lambda: _commit_if_owned(db, lease),
            )
            if existing_document and resumed_parse is None:
                db.add(DocumentVersion(
                    document_id=doc.id,
                    version=doc.version,
                    title=doc.title,
                    content=doc.content,
                    file_size=doc.file_size,
                    created_by=job.requested_by,
                    note=f"本地同步前快照：{file.relative_path}",
                ))
                doc.version += 1
                doc.title = title
                doc.content = content
                doc.file_size = file.size_bytes
                doc.content_hash = file.content_hash
            else:
                doc.title = title
            apply_ingested_classification(doc, classification, folders, new_document=not existing_document)
            doc.tags = {
                **(doc.tags or {}),
                **local_document_tags(source_id=source.id, relative_path=file.relative_path),
            }
            mapping.document_id = doc.id
            mapping.content_hash = file.content_hash
            mapping.size_bytes = file.size_bytes
            mapping.modified_ns = file.modified_ns
            mapping.local_device = file._device
            mapping.local_inode = file._inode
            mapping.status = "active"
            mapping.missing_since = None
            mapping.last_seen_at = now
            mapping.last_success_at = datetime.now(timezone.utc)
            mapping.last_error = None
            if lease is not None:
                await lease.ensure()
            prior_generation = invalidate_document_index(doc)
            job.processed_count += 1
            document_id = doc.id
            organization_id = source.organization_id
            requested_by = job.requested_by
            await _commit_if_owned(db, lease)
            await cleanup_invalidated_index(document_id, prior_generation)
            if lease is not None:
                await lease.ensure()
            try:
                index_expected = capture_document_index_expectation(doc)
                index_receipt = await refresh_document_index(
                    db,
                    doc,
                    expected=index_expected,
                    api_key=embedding_key,
                )
                if lease is not None:
                    await lease.ensure()
                await promote_document_index(db, doc, index_receipt)
                if lease is not None:
                    await lease.ensure()
                await commit_promoted_index(
                    db,
                    index_receipt,
                    commit_operation=lambda: _commit_if_owned(db, lease),
                )
                await _schedule_ingested_document_memory(
                    db,
                    document_id=document_id,
                    organization_id=organization_id,
                    user_id=requested_by,
                )
            except LeaseLostError:
                await db.rollback()
                raise
            except Exception as index_error:
                await db.rollback()
                job = await db.get(IngestionJob, job_id)
                source = await db.get(DataSource, source_id)
                mapping_result = await db.execute(
                    select(SourceFile).where(SourceFile.source_id == source_id)
                )
                mappings = {
                    item.relative_path: item
                    for item in mapping_result.scalars().all()
                }
                document_ids = [
                    item.document_id for item in mappings.values() if item.document_id
                ]
                document_result = (
                    await db.execute(select(Document).where(Document.id.in_(document_ids)))
                    if document_ids
                    else None
                )
                documents = (
                    {item.id: item for item in document_result.scalars().all()}
                    if document_result
                    else {}
                )
                committed_document = documents.get(document_id)
                if committed_document is None:
                    raise RuntimeError("committed local document is unavailable")
                processing_job, processing_job_created = (
                    await ensure_document_processing_job(
                        db,
                        document=committed_document,
                        organization_id=organization_id,
                        requested_by=requested_by,
                        operation="index",
                        preserve_folder=True,
                        preserve_tags=True,
                        preserve_summary=True,
                    )
                )
                await _commit_if_owned(db, lease)
                if processing_job_created:
                    deferred_processing_job_ids.append(processing_job.id)
                index_pending.append(
                    {
                        "path": file.relative_path,
                        "error": document_processing_error_code(index_error),
                        "processing_job_id": str(processing_job.id),
                    }
                )
                logger.warning(
                    "source_file_index_deferred job=%s path=%s error=%s",
                    job_id,
                    file.relative_path,
                    type(index_error).__name__,
                )
        except LeaseLostError:
            await db.rollback()
            raise
        except Exception as exc:
            await db.rollback()
            job = await db.get(IngestionJob, job_id)
            source = await db.get(DataSource, source_id)
            job.failed_count += 1
            failures.append({"path": file.relative_path, "error": type(exc).__name__})
            logger.exception("source_file_ingestion_failed job=%s path=%s", job.id, file.relative_path)
            mapping_result = await db.execute(select(SourceFile).where(SourceFile.source_id == source_id))
            mappings = {item.relative_path: item for item in mapping_result.scalars().all()}
            failed_mapping = mappings.get(file.relative_path)
            if failed_mapping:
                failed_mapping.status = "error"
                failed_mapping.failure_count += 1
                failed_mapping.last_error = {
                    "type": type(exc).__name__,
                    "message": str(exc)[:500],
                    "job_id": str(job.id),
                    "occurred_at": datetime.now(timezone.utc).isoformat(),
                }
                failed_mapping.last_seen_at = now
            document_ids = [item.document_id for item in mappings.values() if item.document_id]
            document_result = await db.execute(select(Document).where(Document.id.in_(document_ids))) if document_ids else None
            documents = {doc.id: doc for doc in document_result.scalars().all()} if document_result else {}

    missing = []
    for relative_path, mapping in mappings.items():
        if (
            relative_path not in seen
            and mapping not in identity_collision_mappings
            and not any(diagnostic_protects(relative_path, item) for item in diagnostics)
        ):
            mapping.status = "missing"
            mapping.missing_since = mapping.missing_since or now
            missing.append(relative_path)

    finished = datetime.now(timezone.utc)
    status = "completed_with_errors" if failures else "completed"
    result = {
        "missing": missing,
        "failures": failures,
        "index_pending": index_pending,
    }
    error_summary = f"{len(failures)} 个文件处理失败" if failures else None
    if hasattr(db, "refresh"):
        await db.refresh(source, attribute_names=["enabled"])
    source.status = (
        "paused"
        if not getattr(source, "enabled", True)
        else ("ready" if not failures else "warning")
    )
    source.last_scan_at = finished
    source.last_error = error_summary
    await _commit_if_owned(db, lease)
    for processing_job_id in deferred_processing_job_ids:
        enqueue_ingestion_job(processing_job_id)
    return {
        "status": status,
        "last_success_at": finished if status == "completed" else None,
        "completed_at": finished,
        "duration_ms": max(0, int((finished - now).total_seconds() * 1000)),
        "result": result,
        "error_summary": error_summary,
    }


async def _parse_verified_local_file(
    file: LocalFile,
    *,
    snapshot_parent: Path | None = None,
):
    """Parse a short-lived verified snapshot, never the mutable source path."""

    with verified_local_snapshot(file, directory=snapshot_parent) as snapshot_path:
        return await process_document_artifact(
            str(snapshot_path),
            snapshot_path.suffix,
        )


async def _load_committed_local_parse(
    db: AsyncSession,
    *,
    job: IngestionJob,
    mapping: SourceFile,
    document: Document | None,
    file: LocalFile,
) -> ParsedDocument | None:
    """Reuse this job's durable parse boundary after an interrupted worker."""

    if (
        document is None
        or mapping.content_hash != file.content_hash
        or document.content_hash != file.content_hash
    ):
        return None
    artifact = (
        await db.execute(
            select(ParseArtifact)
            .where(
                ParseArtifact.ingestion_job_id == job.id,
                ParseArtifact.source_file_id == mapping.id,
                ParseArtifact.document_id == document.id,
                ParseArtifact.status == "completed",
            )
            .order_by(ParseArtifact.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if artifact is None:
        return None
    if hashlib.sha256(artifact.content.encode("utf-8")).hexdigest() != artifact.content_hash:
        raise RuntimeError("committed parse artifact failed its content hash check")
    return ParsedDocument(
        markdown=artifact.content,
        parser_name=artifact.parser_name,
        parser_version=artifact.parser_version,
        source_extension=artifact.source_extension,
        mime_type=artifact.source_mime_type,
        metadata=dict(artifact.metadata_ or {}),
        warnings=list(artifact.warnings or []),
        quality_score=artifact.quality_score,
        duration_ms=artifact.duration_ms or 0,
    )


async def _run_document_processing_job(
    db: AsyncSession,
    job: IngestionJob,
    *,
    advisory_lock: AdvisoryJobLock,
) -> None:
    """Claim and finalize a document-bound job with the existing durable lease."""

    now = datetime.now(timezone.utc)
    if job.status == "running" and not is_stale_running_job(job, now):
        return
    if job.status not in resumable_statuses() or job.document_id is None:
        return

    job_id = job.id
    job_kind = job.job_kind
    original_result = dict(job.result or {})
    job.status = "running"
    lease_owner = f"{job_kind}:{uuid4().hex}"
    job.lease_owner = lease_owner
    job.lease_expires_at = now + timedelta(seconds=JOB_LEASE_SECONDS)
    job.started_at = job.started_at or now
    started_at = job.started_at
    job.last_attempt_at = now
    job.attempt_count += 1
    await db.commit()

    lease = LeaseGuard(
        job_id=job_id,
        lease_owner=lease_owner,
        advisory_lock=advisory_lock,
    )
    lease.start()
    try:
        if job_kind == "memory_extract":
            from app.services import memory_extraction_service

            completion = await memory_extraction_service.process_memory_extraction_job(
                db, job
            )
        else:
            from app.services import document_processing

            completion = await document_processing.process_document_processing_job(db, job)
        completion.setdefault(
            "duration_ms",
            max(
                0,
                int(
                    (
                        (completion.get("completed_at") or datetime.now(timezone.utc))
                        - started_at
                    ).total_seconds()
                    * 1000
                ),
            ),
        )
        if not await _finalize_job_if_owned(
            job_id=job_id,
            lease_owner=lease_owner,
            values=completion,
        ):
            raise LeaseLostError("摄取任务租约已由其他 worker 接管")
    except LeaseLostError:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        failed_job = await db.get(IngestionJob, job_id)
        completed_at = datetime.now(timezone.utc)
        result = dict(failed_job.result or {}) if failed_job else original_result
        if job_kind == "memory_extract":
            from app.services import memory_extraction_service

            error_code = memory_extraction_service.memory_extraction_error_code(exc)
        else:
            from app.services import document_processing

            error_code = document_processing.document_processing_error_code(exc)
        result.update(
            {
                "outcome": "failed",
                "error_code": error_code,
            }
        )
        duration_ms = (
            max(0, int((completed_at - started_at).total_seconds() * 1000))
            if started_at
            else None
        )
        if not await _finalize_job_if_owned(
            job_id=job_id,
            lease_owner=lease_owner,
            values={
                "status": "failed",
                "failed_count": 1,
                "error_summary": str(exc)[:1000],
                "result": result,
                "completed_at": completed_at,
                "duration_ms": duration_ms,
            },
        ):
            raise LeaseLostError("摄取任务租约已由其他 worker 接管") from exc
        logger.exception(
            "document_bound_job_failed kind=%s job=%s", job_kind, job_id
        )
    finally:
        await lease.stop()


async def run_ingestion_job(job_id: UUID, *, in_process_guard: bool = True) -> None:
    if in_process_guard and job_id in _running_jobs:
        return
    if in_process_guard:
        _running_jobs.add(job_id)
    advisory_lock = AdvisoryJobLock()
    try:
        # Resolve source only to build the stable source/job fence.  The lock
        # stays on this independent connection through every external write.
        async with async_session() as probe:
            source_id = (await probe.execute(select(IngestionJob.source_id).where(IngestionJob.id == job_id))).scalar_one_or_none()
        if not await advisory_lock.acquire(job_id=job_id, source_id=source_id):
            return
        async with async_session() as db:
            job_result = await db.execute(
                select(IngestionJob).where(IngestionJob.id == job_id).with_for_update(skip_locked=True)
            )
            job = job_result.scalar_one_or_none()
            if job and job.job_kind in {"document_process", "memory_extract"}:
                await _run_document_processing_job(
                    db,
                    job,
                    advisory_lock=advisory_lock,
                )
                return
            if not job or not job.source_id or job.source_id != source_id:
                return
            source_result = await db.execute(
                select(DataSource).where(DataSource.id == job.source_id).with_for_update(skip_locked=True)
            )
            source = source_result.scalar_one_or_none()
            if not source or not source.enabled:
                job.status = "failed"
                job.error_summary = "数据源不存在或已停用"
                job.completed_at = datetime.now(timezone.utc)
                await db.commit()
                return
            now = datetime.now(timezone.utc)
            if job.status == "running" and not is_stale_running_job(job, now):
                return
            if job.status not in resumable_statuses():
                return
            if source.kind == "local_directory" and source.device_id != settings.LOCAL_DEVICE_ID:
                return
            if (
                source.kind == "local_directory"
                and settings.DEPLOYMENT_PROFILE == DeploymentProfile.DESKTOP
                and settings.ENABLE_DESKTOP_RUNTIME
            ):
                from app.services.desktop_source_lifecycle import (
                    DesktopSourceLifecycleError,
                    validate_desktop_source_authorization,
                )

                try:
                    validate_desktop_source_authorization(source)
                except DesktopSourceLifecycleError:
                    job.status = "failed"
                    job.error_summary = "桌面目录授权已撤销或不可用"
                    job.completed_at = datetime.now(timezone.utc)
                    source.enabled = False
                    source.status = "authorization_unavailable"
                    await db.commit()
                    return
            active_result = await db.execute(
                select(IngestionJob.id).where(
                    IngestionJob.source_id == source.id,
                    IngestionJob.id != job.id,
                    IngestionJob.status == "running",
                )
            )
            if active_result.scalar_one_or_none() is not None:
                job.status = "failed"
                job.error_summary = "同一数据源已有运行中的摄取任务"
                job.completed_at = datetime.now(timezone.utc)
                await db.commit()
                return
            job.status = "running"
            # The device scopes recovery; the opaque token scopes this one worker.
            lease_owner = f"{source.kind}:{uuid4().hex}"
            job.lease_owner = lease_owner
            job.lease_expires_at = now + timedelta(seconds=JOB_LEASE_SECONDS)
            job.started_at = job.started_at or now
            job.last_attempt_at = now
            job.attempt_count += 1
            # This is the atomic claim transaction; it cannot renew while it
            # owns the row lock. All subsequent commits use the owner guard.
            await db.commit()
            lease = LeaseGuard(job_id=job.id, lease_owner=lease_owner, advisory_lock=advisory_lock)
            lease.start()
            try:
                if source.kind == "microsoft_graph":
                    completion = await _sync_cloud_job(db, job, source, lease=lease)
                elif source.kind == "local_directory":
                    from app.local_connector import local_directory_available

                    if not local_directory_available():
                        raise RuntimeError("当前部署不提供安全的本地目录扫描")
                    completion = await _sync_local_job(db, job, source, lease=lease)
                else:
                    raise RuntimeError(f"不支持的数据源类型：{source.kind}")
                if not await _finalize_job_if_owned(
                    job_id=job.id,
                    lease_owner=lease_owner,
                    values=completion,
                ):
                    raise LeaseLostError("摄取任务租约已由其他 worker 接管")
            except LeaseLostError:
                await db.rollback()
                raise
            except Exception as exc:
                await db.rollback()
                job = await db.get(IngestionJob, job_id)
                source = await db.get(DataSource, job.source_id) if job and job.source_id else None
                completed_at = datetime.now(timezone.utc)
                duration_ms = None
                if job:
                    duration_ms = (
                        max(0, int((completed_at - job.started_at).total_seconds() * 1000))
                        if job.started_at else None
                    )
                if source:
                    source.status = "error"
                    source.last_error = str(exc)[:1000]
                    if source.auto_sync:
                        source.next_sync_at = datetime.now(timezone.utc) + timedelta(
                            minutes=max(15, source.sync_interval_minutes)
                        )
                    await _commit_if_owned(db, lease)
                if job and not await _finalize_job_if_owned(
                    job_id=job.id,
                    lease_owner=lease_owner,
                    values={
                        "status": "failed",
                        "error_summary": str(exc)[:1000],
                        "completed_at": completed_at,
                        "duration_ms": duration_ms,
                    },
                ):
                    raise LeaseLostError("摄取任务租约已由其他 worker 接管") from exc
                logger.exception("ingestion_job_failed job=%s", job_id)
            finally:
                await lease.stop()
    finally:
        await advisory_lock.close()
        if in_process_guard:
            _running_jobs.discard(job_id)
