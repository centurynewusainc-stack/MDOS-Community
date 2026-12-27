from __future__ import annotations

import unittest

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api_errors import install_business_error_handlers
from app.services.ai_policy import (
    AIExecutionDisabled,
    AIProviderUnavailable,
    CloudExportForbidden,
    InvalidLocalAIConfiguration,
)


class AIBusinessErrorTests(unittest.IsolatedAsyncioTestCase):
    async def _response_for(self, error: Exception):
        app = FastAPI()
        install_business_error_handlers(app)

        @app.get("/probe")
        async def probe():
            raise error

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            return await client.get("/probe")

    async def test_disabled_ai_is_a_business_conflict_not_500(self):
        response = await self._response_for(AIExecutionDisabled("disabled"))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "ai_disabled")
        self.assertEqual(
            response.json()["error"]["recovery_action"],
            "open_ai_settings",
        )

    async def test_local_configuration_and_provider_failure_are_stable(self):
        configuration = await self._response_for(
            InvalidLocalAIConfiguration("missing model")
        )
        unavailable = await self._response_for(
            AIProviderUnavailable("connection refused")
        )
        forbidden = await self._response_for(CloudExportForbidden("local only"))

        self.assertEqual(configuration.status_code, 422)
        self.assertEqual(configuration.json()["error"]["code"], "local_ai_not_configured")
        self.assertEqual(unavailable.status_code, 503)
        self.assertEqual(unavailable.json()["error"]["code"], "ai_provider_unavailable")
        self.assertEqual(forbidden.status_code, 409)
        self.assertEqual(forbidden.json()["error"]["code"], "cloud_export_forbidden")


if __name__ == "__main__":
    unittest.main()
