"""Pure grounding contracts for chat answers and internal research reports."""

from __future__ import annotations

import json
import re
from typing import Iterable

from pydantic import BaseModel, Field, ValidationError, field_validator


_CITATION_PATTERN = re.compile(r"\[(S\d+)\]")
_INSUFFICIENT_MARKERS = (
    "现有文档不足以判断",
    "现有资料不足以判断",
    "证据不足",
    "资料不足",
    "insufficient evidence",
    "not enough evidence",
)


class GroundingError(ValueError):
    """Raised when model output cannot be safely tied to allowed evidence."""


class ResearchFinding(BaseModel):
    statement: str = Field(min_length=1)
    citation_ids: list[str] = Field(min_length=1)


class ResearchConflict(BaseModel):
    description: str = Field(min_length=1)
    citation_ids: list[str] = Field(min_length=2)

    @field_validator("citation_ids")
    @classmethod
    def require_distinct_sources(cls, citation_ids: list[str]) -> list[str]:
        if len(set(citation_ids)) < 2:
            raise ValueError("A conflict requires at least two distinct citation IDs")
        return citation_ids


class ResearchInference(BaseModel):
    statement: str = Field(min_length=1)
    basis_citation_ids: list[str] = Field(min_length=1)
    uncertainty: str = Field(min_length=1)


class ResearchAction(BaseModel):
    action: str = Field(min_length=1)
    basis_citation_ids: list[str] = Field(min_length=1)


class ResearchReportPayload(BaseModel):
    conclusion: str = Field(min_length=1)
    conclusion_citation_ids: list[str] = Field(min_length=1)
    findings: list[ResearchFinding] = Field(min_length=1)
    conflicts: list[ResearchConflict] = Field(default_factory=list)
    inferences: list[ResearchInference] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    recommended_actions: list[ResearchAction] = Field(default_factory=list)
    # Optional only for historical parsing/rendering. Active pipelines require it.
    semantic_contract: dict | None = None


def extract_citation_ids(content: str) -> list[str]:
    """Return citation identifiers once each, preserving first-seen order."""

    return list(dict.fromkeys(_CITATION_PATTERN.findall(content or "")))


def _declares_insufficient_evidence(content: str) -> bool:
    normalized = (content or "").casefold()
    return any(marker.casefold() in normalized for marker in _INSUFFICIENT_MARKERS)


def _ensure_allowed(citation_ids: Iterable[str], allowed_ids: set[str]) -> None:
    unknown = sorted(set(citation_ids) - allowed_ids)
    if unknown:
        raise GroundingError(f"unknown_citation:{','.join(unknown)}")


def validate_chat_grounding(
    content: str,
    *,
    allowed_ids: set[str],
    evidence_available: bool,
) -> list[str]:
    """Validate the minimum enforceable grounding contract for free-form chat."""

    if not (content or "").strip():
        raise GroundingError("empty_answer")
    citation_ids = extract_citation_ids(content)
    _ensure_allowed(citation_ids, allowed_ids)
    if not evidence_available and not _declares_insufficient_evidence(content):
        raise GroundingError("insufficient_evidence_required")
    if evidence_available and not citation_ids and not _declares_insufficient_evidence(content):
        raise GroundingError("citation_required")
    return citation_ids


def _json_object(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise GroundingError("invalid_report:json_object_required")
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise GroundingError("invalid_report:invalid_json") from exc
    if not isinstance(value, dict):
        raise GroundingError("invalid_report:object_required")
    return value


def research_report_citation_ids(report: ResearchReportPayload) -> list[str]:
    """Return every report citation once, in report order."""

    values: list[str] = list(report.conclusion_citation_ids)
    for finding in report.findings:
        values.extend(finding.citation_ids)
    for conflict in report.conflicts:
        values.extend(conflict.citation_ids)
    for inference in report.inferences:
        values.extend(inference.basis_citation_ids)
    for action in report.recommended_actions:
        values.extend(action.basis_citation_ids)
    return list(dict.fromkeys(values))


def parse_and_validate_research_report(
    raw: str,
    allowed_ids: set[str],
) -> ResearchReportPayload:
    """Parse a strict report and reject any claim that escapes allowed evidence."""

    try:
        report = ResearchReportPayload.model_validate(_json_object(raw))
    except ValidationError as exc:
        raise GroundingError("invalid_report:schema") from exc
    citation_ids = research_report_citation_ids(report)
    _ensure_allowed(citation_ids, allowed_ids)
    return report


def _citations(citation_ids: list[str]) -> str:
    return " ".join(f"[{citation_id}]" for citation_id in citation_ids)


def render_research_report(report: ResearchReportPayload) -> str:
    """Render validated structured research without collapsing facts into inference."""

    sections = [
        "## 结论",
        f"{report.conclusion} {_citations(report.conclusion_citation_ids)}".strip(),
        "## 文档事实",
        *(
            f"- {item.statement} {_citations(item.citation_ids)}".strip()
            for item in report.findings
        ),
    ]
    if report.conflicts:
        sections.extend(
            [
                "## 证据冲突",
                *(
                    f"- {item.description} {_citations(item.citation_ids)}".strip()
                    for item in report.conflicts
                ),
            ]
        )
    sections.extend(
        [
            "## 推断与不确定性",
            *(
                f"- {item.statement} {_citations(item.basis_citation_ids)}"
                f"（不确定性：{item.uncertainty}）"
                for item in report.inferences
            ),
            "## 信息缺口",
            *(f"- {item}" for item in report.missing_information),
            "## 建议行动",
            *(
                f"- {item.action} {_citations(item.basis_citation_ids)}".strip()
                for item in report.recommended_actions
            ),
        ]
    )
    if not report.inferences:
        sections.insert(sections.index("## 信息缺口"), "- 暂无需要单独声明的推断")
    if not report.missing_information:
        sections.insert(sections.index("## 建议行动"), "- 暂未识别到关键缺口")
    if not report.recommended_actions:
        sections.append("- 暂无有充分证据支持的行动建议")
    return "\n\n".join(sections)
