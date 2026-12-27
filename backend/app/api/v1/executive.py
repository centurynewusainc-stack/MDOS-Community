"""企业高管 API 端点

- POST /departments — 创建部门
- GET /departments — 列出部门
- GET /departments/{id}/members — 部门成员
- POST /team-goals — 创建目标
- GET /team-goals — 列出目标
- PUT /team-goals/{id} — 更新目标进度
- POST /dependencies — 创建跨部门依赖
- GET /dependencies — 列出依赖
- GET /executive/insights — 高洞察看
- GET /executive/dashboard — 高管仪表盘
"""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_membership, get_current_user
from app.database import get_db
from app.models.executive import (
    DEPENDENCY_STATUSES,
    GOAL_STATUSES,
    CrossDeptDependency,
    ExecutiveInsight,
    TeamGoal,
)
from app.models.organization import OrganizationMember
from app.models.user import User

router = APIRouter(tags=["executive"])


class DepartmentCreate(BaseModel):
    name: str
    parent_id: str | None = None
    head_user_id: str | None = None


class TeamGoalCreate(BaseModel):
    title: str
    description: str | None = None
    department_id: str | None = None
    goal_type: str = "company"
    period: str | None = None
    target_value: float | None = None
    unit: str | None = None


class TeamGoalUpdate(BaseModel):
    current_value: float | None = None
    status: str | None = None


class DependencyCreate(BaseModel):
    title: str
    description: str | None = None
    requesting_dept_id: str
    providing_dept_id: str
    project_id: str | None = None
    due_date: str | None = None


# ── 部门 ──────────────────────────────────────────────────────────


@router.post("/departments")
async def create_department(
    data: DepartmentCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """创建部门。"""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="仅管理员可创建部门")

    from app.models.organization import Department

    parent_id = None
    if data.parent_id:
        try:
            parent_id = UUID(data.parent_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="parent_id 格式无效")

    head_id = None
    if data.head_user_id:
        try:
            head_id = UUID(data.head_user_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="head_user_id 格式无效")

    dept = Department(
        org_id=org_id,
        name=data.name,
    )
    db.add(dept)
    await db.flush()
    await db.refresh(dept)

    return {"department": {"id": str(dept.id), "name": dept.name}}


@router.get("/departments")
async def list_departments(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出部门。"""
    from app.models.organization import Department

    result = await db.execute(
        select(Department).where(Department.org_id == org_id)
    )
    depts = result.scalars().all()
    return {
        "items": [
            {"id": str(d.id), "name": d.name}
            for d in depts
        ]
    }


# ── 团队目标 ──────────────────────────────────────────────────────


@router.post("/team-goals")
async def create_team_goal(
    data: TeamGoalCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """创建团队目标。"""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="仅管理员可创建目标")

    dept_id = None
    if data.department_id:
        try:
            dept_id = UUID(data.department_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="department_id 格式无效")

    goal = TeamGoal(
        organization_id=org_id,
        department_id=dept_id,
        title=data.title,
        description=data.description,
        goal_type=data.goal_type,
        period=data.period,
        target_value=data.target_value,
        current_value=0,
        unit=data.unit,
    )
    db.add(goal)
    await db.flush()
    await db.refresh(goal)

    return {"goal": {"id": str(goal.id), "title": goal.title, "goal_type": goal.goal_type}}


@router.get("/team-goals")
async def list_team_goals(
    org_id: UUID = Query(...),
    department_id: str | None = None,
    period: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出团队目标。"""
    conditions = [TeamGoal.organization_id == org_id]
    if department_id:
        try:
            conditions.append(TeamGoal.department_id == UUID(department_id))
        except ValueError:
            pass
    if period:
        conditions.append(TeamGoal.period == period)

    query = (
        select(TeamGoal)
        .where(*conditions)
        .order_by(TeamGoal.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    goals = result.scalars().all()

    return {
        "items": [
            {
                "id": str(g.id),
                "title": g.title,
                "goal_type": g.goal_type,
                "period": g.period,
                "target_value": g.target_value,
                "current_value": g.current_value,
                "unit": g.unit,
                "status": g.status,
                "progress": round((g.current_value or 0) / g.target_value * 100, 1) if g.target_value and g.target_value > 0 else None,
                "created_at": g.created_at.isoformat() if g.created_at else None,
            }
            for g in goals
        ]
    }


@router.put("/team-goals/{goal_id}")
async def update_team_goal(
    goal_id: UUID,
    data: TeamGoalUpdate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """更新目标进度。"""
    goal = await db.get(TeamGoal, goal_id)
    if not goal:
        raise HTTPException(status_code=404, detail="目标不存在")

    if data.current_value is not None:
        goal.current_value = data.current_value
    if data.status is not None:
        if data.status not in GOAL_STATUSES:
            raise HTTPException(status_code=400, detail=f"无效状态: {data.status}")
        goal.status = data.status

    goal.updated_at = datetime.now(timezone.utc)
    await db.commit()

    return {
        "goal": {
            "id": str(goal.id),
            "current_value": goal.current_value,
            "status": goal.status,
            "progress": round((goal.current_value or 0) / goal.target_value * 100, 1) if goal.target_value and goal.target_value > 0 else None,
        }
    }


# ── 跨部门依赖 ──────────────────────────────────────────────────


@router.post("/dependencies")
async def create_dependency(
    data: DependencyCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """创建跨部门依赖。"""
    try:
        requesting_id = UUID(data.requesting_dept_id)
        providing_id = UUID(data.providing_dept_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="部门 ID 格式无效")

    project_id = None
    if data.project_id:
        try:
            project_id = UUID(data.project_id)
        except ValueError:
            pass

    due_date = None
    if data.due_date:
        try:
            due_date = datetime.fromisoformat(data.due_date)
        except ValueError:
            pass

    dep = CrossDeptDependency(
        organization_id=org_id,
        requesting_dept_id=requesting_id,
        providing_dept_id=providing_id,
        title=data.title,
        description=data.description,
        project_id=project_id,
        due_date=due_date,
    )
    db.add(dep)
    await db.flush()
    await db.refresh(dep)

    return {"dependency": {"id": str(dep.id), "title": dep.title, "status": dep.status}}


@router.get("/dependencies")
async def list_dependencies(
    org_id: UUID = Query(...),
    department_id: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出跨部门依赖。"""
    conditions = [CrossDeptDependency.organization_id == org_id]
    if department_id:
        try:
            dept_uuid = UUID(department_id)
            conditions.append(
                (CrossDeptDependency.requesting_dept_id == dept_uuid)
                | (CrossDeptDependency.providing_dept_id == dept_uuid)
            )
        except ValueError:
            pass

    query = (
        select(CrossDeptDependency)
        .where(*conditions)
        .order_by(CrossDeptDependency.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    deps = result.scalars().all()

    return {
        "items": [
            {
                "id": str(d.id),
                "title": d.title,
                "requesting_dept_id": str(d.requesting_dept_id),
                "providing_dept_id": str(d.providing_dept_id),
                "status": d.status,
                "due_date": d.due_date.isoformat() if d.due_date else None,
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
            for d in deps
        ]
    }


# ── 高洞察看 ──────────────────────────────────────────────────────


@router.get("/executive/insights")
async def list_insights(
    org_id: UUID = Query(...),
    insight_type: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """高管洞察列表（仅管理员）。"""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="仅管理员可查看高管洞察")

    conditions = [ExecutiveInsight.organization_id == org_id, ExecutiveInsight.status == "active"]
    if insight_type:
        conditions.append(ExecutiveInsight.insight_type == insight_type)

    query = (
        select(ExecutiveInsight)
        .where(*conditions)
        .order_by(ExecutiveInsight.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    insights = result.scalars().all()

    return {
        "items": [
            {
                "id": str(i.id),
                "type": i.insight_type,
                "title": i.title,
                "content": i.content,
                "severity": i.severity,
                "evidence_count": i.evidence_count,
                "source_projects": i.source_projects,
                "source_departments": i.source_departments,
                "created_at": i.created_at.isoformat() if i.created_at else None,
            }
            for i in insights
        ]
    }


@router.get("/executive/dashboard")
async def executive_dashboard(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """高管仪表盘（聚合数据，不读取个人记忆）。"""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="仅管理员可查看高管仪表盘")

    # 目标统计
    goals_result = await db.execute(
        select(TeamGoal).where(TeamGoal.organization_id == org_id, TeamGoal.status == "active")
    )
    goals = goals_result.scalars().all()

    total_target = sum(g.target_value or 0 for g in goals)
    total_current = sum(g.current_value or 0 for g in goals)
    avg_progress = round(total_current / total_target * 100, 1) if total_target > 0 else 0

    # 依赖统计
    deps_result = await db.execute(
        select(CrossDeptDependency).where(CrossDeptDependency.organization_id == org_id)
    )
    deps = deps_result.scalars().all()
    blocked_deps = [d for d in deps if d.status == "blocked"]
    pending_deps = [d for d in deps if d.status == "pending"]

    # 洞察统计
    insights_result = await db.execute(
        select(ExecutiveInsight).where(
            ExecutiveInsight.organization_id == org_id,
            ExecutiveInsight.status == "active",
        )
    )
    insights = insights_result.scalars().all()
    critical_insights = [i for i in insights if i.severity == "critical"]
    high_insights = [i for i in insights if i.severity == "high"]

    return {
        "goals": {
            "total": len(goals),
            "avg_progress": avg_progress,
            "completed": len([g for g in goals if g.status == "completed"]),
        },
        "dependencies": {
            "total": len(deps),
            "blocked": len(blocked_deps),
            "pending": len(pending_deps),
        },
        "insights": {
            "total": len(insights),
            "critical": len(critical_insights),
            "high": len(high_insights),
        },
        "team_health": {
            "total_departments": 0,  # TODO: count from departments table
            "total_members": 0,  # TODO: count from organization_members
        },
    }
