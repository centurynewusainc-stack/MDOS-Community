"""Strict, source-bound contracts for AI-generated executable task plans."""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class TaskPlanningError(ValueError):
    """Raised when a model task plan cannot be safely used as candidates."""


class TaskPlanItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    objective: str = Field(min_length=1, max_length=1000)
    next_step: str = Field(min_length=1, max_length=1000)
    suggested_owner: str | None = Field(default=None, max_length=255)
    due_date: date | None = None
    estimated_minutes: int | None = Field(default=None, ge=1, le=10080)
    dependencies: list[str] = Field(default_factory=list, max_length=10)
    acceptance_criteria: list[str] = Field(min_length=1, max_length=10)
    risk: str | None = Field(default=None, max_length=1000)
    source_quote: str = Field(min_length=1, max_length=1000)
    uncertainty: str | None = Field(default=None, max_length=1000)
    priority: Literal["P0", "P1", "P2"] = "P1"
    tags: list[str] = Field(default_factory=list, max_length=10)


class TaskPlanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=2000)
    tasks: list[TaskPlanItem] = Field(default_factory=list, max_length=6)


def _json_object(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise TaskPlanningError("invalid_plan:json_object_required")
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise TaskPlanningError("invalid_plan:invalid_json") from exc
    if not isinstance(value, dict):
        raise TaskPlanningError("invalid_plan:object_required")
    return value


def parse_and_validate_task_plan(raw: str, source_content: str) -> TaskPlanPayload:
    """Parse a strict task plan and bind every task to an exact source quote."""

    try:
        plan = TaskPlanPayload.model_validate(_json_object(raw))
    except ValidationError as exc:
        raise TaskPlanningError("invalid_plan:schema") from exc

    keys = [item.key for item in plan.tasks]
    if len(keys) != len(set(keys)):
        raise TaskPlanningError("invalid_plan:duplicate_task_key")
    known_keys = set(keys)
    for item in plan.tasks:
        if len(item.source_quote.strip()) < 4 or item.source_quote not in source_content:
            raise TaskPlanningError(f"invalid_plan:source_quote:{item.key}")
        if any(not criterion.strip() for criterion in item.acceptance_criteria):
            raise TaskPlanningError(f"invalid_plan:acceptance_criteria:{item.key}")
        if len(item.dependencies) != len(set(item.dependencies)):
            raise TaskPlanningError(f"invalid_plan:duplicate_dependency:{item.key}")
        for dependency in item.dependencies:
            if dependency == item.key or dependency not in known_keys:
                raise TaskPlanningError(
                    f"invalid_plan:unknown_dependency:{item.key}:{dependency}"
                )

    dependencies_by_key = {item.key: item.dependencies for item in plan.tasks}
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(key: str) -> None:
        if key in visiting:
            raise TaskPlanningError(f"invalid_plan:circular_dependency:{key}")
        if key in visited:
            return
        visiting.add(key)
        for dependency in dependencies_by_key[key]:
            visit(dependency)
        visiting.remove(key)
        visited.add(key)

    for key in keys:
        visit(key)
    return plan


def build_task_candidates(plan: TaskPlanPayload, *, evidence: dict) -> list[dict]:
    """Map validated model keys to server-generated candidate identifiers."""

    id_by_key = {item.key: str(uuid4()) for item in plan.tasks}
    candidates: list[dict] = []
    for item in plan.tasks:
        item_evidence = dict(evidence)
        item_evidence["source_quote"] = item.source_quote
        candidates.append(
            {
                "id": id_by_key[item.key],
                "status": "candidate",
                "title": item.title,
                "description": item.description,
                "priority": item.priority,
                "tags": list(item.tags),
                "objective": item.objective,
                "next_step": item.next_step,
                "suggested_owner": item.suggested_owner,
                "due_date": item.due_date.isoformat() if item.due_date else None,
                "estimated_minutes": item.estimated_minutes,
                "dependency_candidate_ids": [
                    id_by_key[key] for key in item.dependencies
                ],
                "acceptance_criteria": list(item.acceptance_criteria),
                "risk": item.risk,
                "uncertainty": item.uncertainty,
                "evidence": item_evidence,
            }
        )
    return candidates


def render_task_description(
    candidate: dict,
    *,
    dependency_titles: dict[str, str],
) -> str:
    """Render structured planning data into the existing editable description."""

    sections: list[str] = []
    if candidate.get("description"):
        sections.append(str(candidate["description"]).strip())
    sections.extend(
        [
            f"## 目标\n{candidate['objective']}",
            f"## 下一步\n{candidate['next_step']}",
        ]
    )
    if candidate.get("suggested_owner"):
        sections.append(
            "## 建议负责人\n"
            f"{candidate['suggested_owner']}（仅为建议，尚未自动分配）"
        )
    if candidate.get("estimated_minutes"):
        sections.append(f"## 预计工时\n{candidate['estimated_minutes']} 分钟")
    dependency_names = [
        dependency_titles[item]
        for item in candidate.get("dependency_candidate_ids") or []
        if item in dependency_titles
    ]
    if dependency_names:
        sections.append("## 前置任务\n" + "\n".join(f"- {name}" for name in dependency_names))
    criteria = candidate.get("acceptance_criteria") or []
    sections.append("## 验收标准\n" + "\n".join(f"- [ ] {item}" for item in criteria))
    if candidate.get("risk"):
        sections.append(f"## 风险\n{candidate['risk']}")
    if candidate.get("uncertainty"):
        sections.append(f"## 不确定项\n{candidate['uncertainty']}")
    quote = str((candidate.get("evidence") or {}).get("source_quote") or "").strip()
    if quote:
        sections.append("## 原文依据\n" + "\n".join(f"> {line}" for line in quote.splitlines()))
    return "\n\n".join(sections)
