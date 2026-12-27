"""Evidence-based work-secretary endpoints; in-app and read-first."""

from datetime import date
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_member
from app.database import get_db
from app.models.user import User
from app.schemas.work_secretary import (
    TaskDraftRequest,
    TaskDraftResponse,
    WorkSecretaryDashboard,
    WorkSecretaryGenerationResponse,
    WorkSecretaryPreparationResponse,
    SecretaryOverview,
)
from app.services.daily_action_lifecycle import (
    DailyActionEvidenceInvalid,
    DailyActionNotFound,
    DailyActionTransitionInvalid,
)
from app.services.work_secretary_task_drafts import (
    TaskDraftEvidenceInvalid,
    TaskDraftProjectInvalid,
    create_task_draft_from_action,
)
from app.services.work_secretary_service import (
    build_work_secretary_dashboard,
    generate_work_secretary_dashboard,
)
from app.services.work_secretary_preparation import (
    inspect_work_secretary_preparation,
    prepare_work_secretary,
)


router = APIRouter(prefix="/work-secretary", tags=["work-secretary"])


@router.get("/overview", response_model=SecretaryOverview)
async def overview(
    org_id: UUID = Query(...),
    timezone_name: str = Query(default="UTC", alias="timezone", max_length=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    from app.services.work_secretary_overview import build_secretary_overview
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(status_code=422, detail="invalid_timezone") from None
    return await build_secretary_overview(db, organization_id=org_id,
        user_id=current_user.id, role=getattr(membership, "role", membership),
        timezone_name=timezone_name)


@router.post("/prepare", response_model=WorkSecretaryPreparationResponse)
async def prepare(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    return await prepare_work_secretary(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=getattr(membership, "role", membership),
    )


@router.get(
    "/preparation/{preparation_id}",
    response_model=WorkSecretaryPreparationResponse,
)
async def preparation_status(
    preparation_id: str,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    # The opaque ID lets clients keep one polling key. The current corpus is
    # always recomputed under the caller's ACL, so it cannot reveal an old run.
    _ = preparation_id
    return await inspect_work_secretary_preparation(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=getattr(membership, "role", membership),
    )


@router.get("/dashboard", response_model=WorkSecretaryDashboard)
async def dashboard(
    org_id: UUID = Query(...),
    dashboard_date: date | None = Query(default=None, alias="date"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    return await build_work_secretary_dashboard(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=getattr(membership, "role", membership),
        target_date=dashboard_date or date.today(),
    )


@router.post("/generate", response_model=WorkSecretaryGenerationResponse)
async def generate(
    org_id: UUID = Query(...),
    dashboard_date: date | None = Query(default=None, alias="date"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    return await generate_work_secretary_dashboard(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=getattr(membership, "role", membership),
        target_date=dashboard_date or date.today(),
    )


@router.post(
    "/actions/{action_id}/task-draft",
    response_model=TaskDraftResponse,
    status_code=201,
)
async def task_draft(
    action_id: UUID,
    data: TaskDraftRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    try:
        task = await create_task_draft_from_action(
            db,
            action_id=action_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=getattr(membership, "role", membership),
            request=data,
        )
    except DailyActionNotFound as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="Daily action not found") from exc
    except (
        DailyActionEvidenceInvalid,
        DailyActionTransitionInvalid,
        TaskDraftEvidenceInvalid,
        TaskDraftProjectInvalid,
    ) as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=409, detail=str(exc)) from exc
    provenance = dict(task.provenance or {})
    return TaskDraftResponse(
        id=task.id,
        action_id=action_id,
        project_id=task.project_id,
        title=task.title,
        description=task.description,
        assignee_user_id=task.assignee_user_id,
        due_date=task.due_date,
        status=task.status,
        priority=task.priority,
        linked_docs=list(task.linked_docs or ()),
        selected_evidence_ids=[
            UUID(value) for value in provenance.get("selected_evidence_ids", ())
        ],
    )
