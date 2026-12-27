"""Pure, read-time decision reassessment derivation."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable


REASSESSMENT_REASON_ORDER = (
    "evidence_revoked",
    "evidence_stale",
    "assumption_due",
    "assumption_refuted",
    "review_overdue",
    "follow_up_overdue",
    "new_conflicting_evidence",
)


def _is_due(value: datetime | None, now: datetime) -> bool:
    return value is not None and value <= now


def decision_reassessment(
    *,
    evidence_states: Iterable[Any],
    assumptions: Iterable[Any],
    follow_ups: Iterable[Any],
    next_review_at: datetime | None,
    now: datetime,
) -> list[str]:
    """Derive closed reasons without mutating rows or writing audit state."""

    reasons: set[str] = set()
    for state in evidence_states:
        if not getattr(state, "current", False):
            reason = getattr(state, "invalidation_reason", None)
            if reason in {"evidence_revoked", "evidence_stale"}:
                reasons.add(reason)
            elif reason == "legacy_unverified":
                reasons.add("evidence_revoked")
        if getattr(state, "has_current_conflict", False):
            reasons.add("new_conflicting_evidence")

    for assumption in assumptions:
        status = getattr(assumption, "status", None)
        if status == "open" and _is_due(
            getattr(assumption, "review_due_at", None), now
        ):
            reasons.add("assumption_due")
        if status == "refuted":
            reasons.add("assumption_refuted")

    if _is_due(next_review_at, now):
        reasons.add("review_overdue")
    if any(
        getattr(item, "status", None) == "pending"
        and _is_due(getattr(item, "due_at", None), now)
        for item in follow_ups
    ):
        reasons.add("follow_up_overdue")

    return [reason for reason in REASSESSMENT_REASON_ORDER if reason in reasons]
