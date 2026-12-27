"""日历 API 端点

- POST /sources/calendar — 创建日历源
- GET /sources/calendar — 列出日历源
- POST /sources/calendar/{id}/sync — 同步日历
- GET /calendar/events — 列出事件
- GET /calendar/events/{id} — 事件详情
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_membership, get_current_user
from app.database import get_db
from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.organization import OrganizationMember
from app.models.user import User
from app.schemas.calendar import CalendarEventDetail, CalendarEventPage
from app.services.calendar_service import sync_calendar_source
from app.services.continuity_analysis_service import (
    ContinuityAnalysisConflict,
    ContinuityAnalysisNotFound,
    analyze_calendar_event,
)
from app.services.continuity_calendar_service import (
    get_visible_calendar_event,
    list_visible_calendar_events,
)

legacy_calendar_sources_router = APIRouter(prefix="/sources", tags=["calendar-sources"])
# Compatibility alias for legacy development-only source tests and callers.
router = legacy_calendar_sources_router


# ── Schema ──────────────────────────────────────────────────────────


class CalendarSourceCreate(BaseModel):
    name: str
    source_type: str = "caldav"  # caldav/google_oauth/microsoft_oauth
    caldav_url: str | None = None
    caldav_username: str | None = None
    caldav_password: str | None = None


class CalendarAnalysisResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    memory_ids: tuple[UUID, ...] = ()
    continuity_thread_id: UUID | None = None
    error_code: str | None = None


# ── 日历源管理 ─────────────────────────────────────────────────────


@legacy_calendar_sources_router.post("/calendar")
async def create_calendar_source(
    data: CalendarSourceCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """创建日历数据源。"""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="仅管理员可创建日历源")

    caldav_credential = None
    if data.caldav_username and data.caldav_password:
        caldav_credential = f"{data.caldav_username}:{data.caldav_password}"

    source = CalendarSource(
        organization_id=org_id,
        created_by=current_user.id,
        name=data.name,
        source_type=data.source_type,
        caldav_url=data.caldav_url,
        caldav_credential=caldav_credential,
    )
    db.add(source)
    await db.flush()
    await db.refresh(source)

    return {
        "source": {
            "id": str(source.id),
            "name": source.name,
            "source_type": source.source_type,
            "status": source.status,
        }
    }


@legacy_calendar_sources_router.get("/calendar")
async def list_calendar_sources(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出日历数据源。"""
    result = await db.execute(
        select(CalendarSource).where(CalendarSource.organization_id == org_id)
    )
    sources = result.scalars().all()
    return {
        "items": [
            {
                "id": str(s.id),
                "name": s.name,
                "source_type": s.source_type,
                "status": s.status,
                "sync_enabled": s.sync_enabled,
                "last_sync_at": s.last_sync_at.isoformat() if s.last_sync_at else None,
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in sources
        ]
    }


@legacy_calendar_sources_router.post("/calendar/{source_id}/sync")
async def sync_calendar(
    source_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """触发日历同步。"""
    source = await db.get(CalendarSource, source_id)
    if not source or source.organization_id != org_id:
        raise HTTPException(status_code=404, detail="日历源不存在")

    try:
        result = await sync_calendar_source(db, source_id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"同步失败: {e}")


# ── 日历事件 ──────────────────────────────────────────────────────

read_only_calendar_router = APIRouter(prefix="/calendar", tags=["calendar-events"])
# Compatibility alias for legacy read-only event callers.
calendar_events_router = read_only_calendar_router


@read_only_calendar_router.get("/events", response_model=CalendarEventPage)
async def list_calendar_events(
    org_id: UUID = Query(...),
    account_id: UUID | None = None,
    calendar_id: UUID | None = None,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    project: str | None = Query(None, max_length=255),
    status: str | None = Query(
        None, pattern="^(confirmed|tentative|cancelled|deleted)$"
    ),
    cursor: str | None = Query(None, max_length=1000),
    page_size: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """List bounded, owner-bound calendar records with current evidence state."""
    try:
        return await list_visible_calendar_events(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            role=getattr(membership, "role", "member"),
            account_id=account_id,
            calendar_id=calendar_id,
            time_from=from_time,
            time_to=to_time,
            project=project,
            status=status,
            cursor=cursor,
            page_size=page_size,
        )
    except ValueError as exc:
        if str(exc) != "invalid_calendar_cursor":
            raise
        raise HTTPException(status_code=400, detail="无效日历游标") from None


@read_only_calendar_router.get(
    "/events/{event_id}", response_model=CalendarEventDetail
)
async def get_calendar_event(
    event_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """Return recurrence/source state while enforcing current evidence ACL."""
    result = await get_visible_calendar_event(
        db,
        event_id=event_id,
        organization_id=org_id,
        user_id=current_user.id,
        role=getattr(membership, "role", "member"),
    )
    if not result:
        raise HTTPException(status_code=404, detail="事件不存在")
    return result


@read_only_calendar_router.post(
    "/events/{event_id}/analyze", response_model=CalendarAnalysisResponse
)
async def analyze_visible_calendar_event(
    event_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """Create source-cited candidates only; never write to the provider event."""

    try:
        result = await analyze_calendar_event(
            db,
            event_id=event_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
        )
    except ContinuityAnalysisNotFound:
        raise HTTPException(status_code=404, detail="analysis_source_not_found") from None
    except ContinuityAnalysisConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return CalendarAnalysisResponse(
        status=result.status,
        memory_ids=tuple(memory.id for memory in result.memories),
        continuity_thread_id=result.continuity_thread_id,
        error_code=result.error_code,
    )
