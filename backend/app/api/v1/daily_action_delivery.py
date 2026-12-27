"""Email-owned delivery endpoints for daily briefings.

This router is intentionally separate from the Stage C in-app daily-actions
surface. Enabling Stage C must never enable SMTP delivery.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_member
from app.database import get_db
from app.models.user import User
router = APIRouter(tags=["daily-action-delivery"])


@router.post("/briefings/send")
async def send_briefing(
    org_id: UUID = Query(...),
    email: str = Query(..., description="接收简报的邮箱地址"),
    briefing_date: str | None = Query(None, description="YYYY-MM-DD，默认今天"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    del org_id, email, briefing_date, current_user, db, _membership
    raise HTTPException(
        status_code=503,
        detail="Briefing email delivery is unavailable until Stage E acceptance",
    )
