from fastapi import APIRouter, Depends, HTTPException
from datetime import datetime, timedelta, timezone
import hashlib
import secrets
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID
from app.database import get_db
from app.models.organization import Organization, OrganizationMember, MemberRole
from app.models.user import User
from app.models.invitation import OrganizationInvitation
from app.schemas.organization import (
    OrganizationResponse,
    OrganizationUpdate,
    MemberResponse,
    MemberCreate,
    MemberUpdate,
    MemberInviteResponse,
    MemberMeResponse,
)
from app.core.deps import (
    get_current_user,
    get_current_membership,
    require_admin,
    permissions_for,
)
from app.services.notifications import create_notification

router = APIRouter(prefix="/organizations", tags=["organizations"])

VALID_ROLES = {r.value for r in MemberRole}


def _member_response(m: OrganizationMember, user: User) -> MemberResponse:
    return MemberResponse(
        id=m.id,
        user_id=m.user_id,
        full_name=user.full_name if user else None,
        email=user.email if user else None,
        role=m.role.value if m.role else "member",
        department=m.department,
        joined_at=m.joined_at,
    )


@router.get("", response_model=list[OrganizationResponse])
async def list_organizations(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Organization)
        .join(OrganizationMember)
        .where(OrganizationMember.user_id == current_user.id)
    )
    orgs = result.scalars().all()
    return [OrganizationResponse.model_validate(o) for o in orgs]


@router.get("/{org_id}", response_model=OrganizationResponse)
async def get_organization(
    org_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == current_user.id,
        )
    )
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=403, detail="Not a member")

    result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    return OrganizationResponse.model_validate(org)


@router.put("/{org_id}", response_model=OrganizationResponse)
async def update_organization(
    org_id: UUID,
    data: OrganizationUpdate,
    membership: OrganizationMember = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    if data.name is not None:
        org.name = data.name
    if data.description is not None:
        org.description = data.description

    await db.flush()
    await db.refresh(org)
    return OrganizationResponse.model_validate(org)


@router.get("/{org_id}/members", response_model=list[MemberResponse])
async def list_members(
    org_id: UUID,
    membership: OrganizationMember = Depends(get_current_membership),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(OrganizationMember).where(OrganizationMember.organization_id == org_id)
    )
    members = result.scalars().all()

    member_responses = []
    for m in members:
        user_result = await db.execute(select(User).where(User.id == m.user_id))
        user = user_result.scalar_one_or_none()
        member_responses.append(_member_response(m, user))
    return member_responses


@router.get("/{org_id}/members/me", response_model=MemberMeResponse)
async def get_my_membership(
    org_id: UUID,
    membership: OrganizationMember = Depends(get_current_membership),
):
    return MemberMeResponse(
        organization_id=org_id,
        user_id=membership.user_id,
        role=membership.role.value,
        department=membership.department,
        permissions=permissions_for(membership.role),
    )


@router.post("/{org_id}/members", response_model=MemberInviteResponse, status_code=201)
async def add_member(
    org_id: UUID,
    data: MemberCreate,
    membership: OrganizationMember = Depends(require_admin),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    role = data.role
    if role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(sorted(VALID_ROLES))}")

    # Only OWNER can grant OWNER/ADMIN roles
    if role in (MemberRole.OWNER.value, MemberRole.ADMIN.value) and membership.role != MemberRole.OWNER:
        raise HTTPException(status_code=403, detail="Only the owner can grant owner/admin roles")

    email = data.email.strip().lower()
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if not user:
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        expires_at = datetime.now(timezone.utc) + timedelta(hours=48)
        existing_invitation = await db.execute(
            select(OrganizationInvitation).where(
                OrganizationInvitation.organization_id == org_id,
                OrganizationInvitation.email == email,
            )
        )
        invitation = existing_invitation.scalar_one_or_none()
        if invitation:
            invitation.invited_by = current_user.id
            invitation.role = role
            invitation.department = data.department
            invitation.token_hash = token_hash
            invitation.expires_at = expires_at
            invitation.accepted_at = None
        else:
            invitation = OrganizationInvitation(
                organization_id=org_id,
                invited_by=current_user.id,
                email=email,
                role=role,
                department=data.department,
                token_hash=token_hash,
                expires_at=expires_at,
            )
            db.add(invitation)
        await db.flush()
        return MemberInviteResponse(
            id=invitation.id,
            email=email,
            role=role,
            department=data.department,
            joined_at=invitation.created_at,
            message="Invitation created",
            invitation_token=raw_token,
            expires_at=expires_at,
        )

    existing = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == user.id,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="User is already a member")

    member = OrganizationMember(
        organization_id=org_id,
        user_id=user.id,
        role=MemberRole(role),
        department=data.department,
    )
    db.add(member)
    await db.flush()

    # Notify the newly added user
    try:
        org_result = await db.execute(select(Organization).where(Organization.id == org_id))
        org_obj = org_result.scalar_one_or_none()
        org_name = org_obj.name if org_obj else "组织"
        await create_notification(
            db,
            org_id,
            user.id,
            type="member_invited",
            title=f"你已加入「{org_name}」",
            body=f"由 {current_user.full_name} 邀请，角色：{role}",
            link="/",
            actor_name=current_user.full_name,
        )
    except Exception as e:
        print(f"invite notify failed: {e}")

    return MemberInviteResponse(
        id=member.id,
        user_id=member.user_id,
        full_name=user.full_name,
        email=user.email,
        role=member.role.value,
        department=member.department,
        joined_at=member.joined_at,
        message="User added",
    )


@router.put("/{org_id}/members/{membership_id}", response_model=MemberResponse)
async def update_member(
    org_id: UUID,
    membership_id: UUID,
    data: MemberUpdate,
    actor: OrganizationMember = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.id == membership_id,
            OrganizationMember.organization_id == org_id,
        )
    )
    target = result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="Member not found")

    if data.role is not None:
        if data.role not in VALID_ROLES:
            raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(sorted(VALID_ROLES))}")
        # Only OWNER can change roles involving owner/admin
        if data.role in (MemberRole.OWNER.value, MemberRole.ADMIN.value) and actor.role != MemberRole.OWNER:
            raise HTTPException(status_code=403, detail="Only the owner can grant owner/admin roles")
        # Never demote the owner; prevent removing the last owner
        if target.role == MemberRole.OWNER:
            raise HTTPException(status_code=403, detail="Cannot change the owner's role")
        if target.role == MemberRole.ADMIN and data.role in (MemberRole.MANAGER.value, MemberRole.MEMBER.value, MemberRole.VIEWER.value) and actor.role != MemberRole.OWNER:
            raise HTTPException(status_code=403, detail="Only the owner can change an admin's role")
        target.role = MemberRole(data.role)

    if data.department is not None:
        target.department = data.department

    await db.flush()

    user_result = await db.execute(select(User).where(User.id == target.user_id))
    user = user_result.scalar_one_or_none()
    return _member_response(target, user)


@router.delete("/{org_id}/members/{membership_id}", status_code=204)
async def remove_member(
    org_id: UUID,
    membership_id: UUID,
    actor: OrganizationMember = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.id == membership_id,
            OrganizationMember.organization_id == org_id,
        )
    )
    target = result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="Member not found")

    if target.role == MemberRole.OWNER:
        raise HTTPException(status_code=403, detail="Cannot remove the owner")
    if target.user_id == actor.user_id:
        raise HTTPException(status_code=403, detail="Cannot remove yourself")

    await db.delete(target)
    await db.flush()


@router.get("/{org_id}/export")
async def export_organization_data(
    org_id: UUID,
    _membership: OrganizationMember = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Export all organization data as a JSON bundle (admin only)."""
    from datetime import datetime, timezone
    from app.models.project import Project, ProjectTask
    from app.models.document import Document, Folder
    from app.models.conversation import Conversation, Message
    from app.models.agent import Agent
    from app.models.comment import Comment

    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    async def _scalar_rows(model):
        result = await db.execute(select(model))
        return [r for r in result.scalars().all()]

    def _clean(obj) -> dict:
        d = {}
        for k, v in obj.__dict__.items():
            if k.startswith("_"):
                continue
            d[k] = str(v) if hasattr(v, "isoformat") or isinstance(v, UUID) else v
        return d

    projects = [p for p in await _scalar_rows(Project) if p.organization_id == org_id]
    project_ids = {p.id for p in projects}

    conversations = [c for c in await _scalar_rows(Conversation) if c.organization_id == org_id]
    conversation_ids = {c.id for c in conversations}

    payload = {
        "organization": org.name,
        "organization_id": str(org_id),
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "projects": [_clean(p) for p in projects],
        "tasks": [_clean(t) for t in await _scalar_rows(ProjectTask) if t.project_id in project_ids],
        "documents": [_clean(d) for d in await _scalar_rows(Document) if d.organization_id == org_id],
        "folders": [_clean(f) for f in await _scalar_rows(Folder) if f.organization_id == org_id],
        "conversations": [_clean(c) for c in conversations],
        "messages": [_clean(m) for m in await _scalar_rows(Message) if m.conversation_id in conversation_ids],
        "agents": [_clean(a) for a in await _scalar_rows(Agent) if a.organization_id == org_id],
        "comments": [_clean(c) for c in await _scalar_rows(Comment) if c.organization_id == org_id],
        "members": [_clean(m) for m in await _scalar_rows(OrganizationMember) if m.organization_id == org_id],
    }
    return payload


@router.post("/{org_id}/import")
async def import_organization_data(
    org_id: UUID,
    payload: dict,
    overwrite: bool = False,
    _membership: OrganizationMember = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Import an organization data bundle (from /export).

    Default skips records that already exist (projects by code, members by user,
    agents by slug). With overwrite=True, existing records are updated instead.
    """
    from uuid import uuid4
    from datetime import datetime, timezone
    from app.models.project import Project, ProjectTask
    from app.models.document import Document, Folder
    from app.models.conversation import Conversation, Message
    from app.models.agent import Agent
    from app.models.comment import Comment

    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    def _uuid() -> str:
        return str(uuid4())

    def _dt(v):
        if isinstance(v, str):
            try:
                return datetime.fromisoformat(v)
            except ValueError:
                return None
        return v

    def _d(v):
        if isinstance(v, str):
            try:
                return datetime.fromisoformat(v).date()
            except ValueError:
                try:
                    from datetime import date
                    return date.fromisoformat(v)
                except ValueError:
                    return None
        return v

    # id maps: old_id -> new_id (only for records we actually create)
    new_project = {}
    new_task = {}
    new_folder = {}
    new_document = {}
    new_conversation = {}
    new_message = {}
    new_agent = {}
    new_comment = {}
    new_member = {}

    stats = {
        "projects": 0, "tasks": 0, "folders": 0, "documents": 0,
        "conversations": 0, "messages": 0, "agents": 0, "comments": 0, "members": 0,
        "skipped": 0, "updated": 0,
    }

    def _skip(reason=""):
        stats["skipped"] += 1

    def _update():
        stats["updated"] += 1

    # --- Projects (skip/update by code) ---
    existing_projects = {}
    res = await db.execute(
        select(Project).where(Project.organization_id == org_id)
    )
    for p in res.scalars().all():
        if p.code:
            existing_projects[p.code] = p
    for row in payload.get("projects", []):
        code = row.get("code")
        existing = existing_projects.get(code) if code else None
        if existing:
            if overwrite:
                if row.get("name") is not None:
                    existing.name = row.get("name")
                if row.get("quarter") is not None:
                    existing.quarter = row.get("quarter")
                if row.get("progress") is not None:
                    existing.progress = row.get("progress")
                if row.get("health") is not None:
                    existing.health = row.get("health")
                if row.get("budget") is not None:
                    existing.budget = row.get("budget")
                if row.get("members") is not None:
                    existing.members = row.get("members")
                new_project[row.get("id")] = str(existing.id)
                _update()
            else:
                _skip()
            continue
        new_id = _uuid()
        new_project[row.get("id")] = new_id
        db.add(Project(
            id=UUID(new_id), organization_id=org_id,
            owner_user_id=row.get("owner_user_id"),
            code=code or f"IMP-{_uuid()[:8]}",
            name=row.get("name") or "导入项目",
            quarter=row.get("quarter"), progress=row.get("progress") or 0,
            health=row.get("health") or "on_track", budget=row.get("budget"),
            members=row.get("members"),
            created_at=_dt(row.get("created_at")) or datetime.now(timezone.utc),
        ))
        stats["projects"] += 1

    # --- Tasks ---
    existing_tasks = {}
    if new_project:
        res = await db.execute(
            select(ProjectTask).where(ProjectTask.project_id.in_([UUID(v) for v in new_project.values()]))
        )
        for t in res.scalars().all():
            existing_tasks[(str(t.project_id), t.title)] = t
    for row in payload.get("tasks", []):
        pid = row.get("project_id")
        if pid not in new_project:
            _skip()
            continue
        new_pid = UUID(new_project[pid])
        title = row.get("title") or "未命名任务"
        existing = existing_tasks.get((str(new_pid), title)) if overwrite else None
        if existing:
            if row.get("description") is not None:
                existing.description = row.get("description")
            if row.get("status") is not None:
                existing.status = row.get("status")
            if row.get("priority") is not None:
                existing.priority = row.get("priority")
            if row.get("assignee_user_id") is not None:
                existing.assignee_user_id = row.get("assignee_user_id")
            if row.get("tags") is not None:
                existing.tags = row.get("tags")
            if row.get("progress") is not None:
                existing.progress = row.get("progress")
            if row.get("due_label") is not None:
                existing.due_label = row.get("due_label")
            new_task[row.get("id")] = str(existing.id)
            _update()
            continue
        new_id = _uuid()
        new_task[row.get("id")] = new_id
        db.add(ProjectTask(
            id=UUID(new_id), project_id=new_pid,
            title=title,
            description=row.get("description"), status=row.get("status") or "todo",
            priority=row.get("priority") or "P2", assignee_user_id=row.get("assignee_user_id"),
            reviewers=row.get("reviewers"),             due_label=row.get("due_label"),
            start_date=_d(row.get("start_date")), due_date=_d(row.get("due_date")),
            tags=row.get("tags"), progress=row.get("progress") or 0,
            order_index=row.get("order_index") or 0, comments=row.get("comments") or 0,
            attachments=row.get("attachments") or 0, subtasks=row.get("subtasks"),
            linked_docs=row.get("linked_docs"),
            created_at=_dt(row.get("created_at")) or datetime.now(timezone.utc),
        ))
        stats["tasks"] += 1

    # --- Folders ---
    for row in payload.get("folders", []):
        new_id = _uuid()
        new_folder[row.get("id")] = new_id
        db.add(Folder(
            id=UUID(new_id), organization_id=org_id,
            name=row.get("name") or "未命名文件夹",
            parent_id=UUID(new_folder[row.get("parent_id")]) if row.get("parent_id") and row.get("parent_id") in new_folder else None,
            icon=row.get("icon"), sort_order=row.get("sort_order") or 0,
            created_at=_dt(row.get("created_at")) or datetime.now(timezone.utc),
        ))
        stats["folders"] += 1

    # --- Documents ---
    for row in payload.get("documents", []):
        new_id = _uuid()
        new_document[row.get("id")] = new_id
        db.add(Document(
            id=UUID(new_id), organization_id=org_id,
            title=row.get("title") or "未命名文档",
            content=row.get("content"),
            folder_id=UUID(new_folder[row.get("folder_id")]) if row.get("folder_id") and row.get("folder_id") in new_folder else None,
            uploaded_by=row.get("uploaded_by") or row.get("owner_user_id"),
            file_type=row.get("file_type") or "txt",
            file_size=row.get("file_size") or 0,
            file_path=row.get("file_path"),
            content_hash=row.get("content_hash"),
            summary=row.get("summary"),
            tags=row.get("tags"),
            metadata_=row.get("metadata_"),
            chunk_count=row.get("chunk_count") or 0,
            is_processed=row.get("is_processed", False),
            version=row.get("version") or 1,
            created_at=_dt(row.get("created_at")) or datetime.now(timezone.utc),
        ))
        stats["documents"] += 1

    # --- Agents ---
    existing_agents = {}
    res = await db.execute(select(Agent).where(Agent.organization_id == org_id))
    for a in res.scalars().all():
        if a.slug:
            existing_agents[a.slug] = a
    for row in payload.get("agents", []):
        slug = row.get("slug") or f"imp-{_uuid()[:8]}"
        existing = existing_agents.get(slug)
        if existing:
            if overwrite:
                if row.get("name") is not None:
                    existing.name = row.get("name")
                if row.get("description") is not None:
                    existing.description = row.get("description")
                if row.get("system_prompt") is not None:
                    existing.system_prompt = row.get("system_prompt")
                if row.get("model") is not None:
                    existing.model = row.get("model")
                if row.get("temperature") is not None:
                    existing.temperature = row.get("temperature")
                if row.get("is_active") is not None:
                    existing.is_active = row.get("is_active")
                new_agent[row.get("id")] = str(existing.id)
                _update()
            else:
                _skip()
            continue
        new_id = _uuid()
        new_agent[row.get("id")] = new_id
        db.add(Agent(
            id=UUID(new_id), organization_id=org_id,
            name=row.get("name") or "未命名 Agent",
            slug=slug,
            description=row.get("description"),
            system_prompt=row.get("system_prompt") or "",
            icon=row.get("icon"), category=row.get("category") or "general",
            capabilities=row.get("capabilities"),
            model=row.get("model") or "gpt-4o", temperature=row.get("temperature") or 0.7,
            is_active=row.get("is_active", True), is_builtin=row.get("is_builtin", False),
            created_at=_dt(row.get("created_at")) or datetime.now(timezone.utc),
        ))
        stats["agents"] += 1

    # --- Conversations ---
    for row in payload.get("conversations", []):
        new_id = _uuid()
        new_conversation[row.get("id")] = new_id
        db.add(Conversation(
            id=UUID(new_id), organization_id=org_id,
            user_id=row.get("user_id"),
            agent_id=UUID(new_agent[row.get("agent_id")]) if row.get("agent_id") and row.get("agent_id") in new_agent else None,
            title=row.get("title") or "未命名会话",
            context_type=row.get("context_type") or "general",
            context_document_id=UUID(new_document[row.get("context_document_id")]) if row.get("context_document_id") and row.get("context_document_id") in new_document else None,
            created_at=_dt(row.get("created_at")) or datetime.now(timezone.utc),
        ))
        stats["conversations"] += 1

    # --- Messages ---
    for row in payload.get("messages", []):
        cid = row.get("conversation_id")
        if cid not in new_conversation:
            _skip()
            continue
        new_id = _uuid()
        new_message[row.get("id")] = new_id
        db.add(Message(
            id=UUID(new_id), conversation_id=UUID(new_conversation[cid]),
            role=row.get("role") or "user", content=row.get("content") or "",
            model=row.get("model"), token_count=row.get("token_count"),
            sources=row.get("sources"), metadata_=row.get("metadata_"),
            created_at=_dt(row.get("created_at")) or datetime.now(timezone.utc),
        ))
        stats["messages"] += 1

    # --- Comments ---
    for row in payload.get("comments", []):
        did = row.get("document_id")
        if did not in new_document:
            _skip()
            continue
        new_id = _uuid()
        new_comment[row.get("id")] = new_id
        db.add(Comment(
            id=UUID(new_id), organization_id=org_id,
            document_id=UUID(new_document[did]),
            user_id=row.get("user_id"),
            parent_id=UUID(new_comment[row.get("parent_id")]) if row.get("parent_id") and row.get("parent_id") in new_comment else None,
            content=row.get("content") or "",
            mentions=row.get("mentions"),
            created_at=_dt(row.get("created_at")) or datetime.now(timezone.utc),
        ))
        stats["comments"] += 1

    # --- Members ---
    for row in payload.get("members", []):
        existing = await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.user_id == row.get("user_id"),
            )
        )
        existing = existing.scalar_one_or_none()
        if existing:
            if overwrite:
                try:
                    role_enum = MemberRole(row.get("role") or "member")
                except ValueError:
                    role_enum = MemberRole.MEMBER
                existing.role = role_enum
                if row.get("department") is not None:
                    existing.department = row.get("department")
                new_member[row.get("id")] = str(existing.id)
                _update()
            else:
                _skip()
            continue
        new_id = _uuid()
        new_member[row.get("id")] = new_id
        try:
            role_enum = MemberRole(row.get("role") or "member")
        except ValueError:
            role_enum = MemberRole.MEMBER
        db.add(OrganizationMember(
            id=UUID(new_id), organization_id=org_id,
            user_id=row.get("user_id"), role=role_enum,
            department=row.get("department"),
            joined_at=_dt(row.get("joined_at")) or datetime.now(timezone.utc),
        ))
        stats["members"] += 1

    await db.flush()
    return {"ok": True, "stats": stats}
