import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import DeploymentProfile


class ProductCapabilitiesTests(unittest.TestCase):
    def build_app(
        self,
        *,
        enable_unaccepted_stages: bool,
        enable_stage_b_memories: bool = False,
        enable_stage_c_daily_actions: bool = False,
        enable_stage_e_continuous_inputs: bool = False,
        enable_macos_continuity_sources: bool = False,
        deployment_profile: DeploymentProfile = DeploymentProfile.DEVELOPMENT,
    ) -> FastAPI:
        from app.api.v1.router import build_api_router

        app = FastAPI()
        app.include_router(
            build_api_router(
                enable_unaccepted_stages=enable_unaccepted_stages,
                enable_stage_b_memories=enable_stage_b_memories,
                enable_stage_c_daily_actions=enable_stage_c_daily_actions,
                enable_stage_e_continuous_inputs=enable_stage_e_continuous_inputs,
                enable_macos_continuity_sources=enable_macos_continuity_sources,
                deployment_profile=deployment_profile,
            )
        )
        return app

    def test_default_runtime_exposes_accepted_stages_a_through_d(self):
        paths = self.build_app(enable_unaccepted_stages=False).openapi()["paths"]

        for path in (
            "/api/v1/documents",
            "/api/v1/agents",
            "/api/v1/projects",
            "/api/v1/search",
            "/api/v1/chat/conversations",
            "/api/v1/chat/send",
            "/api/v1/analytics/overview",
            "/api/v1/notifications",
            "/api/v1/sources",
            "/api/v1/capabilities",
            "/api/v1/memories/confirmed",
            "/api/v1/actions/today",
            "/api/v1/briefings/today",
            "/api/v1/decisions",
        ):
            with self.subTest(path=path):
                self.assertIn(path, paths)

        for path in (
            "/api/v1/daily-actions",
            "/api/v1/sources/email",
            "/api/v1/sources/calendar",
            "/api/v1/sources/chat",
            "/api/v1/chat-messages",
            "/api/v1/meeting-notes",
            "/api/v1/executions",
            "/api/v1/growth/dashboard",
            "/api/v1/executive/dashboard",
            "/api/v1/timeline",
        ):
            with self.subTest(path=path):
                self.assertNotIn(path, paths)

    def test_flag_restores_unaccepted_routes_and_capabilities_report_same_truth(self):
        from app.core.deps import get_current_user

        app = self.build_app(enable_unaccepted_stages=True)
        paths = app.openapi()["paths"]
        for path in (
            "/api/v1/memories/confirmed",
            "/api/v1/actions/today",
            "/api/v1/decisions",
            "/api/v1/sources/email",
            "/api/v1/sources/calendar",
            "/api/v1/sources/chat",
            "/api/v1/meeting-notes",
            "/api/v1/executions",
            "/api/v1/growth/dashboard",
            "/api/v1/executive/dashboard",
            "/api/v1/timeline",
        ):
            with self.subTest(path=path):
                self.assertIn(path, paths)

        app.dependency_overrides[get_current_user] = lambda: object()
        with TestClient(app) as client:
            response = client.get("/api/v1/capabilities")

        self.assertEqual(response.status_code, 200)
        capabilities = response.json()
        self.assertTrue(capabilities["memories"]["enabled"])
        self.assertTrue(capabilities["chat"]["enabled"])
        self.assertTrue(capabilities["chat_sources"]["enabled"])
        self.assertEqual(capabilities["memories"]["status"], "stable")
        self.assertEqual(capabilities["chat"]["status"], "stable")
        self.assertEqual(capabilities["chat_sources"]["status"], "unaccepted")
        self.assertEqual(capabilities["documents"]["status"], "stable")
        self.assertEqual(capabilities["daily_actions"]["stage"], "C")
        self.assertFalse(capabilities["desktop_runtime"]["enabled"])
        self.assertEqual(capabilities["desktop_runtime"]["status"], "unaccepted")

    def test_stage_b_flag_does_not_expose_unaccepted_stage_e_and_later(self):
        from app.core.deps import get_current_user

        app = self.build_app(
            enable_unaccepted_stages=False,
            enable_stage_b_memories=True,
        )
        paths = app.openapi()["paths"]
        self.assertIn("/api/v1/memories/confirmed", paths)
        self.assertIn("/api/v1/actions/today", paths)
        self.assertIn("/api/v1/decisions", paths)
        for path in (
            "/api/v1/sources/email",
            "/api/v1/sources/calendar",
            "/api/v1/sources/chat",
            "/api/v1/meeting-notes",
            "/api/v1/executions",
            "/api/v1/growth/dashboard",
            "/api/v1/executive/dashboard",
            "/api/v1/timeline",
        ):
            with self.subTest(path=path):
                self.assertNotIn(path, paths)

        app.dependency_overrides[get_current_user] = lambda: object()
        with TestClient(app) as client:
            capabilities = client.get("/api/v1/capabilities").json()

        self.assertEqual(capabilities["memories"]["stage"], "B")
        self.assertTrue(capabilities["memories"]["enabled"])
        self.assertEqual(capabilities["memories"]["status"], "stable")
        self.assertTrue(capabilities["daily_actions"]["enabled"])
        self.assertEqual(capabilities["daily_actions"]["status"], "stable")
        self.assertTrue(capabilities["decisions"]["enabled"])
        self.assertEqual(capabilities["decisions"]["status"], "stable")
        for name in (
            "email",
            "calendar",
            "chat_sources",
            "meetings",
            "executions",
            "growth",
            "executive",
            "timeline",
        ):
            with self.subTest(capability=name):
                self.assertFalse(capabilities[name]["enabled"])

    def test_stage_e_flag_enables_only_read_only_continuity_capabilities(self):
        from app.product_capabilities import stage_capabilities

        capabilities = stage_capabilities(
            False,
            enable_stage_e_continuous_inputs=True,
        )

        for name in ("email", "calendar", "continuity"):
            with self.subTest(capability=name):
                self.assertTrue(capabilities[name].enabled)
                self.assertEqual(capabilities[name].reason, "enabled by dedicated stage flag")
        self.assertFalse(capabilities["email_delivery"].enabled)
        self.assertFalse(capabilities["executions"].enabled)

    def test_capabilities_endpoint_requires_authentication(self):
        app = self.build_app(enable_unaccepted_stages=False)

        with TestClient(app) as client:
            response = client.get("/api/v1/capabilities")

        self.assertEqual(response.status_code, 403)

    def test_local_macos_flag_is_profile_bounded_and_never_opens_microsoft_oauth(self):
        for profile in (DeploymentProfile.DEVELOPMENT, DeploymentProfile.DESKTOP):
            with self.subTest(profile=profile):
                app = self.build_app(
                    enable_unaccepted_stages=False,
                    enable_macos_continuity_sources=True,
                    deployment_profile=profile,
                )
                paths = app.openapi()["paths"]
                self.assertIn("/api/v1/continuity/local-macos/status", paths)
                self.assertIn(
                    "/api/v1/continuity/local-macos/permissions/{source_kind}/request",
                    paths,
                )
                self.assertIn(
                    "/api/v1/continuity/local-macos/accounts/{account_id}/channels",
                    paths,
                )
                self.assertIn(
                    "/api/v1/continuity/local-macos/accounts/{account_id}/channels/{source_kind}",
                    paths,
                )
                self.assertIn(
                    "/api/v1/continuity/local-macos/accounts/{account_id}/channels/{source_kind}/rescan",
                    paths,
                )
                self.assertIn("/api/v1/continuity/accounts", paths)
                self.assertNotIn("/api/v1/continuity/oauth/microsoft/authorize", paths)
                self.assertNotIn("/api/v1/continuity/oauth/microsoft/callback", paths)

                from app.core.deps import get_current_user

                app.dependency_overrides[get_current_user] = lambda: object()
                with TestClient(app) as client:
                    capabilities = client.get("/api/v1/capabilities").json()
                self.assertTrue(capabilities["local_macos_continuity"]["enabled"])
                self.assertFalse(capabilities["email"]["enabled"])
                self.assertFalse(capabilities["calendar"]["enabled"])
                self.assertFalse(capabilities["continuity"]["enabled"])
                self.assertFalse(capabilities["microsoft_continuity_oauth"]["enabled"])

        for profile in (
            DeploymentProfile.PRIVATE,
            DeploymentProfile.SAAS,
            "production",
        ):
            with self.subTest(profile=profile):
                app = self.build_app(
                    enable_unaccepted_stages=False,
                    enable_macos_continuity_sources=True,
                    deployment_profile=profile,
                )
                paths = app.openapi()["paths"]
                self.assertNotIn("/api/v1/continuity/local-macos/status", paths)
                self.assertNotIn(
                    "/api/v1/continuity/local-macos/permissions/{source_kind}/request",
                    paths,
                )
                self.assertNotIn("/api/v1/continuity/accounts", paths)

    def test_stable_capabilities_use_runtime_reason_without_acceptance_claim(self):
        from app.product_capabilities import stage_capabilities

        stable = [
            capability
            for capability in stage_capabilities(False).values()
            if capability.status == "stable"
        ]
        self.assertTrue(stable)
        self.assertEqual(
            {capability.reason for capability in stable},
            {"default runtime capability enabled"},
        )


if __name__ == "__main__":
    unittest.main()
