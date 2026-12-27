"""会议纪要 API 端点

- POST /meeting-notes — 创建会议纪要
- GET /meeting-notes — 列出会议纪要
- GET /meeting-notes/{id} — 会议详情
- POST /meeting-notes/{id}/finalize — 定稿
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_membership, get_current_user
from app.database import get_db
from app.models.organization import OrganizationMember
from app.models.user import User
from app.services.meeting_service import (
    create_meeting_note,
    finalize_meeting_note,
    get_meeting_with_context,
    list_meeting_notes,
)

router = APIRouter(prefix="/meeting-notes", tags=["meeting-notes"])


class MeetingNoteCreate(BaseModel):
    title: str
    meeting_date: str  # ISO 8601
    duration_minutes: int | None = None
    attendees: list[dict] | None = None
    agenda: list[str] | None = None
    calendar_event_id: str | None = None
    content: str | None = None  # 会议内容（触发 AI 提取）


@router.post("")
async def create_note(
    data: MeetingNoteCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """创建会议纪要。"""
    try:
        meeting_date = datetime.fromisoformat(data.meeting_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="日期格式无效")

    cal_event_id = None
    if data.calendar_event_id:
        try:
            cal_event_id = UUID(data.calendar_event_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="calendar_event_id 格式无效")

    note = await create_meeting_note(
        db,
        organization_id=org_id,
        title=data.title,
        meeting_date=meeting_date,
        duration_minutes=data.duration_minutes,
        attendees=data.attendees,
        agenda=data.agenda,
        calendar_event_id=cal_event_id,
        content=data.content,
    )

    return {
        "note": {
            "id": str(note.id),
            "title": note.title,
            "meeting_date": note.meeting_date.isoformat() if note.meeting_date else None,
            "status": note.status,
            "ai_summary": note.ai_summary,
            "ai_action_items": note.ai_action_items or [],
            "ai_decisions": note.ai_decisions or [],
            "ai_promises": note.ai_promises or [],
        }
    }


@router.get("")
async def list_notes(
    org_id: UUID = Query(...),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出会议纪要。"""
    notes = await list_meeting_notes(db, organization_id=org_id, limit=limit, offset=offset)
    return {
        "items": [
            {
                "id": str(n.id),
                "title": n.title,
                "meeting_date": n.meeting_date.isoformat() if n.meeting_date else None,
                "duration_minutes": n.duration_minutes,
                "attendees": n.attendees or [],
                "ai_summary": n.ai_summary,
                "status": n.status,
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
            for n in notes
        ]
    }


@router.get("/{note_id}")
async def get_note(
    note_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """获取会议详情 + 关联记忆。"""
    result = await get_meeting_with_context(db, note_id)
    if not result:
        raise HTTPException(status_code=404, detail="会议纪要不存在")
    return result


@router.post("/{note_id}/finalize")
async def finalize_note(
    note_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """定稿会议纪要。"""
    try:
        note = await finalize_meeting_note(db, note_id)
        return {
            "note": {
                "id": str(note.id),
                "title": note.title,
                "status": note.status,
            }
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
