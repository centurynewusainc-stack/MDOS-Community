import asyncio
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID

from app.database import get_db
from app.models.notification import Notification
from app.models.notification_preference import UserNotificationPreference
from app.models.user import User
from app.models.organization import OrganizationMember
from app.schemas.notification_preference import (
    NotificationPreferenceResponse,
    NotificationPreferenceUpdate,
)
from app.core.deps import get_current_user, get_current_membership
from app.core.security import create_sse_ticket, decode_sse_ticket
from app.services.notification_hub import hub

router = APIRouter(prefix="/notifications", tags=["notifications"])


async def _get_or_create_prefs(db: AsyncSession, user_id: UUID) -> UserNotificationPreference:
    result = await db.execute(
        select(UserNotificationPreference).where(UserNotificationPreference.user_id == user_id)
    )
    prefs = result.scalar_one_or_none()
    if prefs is None:
        prefs = UserNotificationPreference(user_id=user_id)
        db.add(prefs)
        await db.flush()
    return prefs


@router.get("/preferences", response_model=NotificationPreferenceResponse)
async def get_my_notification_preferences(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    prefs = await _get_or_create_prefs(db, current_user.id)
    return NotificationPreferenceResponse.model_validate(prefs)


@router.put("/preferences", response_model=NotificationPreferenceResponse)
async def update_my_notification_preferences(
    data: NotificationPreferenceUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    prefs = await _get_or_create_prefs(db, current_user.id)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(prefs, field, value)
    await db.flush()
    return NotificationPreferenceResponse.model_validate(prefs)


class NotificationResponse(BaseModel):
    id: UUID
    organization_id: UUID
    user_id: UUID
    type: str
    title: str
    body: str | None = None
    link: str | None = None
    actor_name: str | None = None
    is_read: bool
    created_at: object | None = None

    model_config = {"from_attributes": True}


@router.get("", response_model=dict)
async def list_notifications(
    org_id: UUID = Query(...),
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    unread_only: bool = Query(False),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """List the current user's notifications for the org (paginated)."""
    unread_result = await db.execute(
        select(func.count(Notification.id)).where(
            Notification.organization_id == org_id,
            Notification.user_id == current_user.id,
            Notification.is_read.is_(False),
        )
    )
    unread = unread_result.scalar() or 0

    conditions = [
        Notification.organization_id == org_id,
        Notification.user_id == current_user.id,
    ]
    if unread_only:
        conditions.append(Notification.is_read.is_(False))

    total_result = await db.execute(select(func.count(Notification.id)).where(*conditions))
    total = total_result.scalar() or 0

    result = await db.execute(
        select(Notification)
        .where(*conditions)
        .order_by(Notification.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    items = result.scalars().all()

    return {
        "unread": unread,
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(items) < total,
        "items": [
            {
                "id": str(n.id),
                "organization_id": str(n.organization_id),
                "user_id": str(n.user_id),
                "type": n.type,
                "title": n.title,
                "body": n.body,
                "link": n.link,
                "actor_name": n.actor_name,
                "is_read": n.is_read,
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
            for n in items
        ],
    }


@router.post("/{notification_id}/read", response_model=dict)
async def mark_notification_read(
    notification_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.organization_id == org_id,
            Notification.user_id == current_user.id,
        )
    )
    notification = result.scalar_one_or_none()
    if not notification:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Notification not found")
    notification.is_read = True
    await db.flush()
    return {"ok": True}


@router.post("/read-all", response_model=dict)
async def mark_all_notifications_read(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Notification).where(
            Notification.organization_id == org_id,
            Notification.user_id == current_user.id,
            Notification.is_read.is_(False),
        )
    )
    for n in result.scalars().all():
        n.is_read = True
    await db.flush()
    return {"ok": True}


@router.delete("/{notification_id}", response_model=dict)
async def delete_notification(
    notification_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.organization_id == org_id,
            Notification.user_id == current_user.id,
        )
    )
    notification = result.scalar_one_or_none()
    if not notification:
        raise HTTPException(status_code=404, detail="Notification not found")
    await db.delete(notification)
    await db.flush()
    return {"ok": True}


@router.delete("", response_model=dict)
async def delete_all_notifications(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Notification).where(
            Notification.organization_id == org_id,
            Notification.user_id == current_user.id,
        )
    )
    for n in result.scalars().all():
        await db.delete(n)
    await db.flush()
    return {"ok": True}


@router.get("/stream")
async def stream_notifications(
    org_id: UUID = Query(...),
    ticket: str = Query(""),
    db: AsyncSession = Depends(get_db),
):
    """Server-Sent Events using a short-lived, organization-bound ticket."""
    if not ticket:
        raise HTTPException(status_code=401, detail="Missing ticket")
    payload = decode_sse_ticket(ticket, org_id=str(org_id), scope="notifications")
    if payload is None or payload.get("sub") is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    user_id = UUID(payload["sub"])

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found")

    membership = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == user_id,
        )
    )
    if membership.scalar_one_or_none() is None:
        raise HTTPException(status_code=403, detail="Not a member of this organization")

    queue = await hub.subscribe(user_id)

    async def event_stream():
        try:
            yield f"event: connected\ndata: ok\n\n"
            while True:
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"event: notification\ndata: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            hub.unsubscribe(user_id, queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/stream-ticket")
async def issue_notification_stream_ticket(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    _membership=Depends(get_current_membership),
):
    return {"ticket": create_sse_ticket(str(current_user.id), str(org_id), "notifications")}
