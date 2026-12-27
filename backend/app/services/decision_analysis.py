"""Explicit, policy-gated AI analysis that never selects a final option."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Mapping

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.decision import (
    Decision,
    DecisionAnalysis,
    DecisionAssumption,
    DecisionEvidence,
    DecisionOption,
)
from app.schemas.decision import DecisionAnalysisPayload
from app.services.ai_policy import (
    AIExecutionDisabled,
    AIExecutionPolicy,
    AIProviderRequestFailed,
    effective_content_policy,
    effective_document_content_policies,
    require_cloud_export_allowed,
)
from app.services.ai_service import AIService
from app.services.decision_access import can_manage_decision
from app.services.decision_evidence import (
    DecisionEvidenceState,
    load_decision_evidence_states,
)
from app.services.decision_lifecycle import (
    DecisionConflict,
    DecisionGateError,
    _role,
    _validate_membership,
    append_decision_event,
)


class AIProviderResponseInvalid(ValueError):
    pass


DecisionAnalysisProvider = Callable[..., Awaitable[Mapping[str, Any]]]


SYSTEM_PROMPT = """你是 MDOS 的决策分析助手。只基于提供的当前证据分析各方案。
你必须区分已验证证据、用户假设和未知信息；给出方案权衡、最强反方观点和缺失信息。
你不能选择最终方案，不能输出 selected_option、selected_option_id、decision、final_decision 或 recommendation 字段。
所有事实性结论必须引用输入中明确给出的 evidence_id。只返回严格 JSON。"""


async def default_decision_analysis_provider(
    *, prompt: str, execution_policy: AIExecutionPolicy
) -> Mapping[str, Any]:
    """Construct the concrete AI client only after the caller passes policy gates."""

    response = await AIService().chat(
        messages=[{"role": "user", "content": prompt}],
        system_prompt=SYSTEM_PROMPT,
        temperature=0.1,
        execution_policy=execution_policy,
    )
    try:
        payload = json.loads(response["content"])
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise AIProviderResponseInvalid("AI 返回内容不是有效 JSON") from exc
    if not isinstance(payload, dict):
        raise AIProviderResponseInvalid("AI 返回内容必须是对象")
    return {
        **payload,
        "provider": execution_policy.mode,
        "model": response.get("model") or execution_policy.model or "unknown",
    }

async def _load_analysis_context(
    db: AsyncSession,
    *,
    decision: Decision,
    actor: Any,
    membership: Any,
) -> tuple[
    tuple[DecisionEvidenceState, ...],
    list[DecisionOption],
    list[DecisionAssumption],
]:
    evidence_result = await db.execute(
        select(DecisionEvidence)
        .where(
            DecisionEvidence.decision_id == decision.id,
            DecisionEvidence.detached_at.is_(None),
        )
        .order_by(DecisionEvidence.created_at, DecisionEvidence.id)
    )
    evidence = await load_decision_evidence_states(
        db,
        rows=tuple(evidence_result.scalars().all()),
        organization_id=decision.organization_id,
        user_id=actor.id,
        role=_role(membership),
    )
    options_result = await db.execute(
        select(DecisionOption)
        .where(DecisionOption.decision_id == decision.id)
        .order_by(DecisionOption.created_at, DecisionOption.id)
    )
    assumptions_result = await db.execute(
        select(DecisionAssumption)
        .where(DecisionAssumption.decision_id == decision.id)
        .order_by(DecisionAssumption.created_at, DecisionAssumption.id)
    )
    return (
        evidence,
        list(options_result.scalars().all()),
        list(assumptions_result.scalars().all()),
    )


def _bounded(value: Any, length: int) -> str:
    return str(value or "")[:length]


def _build_prompt(
    *,
    decision: Any,
    evidence: list[DecisionEvidenceState],
    options: list[Any],
    assumptions: list[Any],
) -> str:
    context = {
        "decision": {
            "title": _bounded(decision.title, 500),
            "question": _bounded(decision.question, 2000),
            "context": _bounded(decision.context, 3000),
        },
        "verified_evidence": [
            {
                "evidence_id": str(state.row.id),
                "stance": state.row.evidence_type,
                "title": _bounded(state.memory.title, 500),
                "statement": _bounded(state.memory.content, 1500),
                "source_quote": _bounded(state.source.source_quote, 1000),
            }
            for state in evidence[:50]
        ],
        "assumptions_and_unknowns": [
            {
                "id": str(item.id),
                "kind": item.kind,
                "status": item.status,
                "content": _bounded(item.content, 1000),
            }
            for item in assumptions[:50]
        ],
        "options": [
            {
                "option_id": str(item.id),
                "title": _bounded(item.title, 500),
                "description": _bounded(item.description, 1500),
                "pros": list(item.pros or [])[:20],
                "cons": list(item.cons or [])[:20],
                "cost_estimate": _bounded(item.cost_estimate, 500),
                "risk_level": item.risk_level,
                "reversibility": item.reversibility,
                "expected_outcome": _bounded(item.expected_outcome, 1000),
                "tradeoffs": list(item.tradeoffs or [])[:20],
            }
            for item in options[:20]
        ],
    }
    return json.dumps(context, ensure_ascii=False, separators=(",", ":"))


def _validate_provider_response(
    response: Mapping[str, Any],
    *,
    allowed_evidence_ids: set,
    allowed_option_ids: set,
) -> tuple[DecisionAnalysisPayload, str, str]:
    raw = dict(response)
    provider_name = _bounded(raw.pop("provider", "unknown"), 100) or "unknown"
    model_name = _bounded(raw.pop("model", "unknown"), 200) or "unknown"
    try:
        payload = DecisionAnalysisPayload.model_validate(raw)
    except ValidationError as exc:
        raise AIProviderResponseInvalid("AI 分析结构无效") from exc
    citation_ids = set(payload.citation_ids)
    if not citation_ids.issubset(allowed_evidence_ids):
        raise AIProviderResponseInvalid("AI 分析引用了未提供的证据")
    option_ids = [item.option_id for item in payload.option_tradeoffs]
    if len(option_ids) != len(set(option_ids)) or not set(option_ids).issubset(
        allowed_option_ids
    ):
        raise AIProviderResponseInvalid("AI 分析引用了未知或重复的方案")
    return payload, provider_name, model_name


async def generate_decision_analysis(
    db: AsyncSession,
    *,
    decision: Decision,
    actor: Any,
    membership: Any,
    execution_policy: AIExecutionPolicy,
    provider: DecisionAnalysisProvider = default_decision_analysis_provider,
) -> DecisionAnalysis:
    """Run only on explicit invocation; never invoked by a read or mutation."""

    _validate_membership(
        organization_id=decision.organization_id,
        actor=actor,
        membership=membership,
    )
    if not can_manage_decision(decision, actor.id, _role(membership)):
        raise DecisionConflict("决策不存在")
    if decision.status == "archived":
        raise DecisionConflict("已归档决策不能生成新分析")
    if execution_policy.mode == "disabled":
        raise AIExecutionDisabled("AI 功能已禁用")

    decision_id = decision.id
    organization_id = decision.organization_id
    starting_version = int(decision.version)
    actor_id = actor.id
    role = _role(membership)

    raw_evidence, options, assumptions = await _load_analysis_context(
        db, decision=decision, actor=actor, membership=membership
    )
    evidence = [state for state in raw_evidence if state.current]
    if not evidence:
        raise DecisionGateError(["verified_evidence_required"])
    input_evidence_ids = {state.row.id for state in evidence}
    if len(options) < 2:
        raise DecisionGateError(["two_options_required"])

    documents = list(
        {state.document.id: state.document for state in evidence if state.document}.values()
    )
    policies = await effective_document_content_policies(db, documents)
    strictest = effective_content_policy(*policies.values())
    require_cloud_export_allowed(strictest, mode=execution_policy)

    prompt = _build_prompt(
        decision=decision,
        evidence=evidence,
        options=options,
        assumptions=assumptions,
    )
    try:
        response = await provider(prompt=prompt, execution_policy=execution_policy)
    except (AIProviderResponseInvalid, AIProviderRequestFailed):
        raise
    except Exception as exc:
        raise AIProviderRequestFailed("AI 决策分析请求失败") from exc
    payload, provider_name, model_name = _validate_provider_response(
        response,
        allowed_evidence_ids={state.row.id for state in evidence},
        allowed_option_ids={item.id for item in options},
    )

    # The provider call can be slow. Re-lock the decision and rebuild the full
    # evidence ACL/freshness view before persisting any derived text.
    db.expire_all()
    locked_result = await db.execute(
        select(Decision)
        .where(Decision.id == decision_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    locked_decision = locked_result.scalar_one_or_none()
    if locked_decision is None or locked_decision.version != starting_version:
        raise DecisionConflict("决策已更新，请重新生成分析")
    actor_snapshot = SimpleNamespace(id=actor_id)
    membership_snapshot = SimpleNamespace(
        organization_id=organization_id,
        user_id=actor_id,
        role=role,
    )
    revalidated, _, _ = await _load_analysis_context(
        db,
        decision=locked_decision,
        actor=actor_snapshot,
        membership=membership_snapshot,
    )
    revalidated_ids = {state.row.id for state in revalidated if state.current}
    if not input_evidence_ids.issubset(revalidated_ids):
        raise DecisionConflict("分析期间证据访问权或版本已变化，请重新生成")
    if not set(payload.citation_ids).issubset(revalidated_ids):
        raise DecisionConflict("分析引用的证据已失效，请重新生成")

    analysis = DecisionAnalysis(
        decision_id=decision_id,
        decision_version=starting_version,
        execution_mode=execution_policy.mode,
        provider=provider_name,
        model=model_name,
        evidence_summary=payload.evidence_summary,
        option_tradeoffs=[
            item.model_dump(mode="json") for item in payload.option_tradeoffs
        ],
        counterargument=payload.counterargument,
        missing_information=payload.missing_information,
        citation_ids=[str(value) for value in payload.citation_ids],
        evidence_ids=[str(value) for value in sorted(input_evidence_ids, key=str)],
        created_by=actor_id,
    )
    db.add(analysis)
    append_decision_event(
        db,
        decision=locked_decision,
        actor_id=actor_id,
        event_type="analysis_generated",
        payload={
            "execution_mode": execution_policy.mode,
            "provider": provider_name,
            "model": model_name,
            "citation_count": len(payload.citation_ids),
        },
    )
    try:
        await db.flush()
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return analysis


def serialize_decision_analysis(
    analysis: DecisionAnalysis,
    *,
    current_version: int,
    current_evidence_ids: set[UUID] | set[str],
) -> dict[str, Any]:
    trusted_ids = {str(value) for value in current_evidence_ids}
    required_ids = {str(value) for value in (analysis.evidence_ids or [])}
    evidence_invalid = not required_ids or not required_ids.issubset(trusted_ids)
    stale = analysis.decision_version != current_version or evidence_invalid
    if evidence_invalid:
        return {
            "id": analysis.id,
            "decision_version": analysis.decision_version,
            "stale": True,
            "redacted": True,
            "execution_mode": analysis.execution_mode,
            "provider": analysis.provider,
            "model": analysis.model,
            "evidence_summary": "分析依据已不可访问或已过期",
            "option_tradeoffs": [],
            "counterargument": "",
            "missing_information": [],
            "citation_ids": [],
            "created_at": analysis.created_at,
        }
    return {
        "id": analysis.id,
        "decision_version": analysis.decision_version,
        "stale": stale,
        "redacted": False,
        "execution_mode": analysis.execution_mode,
        "provider": analysis.provider,
        "model": analysis.model,
        "evidence_summary": analysis.evidence_summary,
        "option_tradeoffs": analysis.option_tradeoffs,
        "counterargument": analysis.counterargument,
        "missing_information": analysis.missing_information,
        "citation_ids": analysis.citation_ids,
        "created_at": analysis.created_at,
    }
