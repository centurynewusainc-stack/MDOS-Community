from typing import Literal, overload

from app.config import settings
from app.connectors.continuity_base import ContinuityProvider
from app.connectors.macos_bridge import MacOSBridgeClient
from app.connectors.macos_continuity import (
    MacOSContinuityProvider,
    MacOSContinuityProviderProtocol,
)
from app.connectors.microsoft_continuity import MicrosoftContinuityProvider


_MICROSOFT_CONTINUITY = MicrosoftContinuityProvider()


@overload
def get_continuity_provider(
    provider: Literal["macos_local"],
    *,
    allow_local: Literal[True],
    enable_macos: bool | None = None,
    deployment_profile: object | None = None,
    bridge_path: str | None = None,
    timeout_seconds: float | None = None,
    local_device_id: str | None = None,
) -> MacOSContinuityProviderProtocol: ...


@overload
def get_continuity_provider(
    provider: Literal["microsoft_graph"],
    *,
    allow_local: bool = False,
    enable_macos: bool | None = None,
    deployment_profile: object | None = None,
    bridge_path: str | None = None,
    timeout_seconds: float | None = None,
    local_device_id: str | None = None,
) -> ContinuityProvider: ...


@overload
def get_continuity_provider(
    provider: str,
    *,
    allow_local: bool = False,
    enable_macos: bool | None = None,
    deployment_profile: object | None = None,
    bridge_path: str | None = None,
    timeout_seconds: float | None = None,
    local_device_id: str | None = None,
) -> ContinuityProvider | MacOSContinuityProviderProtocol: ...


def get_continuity_provider(
    provider: str,
    *,
    allow_local: bool = False,
    enable_macos: bool | None = None,
    deployment_profile: object | None = None,
    bridge_path: str | None = None,
    timeout_seconds: float | None = None,
    local_device_id: str | None = None,
) -> ContinuityProvider | MacOSContinuityProviderProtocol:
    if provider == _MICROSOFT_CONTINUITY.provider:
        return _MICROSOFT_CONTINUITY
    if provider == MacOSContinuityProvider.provider:
        enabled = (
            settings.ENABLE_MACOS_CONTINUITY_SOURCES
            if enable_macos is None
            else enable_macos
        )
        profile = settings.DEPLOYMENT_PROFILE if deployment_profile is None else deployment_profile
        profile_value = getattr(profile, "value", profile)
        if not allow_local or not enabled or profile_value not in {"development", "desktop"}:
            raise KeyError(provider)
        client = MacOSBridgeClient(
            bridge_path=(
                settings.MACOS_CONTINUITY_BRIDGE_PATH
                if bridge_path is None
                else bridge_path
            ),
            deployment_profile=profile,
            timeout_seconds=(
                settings.MACOS_CONTINUITY_TIMEOUT_SECONDS
                if timeout_seconds is None
                else timeout_seconds
            ),
        )
        return MacOSContinuityProvider(
            bridge=client,
            device_id=(
                settings.LOCAL_DEVICE_ID
                if local_device_id is None
                else local_device_id
            ),
        )
    raise KeyError(provider)
