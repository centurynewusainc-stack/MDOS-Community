"""Model-only inline research transport, lifted into canonical audited reports.

Never call this adapter to load historical/persisted reports. It attaches each
proof to its generated item, assigns canonical identities, and then runs the
unchanged report/semantic validators before any independent evidence audit.
"""
from __future__ import annotations

import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.services.ai_grounding import (
    GroundingError, ResearchConflict,
    ResearchInference, ResearchReportPayload, parse_and_validate_research_report,
)
from app.services.evidence_claim_audit import evidence_span_catalog
from app.services.research_semantics import validate_research_semantics


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _IntervalInput(_Strict):
    span_id: str = Field(min_length=1)
    range_index: int = Field(ge=0)


class _Overlap(_Strict):
    kind: Literal["interval_overlap"]
    inputs: list[_IntervalInput] = Field(min_length=2)


class _EvidenceDerivation(_Strict):
    kind: Literal["source_statement", "conditional_risk"]
    evidence_ref_ids: list[str] = Field(min_length=1)


class _Deadline(_Strict):
    kind: Literal["deadline_dependency"]
    evidence_ref_ids: list[str] = Field(min_length=1)
    certainty: Literal["conditional"] = "conditional"


class _Operation(_Strict):
    kind: Literal["obtain_information", "coordinate", "decide_or_execute", "execute"]
    target: Annotated[str, Field(pattern=r"^(?:[XIM][1-9]\d*|S[1-9]\d*:[1-9]\d*)$", description="单一输出目标。obtain_information只能选M；coordinate只能选X或已验证的时间交集I；decide_or_execute只能选风险I；execute选择一条原文要求的span id并逐字保留执行目的。目标不能是requires。")]
    requires: list[Annotated[str, Field(pattern=r"^[XIM][1-9]\d*$")]]
    evidence_ref_ids: list[str] = Field(min_length=1)


class _Finding(_Strict):
    span_ids: list[str] = Field(min_length=1, description="选择已有原文片段id；服务器逐字生成事实及父来源。不得提供statement或改写事实。")


class _Conflict(ResearchConflict, _Strict):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Inference(ResearchInference, _Strict):
    model_config = ConfigDict(extra="forbid", strict=True)
    derivation: Annotated[_Overlap | _EvidenceDerivation | _Deadline, Field(discriminator="kind")]


class _Action(_Strict):
    operation: _Operation


class InlineResearchReport(_Strict):
    conclusion: str = Field(min_length=1)
    conclusion_citation_ids: list[str] = Field(min_length=1)
    findings: list[_Finding] = Field(min_length=1)
    conflicts: list[_Conflict]
    inferences: list[_Inference]
    missing_information: list[str]
    recommended_actions: list[_Action] = Field(description="每项只产生一个可验收输出；生产前置输入与消费输入的行动必须拆开。")


class ResearchGenerationError(GroundingError):
    def __init__(self, issues: list[str]):
        self.feedback = {"issues": [item[:240] for item in issues[:12]],
                         "issue_count": len(issues), "omitted_issue_count": max(0, len(issues) - 12)}
        super().__init__("invalid_generation:" + " | ".join(self.feedback["issues"]))


def _parse_object(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ResearchGenerationError(["duplicate_json_key"])
            result[key] = value
        return result
    try:
        result = json.loads(text, object_pairs_hook=pairs)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ResearchGenerationError(["json_object_required"]) from exc
    if not isinstance(result, dict):
        raise ResearchGenerationError(["json_object_required"])
    return result


def _schema_feedback(exc: ValidationError) -> ResearchGenerationError:
    safe_fields = {"conclusion", "conclusion_citation_ids", "findings", "conflicts", "inferences", "missing_information", "recommended_actions", "statement", "description", "citation_ids", "basis_citation_ids", "uncertainty", "action", "derivation", "operation", "target", "span_ids", "requires", "kind", "inputs", "span_id", "range_index", "evidence_ref_ids", "certainty", "source_statement", "conditional_risk", "deadline_dependency", "interval_overlap"}
    issues = []
    for error in exc.errors(include_input=False, include_url=False):
        path = ".".join(str(part) if isinstance(part, int) or part in safe_fields else "unexpected_field" for part in error["loc"])
        issues.append(f"{path}:{error['type']}")
    return ResearchGenerationError(issues)


def parse_research_generation(raw: str, evidence: list[dict]) -> ResearchReportPayload:
    """Normalize model transport only; never infer meaning or upgrade stored data."""
    value = _parse_object(raw)
    spans = {item["id"]: item for item in evidence_span_catalog(evidence)}
    sources = {item["citation_id"] for item in spans.values()}
    # Historical readers use the canonical parser directly, never this adapter.
    # Accepting canonical model output here would bypass extractive facts/targets.
    if "semantic_contract" in value:
        raise ResearchGenerationError(["active_generation_requires_extractive_findings_and_operations"])
    try:
        value = InlineResearchReport.model_validate(value).model_dump(mode="json")
    except ValidationError as exc:
        raise _schema_feedback(exc) from exc

    issues = []
    def citation_ids(items, path):
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            issues.append(path + ":citation_array_required")
            return items
        normalized = []
        for item in items:
            parent = item if item in sources else spans.get(item, {}).get("citation_id")
            if parent is None:
                issues.append(path + ":unknown_source_or_span")
            elif parent not in normalized:
                normalized.append(parent)
        return normalized

    for index, item in enumerate(value["findings"]):
        refs = item.pop("span_ids")
        if len(refs) != len(set(refs)) or any(ref not in spans for ref in refs):
            issues.append(f"findings.{index}.span_ids:unique_known_spans_required")
            continue
        # Newline separates extracts; it cannot invent a causal conjunction.
        item.update(statement="\n".join(spans[ref]["text"] for ref in refs),
                    citation_ids=list(dict.fromkeys(spans[ref]["citation_id"] for ref in refs)))
    value["conclusion_citation_ids"] = citation_ids(value.get("conclusion_citation_ids"), "conclusion_citation_ids")
    for field, citation_field in (("conflicts", "citation_ids"), ("inferences", "basis_citation_ids")):
        items = value.get(field) or []
        if not isinstance(items, list):
            issues.append(field + ":array_required")
            continue
        for index, item in enumerate(items):
            if isinstance(item, dict):
                item[citation_field] = citation_ids(item.get(citation_field), f"{field}.{index}.{citation_field}")
    alias_to_c = {}
    for prefix, field in (("X", "conflicts"), ("I", "inferences"), ("M", "missing_information")):
        for index, item in enumerate(value[field], 1):
            alias = f"{prefix}{index}"
            alias_to_c[alias] = f"C{len(alias_to_c) + 1}"
    derivations = [{"claim_id":f"I{index}", **item.pop("derivation")} for index, item in enumerate(value["inferences"], 1)]
    kinds = {item["claim_id"]:item["kind"] for item in derivations}
    actions, operations = [], []
    for index, item in enumerate(value["recommended_actions"]):
        operation = item.pop("operation")
        operations.append(operation)
        target, kind = operation["target"], operation["kind"]
        path = f"recommended_actions.{index}.operation"
        if (kind != "execute" and target not in alias_to_c) or any(ref not in alias_to_c for ref in operation["requires"]):
            issues.append(path + ":constraint_ref_out_of_range")
        if target in operation["requires"]:
            issues.append(path + ":own_target_prerequisite")
        valid_target = (
            kind == "obtain_information" and target.startswith("M")
            or kind == "coordinate" and (target.startswith("X") or kinds.get(target) == "interval_overlap")
            or kind == "decide_or_execute" and kinds.get(target) in {"conditional_risk", "deadline_dependency"}
            or kind == "execute" and target in spans and target in operation["evidence_ref_ids"]
        )
        if not valid_target:
            issues.append(path + ":invalid_target_kind")
        refs = operation["evidence_ref_ids"]
        if any(ref not in spans for ref in refs):
            issues.append(path + ".evidence_ref_ids:known_original_spans_required")
        item.update(action="待服务端生成", basis_citation_ids=list(dict.fromkeys(spans[ref]["citation_id"] for ref in refs if ref in spans)))
        actions.append({"action_id":f"A{index + 1}", "evidence_ref_ids":refs,
                        "requires_constraint_ids":[alias_to_c[ref] for ref in operation["requires"] if ref in alias_to_c],
                        "resolves_constraint_ids":[alias_to_c[target]] if target in alias_to_c else []})
    value["semantic_contract"] = {"version": 1, "temporal_derivations": derivations, "action_contracts": actions}
    if issues:
        raise ResearchGenerationError(issues)
    parsed = parse_and_validate_research_report(json.dumps(value, ensure_ascii=False), sources)
    normalized = validate_research_semantics(parsed.model_dump(mode="json"), evidence,
        positive_overlap_claim_ids={op["target"] for op in operations if op["kind"] == "coordinate" and op["target"].startswith("I")})
    # Materialize purpose only after temporal targets have been computed/verified.
    for item, operation in zip(normalized["recommended_actions"], operations):
        target, kind = operation["target"], operation["kind"]
        if kind == "execute":
            item["action"] = "执行以下原文要求并记录结果：" + spans[target]["text"]
            continue
        index = int(target[1:]) - 1
        text = (normalized["missing_information"][index] if target.startswith("M") else
                normalized["conflicts"][index]["description"] if target.startswith("X") else
                normalized["inferences"][index]["statement"])
        prefix = {"obtain_information":"取得并记录以下信息的核实结果：", "coordinate":"制定并记录以下冲突的协调方案：", "decide_or_execute":"根据前置输入形成以下风险的处置决定："}[kind]
        item["action"] = prefix + text
    return ResearchReportPayload.model_validate(normalized)


def research_generation_schema() -> dict:
    """Active generation has no free-fact/operation compatibility bypass."""
    return InlineResearchReport.model_json_schema()
