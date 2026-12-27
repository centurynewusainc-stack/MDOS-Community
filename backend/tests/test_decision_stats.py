from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4


class DecisionStatsTests(unittest.IsolatedAsyncioTestCase):
    async def test_stats_are_acl_scoped_and_use_actual_due_dates(self):
        from app.services.decision_retrospective import decision_stats

        aggregate = MagicMock()
        aggregate.one.return_value = (1, 0, 1, 0, 0, 1)
        review_results = MagicMock()
        review_results.all.return_value = [("better", 1)]
        overdue_followups = MagicMock()
        overdue_followups.scalar_one.return_value = 1
        db = AsyncMock()
        db.execute.side_effect = [aggregate, review_results, overdue_followups]
        now = datetime(2026, 8, 26, 12, 0, tzinfo=timezone.utc)

        stats = await decision_stats(
            db,
            organization_id=uuid4(),
            user_id=uuid4(),
            role="member",
            days=30,
            now=now,
        )

        self.assertEqual(stats["visible_total"], 1)
        self.assertEqual(stats["reviews_due"], 1)
        self.assertEqual(stats["overdue_follow_ups"], 1)
        self.assertEqual(stats["review_results"], {"better": 1})
        statements = [str(call.args[0]) for call in db.execute.await_args_list]
        self.assertTrue(all("decisions.organization_id" in sql for sql in statements))
        self.assertIn("decisions.visibility", statements[0])
        self.assertIn("decisions.next_review_at", statements[0])

    async def test_stats_reject_unbounded_period(self):
        from app.services.decision_retrospective import decision_stats

        with self.assertRaises(ValueError):
            await decision_stats(
                AsyncMock(),
                organization_id=uuid4(),
                user_id=uuid4(),
                role="member",
                days=366,
                now=datetime.now(timezone.utc),
            )


if __name__ == "__main__":
    unittest.main()
