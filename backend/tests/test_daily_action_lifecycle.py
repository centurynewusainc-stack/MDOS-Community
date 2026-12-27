from datetime import date, datetime, timedelta, timezone
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class DailyActionLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def _action(self, *, status="pending"):
        from app.models.daily_action import DailyAction

        return DailyAction(
            id=uuid4(),
            organization_id=uuid4(),
            user_id=uuid4(),
            action_type="risk",
            title="Original title",
            description="Original description",
            source_key="c" * 64,
            urgency_score=20,
            importance_score=30,
            risk_score=15,
            final_score=65,
            action_date=date(2026, 8, 26),
            status=status,
        )

    def _current_state(self):
        from app.services.daily_action_evidence import ActionEvidenceState

        return ActionEvidenceState(
            items=(), expected_count=1, current_complete=True, reason=None
        )

    def _db(self, action):
        db = AsyncMock()
        # AsyncSession.get_bind is synchronous, unlike execute/commit.
        db.get_bind = Mock(return_value=Mock(dialect=Mock(name="sqlite")))
        db.execute.return_value = _Result(action)
        return db

    async def test_edit_preserves_original_and_records_user_override(self):
        from app.services.daily_action_lifecycle import edit_action

        action = self._action()
        db = self._db(action)
        with patch(
            "app.services.daily_action_lifecycle.load_action_evidence_states",
            return_value={action.id: self._current_state()},
        ):
            updated = await edit_action(
                db,
                action_id=action.id,
                organization_id=action.organization_id,
                user_id=action.user_id,
                role="member",
                title="User title",
                description="User description",
                deadline=datetime(2026, 8, 30, tzinfo=timezone.utc),
            )

        self.assertEqual(updated.title, "Original title")
        self.assertEqual(updated.description, "Original description")
        self.assertEqual(updated.user_title, "User title")
        self.assertEqual(updated.edited_by, action.user_id)
        self.assertIsNotNone(updated.edited_at)
        db.commit.assert_awaited_once()

    async def test_allowed_transition_and_structured_dismissal(self):
        from app.services.daily_action_lifecycle import dismiss_action

        action = self._action(status="accepted")
        db = self._db(action)
        with patch(
            "app.services.daily_action_lifecycle.load_action_evidence_states",
            return_value={action.id: self._current_state()},
        ):
            updated = await dismiss_action(
                db,
                action_id=action.id,
                organization_id=action.organization_id,
                user_id=action.user_id,
                role="member",
                category="wrong_priority",
                feedback="Important, but not today",
            )

        self.assertEqual(updated.status, "dismissed")
        self.assertEqual(updated.feedback_category, "wrong_priority")
        self.assertEqual(updated.user_feedback, "Important, but not today")

    async def test_terminal_states_are_immutable(self):
        from app.services.daily_action_lifecycle import (
            DailyActionTransitionInvalid,
            accept_action,
        )

        for terminal in ("dismissed", "completed"):
            action = self._action(status=terminal)
            db = self._db(action)
            with (
                self.subTest(status=terminal),
                patch(
                    "app.services.daily_action_lifecycle.load_action_evidence_states",
                    return_value={action.id: self._current_state()},
                ),
                self.assertRaises(DailyActionTransitionInvalid),
            ):
                await accept_action(
                    db,
                    action_id=action.id,
                    organization_id=action.organization_id,
                    user_id=action.user_id,
                    role="member",
                    feedback=None,
                )
            db.commit.assert_not_awaited()

    async def test_postpone_requires_a_future_time(self):
        from app.services.daily_action_lifecycle import (
            DailyActionTransitionInvalid,
            postpone_action,
        )

        action = self._action()
        db = self._db(action)
        with (
            patch(
                "app.services.daily_action_lifecycle.load_action_evidence_states",
                return_value={action.id: self._current_state()},
            ),
            self.assertRaises(DailyActionTransitionInvalid),
        ):
            await postpone_action(
                db,
                action_id=action.id,
                organization_id=action.organization_id,
                user_id=action.user_id,
                role="member",
                until=datetime.now(timezone.utc) - timedelta(minutes=1),
                feedback=None,
            )

    async def test_legacy_or_revoked_evidence_cannot_be_executed(self):
        from app.services.daily_action_evidence import ActionEvidenceState
        from app.services.daily_action_lifecycle import (
            DailyActionEvidenceInvalid,
            complete_action,
        )

        for source_key, state in (
            (
                None,
                ActionEvidenceState(
                    items=(),
                    expected_count=0,
                    current_complete=False,
                    reason="legacy_unverifiable",
                ),
            ),
            (
                "d" * 64,
                ActionEvidenceState(
                    items=(),
                    expected_count=1,
                    current_complete=False,
                    reason="evidence_revoked_or_stale",
                ),
            ),
        ):
            action = self._action()
            action.source_key = source_key
            db = self._db(action)
            with (
                self.subTest(reason=state.reason),
                patch(
                    "app.services.daily_action_lifecycle.load_action_evidence_states",
                    return_value={action.id: state},
                ),
                self.assertRaises(DailyActionEvidenceInvalid),
            ):
                await complete_action(
                    db,
                    action_id=action.id,
                    organization_id=action.organization_id,
                    user_id=action.user_id,
                    role="member",
                    result_text=None,
                )


if __name__ == "__main__":
    unittest.main()
