"""Create one internal project task from one executable secretary suggestion."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, select

from app.models.organization import OrganizationMember
from app.models.daily_action import DailyAction
from app.models.project import Project, ProjectTask
from app.schemas.work_secretary import TaskDraftRequest
from app.services.daily_action_lifecycle import (
    DailyActionTransitionInvalid,
    load_action_for_user,
)
from app.services.daily_action_identity import action_family_expression, action_family_key


class TaskDraftProjectInvalid(ValueError):
    pass


class TaskDraftEvidenceInvalid(ValueError):
    pass


async def _existing_task(db, *, task_id: UUID, organization_id: UUID):
    return (
        await db.execute(
            select(ProjectTask)
            .join(Project, Project.id == ProjectTask.project_id)
            .where(
                ProjectTask.id == task_id,
                Project.organization_id == organization_id,
            )
        )
    ).scalar_one_or_none()


async def create_task_draft_from_action(
    db,
    *,
    action_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
    request: TaskDraftRequest,
) -> ProjectTask:
    action, evidence_state = await load_action_for_user(
        db,
        action_id=action_id,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        require_current_evidence=True,
        for_update=True,
    )
    if action.task_draft_id is not None:
        existing = await _existing_task(
            db,
            task_id=action.task_draft_id,
            organization_id=organization_id,
        )
        if existing is None:
            raise TaskDraftProjectInvalid("linked task draft is unavailable")
        return existing
    if (action.status or "pending") not in {"pending", "accepted"}:
        raise DailyActionTransitionInvalid(
            f"cannot create task draft from {action.status} action"
        )

    # The lifecycle loader holds the same user-level transaction lock used by
    # generation. Never transfer the historical row's unique task FK or imply
    # that an old task was approved against this new evidence snapshot.
    linked_family_action = (await db.execute(select(DailyAction).where(
        DailyAction.organization_id == organization_id,
        DailyAction.user_id == user_id,
        action_family_expression() == action_family_key(action),
        DailyAction.id != action.id,
        DailyAction.task_draft_id.is_not(None),
    ).limit(1))).scalar_one_or_none()
    if linked_family_action:
        raise DailyActionTransitionInvalid(
            "action family already has a task; review existing task against the new evidence before proceeding"
        )

    project = (
        await db.execute(
            select(Project).where(
                Project.id == request.project_id,
                Project.organization_id == organization_id,
            )
        )
    ).scalar_one_or_none()
    if project is None:
        raise TaskDraftProjectInvalid("project is unavailable")

    if request.assignee_user_id is not None:
        membership = (
            await db.execute(
                select(OrganizationMember).where(
                    OrganizationMember.organization_id == organization_id,
                    OrganizationMember.user_id == request.assignee_user_id,
                )
            )
        ).scalar_one_or_none()
        if membership is None:
            raise TaskDraftProjectInvalid("assignee is not an organization member")

    visible_evidence = {
        item.memory_evidence_id: item for item in evidence_state.items
    }
    selected_ids = list(dict.fromkeys(request.selected_evidence_ids))
    if any(evidence_id not in visible_evidence for evidence_id in selected_ids):
        raise TaskDraftEvidenceInvalid("selected evidence is stale or unavailable")
    document_ids = list(
        dict.fromkeys(
            str(visible_evidence[evidence_id].document_id)
            for evidence_id in selected_ids
        )
    )
    next_order = (
        await db.execute(
            select(func.count(ProjectTask.id)).where(
                ProjectTask.project_id == project.id,
                ProjectTask.status == "todo",
            )
        )
    ).scalar() or 0
    task = ProjectTask(
        id=uuid4(),
        project_id=project.id,
        title=request.title.strip(),
        description=request.description,
        status="todo",
        priority=request.priority,
        assignee_user_id=request.assignee_user_id,
        due_date=request.due_date,
        order_index=int(next_order),
        progress=0,
        comments=0,
        attachments=0,
        tags=["work-secretary-draft"],
        linked_docs=document_ids,
        provenance={
            "kind": "work_secretary_action",
            "daily_action_id": str(action.id),
            "selected_evidence_ids": [str(value) for value in selected_ids],
        },
    )
    db.add(task)
    # ``DailyAction.task_draft_id`` has a database foreign key but no ORM
    # relationship to this newly constructed task. Persist the task first so
    # SQLAlchemy cannot flush the action update ahead of the referenced row.
    await db.flush([task])
    action.task_draft_id = task.id
    action.status = "accepted"
    action.accepted_at = action.accepted_at or datetime.now(timezone.utc)
    await db.flush()
    await db.commit()
    await db.refresh(task)
    return task
