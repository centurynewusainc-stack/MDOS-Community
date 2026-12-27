"""记忆 API 端点

提供连续记忆的 CRUD、提取、确认、查询和图谱功能。
"""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.core.deps import get_current_user, get_current_membership, require_member
from app.services.ai_policy import AIProviderError, CloudExportForbidden
from app.services.memory_extraction_service import (
    MemoryExtractionDocumentNotFound,
    extract_memories_from_document,
    extract_memories_from_text,
)
from app.services.memory_confirmation_service import (
    MemoryEvidenceStale,
    batch_confirm_memories,
    confirm_memory,
    expire_memory,
    get_memory_review_contexts,
    get_memory_stats,
    get_memory_with_relations,
    list_candidate_memories,
    list_confirmed_memories,
    reject_memory,
)
from app.services.memory_graph_service import (
    get_deadline_memories,
    get_person_memories,
    get_project_memories,
    get_related_memories,
    get_memory_graph_overview,
    get_memory_timeline,
    get_risk_opportunity_overview,
    search_memories,
)
from app.services.memory_access import MemoryAccessDenied

router = APIRouter(prefix="/memories", tags=["memories"])


# ── 请求/响应模型 ─────────────────────────────────────────────────


class MemoryExtractRequest(BaseModel):
    """从文档提取记忆"""
    document_id: UUID = Field(..., description="要提取记忆的文档 ID")


class MemoryExtractTextRequest(BaseModel):
    """从文本提取记忆"""
    title: str = Field(..., max_length=500)
    content: str = Field(..., max_length=10000)
    source_type: str = Field(default="manual", description="来源类型: manual / email / chat")


class MemoryConfirmRequest(BaseModel):
    """确认候选记忆"""
    memory_id: UUID


class MemoryBatchConfirmRequest(BaseModel):
    """批量确认候选记忆"""
    memory_ids: list[UUID] = Field(..., min_length=1, max_length=50)


class MemoryRejectRequest(BaseModel):
    """拒绝候选记忆"""
    memory_id: UUID
    reason: str = Field(default="用户拒绝", max_length=500)


class MemoryExpireRequest(BaseModel):
    """标记记忆过期"""
    memory_id: UUID


class MemoryResponse(BaseModel):
    """记忆响应"""
    id: str
    memory_type: str
    title: str
    content: str
    source_quote: str | None
    confidence: float
    status: str
    event_time: str | None
    deadline: str | None
    related_person: str | None
    related_organization: str | None
    related_project: str | None
    related_goal: str | None
    confirmed_by: str | None
    confirmed_at: str | None
    document_id: str | None
    created_at: str | None

    class Config:
        from_attributes = True


class MemoryStatsResponse(BaseModel):
    """记忆统计"""
    total: int
    by_status: dict
    by_type: dict


class MemoryGraphResponse(BaseModel):
    """记忆图谱"""
    nodes: list[dict]
    edges: list[dict]


class MemoryWithRelationsResponse(BaseModel):
    """带关系的记忆"""
    memory: dict
    outgoing_relations: list[dict]
    incoming_relations: list[dict]


class RiskOpportunityResponse(BaseModel):
    """风险与机会概览"""
    risks: list[dict]
    opportunities: list[dict]
    pending_decisions: list[dict]
    summary: dict


def _serialize_memory(memory, review_context: dict | None = None) -> dict:
    context = review_context or {"evidence": [], "can_confirm": False, "conflicts": []}
    return {
        "id": str(memory.id),
        "memory_type": memory.memory_type,
        "title": memory.title,
        "content": memory.content,
        "source_quote": memory.source_quote,
        "confidence": memory.confidence,
        "status": memory.status,
        "event_time": memory.event_time.isoformat() if memory.event_time else None,
        "deadline": memory.deadline.isoformat() if memory.deadline else None,
        "related_person": memory.related_person,
        "related_organization": memory.related_organization,
        "related_project": memory.related_project,
        "related_goal": memory.related_goal,
        "confirmed_by": str(memory.confirmed_by) if memory.confirmed_by else None,
        "confirmed_at": memory.confirmed_at.isoformat() if memory.confirmed_at else None,
        "document_id": str(memory.document_id) if memory.document_id else None,
        "created_at": memory.created_at.isoformat() if memory.created_at else None,
        "metadata_": memory.metadata_,
        **context,
    }


# ── 提取端点 ─────────────────────────────────────────────────────


@router.post("/extract", status_code=201)
async def extract_from_document(
    data: MemoryExtractRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """从文档提取候选记忆。AI 提取为候选，需用户确认后才进入正式记忆。"""
    try:
        memories = await extract_memories_from_document(
            db,
            document_id=data.document_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
        )
        return {
            "extracted": len(memories),
            "memories": [
                {
                    "id": str(m.id),
                    "memory_type": m.memory_type,
                    "title": m.title,
                    "content": m.content,
                    "confidence": m.confidence,
                    "status": m.status,
                }
                for m in memories
            ],
        }
    except MemoryExtractionDocumentNotFound as exc:
        raise HTTPException(status_code=404, detail="文档不存在或无权访问") from exc
    except CloudExportForbidden as exc:
        raise HTTPException(status_code=409, detail="文档内容策略禁止云端 AI 处理") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AIProviderError as exc:
        raise HTTPException(status_code=502, detail="记忆提取服务暂时不可用") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="记忆提取失败") from exc


@router.post("/extract-text", status_code=201)
async def extract_from_text(
    data: MemoryExtractTextRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """从任意文本提取候选记忆（用于邮件、聊天等非文档来源）。"""
    raise HTTPException(
        status_code=409,
        detail="当前仅允许从带有可验证文档证据的来源提取正式记忆",
    )


# ── 确认/拒绝端点 ────────────────────────────────────────────────


@router.post("/confirm")
async def confirm_single_memory(
    data: MemoryConfirmRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """确认单条候选记忆为正式记忆。"""
    try:
        memory = await confirm_memory(
            db,
            memory_id=data.memory_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
        )
        return {"status": "confirmed", "memory_id": str(memory.id)}
    except MemoryAccessDenied as exc:
        raise HTTPException(status_code=404, detail="记忆不存在或无权访问") from exc
    except MemoryEvidenceStale as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/confirm-batch")
async def confirm_batch_memories(
    data: MemoryBatchConfirmRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """批量确认候选记忆。"""
    result = await batch_confirm_memories(
        db,
        memory_ids=data.memory_ids,
        organization_id=org_id,
        user_id=current_user.id,
        role=membership.role,
    )
    return result


@router.post("/reject")
async def reject_single_memory(
    data: MemoryRejectRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """拒绝候选记忆（标记为 revoked）。"""
    try:
        memory = await reject_memory(
            db,
            memory_id=data.memory_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
            reason=data.reason,
        )
        return {"status": "revoked", "memory_id": str(memory.id)}
    except MemoryAccessDenied as exc:
        raise HTTPException(status_code=404, detail="记忆不存在或无权访问") from exc
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/expire")
async def expire_single_memory(
    data: MemoryExpireRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """标记记忆为过期。"""
    try:
        memory = await expire_memory(
            db,
            memory_id=data.memory_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
        )
        return {"status": "expired", "memory_id": str(memory.id)}
    except MemoryAccessDenied as exc:
        raise HTTPException(status_code=404, detail="记忆不存在或无权访问") from exc
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── 查询端点 ─────────────────────────────────────────────────────


@router.get("/candidates")
async def list_candidates(
    org_id: UUID = Query(...),
    memory_type: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出待确认的候选记忆。"""
    memories = await list_candidate_memories(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
        memory_type=memory_type,
        limit=limit,
        offset=offset,
    )
    contexts = await get_memory_review_contexts(
        db,
        memory_ids=[memory.id for memory in memories],
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
    )
    return {
        "items": [_serialize_memory(m, contexts.get(m.id)) for m in memories],
    }


@router.get("/confirmed")
async def list_confirmed(
    org_id: UUID = Query(...),
    memory_type: str | None = None,
    related_person: str | None = None,
    related_project: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出已确认的正式记忆。"""
    memories = await list_confirmed_memories(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
        memory_type=memory_type,
        related_person=related_person,
        related_project=related_project,
        limit=limit,
        offset=offset,
    )
    contexts = await get_memory_review_contexts(
        db,
        memory_ids=[memory.id for memory in memories],
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
    )
    return {
        "items": [_serialize_memory(m, contexts.get(m.id)) for m in memories],
    }


@router.get("/search")
async def search(
    org_id: UUID = Query(...),
    keyword: str = Query(..., min_length=1, max_length=200),
    memory_type: str | None = None,
    limit: int = Query(20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """关键词搜索记忆。"""
    memories = await search_memories(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
        keyword=keyword,
        memory_type=memory_type,
        limit=limit,
    )
    return {
        "items": [
            {
                "id": str(m.id),
                "memory_type": m.memory_type,
                "title": m.title,
                "content": m.content,
                "confidence": m.confidence,
                "status": m.status,
                "related_person": m.related_person,
                "related_project": m.related_project,
            }
            for m in memories
        ],
    }


@router.get("/stats", response_model=MemoryStatsResponse)
async def stats(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """获取记忆统计信息。"""
    return await get_memory_stats(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
    )


@router.get("/deadlines")
async def deadlines(
    org_id: UUID = Query(...),
    within_days: int = Query(7, ge=1, le=90),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """查询即将到期的承诺/行动。"""
    memories = await get_deadline_memories(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
        within_days=within_days,
    )
    return {
        "items": [
            {
                "id": str(m.id),
                "memory_type": m.memory_type,
                "title": m.title,
                "content": m.content,
                "deadline": m.deadline.isoformat() if m.deadline else None,
                "related_person": m.related_person,
                "related_project": m.related_project,
                "confidence": m.confidence,
            }
            for m in memories
        ],
    }


@router.get("/timeline")
async def timeline(
    org_id: UUID = Query(...),
    days: int = Query(30, ge=1, le=365),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """获取记忆时间线。"""
    items = await get_memory_timeline(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
        days=days,
    )
    return {"items": items}


# ── 图谱端点 ─────────────────────────────────────────────────────


@router.get("/graph")
async def graph(
    org_id: UUID = Query(...),
    person: str | None = None,
    project: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """查询记忆图谱（按人物或项目）。"""
    if person:
        memories = await get_person_memories(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            role=_membership.role,
            person_name=person,
        )
    elif project:
        memories = await get_project_memories(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            role=_membership.role,
            project_name=project,
        )
    else:
        return await get_memory_graph_overview(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            role=_membership.role,
        )

    nodes = [
        {
            "id": str(m.id),
            "memory_type": m.memory_type,
            "title": m.title,
            "confidence": m.confidence,
        }
        for m in memories
    ]
    return {"nodes": nodes, "edges": []}


@router.get("/risk-overview")
async def risk_overview(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """获取风险与机会概览，与默认记忆图谱分离。"""
    return await get_risk_opportunity_overview(
        db,
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
    )


@router.get("/{memory_id}")
async def get_memory(
    memory_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """获取单条记忆及其关联关系。"""
    result = await get_memory_with_relations(
        db,
        memory_id=memory_id,
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
    )
    if not result:
        raise HTTPException(status_code=404, detail="记忆不存在")

    memory = result["memory"]
    contexts = await get_memory_review_contexts(
        db,
        memory_ids=[memory.id],
        organization_id=org_id,
        user_id=current_user.id,
        role=_membership.role,
    )

    return {
        "memory": _serialize_memory(memory, contexts.get(memory.id)),
        "outgoing_relations": result["outgoing_relations"],
        "incoming_relations": result["incoming_relations"],
    }


@router.get("/{memory_id}/related")
async def get_related(
    memory_id: UUID,
    depth: int = Query(1, ge=1, le=3),
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """获取与指定记忆关联的记忆图谱。"""
    try:
        return await get_related_memories(
            db,
            memory_id=memory_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=_membership.role,
            depth=depth,
        )
    except MemoryAccessDenied as exc:
        raise HTTPException(status_code=404, detail="记忆不存在或无权访问") from exc
