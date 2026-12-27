from __future__ import annotations

import unittest
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from sqlalchemy.exc import IntegrityError


class DecisionConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_expected_version_mismatch_fails_before_mutation(self):
        from app.services.decision_lifecycle import (
            DecisionConflict,
            _lock_manageable_decision,
        )

        organization_id = uuid4()
        user_id = uuid4()
        decision = SimpleNamespace(
            version=7,
            created_by=user_id,
            visibility="private",
            allowed_user_ids=[],
        )
        result = MagicMock()
        result.scalar_one_or_none.return_value = decision
        db = AsyncMock()
        db.execute.return_value = result

        with self.assertRaises(DecisionConflict):
            await _lock_manageable_decision(
                db,
                organization_id=organization_id,
                decision_id=uuid4(),
                user_id=user_id,
                role="member",
                expected_version=6,
            )

        db.flush.assert_not_awaited()
        db.commit.assert_not_awaited()

    async def test_commit_failure_rolls_back_atomic_decision(self):
        from app.services.decision_lifecycle import (
            DecisionDecideCommand,
            FollowUpCommand,
            decide,
        )

        organization_id = uuid4()
        user = SimpleNamespace(id=uuid4(), full_name="用户")
        membership = SimpleNamespace(
            organization_id=organization_id, user_id=user.id, role="member"
        )
        decision = SimpleNamespace(
            id=uuid4(), organization_id=organization_id, status="open", version=1,
            decision=None, decision_maker=None, selected_option_id=None,
            decision_rationale=None, decided_by=None, expected_outcome=None,
            next_review_at=None, decided_at=None,
        )
        options = [
            SimpleNamespace(id=uuid4(), is_selected=False, selection_reason=None),
            SimpleNamespace(id=uuid4(), is_selected=False, selection_reason=None),
        ]
        command = DecisionDecideCommand(
            organization_id=organization_id,
            decision_id=decision.id,
            expected_version=1,
            option_id=options[0].id,
            decision_text="决定",
            rationale="充分理由",
            expected_outcome="预期结果",
            next_review_at=datetime.now(timezone.utc) + timedelta(days=30),
            acknowledge_no_opposition=True,
            follow_ups=(FollowUpCommand("跟进", user.id, None),),
            no_action_reason=None,
        )
        db = AsyncMock()
        db.add = MagicMock()
        db.commit.side_effect = IntegrityError("commit", {}, Exception("fk"))
        current = [
            SimpleNamespace(
                current=True, row=SimpleNamespace(evidence_type="support")
            )
        ]

        with patch(
            "app.services.decision_lifecycle._lock_manageable_decision",
            AsyncMock(return_value=decision),
        ), patch(
            "app.services.decision_lifecycle._load_options_for_update",
            AsyncMock(return_value=options),
        ), patch(
            "app.services.decision_lifecycle._load_all_current_decision_evidence",
            AsyncMock(return_value=current),
        ), patch(
            "app.services.decision_lifecycle._load_assumptions_for_update",
            AsyncMock(return_value=[]),
        ), patch(
            "app.services.decision_lifecycle._validate_follow_up_owners",
            AsyncMock(return_value=None),
        ):
            with self.assertRaises(IntegrityError):
                await decide(
                    db, command=command, actor=user, membership=membership
                )

        db.commit.assert_awaited_once()
        db.rollback.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
