from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, or_, cast, String
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID

from app.database import get_db
from app.core.deps import get_current_user
from app.models.agent import Agent
from app.models.document import Document
from app.models.organization import OrganizationMember
from app.models.project import Project, ProjectTask
from app.models.user import User
from app.services.document_access import document_access_condition

router = APIRouter(prefix="/search", tags=["search"])


@router.get("")
async def global_search(
    q: str = Query(..., min_length=1),
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    membership_result = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == current_user.id,
        )
    )
    membership = membership_result.scalar_one_or_none()
    if not membership:
        raise HTTPException(status_code=403, detail="Not a member")

    term = f"%{q}%"

    docs_result = await db.execute(
        select(Document).where(
            document_access_condition(
                org_id,
                current_user.id,
                membership.role,
            ),
            Document.deleted_at.is_(None),
            or_(
                Document.title.ilike(term),
                Document.content.ilike(term),
                cast(Document.tags, String).ilike(term),
                Document.summary.ilike(term),
            ),
        ).limit(8)
    )

    agents_result = await db.execute(
        select(Agent).where(
            Agent.organization_id == org_id,
            or_(Agent.name.ilike(term), Agent.description.ilike(term), Agent.category.ilike(term)),
        ).limit(6)
    )

    members_result = await db.execute(
        select(User)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == org_id,
            or_(User.full_name.ilike(term), User.email.ilike(term), User.position.ilike(term)),
        )
        .limit(6)
    )

    projects_result = await db.execute(
        select(Project).where(
            Project.organization_id == org_id,
            or_(Project.name.ilike(term), Project.code.ilike(term), Project.budget.ilike(term)),
        ).limit(6)
    )

    tasks_result = await db.execute(
        select(ProjectTask)
        .join(Project, Project.id == ProjectTask.project_id)
        .where(
            Project.organization_id == org_id,
            or_(
                ProjectTask.title.ilike(term),
                ProjectTask.description.ilike(term),
                cast(ProjectTask.tags, String).ilike(term),
            ),
        )
        .limit(10)
    )

    docs = docs_result.scalars().all()
    agents = agents_result.scalars().all()
    members = members_result.scalars().all()
    projects = projects_result.scalars().all()
    tasks = tasks_result.scalars().all()

    # RAG semantic search to enrich document results
    rag_docs: list[dict] = []
    try:
        from app.services.retrieval_service import (
            search_active_document_vectors,
            validate_vector_results,
        )

        raw_rag_results = await search_active_document_vectors(
            db,
            org_id,
            q,
            5,
            None,
            user_id=current_user.id,
            role=membership.role,
        )
        validated = await validate_vector_results(
            db,
            org_id,
            raw_rag_results,
            user_id=current_user.id,
            role=membership.role,
        )
        rag_results = [row for row, _document, _chunk in validated]
        existing_ids = {str(d.id) for d in docs}
        best: dict[str, dict] = {}
        for r in rag_results:
            if not r.get("doc_id") or r["doc_id"] in existing_ids:
                continue
            cur = best.get(r["doc_id"])
            if cur is None or r.get("score", 0) > cur.get("score", 0):
                best[r["doc_id"]] = r
        rag_docs = sorted(best.values(), key=lambda x: x.get("score", 0), reverse=True)
    except Exception as e:
        print(f"RAG search failed: {e}")

    doc_items = [
        {
            "id": str(d.id),
            "title": d.title,
            "summary": d.summary,
            "category": d.tags.get("category") if d.tags else None,
            "type": d.file_type,
            "score": 1.0,
        }
        for d in docs
    ]
    for r in rag_docs:
        doc_items.append(
            {
                "id": r["doc_id"],
                "title": r.get("title") or "",
                "summary": (r.get("content") or "")[:160],
                "category": None,
                "type": "md",
                "score": round(r.get("score", 0), 3),
            }
        )

    return {
        "query": q,
        "documents": doc_items,
        "agents": [
            {
                "id": str(a.id),
                "name": a.name,
                "description": a.description,
                "category": a.category,
            }
            for a in agents
        ],
        "members": [
            {
                "id": str(m.id),
                "name": m.full_name,
                "email": m.email,
                "position": m.position,
            }
            for m in members
        ],
        "projects": [
            {
                "id": str(p.id),
                "code": p.code,
                "name": p.name,
                "health": p.health,
                "progress": p.progress,
            }
            for p in projects
        ],
        "tasks": [
            {
                "id": str(t.id),
                "project_id": str(t.project_id),
                "title": t.title,
                "status": t.status,
                "priority": t.priority,
            }
            for t in tasks
        ],
    }
