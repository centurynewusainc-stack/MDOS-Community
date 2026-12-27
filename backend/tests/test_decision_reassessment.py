from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from pydantic import ValidationError


class DecisionReassessmentTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 8, 26, 8, 0, tzinfo=timezone.utc)

    def test_due_and_refuted_assumptions_require_reassessment(self):
        from app.services.decision_reassessment import decision_reassessment

        reasons = decision_reassessment(
            evidence_states=[],
            assumptions=[
                SimpleNamespace(
                    kind="assumption",
                    status="open",
                    review_due_at=self.now - timedelta(seconds=1),
                ),
                SimpleNamespace(
                    kind="assumption",
                    status="refuted",
                    review_due_at=None,
                ),
            ],
            follow_ups=[],
            next_review_at=None,
            now=self.now,
        )

        self.assertEqual(reasons, ["assumption_due", "assumption_refuted"])

    def test_reasons_are_closed_deterministic_and_deduplicated(self):
        from app.services.decision_reassessment import decision_reassessment

        reasons = decision_reassessment(
            evidence_states=[
                SimpleNamespace(
                    current=False,
                    invalidation_reason="evidence_stale",
                    has_current_conflict=True,
                ),
                SimpleNamespace(
                    current=False,
                    invalidation_reason="evidence_revoked",
                    has_current_conflict=False,
                ),
                SimpleNamespace(
                    current=False,
                    invalidation_reason="evidence_stale",
                    has_current_conflict=False,
                ),
            ],
            assumptions=[],
            follow_ups=[
                SimpleNamespace(
                    status="pending", due_at=self.now - timedelta(days=1)
                ),
                SimpleNamespace(
                    status="pending", due_at=self.now - timedelta(hours=1)
                ),
            ],
            next_review_at=self.now - timedelta(seconds=1),
            now=self.now,
        )

        self.assertEqual(
            reasons,
            [
                "evidence_revoked",
                "evidence_stale",
                "review_overdue",
                "follow_up_overdue",
                "new_conflicting_evidence",
            ],
        )

    def test_exact_deadline_is_overdue_and_completed_followup_is_not(self):
        from app.services.decision_reassessment import decision_reassessment

        reasons = decision_reassessment(
            evidence_states=[],
            assumptions=[],
            follow_ups=[
                SimpleNamespace(status="completed", due_at=self.now),
                SimpleNamespace(status="pending", due_at=self.now),
            ],
            next_review_at=self.now,
            now=self.now,
        )

        self.assertEqual(reasons, ["review_overdue", "follow_up_overdue"])

    def test_read_time_reassessment_does_not_mutate_inputs(self):
        from app.services.decision_reassessment import decision_reassessment

        assumption = SimpleNamespace(
            kind="unknown", status="open", review_due_at=self.now
        )
        follow_up = SimpleNamespace(status="pending", due_at=self.now)
        before = (vars(assumption).copy(), vars(follow_up).copy())

        decision_reassessment(
            evidence_states=[],
            assumptions=[assumption],
            follow_ups=[follow_up],
            next_review_at=None,
            now=self.now,
        )

        self.assertEqual(vars(assumption), before[0])
        self.assertEqual(vars(follow_up), before[1])

    def test_only_current_accessible_conflict_marks_attached_evidence(self):
        from app.services.decision_evidence import (
            DecisionEvidenceState,
            apply_current_conflict_contexts,
        )

        memory_id = uuid4()
        state = DecisionEvidenceState(
            row=SimpleNamespace(),
            current=True,
            invalidation_reason=None,
            source=SimpleNamespace(),
            memory=SimpleNamespace(id=memory_id),
            document=SimpleNamespace(),
        )
        contexts = {
            memory_id: {
                "conflicts": [
                    {"evidence": [{"is_current": False}]},
                    {"evidence": [{"is_current": True}]},
                ]
            }
        }

        marked = apply_current_conflict_contexts([state], contexts)

        self.assertFalse(state.has_current_conflict)
        self.assertTrue(marked[0].has_current_conflict)

    def test_assumption_schemas_are_closed_and_bounded(self):
        from app.schemas.decision import (
            DecisionAssumptionCreateRequest,
            DecisionAssumptionResolveRequest,
        )

        request = DecisionAssumptionCreateRequest(
            kind="unknown",
            content="尚未获得客户续约概率",
            review_due_at=self.now,
            expected_version=1,
        )
        self.assertEqual(request.kind, "unknown")
        with self.assertRaises(ValidationError):
            DecisionAssumptionCreateRequest(
                kind="fact", content="伪装成事实", review_due_at=None, expected_version=1
            )
        with self.assertRaises(ValidationError):
            DecisionAssumptionCreateRequest(
                kind="assumption", content="有效内容", expected_version=1, forged=True
            )
        with self.assertRaises(ValidationError):
            DecisionAssumptionResolveRequest(status="open", expected_version=1)
        resolved = DecisionAssumptionResolveRequest(
            status="confirmed", resolution_evidence_id=uuid4(), expected_version=1
        )
        self.assertEqual(resolved.status, "confirmed")


class DecisionAssumptionMutationTests(unittest.IsolatedAsyncioTestCase):
    async def test_add_assumption_normalizes_content_without_committing(self):
        from app.services.decision_evidence import add_assumption

        actor = SimpleNamespace(id=uuid4())
        decision = SimpleNamespace(id=uuid4(), status="open")
        command = SimpleNamespace(
            kind="assumption",
            content="  企业客户会接受年度订阅  ",
            review_due_at=None,
        )
        db = AsyncMock()
        db.add = MagicMock()

        row = await add_assumption(
            db, decision=decision, command=command, actor=actor
        )

        self.assertEqual(row.content, "企业客户会接受年度订阅")
        self.assertEqual(row.status, "open")
        self.assertEqual(row.created_by, actor.id)
        db.add.assert_called_once_with(row)
        db.flush.assert_awaited_once()
        db.commit.assert_not_awaited()

    async def test_resolve_assumption_scopes_row_to_decision(self):
        from app.models.decision import DecisionAssumption
        from app.services.decision_evidence import resolve_assumption

        actor = SimpleNamespace(id=uuid4())
        decision = SimpleNamespace(id=uuid4(), status="decided")
        row = DecisionAssumption(
            id=uuid4(),
            decision_id=decision.id,
            kind="unknown",
            content="客户预算是否已批准",
            status="open",
            created_by=actor.id,
        )
        result = MagicMock()
        result.scalar_one_or_none.return_value = row
        db = AsyncMock()
        db.execute.return_value = result
        evidence_id = uuid4()

        resolved = await resolve_assumption(
            db,
            decision=decision,
            assumption_id=row.id,
            command=SimpleNamespace(
                status="confirmed", resolution_evidence_id=None
            ),
            actor=actor,
            membership=SimpleNamespace(role="member"),
        )

        self.assertIs(resolved, row)
        self.assertEqual(row.status, "confirmed")
        self.assertIsNone(row.resolution_evidence_id)
        self.assertEqual(row.resolved_by, actor.id)
        self.assertIsNotNone(row.resolved_at)
        db.flush.assert_awaited_once()
        db.commit.assert_not_awaited()

    async def test_resolve_assumption_rejects_evidence_from_another_decision(self):
        from app.models.decision import DecisionAssumption
        from app.services.decision_evidence import (
            DecisionEvidenceUnavailable,
            resolve_assumption,
        )

        actor = SimpleNamespace(id=uuid4())
        organization_id = uuid4()
        decision = SimpleNamespace(
            id=uuid4(), organization_id=organization_id, status="decided"
        )
        row = DecisionAssumption(
            id=uuid4(),
            decision_id=decision.id,
            kind="assumption",
            content="需要核对",
            status="open",
            created_by=actor.id,
        )
        assumption_result = MagicMock()
        assumption_result.scalar_one_or_none.return_value = row
        evidence_result = MagicMock()
        evidence_result.scalar_one_or_none.return_value = None
        db = AsyncMock()
        db.execute.side_effect = [assumption_result, evidence_result]

        with self.assertRaises(DecisionEvidenceUnavailable):
            await resolve_assumption(
                db,
                decision=decision,
                assumption_id=row.id,
                command=SimpleNamespace(
                    status="confirmed", resolution_evidence_id=uuid4()
                ),
                actor=actor,
                membership=SimpleNamespace(role="member"),
            )
        self.assertEqual(row.status, "open")
        db.flush.assert_not_awaited()


class DecisionReassessmentPaginationTests(unittest.IsolatedAsyncioTestCase):
    async def test_reassessment_filter_scans_in_bounded_batches_until_page_is_full(self):
        from app.services.decision_service import DecisionListEntry, list_decisions

        first_batch = [SimpleNamespace(id=uuid4()) for _ in range(100)]
        second_batch = [SimpleNamespace(id=uuid4())]

        class FakeStream:
            async def partitions(self, size):
                self.partition_size = size
                yield first_batch
                yield second_batch

            async def close(self):
                self.closed = True

        stream = FakeStream()
        db = AsyncMock()
        db.stream_scalars.return_value = stream
        non_matches = [DecisionListEntry(item, ()) for item in first_batch]
        match = DecisionListEntry(second_batch[0], ("evidence_revoked",))

        with patch(
            "app.services.decision_service._decision_list_entries",
            AsyncMock(side_effect=[non_matches, [match]]),
        ):
            result = await list_decisions(
                db,
                organization_id=uuid4(),
                user_id=uuid4(),
                role="member",
                needs_reassessment=True,
                limit=1,
            )

        self.assertEqual(result, [match])
        db.stream_scalars.assert_awaited_once()
        self.assertEqual(stream.partition_size, 100)
        self.assertTrue(stream.closed)


if __name__ == "__main__":
    unittest.main()
