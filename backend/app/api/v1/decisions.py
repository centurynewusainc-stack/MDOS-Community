"""Hardened, evidence-first Stage D decision endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from types import SimpleNamespace
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_member
from app.database import get_db
from app.models.decision import Decision, DecisionEvidence
from app.models.organization import OrganizationMember
from app.models.user import User
from app.schemas.decision import (
    DecisionAnalysisRequest,
    DecisionAssumptionCreateRequest,
    DecisionAssumptionResolveRequest,
    DecisionCreateRequest,
    DecisionDecideRequest,
    DecisionEvidenceAttachRequest,
    DecisionOptionRequest,
    DecisionRetrospectiveRequest,
    DecisionUpdateRequest,
    ExpectedVersionRequest,
)
from app.services.ai_policy import (
    AIExecutionDisabled,
    AIProviderError,
    CloudExportForbidden,
    load_ai_execution_policy,
)
from app.services.decision_analysis import (
    AIProviderResponseInvalid,
    generate_decision_analysis,
    serialize_decision_analysis,
)
from app.services.decision_access import can_manage_decision
from app.services.decision_evidence import (
    DecisionAssumptionUnavailable,
    DecisionEvidenceMutationDenied,
    DecisionEvidenceUnavailable,
    add_assumption,
    attach_verified_evidence,
    resolve_assumption,
    serialize_decision_evidence,
)
from app.services.decision_lifecycle import (
    DecisionArchiveCommand,
    DecisionConflict,
    DecisionCreateCommand,
    DecisionDecideCommand,
    DecisionGateError,
    DecisionMutationDenied,
    DecisionNotFound,
    DecisionOptionCommand,
    FollowUpCommand,
    FollowUpCompleteCommand,
    _lock_manageable_decision,
    add_option,
    append_decision_event,
    archive_decision,
    complete_follow_up,
    create_decision,
    decide,
    update_option,
)
from app.services.decision_retrospective import (
    RetrospectiveCommand,
    decision_stats,
    record_retrospective,
    serialize_lesson_candidate,
)
from app.services.decision_service import get_decision_detail, list_decisions


logger = logging.getLogger("mdos.decisions")
router = APIRouter(prefix="/decisions", tags=["decisions"])


def _role(membership):
    return getattr(membership, "role", membership)


def _operation_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (AIProviderError, AIProviderResponseInvalid)):
        return HTTPException(status_code=502, detail="决策分析服务暂时不可用")
    if isinstance(
        exc,
        (
            DecisionNotFound,
            DecisionAssumptionUnavailable,
            DecisionEvidenceMutationDenied,
            DecisionMutationDenied,
        ),
    ):
        return HTTPException(status_code=404, detail="决策不存在")
    if isinstance(exc, DecisionGateError):
        return HTTPException(
            status_code=409,
            detail=f"决策条件尚未满足：{','.join(exc.reasons)}",
        )
    if isinstance(
        exc,
        (
            DecisionConflict,
            DecisionEvidenceUnavailable,
            CloudExportForbidden,
            AIExecutionDisabled,
            ValueError,
        ),
    ):
        return HTTPException(status_code=409, detail=str(exc))
    logger.error("decision_request_failed error_type=%s", type(exc).__name__)
    return HTTPException(status_code=500, detail="决策操作未完成")


async def _run(operation):
    try:
        return await operation
    except HTTPException:
        raise
    except Exception as exc:
        raise _operation_error(exc) from exc


async def _validate_allowed_users(
    db: AsyncSession, organization_id: UUID, user_ids: list[UUID]
) -> None:
    requested = set(user_ids)
    if not requested:
        return
    result = await db.execute(
        select(OrganizationMember.user_id).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id.in_(requested),
        )
    )
    if set(result.scalars().all()) != requested:
        raise DecisionGateError(["allowed_user_invalid"])


def _decision_payload(decision: Decision, *, can_manage: bool | None = None) -> dict:
    payload = {
        "id": decision.id,
        "organization_id": decision.organization_id,
        "title": decision.title,
        "question": decision.question,
        "context": decision.context,
        "project_id": decision.project_id,
        "related_persons": decision.related_persons or [],
        "related_goals": decision.related_goals or [],
        "deadline": decision.deadline,
        "status": decision.status,
        "visibility": decision.visibility,
        "allowed_user_ids": decision.allowed_user_ids or [],
        "version": decision.version,
        "decision": decision.decision,
        "decision_maker": decision.decision_maker,
        "selected_option_id": decision.selected_option_id,
        "decision_rationale": decision.decision_rationale,
        "decided_by": decision.decided_by,
        "expected_outcome": decision.expected_outcome,
        "next_review_at": decision.next_review_at,
        "decided_at": decision.decided_at,
        "created_by": decision.created_by,
        "created_at": decision.created_at,
        "updated_at": decision.updated_at,
    }
    if can_manage is not None:
        payload["can_manage"] = can_manage
    return payload


def _option_payload(option) -> dict:
    return {
        "id": option.id,
        "decision_id": option.decision_id,
        "title": option.title,
        "description": option.description,
        "pros": option.pros or [],
        "cons": option.cons or [],
        "cost_estimate": option.cost_estimate,
        "risk_level": option.risk_level,
        "reversibility": option.reversibility,
        "expected_outcome": option.expected_outcome,
        "tradeoffs": option.tradeoffs or [],
        "is_selected": option.is_selected,
        "selection_reason": option.selection_reason,
        "created_at": option.created_at,
    }


def _assumption_payload(item) -> dict:
    return {
        "id": item.id,
        "kind": item.kind,
        "content": item.content,
        "status": item.status,
        "review_due_at": item.review_due_at,
        "resolved_at": item.resolved_at,
        "resolution_evidence_id": item.resolution_evidence_id,
        "created_at": item.created_at,
    }


def _follow_up_payload(item) -> dict:
    return {
        "id": item.id,
        "title": item.title,
        "owner_id": item.owner_id,
        "due_at": item.due_at,
        "status": item.status,
        "completed_at": item.completed_at,
    }


def _retrospective_payload(item) -> dict:
    return {
        "id": item.id,
        "expected_outcome": item.expected_outcome,
        "actual_outcome": item.actual_outcome,
        "result": item.result,
        "assumptions_confirmed": item.assumptions_confirmed,
        "assumptions_refuted": item.assumptions_refuted,
        "what_worked": item.what_worked,
        "what_failed": item.what_failed,
        "lessons_learned": item.lessons_learned,
        "next_review_at": item.next_review_at,
        "created_by": item.created_by,
        "created_at": item.created_at,
    }


def _detail_payload(detail: dict) -> dict:
    decision = detail["decision"]
    current_evidence_ids = {
        state.row.id for state in detail["evidence_states"] if state.current
    }
    return {
        "decision": _decision_payload(decision, can_manage=detail["can_manage"]),
        "evidence": [serialize_decision_evidence(state) for state in detail["evidence_states"]],
        "options": [_option_payload(item) for item in detail["options"]],
        "assumptions": [_assumption_payload(item) for item in detail["assumptions"]],
        "follow_ups": [_follow_up_payload(item) for item in detail["follow_ups"]],
        "retrospectives": [
            _retrospective_payload(item) for item in detail["retrospectives"]
        ],
        "lesson_candidates": [
            serialize_lesson_candidate(item) for item in detail["lesson_candidates"]
        ],
        "analyses": [
            serialize_decision_analysis(
                item,
                current_version=decision.version,
                current_evidence_ids=current_evidence_ids,
            )
            for item in detail["analyses"]
        ],
        "timeline": [
            {
                "id": item.id,
                "decision_version": item.decision_version,
                "event_type": item.event_type,
                "payload": item.payload,
                "actor_id": item.actor_id,
                "created_at": item.created_at,
            }
            for item in detail["events"]
        ],
        "needs_reassessment": bool(detail["reassessment_reasons"]),
        "reassessment_reasons": detail["reassessment_reasons"],
        "history_counts": detail["history_counts"],
        "history_limits": detail["history_limits"],
    }


@router.get("")
async def get_decisions(
    org_id: UUID = Query(...),
    status: str | None = Query(default=None, pattern="^(open|decided|retrospected|archived)$"),
    project_id: UUID | None = None,
    needs_reassessment: bool | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    items = await _run(
        list_decisions(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            role=_role(membership),
            status=status,
            project_id=project_id,
            needs_reassessment=needs_reassessment,
            limit=limit,
            offset=offset,
        )
    )
    return {
        "items": [
            {
                **_decision_payload(
                    entry.decision,
                    can_manage=can_manage_decision(
                        entry.decision, current_user.id, _role(membership)
                    ),
                ),
                "needs_reassessment": bool(entry.reassessment_reasons),
                "reassessment_reasons": list(entry.reassessment_reasons),
            }
            for entry in items
        ]
    }


@router.post("", status_code=201)
async def create_new_decision(
    data: DecisionCreateRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    await _run(_validate_allowed_users(db, org_id, data.allowed_user_ids))
    command = DecisionCreateCommand(
        organization_id=org_id,
        title=data.title,
        question=data.question,
        context=data.context,
        project_id=data.project_id,
        related_persons=tuple(data.related_persons),
        related_goals=tuple(data.related_goals),
        deadline=data.deadline,
        visibility=data.visibility,
        allowed_user_ids=tuple(data.allowed_user_ids),
    )
    decision = await _run(
        create_decision(db, command=command, actor=current_user, membership=membership)
    )
    return {"decision": _decision_payload(decision)}


@router.get("/stats")
async def get_stats(
    org_id: UUID = Query(...),
    days: int = Query(30, ge=1, le=365),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    return await _run(
        decision_stats(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            role=_role(membership),
            days=days,
            now=datetime.now(timezone.utc),
        )
    )


@router.get("/{decision_id}")
async def get_detail(
    decision_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    detail = await _run(
        get_decision_detail(
            db,
            organization_id=org_id,
            decision_id=decision_id,
            user_id=current_user.id,
            role=_role(membership),
        )
    )
    if detail is None:
        raise HTTPException(status_code=404, detail="决策不存在")
    return _detail_payload(detail)


@router.put("/{decision_id}")
async def update_decision(
    decision_id: UUID,
    data: DecisionUpdateRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    async def operation():
        decision = await _lock_manageable_decision(
            db,
            organization_id=org_id,
            decision_id=decision_id,
            user_id=current_user.id,
            role=_role(membership),
            expected_version=data.expected_version,
        )
        if decision.status != "open":
            raise DecisionConflict("只有待决定状态可以编辑")
        if data.allowed_user_ids is not None:
            await _validate_allowed_users(db, org_id, data.allowed_user_ids)
        changed = set(data.model_fields_set) - {"expected_version"}
        for field in changed:
            value = getattr(data, field)
            if field == "allowed_user_ids":
                value = [str(item) for item in (value or [])]
            setattr(decision, field, value)
        decision.version += 1
        append_decision_event(
            db,
            decision=decision,
            actor_id=current_user.id,
            event_type="updated",
            payload={"fields": sorted(changed)},
        )
        await db.commit()
        await db.refresh(decision)
        return {"decision": _decision_payload(decision)}

    return await _run(operation())


@router.post("/{decision_id}/evidence", status_code=201)
async def add_new_evidence(
    decision_id: UUID,
    data: DecisionEvidenceAttachRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    async def operation():
        decision = await _lock_manageable_decision(
            db,
            organization_id=org_id,
            decision_id=decision_id,
            user_id=current_user.id,
            role=_role(membership),
            expected_version=data.expected_version,
        )
        row = await attach_verified_evidence(
            db,
            decision=decision,
            memory_id=data.memory_id,
            memory_evidence_id=data.memory_evidence_id,
            stance=data.stance,
            note=data.note,
            actor=current_user,
            membership=membership,
        )
        decision.version += 1
        append_decision_event(
            db,
            decision=decision,
            actor_id=current_user.id,
            event_type="evidence_attached",
            payload={"evidence_id": str(row.id), "stance": row.evidence_type},
        )
        await db.commit()
        return {"evidence_id": row.id, "version": decision.version}

    return await _run(operation())


@router.delete("/{decision_id}/evidence/{evidence_id}", status_code=204)
async def detach_evidence(
    decision_id: UUID,
    evidence_id: UUID,
    expected_version: int = Query(..., ge=1),
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    async def operation():
        decision = await _lock_manageable_decision(
            db,
            organization_id=org_id,
            decision_id=decision_id,
            user_id=current_user.id,
            role=_role(membership),
            expected_version=expected_version,
        )
        if decision.status != "open":
            raise DecisionConflict("只有待决定状态可以移除证据")
        result = await db.execute(
            select(DecisionEvidence)
            .where(
                DecisionEvidence.id == evidence_id,
                DecisionEvidence.decision_id == decision.id,
                DecisionEvidence.detached_at.is_(None),
            )
            .with_for_update()
        )
        row = result.scalar_one_or_none()
        if row is None:
            raise DecisionNotFound("证据不存在")
        row.detached_at = datetime.now(timezone.utc)
        row.detached_by = current_user.id
        decision.version += 1
        append_decision_event(
            db,
            decision=decision,
            actor_id=current_user.id,
            event_type="evidence_detached",
            payload={"evidence_id": str(row.id)},
        )
        await db.commit()
        return Response(status_code=204)

    return await _run(operation())


@router.post("/{decision_id}/assumptions", status_code=201)
async def create_assumption(
    decision_id: UUID,
    data: DecisionAssumptionCreateRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    async def operation():
        decision = await _lock_manageable_decision(
            db,
            organization_id=org_id,
            decision_id=decision_id,
            user_id=current_user.id,
            role=_role(membership),
            expected_version=data.expected_version,
        )
        row = await add_assumption(
            db, decision=decision, command=data, actor=current_user
        )
        decision.version += 1
        append_decision_event(
            db,
            decision=decision,
            actor_id=current_user.id,
            event_type="assumption_added",
            payload={"assumption_id": str(row.id), "kind": row.kind},
        )
        await db.commit()
        return {"assumption": _assumption_payload(row), "version": decision.version}

    return await _run(operation())


@router.put("/{decision_id}/assumptions/{assumption_id}")
async def update_assumption(
    decision_id: UUID,
    assumption_id: UUID,
    data: DecisionAssumptionResolveRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    async def operation():
        decision = await _lock_manageable_decision(
            db,
            organization_id=org_id,
            decision_id=decision_id,
            user_id=current_user.id,
            role=_role(membership),
            expected_version=data.expected_version,
        )
        row = await resolve_assumption(
            db,
            decision=decision,
            assumption_id=assumption_id,
            command=data,
            actor=current_user,
            membership=membership,
        )
        decision.version += 1
        append_decision_event(
            db,
            decision=decision,
            actor_id=current_user.id,
            event_type="assumption_resolved",
            payload={"assumption_id": str(row.id), "status": row.status},
        )
        await db.commit()
        return {"assumption": _assumption_payload(row), "version": decision.version}

    return await _run(operation())


def _option_command(data: DecisionOptionRequest) -> DecisionOptionCommand:
    return DecisionOptionCommand(
        title=data.title,
        description=data.description,
        pros=tuple(data.pros),
        cons=tuple(data.cons),
        cost_estimate=data.cost_estimate,
        risk_level=data.risk_level,
        reversibility=data.reversibility,
        expected_outcome=data.expected_outcome,
        tradeoffs=tuple(data.tradeoffs),
    )


@router.post("/{decision_id}/options", status_code=201)
async def create_option(
    decision_id: UUID,
    data: DecisionOptionRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    async def operation():
        decision = await _lock_manageable_decision(
            db,
            organization_id=org_id,
            decision_id=decision_id,
            user_id=current_user.id,
            role=_role(membership),
            expected_version=data.expected_version,
        )
        option = await add_option(
            db, decision=decision, command=_option_command(data), actor=current_user
        )
        await db.commit()
        return {"option": _option_payload(option), "version": decision.version}

    return await _run(operation())


@router.put("/{decision_id}/options/{option_id}")
async def edit_option(
    decision_id: UUID,
    option_id: UUID,
    data: DecisionOptionRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    async def operation():
        decision = await _lock_manageable_decision(
            db,
            organization_id=org_id,
            decision_id=decision_id,
            user_id=current_user.id,
            role=_role(membership),
            expected_version=data.expected_version,
        )
        option = await update_option(
            db,
            decision=decision,
            option_id=option_id,
            command=_option_command(data),
            actor=current_user,
        )
        await db.commit()
        return {"option": _option_payload(option), "version": decision.version}

    return await _run(operation())


@router.post("/{decision_id}/analysis", status_code=201)
async def analyze_decision(
    decision_id: UUID,
    data: DecisionAnalysisRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    async def operation():
        detail = await get_decision_detail(
            db,
            organization_id=org_id,
            decision_id=decision_id,
            user_id=current_user.id,
            role=_role(membership),
        )
        if detail is None:
            raise DecisionNotFound("决策不存在")
        decision = detail["decision"]
        if decision.version != data.expected_version:
            raise DecisionConflict("决策已更新，请刷新后重试")
        policy = await load_ai_execution_policy(db, org_id)
        analysis = await generate_decision_analysis(
            db,
            decision=decision,
            actor=current_user,
            membership=membership,
            execution_policy=policy,
        )
        return serialize_decision_analysis(
            analysis,
            current_version=decision.version,
            current_evidence_ids={str(value) for value in analysis.evidence_ids},
        )

    return await _run(operation())


@router.post("/{decision_id}/decide")
async def decide_now(
    decision_id: UUID,
    data: DecisionDecideRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    command = DecisionDecideCommand(
        organization_id=org_id,
        decision_id=decision_id,
        expected_version=data.expected_version,
        option_id=data.option_id,
        decision_text=data.decision,
        rationale=data.rationale,
        expected_outcome=data.expected_outcome,
        next_review_at=data.next_review_at,
        acknowledge_no_opposition=data.acknowledge_no_opposition,
        follow_ups=tuple(
            FollowUpCommand(item.title, item.owner_id, item.due_at)
            for item in data.follow_ups
        ),
        no_action_reason=data.no_action_reason,
    )
    decision = await _run(
        decide(db, command=command, actor=current_user, membership=membership)
    )
    return {"decision": _decision_payload(decision)}


@router.post("/{decision_id}/follow-ups/{follow_up_id}/complete")
async def mark_follow_up_complete(
    decision_id: UUID,
    follow_up_id: UUID,
    data: ExpectedVersionRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    follow_up = await _run(
        complete_follow_up(
            db,
            command=FollowUpCompleteCommand(
                organization_id=org_id,
                decision_id=decision_id,
                follow_up_id=follow_up_id,
                expected_version=data.expected_version,
            ),
            actor=current_user,
            membership=membership,
        )
    )
    return {"follow_up": _follow_up_payload(follow_up)}


@router.post("/{decision_id}/retrospectives", status_code=201)
async def create_retrospective(
    decision_id: UUID,
    data: DecisionRetrospectiveRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    review = await _run(
        record_retrospective(
            db,
            command=RetrospectiveCommand(
                organization_id=org_id,
                decision_id=decision_id,
                expected_version=data.expected_version,
                actual_outcome=data.actual_outcome,
                result=data.result,
                assumptions_confirmed=tuple(data.assumptions_confirmed),
                assumptions_refuted=tuple(data.assumptions_refuted),
                what_worked=data.what_worked,
                what_failed=data.what_failed,
                lessons_learned=data.lessons_learned,
                applicable_situation=data.applicable_situation,
                anti_pattern=data.anti_pattern,
                next_review_at=data.next_review_at,
            ),
            actor=current_user,
            membership=membership,
        )
    )
    return {"retrospective": _retrospective_payload(review)}


@router.post("/{decision_id}/archive")
async def archive(
    decision_id: UUID,
    data: ExpectedVersionRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    decision = await _run(
        archive_decision(
            db,
            command=DecisionArchiveCommand(
                organization_id=org_id,
                decision_id=decision_id,
                expected_version=data.expected_version,
            ),
            actor=current_user,
            membership=membership,
        )
    )
    return {"decision": _decision_payload(decision)}
