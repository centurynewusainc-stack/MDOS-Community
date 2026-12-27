import asyncio
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from uuid import UUID
from app.database import get_db
from app.models.comment import Comment
from app.models.document import Document
from app.models.organization import OrganizationMember
from app.models.user import User
from app.schemas.comment import CommentCreate, CommentResponse
from app.core.deps import get_current_user, get_current_membership, require_member, role_ge
from app.core.security import create_sse_ticket, decode_sse_ticket
from app.models.organization import MemberRole
from app.services.notifications import create_notification, create_notifications_for_org
from app.services.comment_hub import comment_hub
from app.services.document_access import document_access_condition

router = APIRouter(prefix="/comments", tags=["comments"])


def build_comment_tree(comments: list[Comment]) -> list[CommentResponse]:
    """Build a tree of comments with replies."""
    comment_map = {}
    roots = []

    for c in comments:
        resp = CommentResponse(
            id=c.id,
            document_id=c.document_id,
            user_id=c.user_id,
            parent_id=c.parent_id,
            content=c.content,
            mentions=c.mentions.split(",") if c.mentions else [],
            created_at=c.created_at,
            updated_at=c.updated_at,
            user_name=c.user.full_name if c.user else None,
            user_email=c.user.email if c.user else None,
            replies=[],
        )
        comment_map[c.id] = resp

    for c in comments:
        resp = comment_map[c.id]
        if c.parent_id and c.parent_id in comment_map:
            comment_map[c.parent_id].replies.append(resp)
        else:
            roots.append(resp)

    return roots


def comment_to_dict(comment: Comment) -> dict:
    """Serialize a comment for real-time push."""
    return {
        "id": str(comment.id),
        "document_id": str(comment.document_id),
        "user_id": str(comment.user_id),
        "parent_id": str(comment.parent_id) if comment.parent_id else None,
        "content": comment.content,
        "mentions": comment.mentions.split(",") if comment.mentions else [],
        "created_at": comment.created_at.isoformat() if comment.created_at else None,
        "updated_at": comment.updated_at.isoformat() if comment.updated_at else None,
        "user_name": comment.user.full_name if comment.user else None,
        "user_email": comment.user.email if comment.user else None,
    }


async def _load_comment(db: AsyncSession, comment_id: UUID) -> Comment:
    result = await db.execute(
        select(Comment).options(selectinload(Comment.user)).where(Comment.id == comment_id)
    )
    return result.scalar_one()


@router.get("/stream/{doc_id}")
async def stream_comments(
    doc_id: UUID,
    org_id: UUID = Query(...),
    ticket: str = Query(""),
    db: AsyncSession = Depends(get_db),
):
    """SSE stream for live comment events on a document."""
    if not ticket:
        raise HTTPException(status_code=401, detail="Missing ticket")
    payload = decode_sse_ticket(ticket, org_id=str(org_id), scope="comments", resource_id=str(doc_id))
    if payload is None or payload.get("sub") is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    user_id = UUID(payload["sub"])

    user_result = await db.execute(select(User).where(User.id == user_id))
    user = user_result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found")

    membership_result = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == user_id,
        )
    )
    membership = membership_result.scalar_one_or_none()
    if membership is None:
        raise HTTPException(status_code=403, detail="Not a member of this organization")

    doc_result = await db.execute(
        select(Document).where(
            Document.id == doc_id,
            document_access_condition(org_id, user_id, membership.role),
            Document.deleted_at.is_(None),
        )
    )
    if doc_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Document not found")

    queue = await comment_hub.subscribe(doc_id)

    async def event_stream():
        try:
            yield f"event: connected\ndata: ok\n\n"
            while True:
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"event: comment\ndata: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            comment_hub.unsubscribe(doc_id, queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/stream-ticket/{doc_id}")
async def issue_comment_stream_ticket(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Document).where(
            Document.id == doc_id,
            document_access_condition(org_id, current_user.id, membership.role),
            Document.deleted_at.is_(None),
        )
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"ticket": create_sse_ticket(str(current_user.id), str(org_id), "comments", str(doc_id))}


@router.get("/document/{doc_id}", response_model=list[CommentResponse])
async def get_document_comments(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    """Get all comments for a document, organized as a tree."""
    accessible = await db.scalar(
        select(Document.id).where(
            Document.id == doc_id,
            document_access_condition(org_id, current_user.id, membership.role),
            Document.deleted_at.is_(None),
        )
    )
    if accessible is None:
        raise HTTPException(status_code=404, detail="Document not found")
    result = await db.execute(
        select(Comment)
        .options(selectinload(Comment.user))
        .where(Comment.document_id == doc_id, Comment.organization_id == org_id)
        .order_by(Comment.created_at)
    )
    comments = result.scalars().all()
    return build_comment_tree(list(comments))


@router.post("/document/{doc_id}", response_model=CommentResponse, status_code=201)
async def create_comment(
    doc_id: UUID,
    data: CommentCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """Create a new comment on a document."""
    result = await db.execute(
        select(Document).where(
            Document.id == doc_id,
            document_access_condition(org_id, current_user.id, membership.role),
            Document.deleted_at.is_(None),
        )
    )
    document = result.scalar_one_or_none()
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    comment = Comment(
        document_id=doc_id,
        organization_id=org_id,
        user_id=current_user.id,
        parent_id=data.parent_id,
        content=data.content,
        mentions=",".join(data.mentions) if data.mentions else None,
    )
    db.add(comment)
    await db.flush()

    # Notify mentioned users
    if data.mentions:
        mention_ids = [m for m in data.mentions if m != str(current_user.id)]
        if mention_ids:
            from uuid import UUID as _UUID
            try:
                await create_notifications_for_org(
                    db,
                    org_id,
                    [_UUID(m) for m in mention_ids],
                    type="mention",
                    title=f"{current_user.full_name} 在评论中提到了你",
                    body=f"文档《{document.title}》：{data.content[:120]}",
                    link=f"/knowledge",
                    actor_name=current_user.full_name,
                )
            except Exception as e:
                print(f"mention notify failed: {e}")

    result = await db.execute(
        select(Comment).options(selectinload(Comment.user)).where(Comment.id == comment.id)
    )
    saved = result.scalar_one()

    await comment_hub.publish(
        doc_id,
        {"event": "create", "comment": comment_to_dict(saved)},
    )

    return CommentResponse(
        id=saved.id,
        document_id=saved.document_id,
        user_id=saved.user_id,
        parent_id=saved.parent_id,
        content=saved.content,
        mentions=saved.mentions.split(",") if saved.mentions else [],
        created_at=saved.created_at,
        updated_at=saved.updated_at,
        user_name=saved.user.full_name if saved.user else None,
        user_email=saved.user.email if saved.user else None,
        replies=[],
    )


@router.delete("/{comment_id}", status_code=204)
async def delete_comment(
    comment_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """Delete a comment."""
    result = await db.execute(
        select(Comment).where(Comment.id == comment_id, Comment.organization_id == org_id)
    )
    comment = result.scalar_one_or_none()
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")

    if comment.user_id != current_user.id and not role_ge(membership.role, MemberRole.ADMIN):
        raise HTTPException(status_code=403, detail="Not authorized to delete this comment")

    await db.delete(comment)
    await db.flush()
    await comment_hub.publish(
        comment.document_id,
        {"event": "delete", "comment_id": str(comment_id)},
    )


@router.get("/members")
async def get_org_members(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership: OrganizationMember = Depends(get_current_membership),
):
    """Get organization members for @mention suggestions."""
    from sqlalchemy.orm import selectinload

    result = await db.execute(
        select(OrganizationMember)
        .options(selectinload(OrganizationMember.user))
        .where(OrganizationMember.organization_id == org_id)
    )
    members = result.scalars().all()
    return [
        {
            "id": str(m.user_id),
            "name": m.user.full_name if m.user else "Unknown",
            "email": m.user.email if m.user else "",
            "role": m.role.value if m.role else "member",
        }
        for m in members
    ]
