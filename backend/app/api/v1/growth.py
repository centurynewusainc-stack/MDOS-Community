"""学习与成长 API 端点

- POST /reflections — 创建反思
- GET /reflections — 列出反思
- GET /reflections/{id} — 反思详情
- POST /experiences/generate — 从反思生成经验
- GET /experiences — 列出经验
- POST /experiences/{id}/apply — 标记经验已应用
- GET /judgment-patterns — 判断偏差
- GET /growth/dashboard — 成长仪表盘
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
from app.services.growth_service import (
    apply_experience,
    create_reflection,
    detect_patterns,
    generate_experiences,
    get_growth_dashboard,
    list_experiences,
    list_reflections,
)

router = APIRouter(tags=["growth"])


class ReflectionCreate(BaseModel):
    reflection_type: str = "daily"
    title: str
    content: str
    period_start: str | None = None
    period_end: str | None = None
    related_projects: list[str] | None = None
    related_decisions: list[str] | None = None


class ExperienceGenerate(BaseModel):
    reflection_id: str


# ── 反思 ──────────────────────────────────────────────────────────


@router.post("/reflections")
async def create_reflection_endpoint(
    data: ReflectionCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """创建反思记录。"""
    period_start = None
    period_end = None
    if data.period_start:
        try:
            period_start = datetime.fromisoformat(data.period_start)
        except ValueError:
            pass
    if data.period_end:
        try:
            period_end = datetime.fromisoformat(data.period_end)
        except ValueError:
            pass

    try:
        reflection = await create_reflection(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            reflection_type=data.reflection_type,
            title=data.title,
            content=data.content,
            period_start=period_start,
            period_end=period_end,
            related_projects=data.related_projects,
            related_decisions=data.related_decisions,
        )
        return {
            "reflection": {
                "id": str(reflection.id),
                "title": reflection.title,
                "type": reflection.reflection_type,
                "ai_insights": reflection.ai_insights,
                "ai_patterns": reflection.ai_patterns,
                "ai_suggestions": reflection.ai_suggestions,
                "created_at": reflection.created_at.isoformat() if reflection.created_at else None,
            }
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/reflections")
async def list_reflections_endpoint(
    org_id: UUID = Query(...),
    reflection_type: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出反思记录。"""
    reflections = await list_reflections(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        reflection_type=reflection_type,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [
            {
                "id": str(r.id),
                "title": r.title,
                "type": r.reflection_type,
                "content": r.content[:200],
                "ai_insights": r.ai_insights,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in reflections
        ]
    }


@router.get("/reflections/{reflection_id}")
async def get_reflection(
    reflection_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """获取反思详情。"""
    from app.models.growth import Reflection
    reflection = await db.get(Reflection, reflection_id)
    if not reflection:
        raise HTTPException(status_code=404, detail="反思记录不存在")

    return {
        "reflection": {
            "id": str(reflection.id),
            "title": reflection.title,
            "type": reflection.reflection_type,
            "content": reflection.content,
            "period_start": reflection.period_start.isoformat() if reflection.period_start else None,
            "period_end": reflection.period_end.isoformat() if reflection.period_end else None,
            "related_projects": reflection.related_projects,
            "related_decisions": reflection.related_decisions,
            "ai_insights": reflection.ai_insights,
            "ai_patterns": reflection.ai_patterns,
            "ai_suggestions": reflection.ai_suggestions,
            "created_at": reflection.created_at.isoformat() if reflection.created_at else None,
        }
    }


# ── 经验 ──────────────────────────────────────────────────────────


@router.post("/experiences/generate")
async def generate_experiences_endpoint(
    data: ExperienceGenerate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """从反思生成经验。"""
    try:
        reflection_id = UUID(data.reflection_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="reflection_id 格式无效")

    try:
        experiences = await generate_experiences(db, reflection_id=reflection_id)
        return {
            "experiences": [
                {
                    "id": str(e.id),
                    "title": e.title,
                    "type": e.experience_type,
                    "content": e.content,
                    "confidence": e.confidence,
                }
                for e in experiences
            ]
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/experiences")
async def list_experiences_endpoint(
    org_id: UUID = Query(...),
    experience_type: str | None = None,
    status: str = "active",
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出经验。"""
    experiences = await list_experiences(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        experience_type=experience_type,
        status=status,
        limit=limit,
    )
    return {
        "items": [
            {
                "id": str(e.id),
                "title": e.title,
                "type": e.experience_type,
                "content": e.content,
                "confidence": e.confidence,
                "times_applied": e.times_applied,
                "success_rate": e.success_rate,
                "status": e.status,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in experiences
        ]
    }


@router.post("/experiences/{experience_id}/apply")
async def apply_experience_endpoint(
    experience_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """标记经验已应用。"""
    try:
        exp = await apply_experience(db, experience_id)
        return {
            "experience": {
                "id": str(exp.id),
                "times_applied": exp.times_applied,
            }
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── 判断偏差 ──────────────────────────────────────────────────────


@router.get("/judgment-patterns")
async def list_patterns_endpoint(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出判断偏差。"""
    patterns = await detect_patterns(db, organization_id=org_id, user_id=current_user.id)
    return {
        "items": [
            {
                "id": str(p.id),
                "name": p.pattern_name,
                "bias_type": p.bias_type,
                "frequency": p.frequency,
                "impact_level": p.impact_level,
                "mitigation": p.mitigation_suggestion,
                "status": p.status,
            }
            for p in patterns
        ]
    }


# ── 成长仪表盘 ──────────────────────────────────────────────────


@router.get("/growth/dashboard")
async def growth_dashboard(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """获取成长仪表盘。"""
    return await get_growth_dashboard(db, organization_id=org_id, user_id=current_user.id)


@router.post("/experiences/extract-all")
async def extract_all_experiences(
    org_id: UUID = Query(...),
    limit: int = Query(10, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """从已完成的行动、已复盘的决策、高影响力记忆中批量提取经验。"""
    from app.services.growth_service import extract_experiences_from_outcomes

    experiences = await extract_experiences_from_outcomes(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        limit=limit,
    )
    return {
        "extracted": len(experiences),
        "experiences": [
            {
                "id": str(e.id),
                "title": e.title,
                "type": e.experience_type,
                "content": e.content,
                "confidence": e.confidence,
            }
            for e in experiences
        ],
    }
