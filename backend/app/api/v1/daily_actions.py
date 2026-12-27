"""Evidence-first, in-app Stage C daily-action endpoints."""

from __future__ import annotations

from datetime import date
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_member
from app.database import get_db
from app.models.daily_action import DailyAction, DailyBriefing
from app.models.user import User
from app.schemas.daily_action import (
    ActionAcceptRequest,
    ActionCompleteRequest,
    ActionDismissRequest,
    ActionEditRequest,
    ActionPostponeRequest,
    DailyActionListResponse,
    DailyActionResponse,
    DailyBriefingResponse,
    serialize_daily_action,
)
from app.services.daily_action_evidence import load_action_evidence_states
from app.services.daily_action_lifecycle import (
    DailyActionEvidenceInvalid,
    DailyActionNotFound,
    DailyActionTransitionInvalid,
    accept_action,
    complete_action,
    dismiss_action,
    edit_action,
    load_action_for_user,
    postpone_action,
)
from app.services.daily_action_service import (
    generate_daily_actions,
    get_action_history,
    get_actions_between,
    get_action_stats,
    get_daily_briefing,
    get_today_actions,
    get_weekly_briefings,
)


logger = logging.getLogger("mdos.daily_actions")
router = APIRouter(tags=["daily-actions"])


def _role(membership):
    return getattr(membership, "role", membership)


async def _serialize_many(
    db: AsyncSession,
    actions: list[DailyAction],
    *,
    org_id: UUID,
    user_id: UUID,
    role,
) -> list[DailyActionResponse]:
    states = await load_action_evidence_states(
        db,
        action_ids=[action.id for action in actions],
        organization_id=org_id,
        user_id=user_id,
        role=role,
    )
    return [serialize_daily_action(action, states[action.id]) for action in actions]


def _briefing_response(
    briefing: DailyBriefing | None,
    actions: list[DailyActionResponse],
) -> DailyBriefingResponse | None:
    if briefing is None:
        return None
    invalidated_count = sum(
        action.invalidation_reason is not None for action in actions
    )
    returned_ids = {str(action.id) for action in actions}
    missing_references = {
        str(action_id)
        for action_id in (briefing.top_actions or [])
        if str(action_id) not in returned_ids
    }
    invalidated_count += len(missing_references)
    stats = dict(briefing.stats or {})
    if invalidated_count:
        stats["invalidated_count"] = invalidated_count
    return DailyBriefingResponse(
        id=briefing.id,
        briefing_date=briefing.briefing_date,
        summary=(
            "部分行动的证据已失效或无权访问，请重新生成。"
            if invalidated_count
            else briefing.summary
        ),
        stats=stats,
    )


def _map_operation_error(exc: Exception) -> HTTPException:
    if isinstance(exc, DailyActionNotFound):
        return HTTPException(status_code=404, detail="Daily action not found")
    if isinstance(exc, (DailyActionEvidenceInvalid, DailyActionTransitionInvalid)):
        return HTTPException(status_code=409, detail=str(exc))
    logger.exception("daily_action_operation_failed", exc_info=exc)
    return HTTPException(status_code=500, detail="Daily action operation failed")


@router.get("/actions/today", response_model=DailyActionListResponse)
async def get_today(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    actions = await get_today_actions(db, org_id, current_user.id)
    briefing = await get_daily_briefing(db, org_id=org_id, user_id=current_user.id)
    serialized = await _serialize_many(
        db,
        actions,
        org_id=org_id,
        user_id=current_user.id,
        role=_role(membership),
    )
    return DailyActionListResponse(
        actions=serialized,
        briefing=_briefing_response(briefing, serialized),
    )


@router.post("/actions/generate", response_model=DailyActionListResponse)
async def generate(
    org_id: UUID = Query(...),
    top_n: int = Query(5, ge=3, le=5),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    try:
        actions = await generate_daily_actions(
            db,
            org_id,
            current_user.id,
            top_n=top_n,
            role=_role(membership),
        )
        briefing = await get_daily_briefing(
            db, org_id=org_id, user_id=current_user.id
        )
        serialized = await _serialize_many(
            db,
            actions,
            org_id=org_id,
            user_id=current_user.id,
            role=_role(membership),
        )
        return DailyActionListResponse(
            actions=serialized,
            briefing=_briefing_response(briefing, serialized),
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise _map_operation_error(exc) from exc


@router.get("/actions/history")
async def get_history(
    org_id: UUID = Query(...),
    days: int = Query(7, ge=1, le=90),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    actions = await get_action_history(db, org_id, current_user.id, days)
    return {
        "items": await _serialize_many(
            db,
            actions,
            org_id=org_id,
            user_id=current_user.id,
            role=_role(membership),
        )
    }


@router.get("/actions/stats")
async def stats(
    org_id: UUID = Query(...),
    days: int = Query(30, ge=1, le=365),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    return await get_action_stats(db, org_id, current_user.id, days)


@router.post("/actions/refresh", response_model=DailyActionListResponse)
async def refresh(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    return await generate(
        org_id=org_id,
        top_n=5,
        current_user=current_user,
        db=db,
        membership=membership,
    )


@router.get("/actions/{action_id}", response_model=DailyActionResponse)
async def get_action(
    action_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    try:
        action, state = await load_action_for_user(
            db,
            action_id=action_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=_role(membership),
            require_current_evidence=False,
        )
        return serialize_daily_action(action, state)
    except Exception as exc:
        raise _map_operation_error(exc) from exc


@router.patch("/actions/{action_id}", response_model=DailyActionResponse)
async def edit(
    action_id: UUID,
    data: ActionEditRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    try:
        role = _role(membership)
        action = await edit_action(
            db,
            action_id=action_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=role,
            title=data.title,
            description=data.description,
            deadline=data.deadline,
            update_fields=set(data.model_fields_set),
        )
        states = await load_action_evidence_states(
            db,
            action_ids=[action.id],
            organization_id=org_id,
            user_id=current_user.id,
            role=role,
        )
        return serialize_daily_action(action, states[action.id])
    except Exception as exc:
        raise _map_operation_error(exc) from exc


async def _transition_response(
    db: AsyncSession,
    action: DailyAction,
    *,
    org_id: UUID,
    user_id: UUID,
    role,
):
    states = await load_action_evidence_states(
        db,
        action_ids=[action.id],
        organization_id=org_id,
        user_id=user_id,
        role=role,
    )
    return {
        "status": action.status,
        "action": serialize_daily_action(action, states[action.id]),
    }


@router.post("/actions/{action_id}/accept")
async def accept(
    action_id: UUID,
    data: ActionAcceptRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    try:
        role = _role(membership)
        action = await accept_action(
            db,
            action_id=action_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=role,
            feedback=data.feedback,
        )
        return await _transition_response(
            db, action, org_id=org_id, user_id=current_user.id, role=role
        )
    except Exception as exc:
        raise _map_operation_error(exc) from exc


@router.post("/actions/{action_id}/postpone")
async def postpone(
    action_id: UUID,
    data: ActionPostponeRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    try:
        role = _role(membership)
        action = await postpone_action(
            db,
            action_id=action_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=role,
            until=data.until,
            feedback=data.feedback,
        )
        return await _transition_response(
            db, action, org_id=org_id, user_id=current_user.id, role=role
        )
    except Exception as exc:
        raise _map_operation_error(exc) from exc


@router.post("/actions/{action_id}/dismiss")
async def dismiss(
    action_id: UUID,
    data: ActionDismissRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    try:
        role = _role(membership)
        action = await dismiss_action(
            db,
            action_id=action_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=role,
            category=data.category,
            feedback=data.feedback,
        )
        return await _transition_response(
            db, action, org_id=org_id, user_id=current_user.id, role=role
        )
    except Exception as exc:
        raise _map_operation_error(exc) from exc


@router.post("/actions/{action_id}/complete")
async def complete(
    action_id: UUID,
    data: ActionCompleteRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    try:
        role = _role(membership)
        action = await complete_action(
            db,
            action_id=action_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=role,
            result_text=data.result,
        )
        return await _transition_response(
            db, action, org_id=org_id, user_id=current_user.id, role=role
        )
    except Exception as exc:
        raise _map_operation_error(exc) from exc


@router.get("/briefings/today")
async def today_briefing(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    briefing = await get_daily_briefing(db, org_id=org_id, user_id=current_user.id)
    actions = await get_today_actions(db, org_id, current_user.id)
    serialized = await _serialize_many(
        db,
        actions,
        org_id=org_id,
        user_id=current_user.id,
        role=_role(membership),
    )
    return {"briefing": _briefing_response(briefing, serialized)}


@router.get("/briefings/weekly")
async def weekly_briefings(
    org_id: UUID = Query(...),
    week: str | None = Query(None, description="YYYY-MM-DD 格式的周起始日"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    week_start = None
    if week:
        try:
            week_start = date.fromisoformat(week)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="week 格式应为 YYYY-MM-DD"
            ) from exc
    briefings = await get_weekly_briefings(db, org_id, current_user.id, week_start)
    if not briefings:
        return {"briefings": [], "summary": {"briefings_count": 0, "total_actions": 0}}
    first_date = min(briefing.briefing_date for briefing in briefings)
    last_date = max(briefing.briefing_date for briefing in briefings)
    actions = await get_actions_between(
        db,
        org_id=org_id,
        user_id=current_user.id,
        first_date=first_date,
        last_date=last_date,
    )
    serialized = await _serialize_many(
        db,
        actions,
        org_id=org_id,
        user_id=current_user.id,
        role=_role(membership),
    )
    actions_by_date: dict[date, list[DailyActionResponse]] = {}
    for action in serialized:
        actions_by_date.setdefault(action.action_date, []).append(action)
    return {
        "briefings": [
            _briefing_response(
                briefing,
                actions_by_date.get(briefing.briefing_date, []),
            )
            for briefing in briefings
        ],
        "summary": {
            "briefings_count": len(briefings),
            "total_actions": sum(
                (briefing.stats or {}).get("total_actions", 0)
                for briefing in briefings
            ),
        },
    }
