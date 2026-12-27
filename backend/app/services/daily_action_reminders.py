"""Evidence-gated, in-app-only reminders for existing daily actions."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Awaitable, Callable
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import async_session
from app.models.daily_action import DailyAction
from app.models.organization import OrganizationMember
from app.services.daily_action_evidence import load_action_evidence_states
from app.services.daily_action_identity import action_family_key, latest_action_condition
from app.services.notifications import create_notification


logger = logging.getLogger("mdos.daily_action_reminders")
_REMINDER_NAMESPACE = UUID("f2a7f725-6dc7-4ca6-bdda-7c38c5f6713d")


@dataclass(frozen=True)
class DailyActionReminder:
    notification_id: UUID
    kind: str
    title: str
    body: str
    link: str = "/daily"


def _normalized(value: date | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime.combine(value, datetime.min.time(), tzinfo=timezone.utc)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def reminder_notification_id(action, kind: str, reminder_date: date) -> UUID:
    """Return the same notification identity for one action/kind/calendar day."""

    identity = ":".join(
        (
            "mdos",
            "daily-action-reminder",
            str(action.organization_id),
            str(action.user_id),
            str(action_family_key(action) or action.id),
            kind,
            reminder_date.isoformat(),
        )
    )
    return uuid5(_REMINDER_NAMESPACE, identity)


def classify_action_reminder(
    action,
    *,
    as_of: date | datetime | None = None,
    timezone_name: str | None = None,
) -> DailyActionReminder | None:
    """Choose at most one highest-priority reminder for an active action."""

    if (action.status or "pending") not in {"pending", "accepted"}:
        return None
    # Match desktop generation's local calendar unless a caller supplies a zone.
    # Convert each instant separately so local DST offsets are not frozen at now.
    zone = ZoneInfo(timezone_name) if timezone_name else None
    if isinstance(as_of, date) and not isinstance(as_of, datetime):
        now = datetime.combine(as_of, datetime.min.time(), tzinfo=zone).astimezone(zone)
    else:
        now = (_normalized(as_of) or datetime.now(timezone.utc)).astimezone(zone)
    effective_deadline = _normalized(action.user_deadline or action.deadline)
    if effective_deadline is not None:
        effective_deadline = effective_deadline.astimezone(zone)
    kind: str | None = None
    if effective_deadline and effective_deadline.date() < now.date():
        kind = "overdue"
    elif effective_deadline and effective_deadline.date() == now.date():
        kind = "due_today"
    elif action.action_type == "waiting_reply":
        kind = "waiting_reply"
    elif action.action_type == "stale_project" and (
        (last_activity := _normalized(getattr(action, "edited_at", None)
         or getattr(action, "accepted_at", None) or getattr(action, "created_at", None)))
        and now - last_activity >= timedelta(days=7)
    ):
        kind = "stalled"
    if kind is None:
        return None

    action_title = str(getattr(action, "user_title", None) or action.title).strip()
    title_prefix = {
        "overdue": "行动已逾期",
        "due_today": "行动今日到期",
        "waiting_reply": "等待回复待跟进",
        "stalled": "行动已有七天未处理记录",
    }[kind]
    deadline_text = (
        f"截止时间：{effective_deadline.isoformat()}。" if effective_deadline else ""
    )
    description = str(
        getattr(action, "user_description", None) or action.description or ""
    ).strip()
    body = f"{deadline_text}{description}".strip() or "请打开每日行动查看证据与处理建议。"
    return DailyActionReminder(
        notification_id=reminder_notification_id(action, kind, now.date()),
        kind=kind,
        title=f"{title_prefix}：{action_title}"[:255],
        body=body,
    )


async def create_daily_action_reminders(
    db: AsyncSession,
    *,
    as_of: date | datetime | None = None,
    timezone_name: str | None = None,
    evidence_loader=load_action_evidence_states,
    notification_creator: Callable[..., Awaitable[object | None]] = create_notification,
) -> int:
    """Create today's evidence-valid reminders and commit one bounded batch."""

    now = as_of if as_of is not None else datetime.now(timezone.utc)
    rows = (
        await db.execute(
            select(DailyAction, OrganizationMember.role)
            .join(
                OrganizationMember,
                and_(
                    OrganizationMember.organization_id == DailyAction.organization_id,
                    OrganizationMember.user_id == DailyAction.user_id,
                ),
            )
            .where(DailyAction.status.in_(("pending", "accepted")), latest_action_condition())
            .order_by(
                DailyAction.organization_id.asc(),
                DailyAction.user_id.asc(),
                DailyAction.id.asc(),
            )
        )
    ).all()
    grouped: dict[tuple[UUID, UUID, object], list[DailyAction]] = {}
    for action, role in rows:
        grouped.setdefault(
            (action.organization_id, action.user_id, role), []
        ).append(action)

    created_count = 0
    for (organization_id, user_id, role), actions in grouped.items():
        states = await evidence_loader(
            db,
            action_ids=[action.id for action in actions],
            organization_id=organization_id,
            user_id=user_id,
            role=role,
        )
        for action in actions:
            state = states.get(action.id)
            if state is None or not state.current_complete:
                continue
            reminder = classify_action_reminder(action, as_of=now, timezone_name=timezone_name)
            if reminder is None:
                continue
            notification = await notification_creator(
                db,
                organization_id,
                user_id,
                type="action_reminder",
                title=reminder.title,
                body=reminder.body,
                link=reminder.link,
                actor_name="MDOS 工作秘书",
                dedupe_id=reminder.notification_id,
            )
            if notification is not None:
                created_count += 1
    await db.commit()
    return created_count


async def daily_action_reminder_scheduler_loop() -> None:
    """Periodically scan existing actions; failures never stop later scans."""

    while True:
        try:
            async with async_session() as db:
                await create_daily_action_reminders(db)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("daily_action_reminder_scan_failed")
        await asyncio.sleep(settings.DAILY_ACTION_REMINDER_SCAN_SECONDS)
