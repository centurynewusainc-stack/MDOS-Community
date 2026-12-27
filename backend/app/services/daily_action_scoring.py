"""Pure deterministic Stage C scoring and explainable feedback rules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from app.services.daily_action_candidates import DailyActionCandidate


@dataclass(frozen=True)
class FeedbackState:
    status: str
    action_date: date | None = None
    postponed_until: datetime | None = None
    category: str | None = None
    type_feedback_counts: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class DailyActionScore:
    final_score: float
    components: dict[str, float]
    reasons: tuple[str, ...]
    advisory_confidence: float
    suppression_reason: str | None = None


_TYPE_SCORES = {
    "risk": 25.0,
    "decision": 22.0,
    "action": 20.0,
    "deadline": 18.0,
    "waiting_reply": 16.0,
    "goal_deviation": 16.0,
    "opportunity": 15.0,
    "stale_project": 12.0,
}


def _deadline_component(deadline: datetime | None, today: date) -> tuple[float, str]:
    if deadline is None:
        return 5.0, "No explicit deadline; kept as a low deadline signal"
    days = (deadline.date() - today).days
    if days <= 0:
        return 40.0, "Deadline is due or overdue"
    if days <= 3:
        return 35.0, "Deadline is within 3 days"
    if days <= 7:
        return 25.0, "Deadline is within 7 days"
    if days <= 14:
        return 15.0, "Deadline is within 14 days"
    return 5.0, "Deadline is more than 14 days away"


def _feedback_effect(
    feedback: FeedbackState | None,
    today: date,
    as_of: datetime,
) -> tuple[float, str | None, str | None]:
    if feedback is None:
        return 0.0, None, None
    if feedback.status == "completed":
        return 0.0, "completed_no_repeat", "Completed suggestions do not repeat"
    if feedback.status == "postponed" and feedback.postponed_until:
        value = feedback.postponed_until
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        if value > as_of:
            return 0.0, "postponed_until_due", "Postponed until the selected date"
    if feedback.status == "dismissed" and feedback.action_date == today:
        return 0.0, "dismissed_today", "Dismissed suggestions stay hidden today"

    type_counts = feedback.type_feedback_counts
    same_type_count = max(0, type_counts.get("not_relevant", 0)) + max(
        0, type_counts.get("wrong_priority", 0)
    )
    if same_type_count:
        adjustment = max(
            -20.0,
            -5.0 * max(0, type_counts.get("not_relevant", 0))
            - 3.0 * max(0, type_counts.get("wrong_priority", 0)),
        )
        return (
            adjustment,
            None,
            f"{same_type_count} same-type feedback signals apply a bounded adjustment",
        )

    adjustments = {
        "wrong_priority": (-10.0, "Feedback marked this as wrong priority"),
        "not_relevant": (-15.0, "Feedback marked this as not relevant"),
        "already_handled": (-20.0, "Feedback marked this as already handled"),
        "other": (-5.0, "Prior dismissal applies a small visible adjustment"),
    }
    adjustment, reason = adjustments.get(feedback.category, (0.0, None))
    return adjustment, None, reason


def score_daily_action(
    candidate: DailyActionCandidate,
    *,
    today: date,
    feedback: FeedbackState | None = None,
    as_of: datetime | None = None,
) -> DailyActionScore:
    deadline, deadline_reason = _deadline_component(candidate.deadline, today)
    type_score = _TYPE_SCORES.get(candidate.action_type, 10.0)
    context_score = min(
        15.0,
        (8.0 if candidate.related_project else 0.0)
        + (7.0 if candidate.related_goal else 0.0),
    )
    risk_score = (
        12.0
        if candidate.is_conflict
        else 15.0
        if candidate.action_type == "risk"
        else 8.0
        if candidate.action_type == "opportunity"
        else 0.0
    )
    evaluation_time = as_of or datetime.combine(
        today, datetime.min.time(), tzinfo=timezone.utc
    )
    if evaluation_time.tzinfo is None:
        evaluation_time = evaluation_time.replace(tzinfo=timezone.utc)
    feedback_score, suppression_reason, feedback_reason = _feedback_effect(
        feedback, today, evaluation_time
    )
    components = {
        "deadline": deadline,
        "type": type_score,
        "context": context_score,
        "risk": risk_score,
        "feedback": feedback_score,
    }
    reasons = [
        deadline_reason,
        f"Action type contributes {type_score:g} points",
    ]
    if context_score:
        reasons.append("Related project or goal increases relevance")
    if candidate.is_conflict:
        reasons.append("Conflicting confirmed evidence requires user judgment")
    elif risk_score:
        reasons.append("Risk or opportunity signal is visible in the score")
    if feedback_reason:
        reasons.append(feedback_reason)
    return DailyActionScore(
        final_score=max(0.0, min(100.0, sum(components.values()))),
        components=components,
        reasons=tuple(reasons),
        advisory_confidence=max(0.0, min(1.0, candidate.provider_confidence)),
        suppression_reason=suppression_reason,
    )
