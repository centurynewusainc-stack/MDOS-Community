"""行动执行 API 端点

- POST /executions — 创建执行任务
- GET /executions — 列出执行任务
- GET /executions/{id} — 详情+审计日志
- POST /executions/{id}/draft — 创建草稿
- POST /executions/{id}/approve — 审批
- POST /executions/{id}/send — 发送
- POST /executions/{id}/complete — 完成
- GET /executions/audit — 审计日志
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_membership, get_current_user
from app.database import get_db
from app.models.execution import ExecutionAuditLog, ExecutionTask
from app.models.organization import OrganizationMember
from app.models.user import User
from app.services.execution_service import (
    approve_draft,
    complete_execution,
    create_draft,
    create_execution,
    get_execution_detail,
    list_executions,
    send_execution,
)

router = APIRouter(prefix="/executions", tags=["executions"])


class ExecutionCreate(BaseModel):
    title: str
    description: str | None = None
    daily_action_id: str | None = None
    project_id: str | None = None
    assignee_user_id: str | None = None
    priority: str = "P2"
    due_date: str | None = None


class DraftCreate(BaseModel):
    draft_type: str
    draft_content: dict


class CompleteRequest(BaseModel):
    result: str | None = None


@router.post("")
async def create_task(
    data: ExecutionCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """创建执行任务。"""
    from datetime import datetime

    daily_action_id = None
    if data.daily_action_id:
        try:
            daily_action_id = UUID(data.daily_action_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="daily_action_id 格式无效")

    project_id = None
    if data.project_id:
        try:
            project_id = UUID(data.project_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="project_id 格式无效")

    assignee_id = None
    if data.assignee_user_id:
        try:
            assignee_id = UUID(data.assignee_user_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="assignee_user_id 格式无效")

    due_date = None
    if data.due_date:
        try:
            due_date = datetime.fromisoformat(data.due_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="due_date 格式无效")

    task = await create_execution(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        title=data.title,
        description=data.description,
        daily_action_id=daily_action_id,
        project_id=project_id,
        assignee_user_id=assignee_id,
        priority=data.priority,
        due_date=due_date,
    )

    return {
        "task": {
            "id": str(task.id),
            "title": task.title,
            "status": task.status,
            "priority": task.priority,
        }
    }


@router.get("")
async def list_tasks(
    org_id: UUID = Query(...),
    status: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出执行任务。"""
    tasks = await list_executions(db, organization_id=org_id, status=status, limit=limit, offset=offset)
    return {
        "items": [
            {
                "id": str(t.id),
                "title": t.title,
                "description": t.description,
                "priority": t.priority,
                "due_date": t.due_date.isoformat() if t.due_date else None,
                "draft_type": t.draft_type,
                "draft_status": t.draft_status,
                "status": t.status,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in tasks
        ]
    }


@router.get("/audit")
async def audit_logs(
    org_id: UUID = Query(...),
    task_id: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """审计日志。"""
    conditions = [ExecutionAuditLog.organization_id == org_id]
    if task_id:
        try:
            conditions.append(ExecutionAuditLog.execution_task_id == UUID(task_id))
        except ValueError:
            pass

    query = (
        select(ExecutionAuditLog)
        .where(*conditions)
        .order_by(ExecutionAuditLog.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    logs = result.scalars().all()

    return {
        "items": [
            {
                "id": str(l.id),
                "execution_task_id": str(l.execution_task_id) if l.execution_task_id else None,
                "action": l.action,
                "detail": l.detail,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in logs
        ]
    }


@router.get("/{task_id}")
async def get_task(
    task_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """获取执行任务详情 + 审计日志。"""
    result = await get_execution_detail(db, task_id)
    if not result:
        raise HTTPException(status_code=404, detail="执行任务不存在")
    return result


@router.post("/{task_id}/draft")
async def add_draft(
    task_id: UUID,
    data: DraftCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """创建草稿。"""
    try:
        task = await create_draft(
            db,
            task_id=task_id,
            draft_type=data.draft_type,
            draft_content=data.draft_content,
        )
        return {
            "task": {
                "id": str(task.id),
                "draft_type": task.draft_type,
                "draft_status": task.draft_status,
            }
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{task_id}/approve")
async def approve_task(
    task_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """审批草稿。"""
    try:
        task = await approve_draft(db, task_id=task_id, user_id=current_user.id)
        return {
            "task": {
                "id": str(task.id),
                "draft_status": task.draft_status,
                "status": task.status,
                "approved_at": task.approved_at.isoformat() if task.approved_at else None,
            }
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{task_id}/send")
async def send_task(
    task_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """发送执行任务（仅管理员）。"""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="仅管理员可发送执行任务")

    try:
        task = await send_execution(db, task_id=task_id, user_id=current_user.id)
        return {
            "task": {
                "id": str(task.id),
                "draft_status": task.draft_status,
                "status": task.status,
                "sent_at": task.sent_at.isoformat() if task.sent_at else None,
                "external_id": task.external_id,
            }
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{task_id}/complete")
async def complete_task(
    task_id: UUID,
    data: CompleteRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """完成执行任务。"""
    try:
        task = await complete_execution(
            db,
            task_id=task_id,
            user_id=current_user.id,
            result=data.result,
        )
        return {
            "task": {
                "id": str(task.id),
                "status": task.status,
            }
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
