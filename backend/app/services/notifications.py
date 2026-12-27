from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.notification import Notification
from app.models.notification_preference import UserNotificationPreference
from app.services.notification_hub import hub

# Maps notification type -> preference field that gates it
TYPE_PREF_MAP = {
    "task_assigned": "notifications_tasks",
    "mention": "notifications_comments",
    "comment": "notifications_comments",
    "member_invited": "notifications_updates",
    "insight": "notifications_ai",
    "action_reminder": "notifications_ai",
}

# Types that also produce an email when notifications_email is enabled + SMTP configured
EMAIL_TYPES = {"task_assigned", "mention", "comment", "member_invited", "insight"}


async def get_user_prefs(db: AsyncSession, user_id: UUID) -> UserNotificationPreference:
    result = await db.execute(
        select(UserNotificationPreference).where(UserNotificationPreference.user_id == user_id)
    )
    prefs = result.scalar_one_or_none()
    if prefs is None:
        prefs = UserNotificationPreference(user_id=user_id)
        db.add(prefs)
        await db.flush()
    return prefs


def prefs_allow(prefs: UserNotificationPreference, type: str) -> bool:
    field = TYPE_PREF_MAP.get(type)
    if field is None:
        return True
    return bool(getattr(prefs, field, True))


async def create_notification(
    db: AsyncSession,
    organization_id: UUID,
    user_id: UUID,
    type: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
    actor_name: str | None = None,
    *,
    dedupe_id: UUID | None = None,
    prefs: UserNotificationPreference | None = None,
) -> Notification | None:
    """Create a notification honoring the recipient's preference toggles.

    Returns None if the user has disabled this notification type.
    Also dispatches an email when the user enables email notifications and
    the org has SMTP configured (email failures are non-fatal).
    """
    prefs = prefs or await get_user_prefs(db, user_id)
    if not prefs_allow(prefs, type):
        return None
    if dedupe_id is not None:
        existing = await db.scalar(
            select(Notification).where(Notification.id == dedupe_id)
        )
        if existing is not None:
            return None

    values: dict[str, object] = dict(
        organization_id=organization_id,
        user_id=user_id,
        type=type,
        title=title,
        body=body,
        link=link,
        actor_name=actor_name,
        is_read=False,
    )
    if dedupe_id is not None:
        values["id"] = dedupe_id
    notification = Notification(**values)
    if dedupe_id is None:
        db.add(notification)
        await db.flush()
    else:
        try:
            async with db.begin_nested():
                db.add(notification)
                await db.flush()
        except IntegrityError:
            # Another scheduler/process inserted the deterministic ID first.
            return None

    # Optional email dispatch
    if getattr(prefs, "notifications_email", True) and type in EMAIL_TYPES:
        try:
            from app.services.digest_service import send_notification_email
            await send_notification_email(db, organization_id, type, title, body or "")
        except Exception as e:
            print(f"[notify] email dispatch failed for {user_id}: {e}")

    await hub.publish(
        user_id,
        {
            "id": str(notification.id),
            "organization_id": str(organization_id),
            "user_id": str(user_id),
            "type": type,
            "title": title,
            "body": body,
            "link": link,
            "actor_name": actor_name,
            "is_read": False,
            "created_at": notification.created_at.isoformat() if notification.created_at else None,
        },
    )
    return notification


async def create_notifications_for_org(
    db: AsyncSession,
    organization_id: UUID,
    user_ids: list[UUID],
    type: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
    actor_name: str | None = None,
) -> list[Notification]:
    """Create notifications for multiple users in an organization (respecting prefs)."""
    notifications = []
    for uid in user_ids:
        n = await create_notification(
            db, organization_id, uid, type, title, body, link, actor_name
        )
        if n is not None:
            notifications.append(n)
    return notifications
