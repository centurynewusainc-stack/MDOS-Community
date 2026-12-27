from copy import deepcopy
from datetime import date
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.core.deps import get_current_user, get_current_membership, require_member
from app.models.conversation import Conversation, Message
from app.models.document import Document
from app.models.project import Project, ProjectTask
from app.models.user import User
from app.models.workflow import WorkflowRun
from app.schemas.workflow import (
    WorkflowConfirmRequest,
    WorkflowMeetingRequest,
    WorkflowRunResponse,
    WorkflowTextToTasksRequest,
)
from app.services.ai_service import AIService, CONTEXT_DOC_MAX_CHARS
from app.services.ai_input_budget import AIInputTooLarge, validate_analysis_input
from app.services.ai_policy import (
    AIExecutionPolicy,
    CloudExportForbidden,
    effective_content_policy,
    effective_document_content_policy,
    load_ai_execution_policy,
    require_cloud_export_allowed,
)
from app.services.context_provenance import (
    message_context_provenance,
    revalidate_context_provenance,
)
from app.services.document_access import document_access_condition
from app.services.task_planning import (
    TaskPlanPayload,
    TaskPlanningError,
    build_task_candidates,
    parse_and_validate_task_plan,
    render_task_description,
)
from app.services.research_workflow import (
    ResearchWorkflowError,
    ResearchWorkflowRecoveryError,
    create_or_get_research_workflow,
    current_task_candidates,
    is_research_message,
    research_description_addendum,
    research_planning_provenance,
    research_task_id,
    revalidate_research_workflow,
    stale_response_update,
)
from app.services.research_task_planning import ResearchTaskCapacityError

router = APIRouter(prefix="/workflows", tags=["workflows"])
ai_service = AIService()


def _task_candidates(extracted: dict, evidence_source) -> list[dict]:
    plan = TaskPlanPayload.model_validate(extracted)
    return build_task_candidates(
        plan,
        evidence={
            "kind": "document",
            "document_id": str(evidence_source.id),
            "document_title": evidence_source.title,
            "document_version": int(getattr(evidence_source, "version", 1) or 1),
        },
    )


def _message_task_candidates(extracted: dict, conversation, message) -> list[dict]:
    plan = TaskPlanPayload.model_validate(extracted)
    return build_task_candidates(
        plan,
        evidence={
            "kind": "message",
            "conversation_id": str(conversation.id),
            "message_id": str(message.id),
            "conversation_title": conversation.title,
            "message_content_hash": sha256(message.content.encode("utf-8")).hexdigest(),
        },
    )


async def _revalidate_candidate_evidence(
    db: AsyncSession,
    *,
    evidence: dict,
    org_id: UUID,
    current_user: User,
    role,
) -> None:
    kind = evidence.get("kind")
    if kind == "document":
        try:
            document_id = UUID(str(evidence["document_id"]))
            expected_version = int(evidence["document_version"])
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="候选任务的文档来源无效") from exc
        document = await db.scalar(
            select(Document).where(
                document_access_condition(
                    org_id,
                    current_user.id,
                    role,
                    document_id=document_id,
                ),
                Document.deleted_at.is_(None),
            )
        )
        if document is None or document.version != expected_version:
            raise HTTPException(status_code=409, detail="来源文档已变化，请重新运行工作流")
        source_quote = str(evidence.get("source_quote") or "")
        if not source_quote or source_quote not in (document.content or ""):
            raise HTTPException(
                status_code=409,
                detail="候选任务的原文依据已失效，请重新运行工作流",
            )
        return

    if kind == "message":
        try:
            conversation_id = UUID(str(evidence["conversation_id"]))
            message_id = UUID(str(evidence["message_id"]))
            expected_hash = str(evidence["message_content_hash"])
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="候选任务的消息来源无效") from exc
        conversation = await db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.organization_id == org_id,
                Conversation.user_id == current_user.id,
            )
        )
        if conversation is None:
            raise HTTPException(status_code=409, detail="来源会话已失效或无权访问")
        message = await db.scalar(
            select(Message).where(
                Message.id == message_id,
                Message.conversation_id == conversation.id,
                Message.role == "assistant",
            )
        )
        if (
            message is None
            or sha256(message.content.encode("utf-8")).hexdigest() != expected_hash
        ):
            raise HTTPException(status_code=409, detail="来源消息已变化或不存在")
        source_quote = str(evidence.get("source_quote") or "")
        if not source_quote or source_quote not in message.content:
            raise HTTPException(
                status_code=409,
                detail="候选任务的原文依据已失效，请重新运行工作流",
            )
        provenance = message_context_provenance(message)
        if provenance is None:
            raise HTTPException(status_code=409, detail="来源消息缺少可复核来源")
        validated = await revalidate_context_provenance(
            db,
            org_id,
            current_user.id,
            role,
            provenance,
        )
        if len(validated) != len(provenance):
            raise HTTPException(status_code=409, detail="来源消息的文档证据已失效")
        return

    raise HTTPException(status_code=409, detail="候选任务缺少可复核来源")


def _workflow_response(workflow: WorkflowRun) -> WorkflowRunResponse:
    response = WorkflowRunResponse.model_validate(workflow)
    pending = workflow.workflow_type == "research_to_tasks" and workflow.status in {
        "research_planning", "research_retryable",
    }
    payload = dict(response.input_payload) if isinstance(response.input_payload, dict) else None
    terminal = bool(pending and payload and
        isinstance(payload.get("_research_task_checkpoint"), dict) and
        payload["_research_task_checkpoint"].get("terminal") is True)
    if payload is not None:
        payload.pop("_research_task_checkpoint", None)
    return response.model_copy(update={
        "input_payload": payload,
        "task_candidates": [] if pending else workflow.result_tasks or [],
        "result_tasks": [] if pending else response.result_tasks,
        "result_summary": None if pending else response.result_summary,
        **({"status": "stale", "stale_message": "任务草稿未通过审计或恢复校验，已停止；请调整问题后重新研究。"} if terminal else {}),
    })


async def _current_workflow_response(
    db: AsyncSession,
    workflow: WorkflowRun,
    *,
    org_id: UUID,
    current_user: User,
    role,
) -> WorkflowRunResponse:
    if workflow.workflow_type != "research_to_tasks":
        return _workflow_response(workflow)
    state = await revalidate_research_workflow(
        db,
        workflow=workflow,
        organization_id=org_id,
        user_id=current_user.id,
        role=role,
    )
    if workflow.status in {"research_planning", "research_retryable"}:
        return _workflow_response(workflow)
    return _workflow_response(workflow).model_copy(
        update={
            "task_candidates": await current_task_candidates(
                db, workflow=workflow, organization_id=org_id
            ),
            "publication_blocker": state.publication_blocker,
            "stale_message": None,
        }
    )


async def _extract_tasks_and_summary(
    content: str,
    *,
    execution_policy: AIExecutionPolicy,
    content_policy: str,
) -> dict:
    try:
        validated_content = validate_analysis_input(content)
    except AIInputTooLarge as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    prompt = f"""
你是企业执行秘书。

今天是 {date.today().isoformat()}。请基于下面会议纪要、文档或已有分析，输出严格 JSON：
{{
  "summary": "不超过120字的总结",
  "tasks": [
    {{
      "key": "T1",
      "title": "任务标题",
      "description": "背景说明或 null",
      "objective": "完成后达到的可验证目标",
      "next_step": "收到任务后可以立即执行的第一步",
      "suggested_owner": "原文明确或合理建议的负责人；未知则 null",
      "due_date": "YYYY-MM-DD；原文无法可靠确定则 null",
      "estimated_minutes": 60,
      "dependencies": ["同一结果中的任务 key"],
      "acceptance_criteria": ["可验证的完成标准"],
      "risk": "执行风险；没有则 null",
      "source_quote": "逐字复制、确实存在于输入中的原文依据",
      "uncertainty": "缺失或需要用户确认的信息；没有则 null",
      "priority": "P0|P1|P2",
      "tags": ["标签1", "标签2"]
    }}
  ]
}}

要求：
- 只抽取输入真正支持的可执行事项，最多 6 条；没有行动项时 tasks 返回 []，不得凑数
- 每条任务必须有唯一 key，dependencies 只能引用本次 tasks 中其他任务的 key
- source_quote 必须从输入中逐字复制，不能改写或拼接不存在的句子
- 建议负责人不得冒充系统分配；日期和预计工时无法确定时使用 null，并在 uncertainty 说明
- summary 以及每条任务的 description、objective、risk 和 uncertainty 必须逐项保持原文的主语、事项和状态，不得把一个事项的状态扩散给另一个事项
- 提醒或待办事项的“当前未完成”只描述该提醒或待办，不能据此声称其对象未提交、未完成或未验收
- 计划时间、截止时间或未来提醒时间不是当前状态观测时间；未提供某事项的完成证据不等于该事项未完成，应在 uncertainty 如实说明状态未知
- estimated_minutes 是 AI 估计，不是来源事实；只能作为可编辑的粗略估计，不得写入 description、objective 或 risk 冒充原文信息
- 验收标准必须能判断是否完成
- 不要输出除 JSON 外的任何文本

文档内容：
{validated_content}
""".strip()

    context_docs = [
        {
            "title": "workflow input",
            "content": validated_content[start:start + CONTEXT_DOC_MAX_CHARS],
            "ai_content_policy": content_policy,
        }
        for start in range(0, len(validated_content), CONTEXT_DOC_MAX_CHARS)
    ]
    last_error: TaskPlanningError | None = None
    previous_output = ""
    for attempt in range(2):
        request_prompt = prompt
        if attempt == 1:
            request_prompt = (
                f"{prompt}\n\n"
                "上次输出未通过服务器验证。请根据错误修正，并完整重发 JSON。\n"
                f"验证错误：{last_error}\n"
                f"上次输出：{previous_output[:12000]}"
            )
        result = await ai_service.chat(
            messages=[{"role": "user", "content": request_prompt}],
            model="deepseek-chat",
            temperature=0.1,
            context_docs=context_docs,
            execution_policy=execution_policy,
        )
        previous_output = str(result.get("content") or "")
        try:
            plan = parse_and_validate_task_plan(previous_output, validated_content)
            return plan.model_dump(mode="json")
        except TaskPlanningError as exc:
            last_error = exc
    raise HTTPException(
        status_code=502,
        detail="AI 任务拆解结果无法验证，请重试",
    )


@router.post("/meeting-summary", response_model=WorkflowRunResponse, status_code=201)
async def run_meeting_summary_workflow(
    data: WorkflowMeetingRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    doc_result = await db.execute(
        select(Document).where(
            document_access_condition(
                org_id,
                current_user.id,
                _membership.role,
                document_id=data.document_id,
            ),
            Document.deleted_at.is_(None),
        )
    )
    document = doc_result.scalar_one_or_none()
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    project_result = await db.execute(
        select(Project).where(Project.id == data.project_id, Project.organization_id == org_id)
    )
    project = project_result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    extracted = await _extract_tasks_and_summary(
        document.content or "",
        execution_policy=await load_ai_execution_policy(db, org_id),
        content_policy=await effective_document_content_policy(db, document),
    )
    task_rows = _task_candidates(extracted, document)

    workflow = WorkflowRun(
        organization_id=org_id,
        document_id=document.id,
        project_id=project.id,
        triggered_by=current_user.id,
        workflow_type="meeting_summary_to_tasks",
        status="awaiting_confirmation",
        input_payload={"document_title": document.title, "project_name": project.name},
        result_summary=extracted.get("summary"),
        result_tasks=task_rows,
    )
    db.add(workflow)
    await db.flush()
    await db.refresh(workflow)
    return _workflow_response(workflow)


@router.post("/text-to-tasks", response_model=WorkflowRunResponse, status_code=201)
async def run_text_to_tasks_workflow(
    data: WorkflowTextToTasksRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    """A human-approved AI answer becomes a project work item set, with provenance."""
    project_result = await db.execute(select(Project).where(Project.id == data.project_id, Project.organization_id == org_id))
    project = project_result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    execution_policy = await load_ai_execution_policy(db, org_id)
    if data.conversation_id is None or data.message_id is None:
        raise HTTPException(
            status_code=409,
            detail="AI 回答缺少服务端可复核来源",
        )
    conversation_result = await db.execute(
        select(Conversation).where(
            Conversation.id == data.conversation_id,
            Conversation.organization_id == org_id,
            Conversation.user_id == current_user.id,
        )
    )
    conversation = conversation_result.scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    message_result = await db.execute(
        select(Message).where(
            Message.id == data.message_id,
            Message.conversation_id == conversation.id,
            Message.role == "assistant",
        )
    )
    message = message_result.scalar_one_or_none()
    if message is None:
        raise HTTPException(status_code=404, detail="Assistant message not found")
    if is_research_message(message, purpose=data.purpose):
        try:
            workflow = await create_or_get_research_workflow(
                db,
                organization_id=org_id,
                user_id=current_user.id,
                role=_membership.role,
                project=project,
                conversation_id=conversation.id,
                message_id=message.id,
                purpose=data.purpose,
                execution_policy=execution_policy,
            )
            return await _current_workflow_response(
                db,
                workflow,
                org_id=org_id,
                current_user=current_user,
                role=_membership.role,
            )
        except ResearchWorkflowRecoveryError as exc:
            messages = {
                "research_task_in_progress": "任务方案仍在生成，请稍后恢复；不必重新研究。",
                "research_task_retry_required": "任务阶段暂未完成，已保留检查点；可继续生成并重新审计。",
                "research_task_checkpoint_invalid": "任务审计或恢复校验未通过，不能继续使用此草稿；请调整问题后重新研究。",
                "research_task_lease_lost": "此轮任务生成已被新的恢复请求接管，请刷新已保存方案。",
            }
            raise HTTPException(status_code=503 if exc.code == "research_task_retry_required" else 409,
                detail={"code": exc.code, "message": messages.get(exc.code, "任务恢复未完成"),
                        "workflow_id": str(exc.workflow_id), "retryable": exc.retryable}) from exc
        except ResearchTaskCapacityError as exc:
            raise HTTPException(status_code=422, detail={
                "code": exc.code,
                "message": f"这项研究至少需要 {exc.required_stages} 个串行步骤，超过单次 {exc.maximum_tasks} 个任务的上限；请缩小研究范围或按阶段拆分。",
                "required_stages": exc.required_stages, "maximum_tasks": exc.maximum_tasks,
            }) from exc
        except ResearchWorkflowError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except TaskPlanningError as exc:
            raise HTTPException(
                status_code=502,
                detail=(
                    "研究任务规划未通过证据或约束校验；原研究消息已保留，"
                    "请重试生成计划。"
                ),
            ) from exc
        except CloudExportForbidden as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    provenance = message_context_provenance(message)
    if provenance is None:
        raise HTTPException(
            status_code=409,
            detail="AI 回答缺少服务端可复核来源",
        )
    validated = await revalidate_context_provenance(
        db,
        org_id,
        current_user.id,
        _membership.role,
        provenance,
    )
    if len(validated) != len(provenance):
        raise HTTPException(status_code=409, detail="AI 回答来源已失效或无权访问")
    content_policy = effective_content_policy(*(
        source.get("ai_content_policy", "inherit") for source in validated
    ))
    try:
        require_cloud_export_allowed(content_policy, mode=execution_policy)
    except CloudExportForbidden as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not message.content.strip():
        raise HTTPException(status_code=400, detail="没有可转为任务的内容")
    extracted = await _extract_tasks_and_summary(
        message.content,
        execution_policy=execution_policy,
        content_policy=content_policy,
    )
    task_rows = _message_task_candidates(extracted, conversation, message)
    workflow = WorkflowRun(organization_id=org_id, project_id=project.id, triggered_by=current_user.id, workflow_type="ai_answer_to_tasks", status="awaiting_confirmation", input_payload={"conversation_id": str(conversation.id), "message_id": str(message.id)}, result_summary=extracted.get("summary"), result_tasks=task_rows)
    db.add(workflow)
    await db.flush()
    await db.refresh(workflow)
    return _workflow_response(workflow)


@router.post("/{workflow_id}/confirm", response_model=WorkflowRunResponse)
async def confirm_workflow_candidates(
    workflow_id: UUID,
    data: WorkflowConfirmRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    result = await db.execute(
        select(WorkflowRun).where(
            WorkflowRun.id == workflow_id,
            WorkflowRun.organization_id == org_id,
            WorkflowRun.triggered_by == current_user.id,
        ).with_for_update()
    )
    workflow = result.scalar_one_or_none()
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    if workflow.project_id is None:
        raise HTTPException(status_code=409, detail="工作流没有目标项目")

    project = await db.scalar(
        select(Project).where(
            Project.id == workflow.project_id,
            Project.organization_id == org_id,
        )
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    research_state = None
    if workflow.workflow_type == "research_to_tasks":
        try:
            research_state = await revalidate_research_workflow(
                db,
                workflow=workflow,
                organization_id=org_id,
                user_id=current_user.id,
                role=_membership.role,
                for_confirmation=True,
            )
        except ResearchWorkflowError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if research_state.publication_blocker:
            raise HTTPException(
                status_code=409,
                detail=research_state.publication_blocker,
            )

    requested = {str(candidate_id) for candidate_id in data.candidate_ids}
    candidates = deepcopy(workflow.result_tasks or [])
    confirmed = {
        str(candidate.get("id"))
        for candidate in candidates
        if candidate.get("status") == "confirmed"
    }
    if requested and requested.issubset(confirmed):
        return await _current_workflow_response(
            db,
            workflow,
            org_id=org_id,
            current_user=current_user,
            role=_membership.role,
        )
    if workflow.status == "completed":
        raise HTTPException(status_code=409, detail="工作流已经确认，请刷新后重试")
    if workflow.status != "awaiting_confirmation":
        raise HTTPException(status_code=409, detail="工作流当前不可确认")
    available = {
        str(candidate.get("id")): candidate
        for candidate in candidates
        if candidate.get("status") == "candidate"
    }
    if not requested or not requested.issubset(available):
        raise HTTPException(status_code=409, detail="候选任务已变化，请刷新后重试")

    if workflow.workflow_type == "research_to_tasks":
        blocked = sorted(
            {
                str(constraint_id)
                for candidate_id in requested
                for constraint_id in (
                    available[candidate_id].get("blocked_by_constraint_ids") or []
                )
            }
        )
        if blocked:
            raise HTTPException(
                status_code=409,
                detail="所选候选任务仍有阻塞约束，不能确认：" + ", ".join(blocked),
            )

    all_candidates = {
        str(candidate.get("id")): candidate
        for candidate in candidates
        if candidate.get("id")
    }
    for candidate_id in requested:
        dependencies = {
            str(item)
            for item in (available[candidate_id].get("dependency_candidate_ids") or [])
        }
        if not dependencies.issubset(all_candidates):
            raise HTTPException(status_code=409, detail="候选任务的前置任务已失效")
        unresolved = dependencies - requested - confirmed
        if unresolved:
            raise HTTPException(
                status_code=409,
                detail="请同时选择尚未确认的前置任务",
            )

    if workflow.workflow_type != "research_to_tasks":
        for candidate_id in requested:
            await _revalidate_candidate_evidence(
                db,
                evidence=available[candidate_id].get("evidence") or {},
                org_id=org_id,
                current_user=current_user,
                role=_membership.role,
            )

    dependency_titles = {
        candidate_id: str(candidate.get("title") or "未命名任务")
        for candidate_id, candidate in all_candidates.items()
    }
    task_id_by_candidate = {
        candidate_id: str(candidate.get("task_id"))
        for candidate_id, candidate in all_candidates.items()
        if candidate.get("status") == "confirmed" and candidate.get("task_id")
    }
    task_id_by_candidate.update({
        candidate_id: str(
            research_task_id(workflow.id, candidate_id)
            if workflow.workflow_type == "research_to_tasks"
            else uuid4()
        )
        for candidate_id in requested
    })
    required_dependency_ids = {
        str(dependency_id)
        for candidate_id in requested
        for dependency_id in (
            available[candidate_id].get("dependency_candidate_ids") or []
        )
    }
    if not required_dependency_ids.issubset(task_id_by_candidate):
        raise HTTPException(
            status_code=409,
            detail="已确认的前置任务缺少项目任务记录，请重新运行工作流",
        )
    # Only previously confirmed predecessors need an existing row. Tasks in the
    # same request receive IDs above and will be inserted together below.
    confirmed_dependency_ids = required_dependency_ids & confirmed
    try:
        confirmed_dependency_task_ids = {
            UUID(task_id_by_candidate[candidate_id])
            for candidate_id in confirmed_dependency_ids
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail="已确认的前置项目任务记录无效，请重新运行工作流并生成新计划",
        ) from exc
    if confirmed_dependency_task_ids:
        locked_rows = (
            await db.execute(
                select(ProjectTask.id)
                .join(Project, Project.id == ProjectTask.project_id)
                .where(
                    ProjectTask.id.in_(confirmed_dependency_task_ids),
                    ProjectTask.project_id == workflow.project_id,
                    Project.organization_id == org_id,
                )
                .order_by(ProjectTask.id)
                .with_for_update(of=ProjectTask)
            )
        ).all()
        locked_task_ids = {task_id for task_id, in locked_rows}
        if locked_task_ids != confirmed_dependency_task_ids:
            raise HTTPException(
                status_code=409,
                detail=(
                    "已确认的前置项目任务已删除或不再属于当前项目，"
                    "请重新运行工作流并生成新计划"
                ),
            )

    for candidate in candidates:
        candidate_id = str(candidate.get("id"))
        if candidate_id not in requested:
            continue
        evidence = candidate.get("evidence") or {}
        try:
            objective = str(candidate["objective"]).strip()
            next_step = str(candidate["next_step"]).strip()
            acceptance_criteria = [
                str(item).strip()
                for item in candidate["acceptance_criteria"]
                if str(item).strip()
            ]
            raw_due_date = candidate.get("due_date")
            due_date = date.fromisoformat(str(raw_due_date)) if raw_due_date else None
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=409,
                detail="候选任务规划字段无效，请重新运行工作流",
            ) from exc
        if not objective or not next_step or not acceptance_criteria:
            raise HTTPException(
                status_code=409,
                detail="候选任务规划字段不完整，请重新运行工作流",
            )
        dependency_candidate_ids = [
            str(item) for item in (candidate.get("dependency_candidate_ids") or [])
        ]
        dependency_task_ids = [
            task_id_by_candidate[item] for item in dependency_candidate_ids
        ]
        planning = {
            "objective": objective,
            "next_step": next_step,
            "suggested_owner": candidate.get("suggested_owner"),
            "estimated_minutes": candidate.get("estimated_minutes"),
            "dependency_candidate_ids": dependency_candidate_ids,
            "dependency_task_ids": dependency_task_ids,
            "acceptance_criteria": acceptance_criteria,
            "risk": candidate.get("risk"),
            "uncertainty": candidate.get("uncertainty"),
        }
        if workflow.workflow_type == "research_to_tasks":
            planning.update(
                research_planning_provenance(
                    candidate,
                    workflow.input_payload or {},
                )
            )
        description = render_task_description(
            candidate,
            dependency_titles=dependency_titles,
        )
        if workflow.workflow_type == "research_to_tasks":
            addendum = research_description_addendum(
                candidate,
                workflow.input_payload or {},
            )
            if addendum:
                description = f"{description}\n\n{addendum}"
        linked_title = (
            evidence.get("document_title")
            or evidence.get("conversation_title")
            or next(
                (
                    source.get("document_title")
                    for source in (evidence.get("sources") or [])
                    if isinstance(source, dict) and source.get("document_title")
                ),
                None,
            )
            or "AI 来源"
        )
        row = ProjectTask(
            id=UUID(task_id_by_candidate[candidate_id]),
            project_id=project.id,
            title=candidate["title"],
            description=description,
            priority=candidate.get("priority", "P1"),
            status="todo",
            assignee_user_id=None,
            due_label=due_date.isoformat() if due_date else None,
            due_date=due_date,
            tags=candidate.get("tags", []),
            progress=0,
            subtasks={
                "done": 0,
                "total": len(acceptance_criteria),
                "items": [
                    {"title": item, "done": False}
                    for item in acceptance_criteria
                ],
            },
            linked_docs=[linked_title],
            provenance={
                "kind": "workflow_candidate",
                "workflow_id": str(workflow.id),
                "candidate_id": candidate_id,
                "evidence": evidence,
                "planning": planning,
            },
        )
        db.add(row)
        candidate["status"] = "confirmed"
        candidate["task_id"] = str(row.id)

    await db.flush()
    workflow.result_tasks = candidates
    workflow.status = (
        "awaiting_confirmation"
        if any(candidate.get("status") == "candidate" for candidate in candidates)
        else "completed"
    )
    await db.flush()
    await db.refresh(workflow)
    return await _current_workflow_response(
        db,
        workflow,
        org_id=org_id,
        current_user=current_user,
        role=_membership.role,
    )


@router.get("", response_model=list[WorkflowRunResponse])
async def list_workflow_runs(
    org_id: UUID = Query(...),
    purpose: Literal["general", "daily_secretary"] | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(WorkflowRun)
        .where(
            WorkflowRun.organization_id == org_id,
            WorkflowRun.triggered_by == current_user.id,
        )
        .order_by(WorkflowRun.created_at.desc())
    )
    responses: list[WorkflowRunResponse] = []
    for item in result.scalars().all():
        item_payload = item.input_payload if isinstance(item.input_payload, dict) else {}
        item_purpose = (
            item_payload.get("purpose", "general")
            if item.workflow_type == "research_to_tasks"
            else "general"
        )
        if purpose is not None and item_purpose != purpose:
            continue
        if item.workflow_type != "research_to_tasks":
            responses.append(_workflow_response(item))
            continue
        try:
            response = await _current_workflow_response(
                db,
                item,
                org_id=org_id,
                current_user=current_user,
                role=_membership.role,
            )
        except ResearchWorkflowError:
            response = WorkflowRunResponse(
                id=item.id,
                organization_id=item.organization_id,
                document_id=item.document_id,
                project_id=item.project_id,
                triggered_by=item.triggered_by,
                workflow_type=item.workflow_type,
                created_at=item.created_at,
                **stale_response_update(item),
            )
        responses.append(response)
    return responses
