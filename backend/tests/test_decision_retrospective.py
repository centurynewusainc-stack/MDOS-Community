from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4


class DecisionRetrospectiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.services.decision_retrospective import RetrospectiveCommand

        self.organization_id = uuid4()
        self.user = SimpleNamespace(id=uuid4())
        self.membership = SimpleNamespace(
            organization_id=self.organization_id,
            user_id=self.user.id,
            role="member",
        )
        self.decision = SimpleNamespace(
            id=uuid4(),
            organization_id=self.organization_id,
            created_by=self.user.id,
            visibility="private",
            allowed_user_ids=[],
            status="decided",
            version=2,
            expected_outcome="四周内获得十位客户反馈",
            next_review_at=datetime.now(timezone.utc),
        )
        self.first = RetrospectiveCommand(
            organization_id=self.organization_id,
            decision_id=self.decision.id,
            expected_version=2,
            actual_outcome="获得十二位客户反馈，其中九位愿意继续使用",
            result="better",
            assumptions_confirmed=(uuid4(),),
            assumptions_refuted=(),
            what_worked="小范围试点降低了沟通成本",
            what_failed="邀请邮件转化偏低",
            lessons_learned="高管工具应先验证高频决策场景",
            applicable_situation="推出新的企业知识产品时",
            anti_pattern="先堆功能再找场景",
            next_review_at=datetime.now(timezone.utc) + timedelta(days=30),
        )
        self.second = RetrospectiveCommand(
            **{
                **vars(self.first),
                "expected_version": 3,
                "actual_outcome": "付费转化达到目标，但团队使用率仍不均衡",
                "result": "as_expected",
                "lessons_learned": "必须同时跟踪付费与持续使用",
            }
        )

    def _db(self):
        db = AsyncMock()
        db.add = MagicMock()
        return db

    async def test_repeated_reviews_append_without_overwriting_history(self):
        from app.models.decision import (
            DecisionLessonCandidate,
            DecisionRetrospective,
        )
        from app.services.decision_retrospective import record_retrospective

        db = self._db()
        with patch(
            "app.services.decision_retrospective._lock_manageable_decision",
            AsyncMock(return_value=self.decision),
        ), patch(
            "app.services.decision_retrospective._apply_assumption_outcomes",
            AsyncMock(return_value=None),
        ):
            first = await record_retrospective(
                db,
                command=self.first,
                actor=self.user,
                membership=self.membership,
            )
            second = await record_retrospective(
                db,
                command=self.second,
                actor=self.user,
                membership=self.membership,
            )

        self.assertNotEqual(first.id, second.id)
        added = [call.args[0] for call in db.add.call_args_list]
        self.assertEqual(
            sum(isinstance(item, DecisionRetrospective) for item in added), 2
        )
        self.assertEqual(
            sum(isinstance(item, DecisionLessonCandidate) for item in added), 2
        )
        self.assertEqual(self.decision.status, "retrospected")
        self.assertEqual(self.decision.version, 4)
        db.commit.assert_awaited()
        self.assertEqual(db.commit.await_count, 2)

    async def test_review_creates_candidate_not_formal_memory(self):
        from app.models.decision import DecisionLessonCandidate
        from app.models.memory import Memory
        from app.services.decision_retrospective import record_retrospective

        db = self._db()
        with patch(
            "app.services.decision_retrospective._lock_manageable_decision",
            AsyncMock(return_value=self.decision),
        ), patch(
            "app.services.decision_retrospective._apply_assumption_outcomes",
            AsyncMock(return_value=None),
        ):
            review = await record_retrospective(
                db,
                command=self.first,
                actor=self.user,
                membership=self.membership,
            )

        added = [call.args[0] for call in db.add.call_args_list]
        candidates = [
            item for item in added if isinstance(item, DecisionLessonCandidate)
        ]
        self.assertEqual(len(candidates), 1)
        self.assertFalse(any(isinstance(item, Memory) for item in added))
        self.assertEqual(candidates[0].retrospective_id, review.id)

    async def test_review_records_assumption_outcomes_and_safe_event(self):
        from app.models.decision import DecisionEvent
        from app.services.decision_retrospective import record_retrospective

        db = self._db()
        with patch(
            "app.services.decision_retrospective._lock_manageable_decision",
            AsyncMock(return_value=self.decision),
        ), patch(
            "app.services.decision_retrospective._apply_assumption_outcomes",
            AsyncMock(return_value=None),
        ):
            review = await record_retrospective(
                db,
                command=self.first,
                actor=self.user,
                membership=self.membership,
            )

        self.assertEqual(review.assumptions_confirmed, [str(value) for value in self.first.assumptions_confirmed])
        self.assertEqual(review.assumptions_refuted, [])
        events = [
            call.args[0]
            for call in db.add.call_args_list
            if isinstance(call.args[0], DecisionEvent)
        ]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_type, "retrospected")
        self.assertNotIn(self.first.lessons_learned, str(events[0].payload))

    async def test_first_review_flush_failure_rolls_back_transaction(self):
        from app.services.decision_retrospective import record_retrospective

        db = self._db()
        db.flush.side_effect = RuntimeError("synthetic flush failure")
        with patch(
            "app.services.decision_retrospective._lock_manageable_decision",
            AsyncMock(return_value=self.decision),
        ), patch(
            "app.services.decision_retrospective._apply_assumption_outcomes",
            AsyncMock(return_value=None),
        ):
            with self.assertRaises(RuntimeError):
                await record_retrospective(
                    db,
                    command=self.first,
                    actor=self.user,
                    membership=self.membership,
                )
        db.rollback.assert_awaited_once()
        db.commit.assert_not_awaited()

    def test_candidate_serialization_labels_boundary(self):
        from app.services.decision_retrospective import serialize_lesson_candidate

        candidate = SimpleNamespace(
            id=uuid4(),
            decision_id=self.decision.id,
            retrospective_id=uuid4(),
            lesson="经验",
            applicable_situation="场景",
            anti_pattern="反模式",
            created_at=datetime.now(timezone.utc),
        )
        payload = serialize_lesson_candidate(candidate)
        self.assertEqual(payload["artifact_type"], "decision_lesson_candidate")
        self.assertFalse(payload["is_memory"])


if __name__ == "__main__":
    unittest.main()
