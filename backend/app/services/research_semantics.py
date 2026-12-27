"""Bounded, evidence-indexed arithmetic and action-input graph invariants.

Source interpretation is an independently audited model responsibility. This
module proves arithmetic/graph consequences, not natural-language entailment.
No persistence, model calls, guessed dates/timezones, or historical upgrades.
"""
from __future__ import annotations

from copy import deepcopy
from itertools import combinations
from datetime import date, datetime, timezone
import re
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.services.ai_grounding import GroundingError
from app.services.evidence_claim_audit import evidence_span_catalog

_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_RANGE = re.compile(r"(?<!\d)(\d{2}:\d{2})\s*[-–—~至]\s*(\d{2}:\d{2})(?!\d)")
_ZONE = re.compile(r"(?<![A-Za-z0-9_:+/-])(?:[A-Za-z_]+/[A-Za-z_]+(?:/[A-Za-z_]+)?|UTC(?:[+-](?:[01]\d|2[0-3]):[0-5]\d)?)(?![A-Za-z0-9_:+/-])")
_UNKNOWN = "时间交集未知：日期、时区或跨日范围不明确。"


class _StrictContract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _IntervalInput(_StrictContract):
    span_id: str = Field(min_length=1)
    range_index: int = Field(ge=0)


class _IntervalOverlap(_StrictContract):
    claim_id: str = Field(pattern=r"^I[1-9]\d*$")
    kind: Literal["interval_overlap"]
    inputs: list[_IntervalInput] = Field(min_length=2)


class _EvidenceDerivation(_StrictContract):
    claim_id: str = Field(pattern=r"^I[1-9]\d*$")
    kind: Literal["source_statement", "conditional_risk"]
    evidence_ref_ids: list[str] = Field(min_length=1)


class _DeadlineDependency(_StrictContract):
    claim_id: str = Field(pattern=r"^I[1-9]\d*$")
    kind: Literal["deadline_dependency"]
    certainty: Literal["conditional"]
    evidence_ref_ids: list[str] = Field(min_length=1)


class _ActionContract(_StrictContract):
    """一个A只产生一个可验收输出；产出评估输入与消费该输入的决策应分成不同A。"""
    action_id: str = Field(pattern=r"^A[1-9]\d*$")
    requires_constraint_ids: list[str]
    resolves_constraint_ids: list[str]
    evidence_ref_ids: list[str] = Field(min_length=1)


class _SemanticContract(_StrictContract):
    version: Literal[1]
    temporal_derivations: list[Annotated[
        _IntervalOverlap | _EvidenceDerivation | _DeadlineDependency,
        Field(discriminator="kind"),
    ]]
    action_contracts: list[_ActionContract]


class SemanticContractError(GroundingError):
    """Bounded, server-generated schema/coverage repair details without inputs."""
    def __init__(self, issues, expected):
        self.feedback = {
            "issues": [item[:240] for item in issues[:12]],
            "issue_count": len(issues),
            "omitted_issue_count": max(0, len(issues) - 12),
            "expected_inference_ids": expected["inference"][:64],
            "expected_action_ids": expected["action"][:64],
            "expected_inference_count": len(expected["inference"]),
            "expected_action_count": len(expected["action"]),
        }
        super().__init__("invalid_semantics:" + " | ".join(self.feedback["issues"]))


def _validate_contract_schema(report):
    contract = report["semantic_contract"]
    expected = {
        "inference": [f"I{i}" for i in range(1, len(report.get("inferences") or []) + 1)],
        "action": [f"A{i}" for i in range(1, len(report.get("recommended_actions") or []) + 1)],
    }
    issues = []
    try:
        _SemanticContract.model_validate(contract)
    except ValidationError as exc:
        safe_path_parts = {"version", "temporal_derivations", "action_contracts", "claim_id", "action_id", "kind", "inputs", "span_id", "range_index", "evidence_ref_ids", "certainty", "requires_constraint_ids", "resolves_constraint_ids", "interval_overlap", "source_statement", "conditional_risk", "deadline_dependency"}
        for error in exc.errors(include_input=False, include_url=False):
            path = ".".join(str(part) if isinstance(part, int) or part in safe_path_parts else "unexpected_field" for part in error["loc"])
            hint = ":required=conditional" if error["loc"] and error["loc"][-1] == "certainty" else ""
            issues.append(f"semantic_contract.{path}:{error['type']}{hint}")
    # Schema and exact identity coverage are collected together, so the only
    # repair sees missing I2/I3 as well as the malformed I1 discriminated shape.
    if isinstance(contract, dict):
        for kind, field, id_field in (("inference", "temporal_derivations", "claim_id"), ("action", "action_contracts", "action_id")):
            items = contract.get(field)
            if not isinstance(items, list):
                continue
            ids = [item.get(id_field) for item in items if isinstance(item, dict) and isinstance(item.get(id_field), str)]
            missing = [value for value in expected[kind] if value not in ids]
            if missing:
                issues.append(f"{kind}_coverage:missing:" + ",".join(missing[:32]))
            if len(ids) != len(set(ids)):
                issues.append(f"{kind}_coverage:duplicate_ids")
            if set(ids) - set(expected[kind]):
                issues.append(f"{kind}_coverage:unknown_ids")
    if issues:
        raise SemanticContractError(issues, expected)


def _fail(reason):
    raise GroundingError("invalid_semantics:" + reason)


def _ids(value, allowed, name, *, nonempty=False):
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        _fail(name + ":array_required")
    if len(value) != len(set(value)) or set(value) - set(allowed) or (nonempty and not value):
        _fail(name + ":unknown_duplicate_or_empty")
    return value


def _shape(value, required):
    if not isinstance(value, dict) or set(value) != set(required):
        _fail("schema")


def constraint_ids(report):
    return [f"C{i}" for i in range(1, 1 + sum(len(report.get(k) or []) for k in ("conflicts", "inferences", "missing_information")))]


def temporal_source_catalog(evidence):
    """Index literal ranges within exact spans; ambiguous context stays unknown."""
    result = []
    for span in evidence_span_catalog(evidence):
        dates = _DATE.findall(span["text"])
        zones = _ZONE.findall(span["text"])
        for index, match in enumerate(_RANGE.finditer(span["text"])):
            entry = {"span_id": span["id"], "range_index": index,
                     "literal_start": match.start(), "literal_end": match.end(),
                     "literal": match.group(), "date": None, "timezone": None,
                     "start": None, "end": None}
            try:
                if len(dates) != 1 or len(zones) != 1:
                    raise ValueError("ambiguous_context")
                day = date.fromisoformat(dates[0])
                zone = zones[0]
                # Fixed UTC offsets and IANA names must actually be valid.
                tz = (datetime.fromisoformat("2000-01-01T00:00:00" + zone[3:]).tzinfo
                      if zone.startswith("UTC+") or zone.startswith("UTC-")
                      else timezone.utc if zone == "UTC" else ZoneInfo(zone))
                start, end = [datetime.fromisoformat(f"{day}T{value}:00") for value in match.groups()]
                if end <= start:
                    raise ValueError("cross_midnight")
                # DST folds and gaps are ambiguous, even with an IANA name.
                for value in (start, end):
                    if value.replace(tzinfo=tz, fold=0).utcoffset() != value.replace(tzinfo=tz, fold=1).utcoffset():
                        raise ValueError("ambiguous_local_time")
                entry.update(date=day.isoformat(), timezone=zone, start=match[1], end=match[2])
            except (ValueError, ZoneInfoNotFoundError):
                pass
            result.append(entry)
    return result


def _overlap(inputs, ranges, allowed_spans):
    if not isinstance(inputs, list) or len(inputs) < 2:
        _fail("interval_inputs")
    chosen = []
    for item in inputs:
        _shape(item, ("span_id", "range_index"))
        if not isinstance(item["span_id"], str) or type(item["range_index"]) is not int:
            _fail("interval_reference")
        key = (item["span_id"], item["range_index"])
        if key not in ranges or item["span_id"] not in allowed_spans:
            _fail("interval_reference")
        chosen.append(ranges[key])
    if len({(x["span_id"], x["range_index"]) for x in chosen}) != len(chosen):
        _fail("duplicate_interval")
    if any(x["date"] is None for x in chosen) or len({x["timezone"] for x in chosen}) != 1:
        return {"status": "unknown", "statement": _UNKNOWN}
    if len({x["date"] for x in chosen}) != 1:
        return {"status": "none", "statement": "所选时间区间没有重叠。"}
    start, end = max(x["start"] for x in chosen), min(x["end"] for x in chosen)
    if start >= end:
        return {"status": "none", "statement": "所选时间区间没有重叠。"}
    return {"status": "positive", "statement": f"时间交集：{chosen[0]['date']} {start}–{end}（{chosen[0]['timezone']}）。"}


def validate_research_semantics(report, evidence, *, positive_overlap_claim_ids=frozenset()):
    """Require exact versioned proof coverage and normalize server-owned claims."""
    normalized = deepcopy(report)
    contract = normalized.get("semantic_contract")
    if contract is None:
        _fail("re_research_required:semantic_contract_missing")
    _validate_contract_schema(normalized)
    _shape(contract, ("version", "temporal_derivations", "action_contracts"))
    if type(contract["version"]) is not int or contract["version"] != 1:
        _fail("version")
    spans = {x["id"]: x for x in evidence_span_catalog(evidence)}
    ranges = {(x["span_id"], x["range_index"]): x for x in temporal_source_catalog(evidence)}
    derivations = contract["temporal_derivations"]
    actions = contract["action_contracts"]
    if not isinstance(derivations, list) or not isinstance(actions, list):
        _fail("schema")
    expected = {f"I{i}": item for i, item in enumerate(normalized.get("inferences") or [], 1)}
    seen = []
    for derivation in derivations:
        if not isinstance(derivation, dict) or not isinstance(derivation.get("claim_id"), str):
            _fail("derivation_schema")
        claim_id = derivation["claim_id"]
        if claim_id not in expected or claim_id in seen:
            _fail("inference_coverage")
        seen.append(claim_id)
        claim = expected[claim_id]
        allowed_spans = {k for k, v in spans.items() if v["citation_id"] in claim["basis_citation_ids"]}
        kind = derivation.get("kind")
        if kind == "interval_overlap":
            _shape(derivation, ("claim_id", "kind", "inputs"))
            overlap = _overlap(derivation["inputs"], ranges, allowed_spans)
            if claim_id in positive_overlap_claim_ids and overlap["status"] != "positive":
                _fail("coordinate_requires_positive_verified_overlap")
            claim["statement"] = overlap["statement"]
        elif kind in ("source_statement", "conditional_risk", "deadline_dependency"):
            required = ["claim_id", "kind", "evidence_ref_ids"]
            if kind == "deadline_dependency":
                required.append("certainty")
                if derivation.get("certainty") != "conditional":
                    _fail("deadline_conditional_required; direct hard constraints belong in source_statement")
            _shape(derivation, required)
            _ids(derivation["evidence_ref_ids"], allowed_spans, "derivation_refs", nonempty=True)
            if kind == "deadline_dependency":
                claim["statement"] = "若所引前提成立，相关期限可能受影响；仅凭日期先后不能断定必然延期。"
        else:
            _fail("derivation_kind")
    if set(seen) != set(expected):
        _fail("inference_coverage")
    expected_actions = {f"A{i}": item for i, item in enumerate(normalized.get("recommended_actions") or [], 1)}
    seen = []
    for action in actions:
        _shape(action, ("action_id", "requires_constraint_ids", "resolves_constraint_ids", "evidence_ref_ids"))
        action_id = action["action_id"]
        if not isinstance(action_id, str) or action_id not in expected_actions or action_id in seen:
            _fail("action_coverage")
        seen.append(action_id)
        for field in ("requires_constraint_ids", "resolves_constraint_ids"):
            _ids(action[field], constraint_ids(normalized), field)
        if set(action["requires_constraint_ids"]) & set(action["resolves_constraint_ids"]):
            _fail("self_requirement")
        allowed = {k for k, v in spans.items() if v["citation_id"] in expected_actions[action_id]["basis_citation_ids"]}
        _ids(action["evidence_ref_ids"], allowed, "action_refs", nonempty=True)
    if set(seen) != set(expected_actions):
        _fail("action_coverage")
    return normalized


def derive_task_relationships(report, tasks, evidence):
    """Derive exact graph from audited action inputs; never infer from titles."""
    report = validate_research_semantics(report, evidence)
    actions = {x["action_id"]: x for x in report["semantic_contract"]["action_contracts"]}
    graph, requires, covered, action_ids_by_task = {}, {}, set(), {}
    for task in tasks:
        key = task.get("key")
        if not isinstance(key, str) or not key or key in graph:
            _fail("task_key")
        ids = _ids(task.get("research_action_ids"), actions, "task_actions", nonempty=True)
        action_ids_by_task[key] = sorted(ids)
        covered.update(ids)
        resolves = set().union(*(set(actions[x]["resolves_constraint_ids"]) for x in ids))
        requires[key] = set().union(*(set(actions[x]["requires_constraint_ids"]) for x in ids))
        graph[key] = {"dependencies": [], "addresses_constraint_ids": sorted(resolves), "blocked_by_constraint_ids": []}
    if covered != set(actions):
        _fail("action_coverage")
    for key, required in requires.items():
        for constraint in sorted(required):
            providers = [k for k, v in graph.items() if constraint in v["addresses_constraint_ids"]]
            if key in providers:
                _fail("self_requirement")
            if len(providers) > 1:
                _fail("ambiguous_provider")
            field = "dependencies" if providers else "blocked_by_constraint_ids"
            graph[key][field].extend(providers or [constraint])
        graph[key]["dependencies"] = sorted(set(graph[key]["dependencies"]))
    visiting, visited = set(), set()
    def visit(key):
        if key in visiting:
            _fail("dependency_cycle")
        if key in visited:
            return
        visiting.add(key)
        for dependency in graph[key]["dependencies"]:
            visit(dependency)
        visiting.remove(key)
        visited.add(key)
    for key in graph:
        visit(key)
    resolved = {c for item in graph.values() for c in item["addresses_constraint_ids"]}
    return {"tasks": graph, "action_ids_by_task": action_ids_by_task,
            "unresolved_constraint_ids": [c for c in constraint_ids(report) if c not in resolved]}


def semantic_generation_contract(evidence):
    """Complete compact examples and server calculations, inside the call cap."""
    spans = evidence_span_catalog(evidence)
    catalog = temporal_source_catalog(evidence)
    ranges = {(x["span_id"], x["range_index"]): x for x in catalog}
    calculations = []
    # Preview all pairs only for a small catalog. Above this threshold preserve
    # every indexed literal but compute only model-selected inputs before audit.
    # Never materialize an unbounded quadratic list before the complete-call cap.
    pair_count = len(catalog) * (len(catalog) - 1) // 2
    preview_pairs = combinations(catalog, 2) if pair_count <= 6 else ()
    for left, right in preview_pairs:
        inputs = [{k: x[k] for k in ("span_id", "range_index")} for x in (left, right)]
        calculations.append({"inputs": inputs, "statement": _overlap(inputs, ranges, {x["id"] for x in spans})["statement"]})
    return {
        "rules": "semantic_contract必填。version=1。每个I编号恰好一个derivation，每个A编号恰好一个action_contract。A按recommended_actions从1编号；C依次为conflicts、inferences、missing_information从1连续编号。requires只列执行该行动必须先取得的输入，resolves列该行动可解决的约束；未知负责人不自动阻塞内部评估，决策不能省略所需评估输入。所有映射及分类独立对原文审计。时间交集从literal_ranges选择inputs；若有server_calculations则采用其statement，否则statement写服务器待计算，程序在审计前按选中范围生成结果。不得自行推算或在其他字段断言未计算的交集；歧义保留未知。deadline_dependency只接受conditional；有原文明示硬约束时直接引用在findings或source_statement，禁止把日期先后升级为必然因果。不要把本例编号当作实际事实。",
        "source_span_index": spans,
        "literal_ranges": catalog,
        "server_calculations": calculations,
        "calculation_mode": "all_pairs_preview" if pair_count <= 6 else "selected_inputs_before_audit",
        "response_schema": _SemanticContract.model_json_schema(),
        "coverage_rule": "若报告有N个inferences，则temporal_derivations必须恰好N项，claim_id依次I1到IN，任何kind都必须覆盖；M个recommended_actions对应恰好M个action_contracts，action_id依次A1到AM。interval_overlap必须inputs且禁止evidence_ref_ids；其他kind必须evidence_ref_ids且禁止inputs。",
    }
