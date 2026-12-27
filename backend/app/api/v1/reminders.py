"""Authenticated reminder evidence and internal candidate analysis endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_membership, get_current_user
from app.database import get_db
from app.models.organization import OrganizationMember
from app.models.user import User
from app.schemas.reminder import ReminderAnalysisResponse, ReminderDetail, ReminderPage
from app.services.continuity_analysis_service import (
    ContinuityAnalysisConflict,
    ContinuityAnalysisNotFound,
    analyze_reminder_item,
)
from app.services.continuity_reminder_service import (
    get_visible_reminder,
    list_visible_reminders,
)


router = APIRouter(prefix="/reminders", tags=["reminders"])


@router.get("", response_model=ReminderPage)
async def list_reminders(
    org_id: UUID = Query(...),
    account_id: UUID | None = None,
    source_id: UUID | None = None,
    is_completed: bool | None = None,
    cursor: str | None = Query(None, max_length=1000),
    page_size: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    try:
        return await list_visible_reminders(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            role=getattr(membership, "role", "member"),
            account_id=account_id,
            source_id=source_id,
            is_completed=is_completed,
            cursor=cursor,
            page_size=page_size,
        )
    except ValueError as exc:
        if str(exc) != "invalid_reminder_cursor":
            raise
        raise HTTPException(
            status_code=400,
            detail="invalid_reminder_cursor",
        ) from None


@router.get("/{reminder_id}", response_model=ReminderDetail)
async def get_reminder(
    reminder_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    result = await get_visible_reminder(
        db,
        reminder_id=reminder_id,
        organization_id=org_id,
        user_id=current_user.id,
        role=getattr(membership, "role", "member"),
    )
    if result is None:
        raise HTTPException(status_code=404, detail="reminder_not_found")
    return result


@router.post(
    "/{reminder_id}/analyze",
    response_model=ReminderAnalysisResponse,
)
async def analyze_visible_reminder(
    reminder_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
) -> ReminderAnalysisResponse:
    """Create MDOS-internal candidates without mutating the provider reminder."""

    try:
        result = await analyze_reminder_item(
            db,
            reminder_id=reminder_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
        )
    except ContinuityAnalysisNotFound:
        raise HTTPException(
            status_code=404, detail="analysis_source_not_found"
        ) from None
    except ContinuityAnalysisConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return ReminderAnalysisResponse(
        status=result.status,
        memory_ids=tuple(memory.id for memory in result.memories),
        continuity_thread_id=result.continuity_thread_id,
        error_code=result.error_code,
    )
