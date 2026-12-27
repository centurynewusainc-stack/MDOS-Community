from datetime import date, datetime, timedelta, timezone
import unittest
from uuid import uuid4


class DailyActionScoringTests(unittest.TestCase):
    def _candidate(self, **overrides):
        from app.services.daily_action_candidates import DailyActionCandidate

        values = {
            "source_key": "a" * 64,
            "action_type": "action",
            "title": "Prepare the launch",
            "description": "Ship the release checklist",
            "memory_ids": (uuid4(),),
            "evidence": (),
            "deadline": None,
            "related_project": None,
            "related_goal": None,
            "provider_confidence": 0.99,
            "uncertainty_reason": None,
            "is_conflict": False,
        }
        values.update(overrides)
        return DailyActionCandidate(**values)

    def test_deadline_and_risk_are_visible_bounded_components(self):
        from app.services.daily_action_scoring import score_daily_action

        today = date(2026, 8, 26)
        score = score_daily_action(
            self._candidate(
                action_type="risk",
                deadline=datetime(2026, 8, 27, tzinfo=timezone.utc),
                related_project="Apollo",
            ),
            today=today,
        )

        self.assertGreaterEqual(score.final_score, 0)
        self.assertLessEqual(score.final_score, 100)
        self.assertEqual(score.components["deadline"], 35)
        self.assertEqual(score.components["type"], 25)
        self.assertEqual(score.components["context"], 8)
        self.assertEqual(score.components["risk"], 15)
        self.assertIn("deadline", " ".join(score.reasons).lower())

    def test_provider_confidence_is_advisory_and_never_changes_score(self):
        from app.services.daily_action_scoring import score_daily_action

        today = date(2026, 8, 26)
        low = score_daily_action(
            self._candidate(provider_confidence=0.01), today=today
        )
        high = score_daily_action(
            self._candidate(provider_confidence=0.99), today=today
        )

        self.assertEqual(low.final_score, high.final_score)
        self.assertNotEqual(low.advisory_confidence, high.advisory_confidence)

    def test_conflict_is_a_decision_without_auto_selecting_truth(self):
        from app.services.daily_action_scoring import score_daily_action

        score = score_daily_action(
            self._candidate(
                action_type="decision",
                is_conflict=True,
                uncertainty_reason="Two confirmed memories conflict",
            ),
            today=date(2026, 8, 26),
        )

        self.assertEqual(score.components["risk"], 12)
        self.assertTrue(any("judgment" in reason.lower() for reason in score.reasons))

    def test_feedback_rules_suppress_or_explain_bounded_adjustment(self):
        from app.services.daily_action_scoring import FeedbackState, score_daily_action

        today = date(2026, 8, 26)
        dismissed = score_daily_action(
            self._candidate(),
            today=today,
            feedback=FeedbackState(status="dismissed", action_date=today),
        )
        postponed = score_daily_action(
            self._candidate(),
            today=today,
            feedback=FeedbackState(
                status="postponed",
                postponed_until=datetime.combine(
                    today + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc
                ),
            ),
        )
        completed = score_daily_action(
            self._candidate(),
            today=today,
            feedback=FeedbackState(status="completed"),
        )
        adjusted = score_daily_action(
            self._candidate(),
            today=today,
            feedback=FeedbackState(
                status="dismissed",
                action_date=today - timedelta(days=3),
                category="wrong_priority",
            ),
        )

        self.assertEqual(dismissed.suppression_reason, "dismissed_today")
        self.assertEqual(postponed.suppression_reason, "postponed_until_due")
        self.assertEqual(completed.suppression_reason, "completed_no_repeat")
        self.assertIsNone(adjusted.suppression_reason)
        self.assertEqual(adjusted.components["feedback"], -10)
        self.assertTrue(any("wrong priority" in item.lower() for item in adjusted.reasons))

    def test_repeated_same_type_feedback_is_bounded_and_explained(self):
        from app.services.daily_action_scoring import FeedbackState, score_daily_action

        feedback = FeedbackState(status="pending")
        self.assertTrue(hasattr(feedback, "type_feedback_counts"))
        feedback = FeedbackState(
            status="pending",
            type_feedback_counts={"not_relevant": 3, "wrong_priority": 4},
        )
        score = score_daily_action(
            self._candidate(action_type="risk"),
            today=date(2026, 8, 26),
            feedback=feedback,
        )

        self.assertEqual(score.components["feedback"], -20)
        self.assertTrue(any("same-type" in item.lower() for item in score.reasons))
        self.assertTrue(any("7" in item for item in score.reasons))


if __name__ == "__main__":
    unittest.main()
