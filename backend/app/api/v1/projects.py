from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID
from datetime import datetime, timezone

from app.database import get_db
from app.models.project import Project, ProjectTask
from app.models.task_comment import TaskComment, TaskCommentRead
from app.models.user import User
from app.models.organization import OrganizationMember
from app.schemas.project import (
    ProjectResponse,
    ProjectTaskResponse,
    ProjectCreate,
    ProjectUpdate,
    ProjectTaskCreate,
    ProjectTaskUpdate,
    ProjectTaskReorder,
    TaskCommentResponse,
    TaskCommentCreate,
)
from app.core.deps import get_current_user, get_current_membership, require_member
from app.services.notifications import create_notification

router = APIRouter(prefix="/projects", tags=["projects"])

TASK_STATUSES = {"backlog", "todo", "doing", "review", "done"}
TASK_PRIORITIES = {"P0", "P1", "P2", "P3"}
HEALTHS = {"on_track", "at_risk", "off_track"}


async def _user_map(db: AsyncSession, user_ids: set[UUID]) -> dict[UUID, User]:
    if not user_ids:
        return {}
    result = await db.execute(select(User).where(User.id.in_(user_ids)))
    return {u.id: u for u in result.scalars().all()}


async def _task_response(
    db: AsyncSession,
    task: ProjectTask,
    current_user_id: UUID | None = None,
) -> ProjectTaskResponse:
    reviewer_names: list[str] = []
    assignee_name: str | None = None
    assignee_email: str | None = None

    ids: set[UUID] = set()
    if task.assignee_user_id:
        ids.add(task.assignee_user_id)
    for r in task.reviewers or []:
        try:
            ids.add(UUID(r))
        except ValueError:
            pass

    user_map = await _user_map(db, ids)
    if task.assignee_user_id and task.assignee_user_id in user_map:
        assignee_name = user_map[task.assignee_user_id].full_name
        assignee_email = user_map[task.assignee_user_id].email
    for r in task.reviewers or []:
        try:
            u = user_map.get(UUID(r))
            if u:
                reviewer_names.append(u.full_name)
        except ValueError:
            pass

    # Unread comment count for the requesting user
    unread_comments = 0
    if current_user_id:
        read_result = await db.execute(
            select(TaskCommentRead.last_read_at).where(
                TaskCommentRead.task_id == task.id,
                TaskCommentRead.user_id == current_user_id,
            )
        )
        last_read = read_result.scalar_one_or_none()
        if last_read is None:
            last_read = task.created_at
        unread_result = await db.execute(
            select(func.count(TaskComment.id)).where(
                TaskComment.task_id == task.id,
                TaskComment.created_at > last_read,
            )
        )
        unread_comments = unread_result.scalar() or 0

    return ProjectTaskResponse(
        id=task.id,
        project_id=task.project_id,
        title=task.title,
        description=task.description,
        status=task.status,
        priority=task.priority,
        assignee_user_id=task.assignee_user_id,
        assignee_name=assignee_name,
        assignee_email=assignee_email,
        reviewers=task.reviewers,
        reviewer_names=reviewer_names,
        due_label=task.due_label,
        start_date=task.start_date,
        due_date=task.due_date,
        tags=task.tags,
        progress=task.progress,
        order_index=task.order_index,
        comments=task.comments,
        unread_comments=unread_comments,
        attachments=task.attachments,
        subtasks=task.subtasks,
        linked_docs=task.linked_docs,
        provenance=task.provenance,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


async def _project_response(db: AsyncSession, project: Project) -> ProjectResponse:
    owner_name: str | None = None
    member_names: dict[str, str] = {}

    ids: set[UUID] = set()
    if project.owner_user_id:
        ids.add(project.owner_user_id)
    for m in project.members or []:
        try:
            ids.add(UUID(m))
        except ValueError:
            pass

    user_map = await _user_map(db, ids)
    if project.owner_user_id and project.owner_user_id in user_map:
        owner_name = user_map[project.owner_user_id].full_name
    for m in project.members or []:
        try:
            u = user_map.get(UUID(m))
            if u:
                member_names[m] = u.full_name
        except ValueError:
            pass

    return ProjectResponse(
        id=project.id,
        organization_id=project.organization_id,
        owner_user_id=project.owner_user_id,
        owner_name=owner_name,
        code=project.code,
        name=project.name,
        quarter=project.quarter,
        progress=project.progress,
        health=project.health,
        budget=project.budget,
        members=project.members,
        member_names=member_names,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


async def _get_project_or_404(
    db: AsyncSession, org_id: UUID, project_id: UUID
) -> Project:
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.organization_id == org_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


async def _get_task_or_404(db: AsyncSession, project_id: UUID, task_id: UUID) -> ProjectTask:
    result = await db.execute(
        select(ProjectTask).where(ProjectTask.id == task_id, ProjectTask.project_id == project_id)
    )
    task = result.scalar_one_or_none()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.get("", response_model=list[ProjectResponse])
async def list_projects(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Project).where(Project.organization_id == org_id).order_by(Project.created_at.desc())
    )
    projects = result.scalars().all()
    return [await _project_response(db, p) for p in projects]


@router.post("", response_model=ProjectResponse, status_code=201)
async def create_project(
    org_id: UUID = Query(...),
    data: ProjectCreate = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(require_member),
):
    if data is None:
        raise HTTPException(status_code=422, detail="Request body is required")

    if data.health not in HEALTHS:
        raise HTTPException(status_code=400, detail=f"Invalid health. Must be one of: {', '.join(sorted(HEALTHS))}")

    project = Project(
        organization_id=org_id,
        owner_user_id=current_user.id,
        code=data.code.strip(),
        name=data.name.strip(),
        quarter=data.quarter,
        health=data.health,
        budget=data.budget,
        members=[str(current_user.id)],
        progress=0,
    )
    db.add(project)
    await db.flush()
    await db.refresh(project)
    return await _project_response(db, project)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    project = await _get_project_or_404(db, org_id, project_id)
    return await _project_response(db, project)


@router.put("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: UUID,
    data: ProjectUpdate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    project = await _get_project_or_404(db, org_id, project_id)

    if data.code is not None:
        project.code = data.code.strip()
    if data.name is not None:
        project.name = data.name.strip()
    if data.quarter is not None:
        project.quarter = data.quarter
    if data.health is not None:
        if data.health not in HEALTHS:
            raise HTTPException(status_code=400, detail=f"Invalid health. Must be one of: {', '.join(sorted(HEALTHS))}")
        project.health = data.health
    if data.budget is not None:
        project.budget = data.budget
    if data.progress is not None:
        project.progress = max(0, min(100, data.progress))
    if data.members is not None:
        project.members = [str(m) for m in data.members]

    await db.flush()
    await db.refresh(project)
    return await _project_response(db, project)


@router.delete("/{project_id}", status_code=204)
async def delete_project(
    project_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    project = await _get_project_or_404(db, org_id, project_id)
    await db.delete(project)
    await db.flush()


@router.get("/{project_id}/tasks", response_model=list[ProjectTaskResponse])
async def list_project_tasks(
    project_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    await _get_project_or_404(db, org_id, project_id)

    tasks_result = await db.execute(
        select(ProjectTask)
        .where(ProjectTask.project_id == project_id)
        .order_by(ProjectTask.order_index, ProjectTask.created_at)
    )
    tasks = tasks_result.scalars().all()
    return [await _task_response(db, t, current_user.id) for t in tasks]


@router.put("/{project_id}/tasks/reorder", response_model=dict)
async def reorder_project_tasks(
    project_id: UUID,
    data: ProjectTaskReorder,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    """Persist task ordering within a status lane (or globally)."""
    await _get_project_or_404(db, org_id, project_id)
    task_ids = [UUID(t) for t in data.task_ids if t]
    if not task_ids:
        raise HTTPException(status_code=400, detail="task_ids must not be empty")

    result = await db.execute(
        select(ProjectTask).where(
            ProjectTask.project_id == project_id,
            ProjectTask.id.in_(task_ids),
        )
    )
    tasks = {t.id: t for t in result.scalars().all()}
    for idx, tid in enumerate(task_ids):
        if tid in tasks:
            tasks[tid].order_index = idx
    await db.flush()
    return {"ok": True}


@router.post("/{project_id}/tasks", response_model=ProjectTaskResponse, status_code=201)
async def create_project_task(
    project_id: UUID,
    data: ProjectTaskCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    project = await _get_project_or_404(db, org_id, project_id)

    if data.status not in TASK_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of: {', '.join(sorted(TASK_STATUSES))}")
    if data.priority not in TASK_PRIORITIES:
        raise HTTPException(status_code=400, detail=f"Invalid priority. Must be one of: {', '.join(sorted(TASK_PRIORITIES))}")

    lane_count = await db.execute(
        select(func.count(ProjectTask.id)).where(
            ProjectTask.project_id == project_id,
            ProjectTask.status == data.status,
        )
    )
    next_order = lane_count.scalar() or 0

    task = ProjectTask(
        project_id=project_id,
        title=data.title.strip(),
        description=data.description,
        status=data.status,
        priority=data.priority,
        assignee_user_id=data.assignee_user_id,
        reviewers=data.reviewers,
        due_label=data.due_label,
        start_date=data.start_date,
        due_date=data.due_date,
        tags=data.tags,
        progress=max(0, min(100, data.progress)),
        order_index=next_order,
        linked_docs=data.linked_docs,
    )
    db.add(task)
    await db.flush()
    await db.refresh(task)

    if data.assignee_user_id and data.assignee_user_id != current_user.id:
        await create_notification(
            db,
            org_id,
            data.assignee_user_id,
            type="task_assigned",
            title=f"你被分配了新任务：{task.title}",
            body=f"项目「{project.name}」中新增任务「{task.title}」（{task.priority}）",
            link=f"/projects?project={project_id}&task={task.id}",
            actor_name=current_user.full_name,
        )
    return await _task_response(db, task, current_user.id)


@router.get("/{project_id}/tasks/{task_id}", response_model=ProjectTaskResponse)
async def get_project_task(
    project_id: UUID,
    task_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    await _get_project_or_404(db, org_id, project_id)
    task = await _get_task_or_404(db, project_id, task_id)
    return await _task_response(db, task, current_user.id)


@router.put("/{project_id}/tasks/{task_id}", response_model=ProjectTaskResponse)
async def update_project_task(
    project_id: UUID,
    task_id: UUID,
    data: ProjectTaskUpdate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    project = await _get_project_or_404(db, org_id, project_id)
    task = await _get_task_or_404(db, project_id, task_id)

    old_assignee = task.assignee_user_id

    if data.title is not None:
        task.title = data.title.strip()
    if data.description is not None:
        task.description = data.description
    if data.status is not None:
        if data.status not in TASK_STATUSES:
            raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of: {', '.join(sorted(TASK_STATUSES))}")
        task.status = data.status
    if data.priority is not None:
        if data.priority not in TASK_PRIORITIES:
            raise HTTPException(status_code=400, detail=f"Invalid priority. Must be one of: {', '.join(sorted(TASK_PRIORITIES))}")
        task.priority = data.priority
    if data.assignee_user_id is not None:
        task.assignee_user_id = data.assignee_user_id
    if data.reviewers is not None:
        task.reviewers = data.reviewers
    if data.due_label is not None:
        task.due_label = data.due_label
    if data.start_date is not None:
        task.start_date = data.start_date
    if data.due_date is not None:
        task.due_date = data.due_date
    if data.tags is not None:
        task.tags = data.tags
    if data.progress is not None:
        task.progress = max(0, min(100, data.progress))
    if data.linked_docs is not None:
        task.linked_docs = data.linked_docs

    await db.flush()
    await db.refresh(task)

    if data.assignee_user_id and data.assignee_user_id != old_assignee and data.assignee_user_id != current_user.id:
        await create_notification(
            db,
            org_id,
            data.assignee_user_id,
            type="task_assigned",
            title=f"你被分配了任务：{task.title}",
            body=f"项目「{project.name}」的任务「{task.title}」已分配给你（{task.priority}）",
            link=f"/projects?project={project_id}&task={task_id}",
            actor_name=current_user.full_name,
        )
    return await _task_response(db, task, current_user.id)


@router.delete("/{project_id}/tasks/{task_id}", status_code=204)
async def delete_project_task(
    project_id: UUID,
    task_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    await _get_project_or_404(db, org_id, project_id)
    task = await _get_task_or_404(db, project_id, task_id)
    await db.delete(task)
    await db.flush()


async def _comment_response(db: AsyncSession, comment: TaskComment) -> TaskCommentResponse:
    author_name = None
    if comment.user_id:
        user_map = await _user_map(db, {comment.user_id})
        u = user_map.get(comment.user_id)
        if u:
            author_name = u.full_name
    return TaskCommentResponse(
        id=comment.id,
        task_id=comment.task_id,
        user_id=comment.user_id,
        author_name=author_name,
        content=comment.content,
        created_at=comment.created_at,
    )


@router.get("/{project_id}/tasks/{task_id}/comments", response_model=list[TaskCommentResponse])
async def list_task_comments(
    project_id: UUID,
    task_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    await _get_project_or_404(db, org_id, project_id)
    await _get_task_or_404(db, project_id, task_id)

    result = await db.execute(
        select(TaskComment)
        .where(TaskComment.task_id == task_id)
        .order_by(TaskComment.created_at.asc())
    )
    comments = result.scalars().all()
    return [await _comment_response(db, c) for c in comments]


@router.post("/{project_id}/tasks/{task_id}/comments", response_model=TaskCommentResponse, status_code=201)
async def create_task_comment(
    project_id: UUID,
    task_id: UUID,
    data: TaskCommentCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    project = await _get_project_or_404(db, org_id, project_id)
    task = await _get_task_or_404(db, project_id, task_id)

    comment = TaskComment(
        task_id=task_id,
        organization_id=org_id,
        user_id=current_user.id,
        content=data.content.strip(),
    )
    task.comments = (task.comments or 0) + 1
    db.add(comment)
    await db.flush()
    await db.refresh(comment)

    # Notify assignee + reviewers that aren't the author
    notify_ids: set[UUID] = set()
    if task.assignee_user_id:
        notify_ids.add(task.assignee_user_id)
    for r in task.reviewers or []:
        try:
            notify_ids.add(UUID(r))
        except ValueError:
            pass

    # Parse @mention names from content and match against org members
    if "@" in comment.content:
        members_result = await db.execute(
            select(User).join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(OrganizationMember.organization_id == org_id)
        )
        for u in members_result.scalars().all():
            if u.full_name and f"@{u.full_name}" in comment.content:
                notify_ids.add(u.id)

    notify_ids.discard(current_user.id)
    for uid in notify_ids:
        await create_notification(
            db,
            org_id,
            uid,
            type="comment",
            title=f"「{task.title}」有新评论",
            body=comment.content[:120],
            link=f"/projects?project={project_id}&task={task_id}",
            actor_name=current_user.full_name,
        )

    return await _comment_response(db, comment)


@router.post("/{project_id}/tasks/{task_id}/comments/read", response_model=dict)
async def mark_task_comments_read(
    project_id: UUID,
    task_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    await _get_project_or_404(db, org_id, project_id)
    await _get_task_or_404(db, project_id, task_id)

    read_at = datetime.now(timezone.utc)
    statement = (
        postgresql_insert(TaskCommentRead)
        .values(
            task_id=task_id,
            user_id=current_user.id,
            last_read_at=read_at,
        )
        .on_conflict_do_update(
            index_elements=[TaskCommentRead.task_id, TaskCommentRead.user_id],
            set_={"last_read_at": read_at},
        )
    )
    await db.execute(statement)
    return {"ok": True}
