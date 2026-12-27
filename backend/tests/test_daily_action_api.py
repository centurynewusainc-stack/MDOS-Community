from datetime import date
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from pydantic import ValidationError


class DailyActionSchemaTests(unittest.IsolatedAsyncioTestCase):
    def test_dismissal_category_is_closed(self):
        from app.schemas.daily_action import ActionDismissRequest

        ActionDismissRequest(category="wrong_priority", feedback="Later")
        with self.assertRaises(ValidationError):
            ActionDismissRequest(category="secret-category")

    def test_serializer_separates_user_edits_and_redacts_revoked_evidence(self):
        from app.api.v1.daily_actions import _briefing_response
        from app.models.daily_action import DailyAction, DailyBriefing
        from app.services.daily_action_evidence import (
            ActionEvidenceState,
            VisibleActionEvidence,
        )
        from app.schemas.daily_action import serialize_daily_action

        action = DailyAction(
            id=uuid4(),
            organization_id=uuid4(),
            user_id=uuid4(),
            action_type="risk",
            title="Original system title",
            description="Sensitive derived detail",
            user_title="My edited title",
            source_key="e" * 64,
            urgency_score=20,
            importance_score=30,
            risk_score=15,
            final_score=65,
            action_date=date(2026, 8, 26),
            status="pending",
        )
        evidence = VisibleActionEvidence(
            memory_id=uuid4(),
            memory_evidence_id=uuid4(),
            document_id=uuid4(),
            document_title="Board notes",
            source_quote="Current quote",
            document_version=2,
            index_generation=uuid4(),
            open_target="/knowledge?document=current",
        )
        visible = serialize_daily_action(
            action,
            ActionEvidenceState(
                items=(evidence,), expected_count=1, current_complete=True, reason=None
            ),
        )
        revoked = serialize_daily_action(
            action,
            ActionEvidenceState(
                items=(),
                expected_count=1,
                current_complete=False,
                reason="evidence_revoked_or_stale",
            ),
        )
        missing_link = serialize_daily_action(
            action,
            ActionEvidenceState(
                items=(),
                expected_count=0,
                current_complete=False,
                reason="legacy_unverifiable",
            ),
        )

        self.assertEqual(visible.title, "My edited title")
        self.assertEqual(visible.original_title, "Original system title")
        self.assertTrue(visible.user_edited)
        self.assertEqual(len(visible.evidence), 1)
        self.assertTrue(visible.can_execute)
        self.assertEqual(revoked.title, "证据已失效或无权访问")
        self.assertIsNone(revoked.description)
        self.assertIsNone(revoked.original_title)
        self.assertEqual(revoked.evidence, [])
        self.assertFalse(revoked.can_execute)
        self.assertEqual(
            missing_link.invalidation_reason, "evidence_revoked_or_stale"
        )

        briefing = DailyBriefing(
            id=uuid4(),
            organization_id=action.organization_id,
            user_id=action.user_id,
            briefing_date=action.action_date,
            summary="Sensitive derived detail",
            stats={"total_actions": 1, "risk_count": 1},
        )
        current_briefing = _briefing_response(briefing, [visible])
        revoked_briefing = _briefing_response(briefing, [revoked])
        self.assertEqual(current_briefing.summary, "Sensitive derived detail")
        self.assertNotIn("Sensitive", revoked_briefing.summary)
        self.assertEqual(revoked_briefing.stats["invalidated_count"], 1)

        missing_action_briefing = DailyBriefing(
            id=uuid4(),
            organization_id=action.organization_id,
            user_id=action.user_id,
            briefing_date=action.action_date,
            summary="Sensitive derived detail",
            top_actions=[str(action.id)],
            stats={"total_actions": 1},
        )
        missing_action_response = _briefing_response(missing_action_briefing, [])
        self.assertNotIn("Sensitive", missing_action_response.summary)
        self.assertEqual(missing_action_response.stats["invalidated_count"], 1)

    async def test_generate_redacts_briefing_when_revoked_actions_are_not_returned(self):
        from app.api.v1.daily_actions import generate
        from app.models.daily_action import DailyBriefing
        from app.models.user import User

        org_id = uuid4()
        user = User(id=uuid4())
        briefing = DailyBriefing(
            id=uuid4(),
            organization_id=org_id,
            user_id=user.id,
            briefing_date=date(2026, 8, 26),
            summary="Revoked board fact",
            top_actions=[str(uuid4())],
            stats={"total_actions": 1},
        )
        with (
            patch(
                "app.api.v1.daily_actions.generate_daily_actions",
                new=AsyncMock(return_value=[]),
            ),
            patch(
                "app.api.v1.daily_actions.get_daily_briefing",
                new=AsyncMock(return_value=briefing),
            ),
        ):
            response = await generate(
                org_id=org_id,
                top_n=5,
                current_user=user,
                db=AsyncMock(),
                membership="member",
            )

        self.assertNotIn("Revoked", response.briefing.summary)
        self.assertEqual(response.briefing.stats["invalidated_count"], 1)

    def test_stage_c_openapi_has_explicit_generation_detail_and_edit_without_delivery(self):
        from app.api.v1.router import build_api_router

        paths = {
            route.path
            for route in build_api_router(
                enable_unaccepted_stages=False,
                enable_stage_b_memories=True,
                enable_stage_c_daily_actions=True,
            ).routes
            if hasattr(route, "path")
        }
        self.assertIn("/api/v1/actions/generate", paths)
        self.assertIn("/api/v1/actions/{action_id}", paths)
        self.assertNotIn("/api/v1/briefings/send", paths)


if __name__ == "__main__":
    unittest.main()
