"""Bounded, local-model-only secretary refresh. No external write authority."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from uuid import UUID, uuid5

from sqlalchemy import select

from app.config import settings
from app.database import async_session
from app.models.organization import OrganizationMember, MemberRole
from app.models.user import User
from app.services.ai_policy import load_ai_execution_policy
from app.services.work_secretary_preparation import prepare_work_secretary
from app.services.work_secretary_service import generate_work_secretary_dashboard

logger = logging.getLogger("mdos.work_secretary")
runtime_active = False
_SIGNAL_NAMESPACE = UUID("c3937957-c792-42d8-8620-a431cbeb3370")


async def notify_source_followups(db, *, organization_id, user_id, role):
    from app.services.work_secretary_overview import build_secretary_overview
    from app.services.notifications import create_notification
    overview = await build_secretary_overview(db, organization_id=organization_id,
        user_id=user_id, role=role)
    for signal in overview.signals:
        if signal.kind not in {"reply_needed", "conflict", "reminder", "completion_review", "waiting_other"}:
            continue
        # Stable source state not a polling timestamp: do not notify unchanged
        # inputs again on every refresh. The existing AI-notification opt-out applies.
        identity = f"{organization_id}:{user_id}:{signal.id}:{signal.occurred_at}"
        await create_notification(db, organization_id, user_id, type="action_reminder",
            title=f"秘书跟进：{signal.title}"[:255], body=signal.detail, link="/daily",
            dedupe_id=uuid5(_SIGNAL_NAMESPACE, identity))
    await db.commit()


async def refresh_continuous_inputs(db, *, organization_id, user_id, role):
    if not (settings.ENABLE_STAGE_E_CONTINUOUS_INPUTS or settings.ENABLE_MACOS_CONTINUITY_SOURCES):
        return
    from app.models.email_source import EmailMessage, EmailSource
    from app.models.calendar_source import CalendarEvent, CalendarSource
    from app.models.continuity import ContinuityAccount
    from app.models.document import Document
    from app.services.continuity_analysis_service import (
        analyze_email_message, analyze_calendar_event, automatic_analysis_selection,
    )
    for model, source, fk, analyzer, argument in (
        (EmailMessage, EmailSource, EmailMessage.email_source_id, analyze_email_message, "message_id"),
        (CalendarEvent, CalendarSource, CalendarEvent.calendar_source_id, analyze_calendar_event, "event_id"),
    ):
        record_id = await db.scalar(select(model.id).join(source, source.id == fk).join(
            ContinuityAccount, ContinuityAccount.id == source.continuity_account_id,
        ).join(Document, Document.id == model.document_id).where(
            source.organization_id == organization_id, source.created_by == user_id,
            source.analysis_enabled.is_(True), source.sync_enabled.is_(True), source.status == "connected",
            ContinuityAccount.status == "connected", model.content_status == "available",
            model.is_deleted.is_(False), Document.deleted_at.is_(None),
            automatic_analysis_selection(model, now=datetime.now(timezone.utc)),
        ).order_by(model.updated_at.asc(), model.id.asc()).limit(1))
        if record_id:
            # The analysis service rechecks ACL, source opt-in and local policy
            # before model I/O, then revalidates current evidence before persisting.
            try:
                await analyzer(db, **{argument: record_id}, organization_id=organization_id,
                    user_id=user_id, role=role, automatic=True)
            except Exception as exc:
                await db.rollback()
                logger.warning("secretary_source_analysis_failed source=%s error_type=%s",
                               record_id, type(exc).__name__)


async def refresh_member(db, *, organization_id, user_id, role) -> str:
    policy = await load_ai_execution_policy(db, organization_id)
    if policy.mode != "local":
        return "local_model_required"
    await prepare_work_secretary(
        db, organization_id=organization_id, user_id=user_id, role=role,
        automatic=True, max_new_jobs=10,
    )
    await refresh_continuous_inputs(db, organization_id=organization_id, user_id=user_id, role=role)
    await generate_work_secretary_dashboard(
        db, organization_id=organization_id, user_id=user_id, role=role,
        target_date=datetime.now().astimezone().date(),
    )
    await notify_source_followups(db, organization_id=organization_id, user_id=user_id, role=role)
    return "refreshed"


async def work_secretary_scheduler_loop() -> None:
    # One batch per tick and one member at a time keeps a local model bounded.
    global runtime_active
    runtime_active = True
    try:
        await _run_loop()
    finally:
        runtime_active = False


async def _run_loop() -> None:
    cursor = None
    while True:
        try:
            if settings.WORK_SECRETARY_AUTOMATION_ENABLED:
                async with async_session() as db:
                    statement = select(OrganizationMember).join(
                        User, User.id == OrganizationMember.user_id,
                    ).where(User.is_active.is_(True), OrganizationMember.role != MemberRole.VIEWER).order_by(OrganizationMember.id).limit(20)
                    if cursor is not None:
                        statement = statement.where(OrganizationMember.id > cursor)
                    members = list((await db.execute(statement)).scalars().all())
                cursor = members[-1].id if len(members) == 20 else None
                for member in members:
                    try:
                        async with async_session() as db:
                            await refresh_member(
                                db, organization_id=member.organization_id,
                                user_id=member.user_id, role=member.role,
                            )
                    except Exception as exc:
                        # Avoid provider error bodies or private document text in logs.
                        logger.warning("secretary_refresh_failed member=%s error_type=%s",
                                       member.id, type(exc).__name__)
        except Exception as exc:
            logger.warning("secretary_scheduler_failed error_type=%s", type(exc).__name__)
        await asyncio.sleep(settings.WORK_SECRETARY_SCAN_SECONDS)
