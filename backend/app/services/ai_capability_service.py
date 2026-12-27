from __future__ import annotations

from datetime import datetime, timezone
from typing import Awaitable, Callable
from uuid import UUID

import httpx
from sqlalchemy import select

from app.models.organization_settings import OrganizationSettings
from app.schemas.organization_settings import AICapabilitySnapshot
from app.services.ai_policy import (
    AIExecutionPolicy,
    InvalidAIExecutionPolicy,
    InvalidLocalAIConfiguration,
    resolve_ai_execution_policy,
)


def resolve_ai_capability(
    settings: object | None,
    *,
    provider_health: bool | None,
) -> AICapabilitySnapshot:
    checked_at = datetime.now(timezone.utc)
    mode = str(getattr(settings, "ai_mode", "disabled") or "disabled").lower()
    if mode == "disabled":
        return AICapabilitySnapshot(
            mode="disabled",
            executable=False,
            reason="ai_disabled",
            recovery_action="open_ai_settings",
            checked_at=checked_at,
        )

    try:
        policy = resolve_ai_execution_policy(settings)
    except InvalidLocalAIConfiguration:
        return AICapabilitySnapshot(
            mode="local",
            executable=False,
            reason="local_ai_not_configured",
            recovery_action="open_ai_settings",
            checked_at=checked_at,
        )
    except InvalidAIExecutionPolicy:
        return AICapabilitySnapshot(
            mode=mode,
            executable=False,
            reason="ai_policy_invalid",
            recovery_action="open_ai_settings",
            checked_at=checked_at,
        )

    if provider_health is False:
        reason = "local_ai_unavailable" if policy.mode == "local" else "ai_provider_unavailable"
        return AICapabilitySnapshot(
            mode=policy.mode,
            executable=False,
            reason=reason,
            recovery_action="retry_later",
            checked_at=checked_at,
        )

    return AICapabilitySnapshot(
        mode=policy.mode,
        executable=True,
        reason="ready",
        recovery_action=None,
        checked_at=checked_at,
    )


async def probe_ai_provider(policy: AIExecutionPolicy, timeout_seconds: float = 1.5) -> bool:
    if policy.mode == "disabled" or not policy.model:
        return False
    base_url = policy.base_url or "https://api.openai.com/v1"
    headers = {"Authorization": f"Bearer {policy.api_key}"} if policy.api_key else {}
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.get(f"{base_url.rstrip('/')}/models", headers=headers)
        if not response.is_success:
            return False
        payload = response.json()
        return isinstance(payload, dict) and isinstance(payload.get("data"), list)
    except (httpx.HTTPError, ValueError):
        return False


async def load_ai_capability_snapshot(
    db,
    organization_id: UUID,
    *,
    probe: Callable[[AIExecutionPolicy], Awaitable[bool]] = probe_ai_provider,
) -> AICapabilitySnapshot:
    settings = await db.scalar(
        select(OrganizationSettings).where(
            OrganizationSettings.organization_id == organization_id
        )
    )
    mode = str(getattr(settings, "ai_mode", "disabled") or "disabled").lower()
    if mode == "disabled":
        return resolve_ai_capability(settings, provider_health=None)
    try:
        policy = resolve_ai_execution_policy(settings)
    except InvalidAIExecutionPolicy:
        return resolve_ai_capability(settings, provider_health=None)
    return resolve_ai_capability(settings, provider_health=await probe(policy))
