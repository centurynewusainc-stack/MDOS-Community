"""跨来源时间线 API 端点

- GET /timeline — 查询时间线
- GET /timeline/entity/{key} — 获取同一事项的时间线
- GET /timeline/stats — 时间线统计
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_member
from app.database import get_db
from app.models.user import User
from app.services.timeline_service import (
    get_entity_timeline,
    get_timeline_stats,
    query_timeline,
)

router = APIRouter(prefix="/timeline", tags=["timeline"])


@router.get("")
async def list_timeline(
    org_id: UUID = Query(...),
    source_type: str | None = Query(None, description="document/email/chat/meeting/memory/action/decision"),
    entity_key: str | None = Query(None),
    start_time: str | None = Query(None, description="ISO 格式"),
    end_time: str | None = Query(None, description="ISO 格式"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    """查询时间线事件。"""
    st = None
    et = None
    if start_time:
        try:
            st = datetime.fromisoformat(start_time)
        except ValueError:
            raise HTTPException(status_code=400, detail="start_time 格式错误")
    if end_time:
        try:
            et = datetime.fromisoformat(end_time)
        except ValueError:
            raise HTTPException(status_code=400, detail="end_time 格式错误")

    events = await query_timeline(
        db,
        organization_id=org_id,
        source_type=source_type,
        entity_key=entity_key,
        start_time=st,
        end_time=et,
        limit=limit,
        offset=offset,
    )

    return {
        "items": [
            {
                "id": str(e.id),
                "source_type": e.source_type,
                "source_id": str(e.source_id) if e.source_id else None,
                "source_title": e.source_title,
                "title": e.title,
                "description": e.description,
                "event_time": e.event_time.isoformat() if e.event_time else None,
                "event_type": e.event_type,
                "entity_key": e.entity_key,
                "entity_type": e.entity_type,
                "ai_category": e.ai_category,
                "ai_importance": e.ai_importance,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in events
        ]
    }


@router.get("/entity/{entity_key}")
async def entity_timeline(
    entity_key: str,
    org_id: UUID = Query(...),
    entity_type: str | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    """获取同一事项的完整时间线。"""
    events = await get_entity_timeline(
        db,
        organization_id=org_id,
        entity_key=entity_key,
        entity_type=entity_type,
    )
    return {
        "entity_key": entity_key,
        "events": [
            {
                "id": str(e.id),
                "source_type": e.source_type,
                "title": e.title,
                "description": e.description,
                "event_time": e.event_time.isoformat() if e.event_time else None,
                "event_type": e.event_type,
                "ai_category": e.ai_category,
                "ai_importance": e.ai_importance,
            }
            for e in events
        ],
    }


@router.get("/stats")
async def timeline_statistics(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    """时间线统计。"""
    return await get_timeline_stats(db, organization_id=org_id)
