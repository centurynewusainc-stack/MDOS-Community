from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID
from app.database import get_db
from app.models.document import Document
from app.models.conversation import Conversation, Message
from app.models.agent import Agent
from app.models.organization import OrganizationMember
from app.models.project import Project, ProjectTask
from app.models.user import User
from app.core.deps import get_current_user, get_current_membership
from app.services.document_access import document_access_condition

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/stats")
async def get_dashboard_stats(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    """Get dashboard statistics for the organization."""
    visible_documents = document_access_condition(
        org_id,
        current_user.id,
        membership.role,
    )
    # Document count
    doc_result = await db.execute(
        select(func.count(Document.id)).where(
            visible_documents,
            Document.deleted_at.is_(None),
        )
    )
    doc_count = doc_result.scalar() or 0

    # Conversation count
    conv_result = await db.execute(
        select(func.count(Conversation.id)).where(
            Conversation.organization_id == org_id,
            Conversation.user_id == current_user.id,
        )
    )
    conv_count = conv_result.scalar() or 0

    # Message count
    msg_result = await db.execute(
        select(func.count(Message.id)).join(Conversation).where(
            Conversation.organization_id == org_id,
            Conversation.user_id == current_user.id,
        )
    )
    msg_count = msg_result.scalar() or 0

    # Agent count
    agent_result = await db.execute(
        select(func.count(Agent.id)).where(Agent.organization_id == org_id)
    )
    agent_count = agent_result.scalar() or 0

    # Member count
    member_result = await db.execute(
        select(func.count(OrganizationMember.id)).where(OrganizationMember.organization_id == org_id)
    )
    member_count = member_result.scalar() or 0

    # Project & task counts
    project_result = await db.execute(
        select(func.count(Project.id)).where(Project.organization_id == org_id)
    )
    project_count = project_result.scalar() or 0

    task_result = await db.execute(
        select(func.count(ProjectTask.id))
        .join(Project)
        .where(Project.organization_id == org_id)
    )
    task_count = task_result.scalar() or 0

    task_done_result = await db.execute(
        select(func.count(ProjectTask.id))
        .join(Project)
        .where(Project.organization_id == org_id, ProjectTask.status == "done")
    )
    task_done = task_done_result.scalar() or 0

    # Recent documents
    recent_docs_result = await db.execute(
        select(Document)
        .where(visible_documents, Document.deleted_at.is_(None))
        .order_by(Document.updated_at.desc())
        .limit(5)
    )
    recent_docs = recent_docs_result.scalars().all()

    # Recent conversations
    recent_conv_result = await db.execute(
        select(Conversation)
        .where(
            Conversation.organization_id == org_id,
            Conversation.user_id == current_user.id,
        )
        .order_by(Conversation.updated_at.desc())
        .limit(5)
    )
    recent_convs = recent_conv_result.scalars().all()

    return {
        "documents": doc_count,
        "conversations": conv_count,
        "messages": msg_count,
        "agents": agent_count,
        "members": member_count,
        "projects": project_count,
        "tasks": task_count,
        "tasks_done": task_done,
        "recent_documents": [
            {
                "id": str(d.id),
                "title": d.title,
                "updated_at": d.updated_at.isoformat() if d.updated_at else None,
                "file_type": d.file_type,
            }
            for d in recent_docs
        ],
        "recent_conversations": [
            {
                "id": str(c.id),
                "title": c.title,
                "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            }
            for c in recent_convs
        ],
    }
