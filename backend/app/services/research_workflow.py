"""Persistence and freshness checks for research-backed workflow plans.

The model is called only after a short, unlocked source snapshot read.  The
same source is reloaded with ``populate_existing`` after inference and before
every read or confirmation so an ORM identity-map entry cannot mask changes.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import date
import hashlib
import json
import time
from typing import Any
from uuid import UUID, uuid4, uuid5

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.conversation import Conversation, Message
from app.models.document import Document, DocumentChunk
from app.models.project import Project, ProjectTask
from app.models.workflow import WorkflowRun
from app.services.ai_policy import (
    AIExecutionPolicy,
    AIProviderError,
    effective_content_policy,
    effective_document_content_policy,
    require_cloud_export_allowed,
)
from app.services.document_access import document_is_accessible
from app.services.research_task_planning import (
    canonical_task_purpose,
    parse_research_task_plan,
    plan_research_tasks,
    research_report_hash,
    _validate_planning_input,
    TaskPlanningError,
)
from app.services.ai_grounding import GroundingError
from app.services.research_semantics import validate_research_semantics, derive_task_relationships


_WORKFLOW_NAMESPACE = UUID("d85797d6-0a72-4df6-8a69-a67765ed0ad3")
_PUBLICATION_BLOCKER = (
    "研究计划引用了非组织可见来源；可保留为私人计划，但不能发布为组织可见项目任务。"
)
_STALE_MESSAGE = (
    "研究计划来源已变化、被撤销或当前无权访问，请重新运行研究后再生成计划；"
    "已确认任务的当前状态请通过项目任务查看。"
)


class ResearchWorkflowError(ValueError):
    """A research workflow cannot be safely created, exposed, or published."""


RESEARCH_CHECKPOINT_KEY = "_research_task_checkpoint"
RESEARCH_PENDING_STATUSES = frozenset({"research_planning", "research_retryable"})
_RESEARCH_LEASE_SECONDS = 1800


class ResearchWorkflowRecoveryError(ResearchWorkflowError):
    def __init__(self, code: str, workflow_id: UUID, *, retryable: bool = True):
        self.code, self.workflow_id, self.retryable = code, str(workflow_id), retryable
        messages = {
            "research_task_in_progress":"研究任务仍在处理中，请稍后重试；不会重复生成。",
            "research_task_retry_required":"研究任务处理中断，已保留恢复检查点，请重试。",
            "research_task_checkpoint_invalid":"研究任务恢复检查点或执行设置不匹配，请重新运行研究。",
            "research_task_lease_lost":"研究任务处理权已变化，请重新读取当前计划后重试。",
        }
        super().__init__(messages[code])


@dataclass(frozen=True)
class ResearchSourceState:
    conversation_id: UUID
    conversation_title: str
    message_id: UUID
    message_content_hash: str
    report: dict
    report_hash: str
    evidence: list[dict]
    source_snapshot: list[dict]
    content_policy: str
    research_quality: dict
    publication_blocker: str | None

    def stable_snapshot(self) -> dict:
        """Return the complete server-owned identity used across model inference."""

        return {
            "conversation_id": str(self.conversation_id),
            "message_id": str(self.message_id),
            "message_content_hash": self.message_content_hash,
            "report": self.report,
            "report_hash": self.report_hash,
            "source_snapshot": self.source_snapshot,
        }


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _acl_hash(document: Document) -> str:
    return _sha256(
        _canonical_json(
            {
                "visibility": document.visibility,
                "uploaded_by": str(document.uploaded_by),
                "allowed_user_ids": sorted(
                    str(value) for value in (document.allowed_user_ids or [])
                ),
            }
        )
    )


def research_workflow_id(
    organization_id: UUID,
    user_id: UUID,
    message_id: UUID,
    project_id: UUID,
    purpose: str,
) -> UUID:
    """Scope one durable plan to its owner, source, project and consumer."""

    return uuid5(
        _WORKFLOW_NAMESPACE,
        ":".join(
            (
                str(organization_id),
                str(user_id),
                str(message_id),
                str(project_id),
                purpose,
            )
        ),
    )


def _candidate_id(workflow_id: UUID, task_key: str) -> UUID:
    return uuid5(workflow_id, f"candidate:{task_key}")


def research_task_id(workflow_id: UUID, candidate_id: str) -> UUID:
    return uuid5(workflow_id, f"project-task:{candidate_id}")


def is_research_message(message: Message, *, purpose: str) -> bool:
    metadata = message.metadata_ if isinstance(message.metadata_, dict) else {}
    return purpose == "daily_secretary" or "research" in metadata


async def load_research_source_state(
    db: Any,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    conversation_id: UUID,
    message_id: UUID,
) -> ResearchSourceState:
    """Reload and validate the structured report plus every original SQL chunk."""

    conversation = await db.scalar(
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.organization_id == organization_id,
            Conversation.user_id == user_id,
        )
        .execution_options(populate_existing=True)
    )
    if conversation is None:
        raise ResearchWorkflowError("来源会话不存在或不属于当前用户")
    message = await db.scalar(
        select(Message)
        .where(
            Message.id == message_id,
            Message.conversation_id == conversation_id,
            Message.role == "assistant",
        )
        .execution_options(populate_existing=True)
    )
    if message is None:
        raise ResearchWorkflowError("研究来源消息不存在或不属于当前会话")

    metadata = message.metadata_ if isinstance(message.metadata_, dict) else {}
    research = metadata.get("research")
    provenance = metadata.get("context_provenance")
    if not isinstance(research, dict) or not isinstance(provenance, list):
        raise ResearchWorkflowError(
            "该研究消息缺少结构化研究报告或完整来源元数据，请重新运行研究"
        )
    report = research.get("report")
    stored_report_hash = research.get("report_hash")
    evidence_hashes = research.get("evidence_hashes")
    if (
        research.get("schema_version") != 1
        or not isinstance(report, dict)
        or not isinstance(stored_report_hash, str)
        or not isinstance(evidence_hashes, dict)
        or not evidence_hashes
        or research_report_hash(report) != stored_report_hash
    ):
        raise ResearchWorkflowError(
            "该研究消息缺少可验证的结构化研究报告哈希，请重新运行研究"
        )

    citation_ids = [
        source.get("citation_id") if isinstance(source, dict) else None
        for source in provenance
    ]
    if (
        not citation_ids
        or any(not isinstance(value, str) or not value for value in citation_ids)
        or len(citation_ids) != len(set(citation_ids))
        or set(citation_ids) != set(evidence_hashes)
        or any(
            not isinstance(value, str) or len(value) != 64
            for value in evidence_hashes.values()
        )
    ):
        raise ResearchWorkflowError(
            "该研究消息的来源哈希不完整，不能从旧版摘要猜测原文，请重新运行研究"
        )

    evidence: list[dict] = []
    source_snapshot: list[dict] = []
    policies: list[str] = []
    has_non_public_source = False
    for source in provenance:
        try:
            citation_id = str(source["citation_id"])
            document_id = UUID(str(source["document_id"]))
            chunk_id = UUID(str(source["chunk_id"]))
            expected_generation = UUID(str(source["index_generation"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ResearchWorkflowError(
                "该研究消息包含旧版或无效来源身份，请重新运行研究"
            ) from exc
        pair = (
            await db.execute(
                select(Document, DocumentChunk)
                .join(DocumentChunk, DocumentChunk.document_id == Document.id)
                .where(
                    Document.id == document_id,
                    Document.organization_id == organization_id,
                    Document.deleted_at.is_(None),
                    DocumentChunk.id == chunk_id,
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if pair is None:
            raise ResearchWorkflowError(_STALE_MESSAGE)
        document, chunk = pair
        if not document_is_accessible(document, user_id, role):
            raise ResearchWorkflowError(_STALE_MESSAGE)
        if (
            document.active_index_generation is None
            or chunk.index_generation is None
            or document.active_index_generation != chunk.index_generation
            or document.active_index_generation != expected_generation
        ):
            raise ResearchWorkflowError(_STALE_MESSAGE)
        chunk_hash = _sha256(chunk.content)
        if chunk_hash != evidence_hashes[citation_id]:
            raise ResearchWorkflowError(_STALE_MESSAGE)

        policy = await effective_document_content_policy(db, document)
        policies.append(policy)
        has_non_public_source = has_non_public_source or (
            document.visibility != "organization"
        )
        evidence.append(
            {
                **source,
                "citation_id": citation_id,
                "document_id": str(document.id),
                "document_title": document.title,
                "chunk_id": str(chunk.id),
                "chunk_index": chunk.chunk_index,
                "chunk_content": chunk.content,
                "index_generation": str(chunk.index_generation),
                "ai_content_policy": policy,
            }
        )
        source_snapshot.append(
            {
                "citation_id": citation_id,
                "document_id": str(document.id),
                "document_title": document.title,
                "chunk_id": str(chunk.id),
                "document_version": int(document.version or 1),
                "document_generation": str(document.active_index_generation),
                "chunk_generation": str(chunk.index_generation),
                "full_chunk_hash": chunk_hash,
                "acl_hash": _acl_hash(document),
                "visibility": document.visibility,
            }
        )

    try:
        if validate_research_semantics(report, evidence) != report:
            raise GroundingError("semantic_proof_mismatch")
    except GroundingError as exc:
        raise ResearchWorkflowError("该研究消息缺少有效的语义证明或证明已变化，请重新运行研究") from exc

    return ResearchSourceState(
        conversation_id=conversation.id,
        conversation_title=conversation.title,
        message_id=message.id,
        message_content_hash=_sha256(message.content),
        report=deepcopy(report),
        report_hash=stored_report_hash,
        evidence=evidence,
        source_snapshot=source_snapshot,
        content_policy=effective_content_policy(*policies),
        research_quality={
            "subquestions": list(research.get("subquestions") or []),
            "insufficient_evidence": bool(
                research.get("insufficient_evidence", False)
            ),
            "quality_repaired": bool(research.get("quality_repaired", False)),
            "audit_issues": list(research.get("audit_issues") or []),
            **(
                {"claim_audit": deepcopy(research["claim_audit"])}
                if "claim_audit" in research
                else {}
            ),
        },
        publication_blocker=_PUBLICATION_BLOCKER if has_non_public_source else None,
    )


def _validated_plan(plan: dict, state: ResearchSourceState) -> dict:
    """Re-run deterministic validation even when the planner binding is patched."""

    try:
        raw = _canonical_json(
            {
                "summary": plan["summary"],
                "tasks": plan["tasks"],
                "unresolved_constraint_ids": plan["unresolved_constraint_ids"],
            }
        )
    except (KeyError, TypeError) as exc:
        raise ResearchWorkflowError("研究任务规划结果结构无效，请保留原研究消息并重试") from exc
    validated = parse_research_task_plan(
        raw,
        report=state.report,
        evidence=state.evidence,
    )
    return {
        **validated,
        "quality_repaired": bool(plan.get("quality_repaired", False)),
        "audit_issues": list(plan.get("audit_issues") or []),
        **({"claim_audit": plan["claim_audit"]} if "claim_audit" in plan else {}),
    }


def _build_candidates(
    *, workflow_id: UUID, state: ResearchSourceState, plan: dict
) -> list[dict]:
    id_by_key = {
        str(task["key"]): str(_candidate_id(workflow_id, str(task["key"])))
        for task in plan["tasks"]
    }
    source_by_id = {
        item["citation_id"]: item for item in state.source_snapshot
    }
    candidates: list[dict] = []
    for task in plan["tasks"]:
        citations = list(task["source_citation_ids"])
        candidate_id = id_by_key[str(task["key"])]
        candidates.append(
            {
                "id": candidate_id,
                "research_task_key": task["key"],
                "status": "candidate",
                "task_status": None,
                "project_task_id": None,
                "title": task["title"],
                "description": task.get("description"),
                "priority": task.get("priority", "P1"),
                "tags": list(task.get("tags") or []),
                "objective": task["objective"],
                "next_step": task["next_step"],
                "suggested_owner": task.get("suggested_owner"),
                "due_date": task.get("due_date"),
                "estimated_minutes": task.get("estimated_minutes"),
                "dependency_candidate_ids": [
                    id_by_key[str(key)] for key in task.get("dependencies") or []
                ],
                "acceptance_criteria": list(task["acceptance_criteria"]),
                "risk": task.get("risk"),
                "uncertainty": task.get("uncertainty"),
                "source_citation_ids": citations,
                "research_action_ids": list(task["research_action_ids"]),
                "addresses_constraint_ids": list(task["addresses_constraint_ids"]),
                "blocked_by_constraint_ids": list(task["blocked_by_constraint_ids"]),
                "evidence": {
                    "kind": "research_message",
                    "conversation_id": str(state.conversation_id),
                    "message_id": str(state.message_id),
                    "conversation_title": state.conversation_title,
                    "message_content_hash": state.message_content_hash,
                    "report_hash": state.report_hash,
                    "source_quote": task["source_quote"],
                    "source_citation_ids": citations,
                    "sources": [source_by_id[value] for value in citations],
                },
            }
        )
    return candidates


async def create_or_get_research_workflow(
    db: Any,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    project: Project,
    conversation_id: UUID,
    message_id: UUID,
    purpose: str,
    execution_policy: AIExecutionPolicy,
) -> WorkflowRun:
    """Commit private checkpoints; never hold a row lock during model work."""
    project_id, project_name = project.id, project.name
    workflow_id = research_workflow_id(organization_id, user_id, message_id, project_id, purpose)
    query = select(WorkflowRun).where(WorkflowRun.id == workflow_id,
        WorkflowRun.organization_id == organization_id, WorkflowRun.project_id == project_id,
        WorkflowRun.triggered_by == user_id, WorkflowRun.workflow_type == "research_to_tasks"
    ).execution_options(populate_existing=True)
    existing = await db.scalar(query)
    if existing is not None and existing.status not in RESEARCH_PENDING_STATUSES:
        await revalidate_research_workflow(
            db,
            workflow=existing,
            organization_id=organization_id,
            user_id=user_id,
            role=role,
        )
        return existing

    before = await load_research_source_state(db, organization_id=organization_id,
        user_id=user_id, role=role, conversation_id=conversation_id, message_id=message_id)
    require_cloud_export_allowed(before.content_policy, mode=execution_policy)
    _validate_planning_input(before.report, before.evidence)
    before_snapshot = deepcopy(before.stable_snapshot())
    binding = {"snapshot_hash":_sha256(_canonical_json(before_snapshot)),
        "organization_id":str(organization_id), "user_id":str(user_id), "project_id":str(project_id),
        "mode":execution_policy.mode, "model":execution_policy.model,
        "endpoint_hash":_sha256(execution_policy.base_url or "")}
    owner = str(uuid4())
    workflow = await db.scalar(query.with_for_update())
    if workflow is None:
        saved = {"version":1, "binding":binding, "plan":None, "repair_used":False}
        workflow = WorkflowRun(id=workflow_id, organization_id=organization_id,
            project_id=project_id, triggered_by=user_id, workflow_type="research_to_tasks",
            status="research_planning", input_payload={"purpose":purpose,
                "server_day":date.today().isoformat(), "project_name":project_name, **before_snapshot},
            result_tasks=[])
        try:
            async with db.begin_nested():
                db.add(workflow)
                await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise ResearchWorkflowRecoveryError("research_task_in_progress", workflow_id) from exc
    else:
        if workflow.status not in RESEARCH_PENDING_STATUSES:
            await db.commit()
            await revalidate_research_workflow(db, workflow=workflow, organization_id=organization_id, user_id=user_id, role=role)
            return workflow
        saved = workflow.input_payload.get(RESEARCH_CHECKPOINT_KEY)
        if (not isinstance(saved, dict) or type(saved.get("version")) is not int or saved.get("version") != 1
                or saved.get("binding") != binding or type(saved.get("repair_used")) is not bool
                or saved.get("terminal", False) is not False):
            await db.rollback()
            raise ResearchWorkflowRecoveryError("research_task_checkpoint_invalid", workflow_id, retryable=False)
        if saved.get("owner") and saved.get("lease_expires_at", 0) > time.time():
            await db.rollback()
            raise ResearchWorkflowRecoveryError("research_task_in_progress", workflow_id)
    saved = {**saved, "owner":owner, "lease_expires_at":time.time() + _RESEARCH_LEASE_SECONDS,
             "stage":"audit" if saved.get("plan") is not None else "generation"}
    workflow.input_payload = {**workflow.input_payload, RESEARCH_CHECKPOINT_KEY:saved}
    workflow.status = "research_planning"
    await db.commit()  # get_db's later error rollback must not discard this row.

    async def owned_row():
        row = await db.scalar(query.with_for_update())
        cp = row.input_payload.get(RESEARCH_CHECKPOINT_KEY) if row is not None else None
        if (not isinstance(cp, dict) or cp.get("owner") != owner
                or cp.get("lease_expires_at", 0) <= time.time()):
            raise ResearchWorkflowRecoveryError("research_task_lease_lost", workflow_id)
        return row, cp

    async def save_checkpoint(checkpoint):
        row, cp = await owned_row()
        row.input_payload = {**row.input_payload, RESEARCH_CHECKPOINT_KEY:{**cp, **deepcopy(checkpoint),
            "stage":"audit" if checkpoint.get("plan") is not None else "generation",
            "lease_expires_at":time.time() + _RESEARCH_LEASE_SECONDS}}
        await db.commit()

    try:
        plan = await plan_research_tasks(report=deepcopy(before.report), evidence=deepcopy(before.evidence),
            execution_policy=execution_policy,
            checkpoint={"plan":saved.get("plan"), "repair_used":saved["repair_used"]},
            on_checkpoint=save_checkpoint)
        validated_plan = _validated_plan(plan, before)
        try:
            after = await load_research_source_state(db, organization_id=organization_id,
                user_id=user_id, role=role, conversation_id=conversation_id, message_id=message_id)
        except ResearchWorkflowError as exc:
            raise ResearchWorkflowError("研究来源在规划期间发生变化，请重新运行研究后再生成计划") from exc
        if after.stable_snapshot() != before_snapshot:
            raise ResearchWorkflowError("研究来源在规划期间发生变化，请重新运行研究后再生成计划")
        workflow, _ = await owned_row()
        workflow.status = "awaiting_confirmation"
        workflow.input_payload = {key:value for key,value in workflow.input_payload.items() if key != RESEARCH_CHECKPOINT_KEY}
        workflow.input_payload = {**workflow.input_payload, "research_quality":after.research_quality,
            "research_constraints":validated_plan["research_constraints"], "research_actions":validated_plan["research_actions"],
            "unresolved_constraint_ids":validated_plan["unresolved_constraint_ids"],
            "derived_relationships":derive_task_relationships(after.report, validated_plan["tasks"], after.evidence),
            "quality_repaired":validated_plan["quality_repaired"], "audit_issues":validated_plan["audit_issues"],
            **({"claim_audit":validated_plan["claim_audit"]} if "claim_audit" in validated_plan else {}),
            "publication_blocker":after.publication_blocker}
        workflow.result_summary = validated_plan["summary"]
        workflow.result_tasks = _build_candidates(workflow_id=workflow_id, state=after, plan=validated_plan)
        await db.commit()
        await db.refresh(workflow)
        return workflow
    except BaseException as exc:
        # A completed rejection is not a transport interruption: never keep
        # resubmitting the same rejected draft until an auditor happens to pass.
        terminal = isinstance(exc, Exception) and not isinstance(
            exc, (AIProviderError, TimeoutError, ResearchWorkflowError)
        )
        await db.rollback()
        row = await db.scalar(query.with_for_update())
        cp = row.input_payload.get(RESEARCH_CHECKPOINT_KEY) if row is not None else None
        if isinstance(cp, dict) and cp.get("owner") == owner:
            row.status = "research_retryable"
            row.input_payload = {**row.input_payload, RESEARCH_CHECKPOINT_KEY:{**cp,
                "owner":None, "lease_expires_at":0, "terminal":terminal,
                "last_error_type":type(exc).__name__}}
            await db.commit()
        else:
            await db.rollback()
        if isinstance(exc, ResearchWorkflowError) or not isinstance(exc, Exception):
            raise
        if terminal:
            raise ResearchWorkflowRecoveryError("research_task_checkpoint_invalid", workflow_id, retryable=False) from exc
        raise ResearchWorkflowRecoveryError("research_task_retry_required", workflow_id) from exc


async def revalidate_research_workflow(
    db: Any,
    *,
    workflow: WorkflowRun,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    for_confirmation: bool = False,
) -> ResearchSourceState:
    payload = workflow.input_payload if isinstance(workflow.input_payload, dict) else {}
    try:
        conversation_id = UUID(str(payload["conversation_id"]))
        message_id = UUID(str(payload["message_id"]))
        stored_snapshot = {
            "conversation_id": str(conversation_id),
            "message_id": str(message_id),
            "message_content_hash": str(payload["message_content_hash"]),
            "report": payload["report"],
            "report_hash": str(payload["report_hash"]),
            "source_snapshot": payload["source_snapshot"],
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ResearchWorkflowError(_STALE_MESSAGE) from exc
    if not isinstance(stored_snapshot["report"], dict) or not isinstance(
        stored_snapshot["source_snapshot"], list
    ):
        raise ResearchWorkflowError(_STALE_MESSAGE)
    current = await load_research_source_state(
        db,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        conversation_id=conversation_id,
        message_id=message_id,
    )
    if current.stable_snapshot() != stored_snapshot:
        raise ResearchWorkflowError(_STALE_MESSAGE)
    if workflow.status in RESEARCH_PENDING_STATUSES:
        if for_confirmation:
            raise ResearchWorkflowRecoveryError("research_task_retry_required", workflow.id)
        return current

    try:
        candidates = workflow.result_tasks or []
        tasks = [{"key": item["research_task_key"], "research_action_ids": item["research_action_ids"]} for item in candidates]
        graph = derive_task_relationships(current.report, tasks, current.evidence)
        if graph != payload.get("derived_relationships") or graph["unresolved_constraint_ids"] != payload.get("unresolved_constraint_ids"):
            raise GroundingError("relationship_proof_mismatch")
        ids = {item["research_task_key"]: item["id"] for item in candidates}
        for item in candidates:
            key = item["research_task_key"]
            if for_confirmation:
                purpose = canonical_task_purpose(current.report, item["research_action_ids"])
                if any(item.get(field) != expected for field, expected in purpose.items()):
                    raise GroundingError("candidate_purpose_mismatch")
            if str(_candidate_id(workflow.id, key)) != item["id"]:
                raise GroundingError("candidate_identity")
            expected = graph["tasks"][key]
            if item.get("dependency_candidate_ids") != [ids[k] for k in expected["dependencies"]]:
                raise GroundingError("dependency_mismatch")
            for field in ("addresses_constraint_ids", "blocked_by_constraint_ids"):
                if item.get(field) != expected[field]:
                    raise GroundingError("constraint_mismatch")
    except (GroundingError, KeyError, TypeError) as exc:
        raise ResearchWorkflowError(_STALE_MESSAGE) from exc

    evidence_by_id = {item["citation_id"]: item for item in current.evidence}
    for candidate in workflow.result_tasks or []:
        evidence = candidate.get("evidence") if isinstance(candidate, dict) else None
        citations = candidate.get("source_citation_ids") if isinstance(candidate, dict) else None
        if (
            not isinstance(evidence, dict)
            or evidence.get("kind") != "research_message"
            or evidence.get("message_content_hash") != current.message_content_hash
            or evidence.get("report_hash") != current.report_hash
            or not isinstance(citations, list)
            or not citations
            or citations != evidence.get("source_citation_ids")
            or any(value not in evidence_by_id for value in citations)
        ):
            raise ResearchWorkflowError(_STALE_MESSAGE)
        quote = evidence.get("source_quote")
        if not isinstance(quote, str) or not any(
            quote in evidence_by_id[value]["chunk_content"] for value in citations
        ):
            raise ResearchWorkflowError(_STALE_MESSAGE)
    return current


async def current_task_candidates(
    db: Any,
    *,
    workflow: WorkflowRun,
    organization_id: UUID,
) -> list[dict]:
    candidates = [dict(item) for item in (workflow.result_tasks or [])]
    task_ids: list[UUID] = []
    for candidate in candidates:
        try:
            if candidate.get("task_id"):
                task_ids.append(UUID(str(candidate["task_id"])))
        except ValueError:
            continue
    status_by_id: dict[str, str] = {}
    if task_ids and workflow.project_id is not None:
        rows = (
            await db.execute(
                select(ProjectTask.id, ProjectTask.status)
                .join(Project, Project.id == ProjectTask.project_id)
                .where(
                    ProjectTask.id.in_(task_ids),
                    ProjectTask.project_id == workflow.project_id,
                    Project.organization_id == organization_id,
                )
            )
        ).all()
        status_by_id = {str(task_id): status for task_id, status in rows}
    for candidate in candidates:
        task_id = str(candidate.get("task_id") or "")
        candidate["project_task_id"] = task_id if task_id in status_by_id else None
        candidate["task_status"] = status_by_id.get(task_id)
    return candidates


def stale_response_update(workflow: WorkflowRun) -> dict:
    payload = workflow.input_payload if isinstance(workflow.input_payload, dict) else {}
    return {
        "status": "stale",
        "input_payload": {
            "purpose": payload.get("purpose", "general"),
            "server_day": payload.get("server_day"),
        },
        "result_summary": None,
        "result_tasks": [],
        "task_candidates": [],
        "publication_blocker": None,
        "stale_message": _STALE_MESSAGE,
    }


def research_description_addendum(candidate: dict, payload: dict) -> str:
    actions = {
        str(item.get("id")): str(item.get("action") or "")
        for item in payload.get("research_actions") or []
        if isinstance(item, dict)
    }
    constraints = {
        str(item.get("id")): str(item.get("text") or "")
        for item in payload.get("research_constraints") or []
        if isinstance(item, dict)
    }
    action_lines = [
        f"- {value}: {actions.get(str(value), '未命名研究行动')}"
        for value in candidate.get("research_action_ids") or []
    ]
    addressed_lines = [
        f"- {value}: {constraints.get(str(value), '未命名研究约束')}"
        for value in candidate.get("addresses_constraint_ids") or []
    ]
    sections = []
    if action_lines:
        sections.append("## 研究行动\n" + "\n".join(action_lines))
    if addressed_lines:
        sections.append("## 研究约束\n" + "\n".join(addressed_lines))
    return "\n\n".join(sections)


def research_planning_provenance(candidate: dict, payload: dict) -> dict:
    return {
        "source_citation_ids": list(candidate.get("source_citation_ids") or []),
        "research_action_ids": list(candidate.get("research_action_ids") or []),
        "addresses_constraint_ids": list(
            candidate.get("addresses_constraint_ids") or []
        ),
        "blocked_by_constraint_ids": list(
            candidate.get("blocked_by_constraint_ids") or []
        ),
        "research_actions": list(payload.get("research_actions") or []),
        "research_constraints": list(payload.get("research_constraints") or []),
        "unresolved_constraint_ids": list(
            payload.get("unresolved_constraint_ids") or []
        ),
        "report_hash": payload.get("report_hash"),
        "semantic_contract": deepcopy((payload.get("report") or {}).get("semantic_contract")),
        "derived_relationships": deepcopy(payload.get("derived_relationships")),
    }
