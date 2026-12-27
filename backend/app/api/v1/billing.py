from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID

from app.database import get_db
from app.core.deps import get_current_user, get_current_membership
from app.models.billing import Plan, Subscription
from app.models.document import Document
from app.models.organization import OrganizationMember
from app.models.organization_settings import OrganizationSettings
from app.models.user import User
from app.schemas.billing import PlanResponse, SubscriptionResponse

router = APIRouter(prefix="/billing", tags=["billing"])


@router.get("/plans", response_model=list[PlanResponse])
async def list_plans(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Plan).where(Plan.is_active == True).order_by(Plan.price_monthly))
    return [PlanResponse.model_validate(plan) for plan in result.scalars().all()]


@router.get("/subscription")
async def get_subscription(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(select(Subscription).where(Subscription.organization_id == org_id))
    subscription = result.scalar_one_or_none()
    if not subscription:
        raise HTTPException(status_code=404, detail="Subscription not found")

    plan_result = await db.execute(select(Plan).where(Plan.id == subscription.plan_id))
    plan = plan_result.scalar_one_or_none()

    return {
        "subscription": SubscriptionResponse.model_validate(subscription),
        "plan": PlanResponse.model_validate(plan) if plan else None,
    }


@router.get("/usage")
async def get_usage(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    sub_result = await db.execute(select(Subscription).where(Subscription.organization_id == org_id))
    subscription = sub_result.scalar_one_or_none()
    plan = None
    if subscription:
        plan_result = await db.execute(select(Plan).where(Plan.id == subscription.plan_id))
        plan = plan_result.scalar_one_or_none()

    docs_result = await db.execute(select(func.count(Document.id)).where(Document.organization_id == org_id))
    members_result = await db.execute(select(func.count(OrganizationMember.id)).where(OrganizationMember.organization_id == org_id))
    settings_result = await db.execute(select(OrganizationSettings).where(OrganizationSettings.organization_id == org_id))
    settings = settings_result.scalar_one_or_none()

    return {
        "documents_used": docs_result.scalar() or 0,
        "document_limit": plan.document_limit if plan else None,
        "members_used": members_result.scalar() or 0,
        "member_limit": plan.user_limit if plan else None,
        "ai_calls_used": settings.ai_calls_used if settings else 0,
        "ai_call_limit_monthly": plan.ai_call_limit_monthly if plan else None,
        "storage_used_mb": 0,
        "storage_limit_mb": plan.storage_limit_mb if plan else None,
    }
