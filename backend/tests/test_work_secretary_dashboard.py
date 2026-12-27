import unittest
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.api.v1.router import build_api_router
from app.config import DeploymentProfile
from app.schemas.continuity import MemoryPipelineStatus
from app.schemas.work_secretary import WorkSecretaryDashboard
from app.schemas.daily_action import DailyActionResponse


class WorkSecretaryDashboardTests(unittest.IsolatedAsyncioTestCase):
    def pipeline(self, *, confirmed_count: int = 0) -> MemoryPipelineStatus:
        return MemoryPipelineStatus(
            source_count=1,
            parse_pending_count=0,
            index_pending_count=0,
            analysis_pending_count=0,
            candidate_count=0,
            confirmed_count=confirmed_count,
            parse_failed_count=0,
            index_failed_count=0,
            analysis_failed_count=0,
            failed_count=0,
            blocking_reason="no_memory_yet" if not confirmed_count else None,
            recovery_action="refresh_sources" if not confirmed_count else None,
            ai_reason="ready",
            checked_at=datetime.now(timezone.utc),
            last_activity_at=None,
        )

    async def test_empty_dashboard_explains_missing_confirmed_memory(self):
        from app.services.work_secretary_service import build_work_secretary_dashboard

        target = date(2026, 9, 2)
        with (
            patch(
                "app.services.work_secretary_service.load_memory_pipeline_status",
                AsyncMock(return_value=self.pipeline()),
            ),
            patch(
                "app.services.work_secretary_service.get_today_actions",
                AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.work_secretary_service.get_daily_briefing",
                AsyncMock(return_value=None),
            ),
            patch(
                "app.services.work_secretary_service.load_daily_action_candidates",
                AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.work_secretary_service._load_generation",
                AsyncMock(return_value=None),
            ),
        ):
            dashboard = await build_work_secretary_dashboard(
                object(),
                organization_id=uuid4(),
                user_id=uuid4(),
                role="member",
                target_date=target,
            )

        self.assertEqual(dashboard.dashboard_date, target)
        self.assertEqual(dashboard.actions, [])
        self.assertEqual(dashboard.blocking_reason, "no_confirmed_memory")
        self.assertEqual(dashboard.recovery_action, "review_memories")
        self.assertEqual(set(dashboard.groups), {
            "top_priorities",
            "decisions",
            "commitments",
            "waiting_replies",
            "stalled_projects",
            "risks",
            "opportunities",
            "meeting_preparation",
            "information_changes",
        })

    async def test_generation_without_executable_actions_is_not_marked_fresh(self):
        from types import SimpleNamespace

        from app.services.work_secretary_service import generate_work_secretary_dashboard

        generation = SimpleNamespace(
            id=uuid4(),
            fingerprint="a" * 64,
            created_at=datetime.now(timezone.utc),
        )
        empty_dashboard = WorkSecretaryDashboard(
            dashboard_date=date(2026, 9, 2),
            source_health=self.pipeline(confirmed_count=1),
            briefing=None,
            actions=[],
            groups={
                "top_priorities": [],
                "decisions": [],
                "commitments": [],
                "waiting_replies": [],
                "stalled_projects": [],
                "risks": [],
                "opportunities": [],
                "meeting_preparation": [],
                "information_changes": [],
            },
            blocking_reason="not_generated",
            recovery_action="generate_dashboard",
            generation_id=generation.id,
            generation_fingerprint=generation.fingerprint,
            generated_at=generation.created_at,
            is_fresh=False,
        )
        with (
            patch(
                "app.services.work_secretary_service.load_daily_action_candidates",
                AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.work_secretary_service._load_generation",
                AsyncMock(return_value=generation),
            ),
            patch(
                "app.services.work_secretary_service.build_work_secretary_dashboard",
                AsyncMock(return_value=empty_dashboard),
            ),
            patch(
                "app.services.work_secretary_service.generate_daily_actions",
                AsyncMock(return_value=[]),
            ) as refresh_actions,
        ):
            result = await generate_work_secretary_dashboard(
                object(),
                organization_id=uuid4(),
                user_id=uuid4(),
                role="member",
                target_date=date(2026, 9, 2),
            )

        self.assertTrue(result.reused)
        self.assertFalse(result.dashboard.is_fresh)
        refresh_actions.assert_awaited_once()

    async def test_all_invalidated_actions_block_and_are_not_fresh(self):
        from types import SimpleNamespace
        from app.services.work_secretary_service import build_work_secretary_dashboard

        action_id = uuid4()
        invalid = DailyActionResponse(
            id=action_id,
            action_type="risk",
            title="失效建议",
            description=None,
            original_title=None,
            original_description=None,
            deadline=None,
            original_deadline=None,
            user_edited=False,
            status="pending",
            final_score=1,
            score_explanation=None,
            uncertainty_reason=None,
            feedback_category=None,
            postponed_until=None,
            action_date=date(2026, 9, 2),
            evidence=[],
            can_execute=False,
            invalidation_reason="source_revoked",
        )
        generation = SimpleNamespace(
            id=uuid4(), fingerprint="b" * 64, created_at=datetime.now(timezone.utc)
        )
        with (
            patch(
                "app.services.work_secretary_service.load_memory_pipeline_status",
                AsyncMock(return_value=self.pipeline(confirmed_count=1)),
            ),
            patch(
                "app.services.work_secretary_service.get_today_actions",
                AsyncMock(return_value=[SimpleNamespace(id=action_id)]),
            ),
            patch(
                "app.services.work_secretary_service.get_daily_briefing",
                AsyncMock(return_value=None),
            ),
            patch(
                "app.services.work_secretary_service.load_action_evidence_states",
                AsyncMock(return_value={action_id: object()}),
            ),
            patch(
                "app.services.work_secretary_service.load_daily_action_candidates",
                AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.work_secretary_service.serialize_daily_action",
                return_value=invalid,
            ),
            patch(
                "app.services.work_secretary_service._load_generation",
                AsyncMock(return_value=generation),
            ),
        ):
            dashboard = await build_work_secretary_dashboard(
                object(),
                organization_id=uuid4(),
                user_id=uuid4(),
                role="member",
                target_date=date(2026, 9, 2),
            )

        self.assertEqual(dashboard.blocking_reason, "evidence_invalidated")
        self.assertEqual(dashboard.recovery_action, "generate_dashboard")
        self.assertFalse(dashboard.is_fresh)

    async def test_freshness_uses_generation_fingerprint_not_action_lifecycle(self):
        from types import SimpleNamespace
        from app.services.daily_action_identity import candidate_snapshot_fingerprint
        from tests.test_daily_action_generation import DailyActionGenerationTests
        from app.services.work_secretary_service import (
            build_work_secretary_dashboard,
            canonical_generation_fingerprint,
        )

        organization_id = uuid4()
        user_id = uuid4()
        target = date(2026, 9, 2)
        action_id = uuid4()
        candidate = DailyActionGenerationTests()._candidate()
        stored_action = SimpleNamespace(id=action_id, source_key=candidate.source_key,
            score_explanation={"snapshot_fingerprint": candidate_snapshot_fingerprint(candidate)})
        completed_action = DailyActionResponse(
            id=action_id,
            action_type="decision",
            title="已完成但证据仍有效",
            description=None,
            original_title=None,
            original_description=None,
            deadline=None,
            original_deadline=None,
            user_edited=False,
            status="completed",
            final_score=1,
            score_explanation=None,
            uncertainty_reason=None,
            feedback_category=None,
            postponed_until=None,
            action_date=target,
            evidence=[],
            can_execute=False,
            invalidation_reason=None,
        )
        current_fingerprint = canonical_generation_fingerprint(
            organization_id=organization_id,
            user_id=user_id,
            target_date=target,
            candidates=[candidate],
        )

        async def build(fingerprint):
            with (
                patch(
                    "app.services.work_secretary_service.load_memory_pipeline_status",
                    AsyncMock(return_value=self.pipeline(confirmed_count=1)),
                ),
                patch(
                    "app.services.work_secretary_service.get_today_actions",
                    AsyncMock(return_value=[stored_action]),
                ),
                patch(
                    "app.services.work_secretary_service.get_daily_briefing",
                    AsyncMock(return_value=None),
                ),
                patch(
                    "app.services.work_secretary_service.load_action_evidence_states",
                    AsyncMock(return_value={action_id: object()}),
                ),
                patch(
                    "app.services.work_secretary_service.serialize_daily_action",
                    return_value=completed_action,
                ),
                patch(
                    "app.services.work_secretary_service.load_daily_action_candidates",
                    AsyncMock(return_value=[candidate]),
                ),
                patch(
                    "app.services.work_secretary_service._load_generation",
                    AsyncMock(
                        return_value=SimpleNamespace(
                            id=uuid4(),
                            fingerprint=fingerprint,
                            created_at=datetime.now(timezone.utc),
                        )
                    ),
                ),
            ):
                return await build_work_secretary_dashboard(
                    object(),
                    organization_id=organization_id,
                    user_id=user_id,
                    role="member",
                    target_date=target,
                )

        current = await build(current_fingerprint)
        changed = await build("f" * 64)

        self.assertTrue(current.is_fresh)
        self.assertIsNone(current.blocking_reason)
        self.assertFalse(changed.is_fresh)
        self.assertEqual(changed.blocking_reason, "evidence_changed")

    def test_route_is_bound_to_the_same_stable_stage_c_group_as_daily_actions(self):
        enabled = build_api_router(
            enable_unaccepted_stages=False,
            enable_stage_b_memories=True,
            enable_stage_c_daily_actions=True,
            deployment_profile=DeploymentProfile.DEVELOPMENT,
        )
        default_stable = build_api_router(
            enable_unaccepted_stages=False,
            enable_stage_b_memories=True,
            enable_stage_c_daily_actions=False,
            deployment_profile=DeploymentProfile.DEVELOPMENT,
        )

        enabled_routes = {(method, route.path) for route in enabled.routes for method in route.methods or ()}
        default_routes = {(method, route.path) for route in default_stable.routes for method in route.methods or ()}
        self.assertIn(("GET", "/api/v1/work-secretary/dashboard"), enabled_routes)
        self.assertIn(("GET", "/api/v1/work-secretary/dashboard"), default_routes)
        self.assertEqual(
            ("GET", "/api/v1/actions/today") in default_routes,
            ("GET", "/api/v1/work-secretary/dashboard") in default_routes,
        )


if __name__ == "__main__":
    unittest.main()
