"""A local-only, database-coordinated connector process.

Run with ``python -m app.local_connector`` on the device that owns the
explicitly authorized local roots.  SaaS deployments fail closed and never
touch the local filesystem.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

from sqlalchemy import select

from app.config import DeploymentProfile, settings
from app.database import async_session
from app.models.ingestion import DataSource, IngestionJob, SourceFile
from app.services.ingestion_service import enqueue_ingestion_job, resumable_statuses, resume_incomplete_jobs
from app.services.local_change_detection import (
    LocalSourceSnapshot,
    PersistedLocalFile,
    local_source_has_changes,
)
from app.services.local_source import LocalSourceError, configured_roots

logger = logging.getLogger("mdos.local_connector")


def connector_capabilities() -> dict[str, dict[str, object]]:
    """Report what this process can actually do, without probing the disk."""

    profile_reasons = {
        DeploymentProfile.DESKTOP: "desktop_profile",
        DeploymentProfile.PRIVATE: "private_profile",
        DeploymentProfile.DEVELOPMENT: "development_profile",
        DeploymentProfile.SAAS: "saas_forbidden",
    }
    reason = profile_reasons.get(settings.DEPLOYMENT_PROFILE)
    if reason is None:
        return {
            "local_directory": {
                "available": False,
                "status": "unknown_deployment_profile",
                "reason": "saas_forbidden",
            }
        }
    if settings.DEPLOYMENT_PROFILE == DeploymentProfile.SAAS:
        return {
            "local_directory": {
                "available": False,
                "status": "unavailable_in_saas",
                "reason": reason,
            }
        }
    if os.name != "posix" or not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        return {
            "local_directory": {
                "available": False,
                "status": "safe_traversal_unavailable",
                "reason": reason,
            }
        }
    if settings.ENABLE_LOCAL_SOURCES is False:
        return {
            "local_directory": {
                "available": False,
                "status": "disabled",
                "reason": reason,
            }
        }
    try:
        authorized_roots = configured_roots()
    except LocalSourceError:
        return {
            "local_directory": {
                "available": False,
                "status": "authorized_root_registry_unavailable",
                "reason": reason,
            }
        }
    if not authorized_roots:
        return {
            "local_directory": {
                "available": False,
                "status": "needs_authorized_root",
                "reason": reason,
            }
        }
    return {
        "local_directory": {
            "available": True,
            "status": "available",
            "reason": reason,
            "rescan_seconds": settings.LOCAL_SOURCE_RESCAN_SECONDS,
        }
    }


def local_directory_available() -> bool:
    return bool(connector_capabilities()["local_directory"]["available"])


async def update_local_heartbeats() -> int:
    if not local_directory_available():
        return 0
    async with async_session() as db:
        sources = await db.execute(
            select(DataSource)
            .where(
                DataSource.kind == "local_directory",
                DataSource.enabled.is_(True),
                DataSource.device_id == settings.LOCAL_DEVICE_ID,
            )
            .with_for_update(skip_locked=True)
        )
        rows = list(sources.scalars().all())
        now = datetime.now(timezone.utc)
        for source in rows:
            source.last_heartbeat_at = now
        await db.commit()
    return len(rows)


async def schedule_enabled_local_sources() -> int:
    """Create at most one queued/running local job per device/source pair."""

    if not local_directory_available():
        return 0
    snapshots: list[tuple[LocalSourceSnapshot, list[PersistedLocalFile]]] = []
    async with async_session() as db:
        result = await db.execute(
            select(DataSource)
            .where(
                DataSource.kind == "local_directory",
                DataSource.enabled.is_(True),
                DataSource.device_id == settings.LOCAL_DEVICE_ID,
            )
        )
        for source in result.scalars().all():
            if (
                settings.DEPLOYMENT_PROFILE == DeploymentProfile.DESKTOP
                and settings.ENABLE_DESKTOP_RUNTIME
            ):
                from app.services.desktop_source_lifecycle import (
                    DesktopSourceLifecycleError,
                    validate_desktop_source_authorization,
                )

                try:
                    validate_desktop_source_authorization(source)
                except DesktopSourceLifecycleError:
                    logger.warning(
                        "desktop_source_authorization_unavailable source_id=%s",
                        source.id,
                    )
                    continue
            persisted_result = await db.execute(
                select(SourceFile).where(SourceFile.source_id == source.id)
            )
            persisted = [
                PersistedLocalFile(
                    relative_path=item.relative_path,
                    size_bytes=item.size_bytes,
                    modified_ns=item.modified_ns,
                    content_hash=item.content_hash,
                    status=item.status,
                )
                for item in persisted_result.scalars().all()
            ]
            snapshots.append((
                LocalSourceSnapshot(
                    id=source.id,
                    organization_id=source.organization_id,
                    created_by=source.created_by,
                    root_path=source.root_path,
                    device_id=source.device_id,
                    include_patterns=source.include_patterns,
                    exclude_patterns=source.exclude_patterns,
                ),
                persisted,
            ))

    changed = [
        source
        for source, persisted in snapshots
        if await local_source_has_changes(source, persisted)
    ]
    job_ids = []
    async with async_session() as db:
        for snapshot in changed:
            locked_result = await db.execute(
                select(DataSource)
                .where(
                    DataSource.id == snapshot.id,
                    DataSource.kind == "local_directory",
                    DataSource.enabled.is_(True),
                    DataSource.device_id == snapshot.device_id,
                    DataSource.root_path == snapshot.root_path,
                )
                .with_for_update(skip_locked=True)
            )
            source = locked_result.scalar_one_or_none()
            if source is None:
                continue
            if (
                settings.DEPLOYMENT_PROFILE == DeploymentProfile.DESKTOP
                and settings.ENABLE_DESKTOP_RUNTIME
            ):
                from app.services.desktop_source_lifecycle import (
                    DesktopSourceLifecycleError,
                    validate_desktop_source_authorization,
                )

                try:
                    validate_desktop_source_authorization(source)
                except DesktopSourceLifecycleError:
                    continue
            active = await db.execute(
                select(IngestionJob.id).where(
                    IngestionJob.source_id == source.id,
                    IngestionJob.status.in_(resumable_statuses()),
                )
            )
            if active.scalar_one_or_none() is not None:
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
        await db.commit()
    for job_id in job_ids:
        enqueue_ingestion_job(job_id)
    return len(job_ids)


async def scan_enabled_local_sources() -> int:
    """The SaaS guard belongs here too, before the scheduler could scan."""

    if not local_directory_available():
        return 0
    return await schedule_enabled_local_sources()


async def resume_local_incomplete_jobs() -> int:
    if not local_directory_available():
        return 0
    return await resume_incomplete_jobs(
        source_kind="local_directory",
        device_id=settings.LOCAL_DEVICE_ID,
    )


async def run_local_agent_once() -> dict[str, int]:
    if not local_directory_available():
        return {"recovered": 0, "heartbeats": 0, "scheduled": 0}
    return {
        "recovered": await resume_local_incomplete_jobs(),
        "heartbeats": await update_local_heartbeats(),
        "scheduled": await scan_enabled_local_sources(),
    }


async def local_agent_loop() -> None:
    while True:
        try:
            outcome = await run_local_agent_once()
            logger.info("local_connector_tick heartbeats=%d scheduled=%d", outcome["heartbeats"], outcome["scheduled"])
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("local_connector_tick_failed")
        await asyncio.sleep(settings.LOCAL_SOURCE_RESCAN_SECONDS)


def main() -> None:
    asyncio.run(local_agent_loop())


if __name__ == "__main__":
    main()
