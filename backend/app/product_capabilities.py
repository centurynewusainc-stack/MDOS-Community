from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class StageCapability:
    stage: str
    status: Literal["stable", "unaccepted"]
    enabled: bool
    reason: str


_CAPABILITY_STATUSES: dict[str, tuple[str, Literal["stable", "unaccepted"], str]] = {
    "auth": ("A", "stable", "default runtime capability enabled"),
    "organizations": ("A", "stable", "default runtime capability enabled"),
    "documents": ("A", "stable", "default runtime capability enabled"),
    "agents": ("A", "stable", "default runtime capability enabled"),
    "dashboard": ("A", "stable", "default runtime capability enabled"),
    "comments": ("A", "stable", "default runtime capability enabled"),
    "organization_settings": ("A", "stable", "default runtime capability enabled"),
    "projects": ("A", "stable", "default runtime capability enabled"),
    "workflows": ("A", "stable", "default runtime capability enabled"),
    "search": ("A", "stable", "default runtime capability enabled"),
    "billing": ("A", "stable", "default runtime capability enabled"),
    "analytics": ("A", "stable", "default runtime capability enabled"),
    "notifications": ("A", "stable", "default runtime capability enabled"),
    "sources": ("A", "stable", "default runtime capability enabled"),
    "memories": ("B", "stable", "default runtime capability enabled"),
    "daily_actions": (
        "C",
        "stable",
        "default runtime capability enabled",
    ),
    "decisions": ("D", "stable", "default runtime capability enabled"),
    "email": ("E", "unaccepted", "This capability has not been accepted for Stage E."),
    "calendar": ("E", "unaccepted", "This capability has not been accepted for Stage E."),
    "continuity": ("E", "unaccepted", "This capability has not been accepted for Stage E."),
    "microsoft_continuity_oauth": (
        "E",
        "unaccepted",
        "Microsoft continuity OAuth has not been accepted for Stage E.",
    ),
    "local_macos_continuity": (
        "E1",
        "unaccepted",
        "Local macOS continuity sources are disabled.",
    ),
    "desktop_runtime": (
        "E1-D",
        "unaccepted",
        "Desktop runtime is disabled.",
    ),
    "email_delivery": ("E", "unaccepted", "Email delivery has not been accepted for Stage E."),
    "chat": ("A", "stable", "default runtime capability enabled"),
    "chat_sources": ("A", "unaccepted", "This capability has not been accepted for Stage A."),
    "meetings": ("A", "unaccepted", "This capability has not been accepted for Stage A."),
    "executions": ("A", "unaccepted", "This capability has not been accepted for Stage A."),
    "growth": ("A", "unaccepted", "This capability has not been accepted for Stage A."),
    "executive": ("A", "unaccepted", "This capability has not been accepted for Stage A."),
    "timeline": ("A", "unaccepted", "This capability has not been accepted for Stage A."),
}


def stage_capabilities(
    enable_unaccepted_stages: bool,
    *,
    enable_stage_b_memories: bool = False,
    enable_stage_c_daily_actions: bool = False,
    enable_stage_d_decisions: bool = False,
    enable_stage_e_continuous_inputs: bool = False,
    enable_macos_continuity_sources: bool = False,
    enable_desktop_runtime: bool = False,
    deployment_profile: object = "development",
) -> dict[str, StageCapability]:
    profile = getattr(deployment_profile, "value", deployment_profile)
    local_enabled = bool(
        enable_macos_continuity_sources
        and profile in {"development", "desktop"}
    )
    desktop_enabled = bool(enable_desktop_runtime and profile == "desktop")
    dedicated = {
        "memories": enable_stage_b_memories,
        "daily_actions": enable_stage_c_daily_actions,
        "decisions": enable_stage_d_decisions,
        "email": enable_stage_e_continuous_inputs,
        "calendar": enable_stage_e_continuous_inputs,
        "continuity": enable_stage_e_continuous_inputs,
        "microsoft_continuity_oauth": enable_stage_e_continuous_inputs,
        "local_macos_continuity": local_enabled,
        "desktop_runtime": desktop_enabled,
    }
    capabilities = {}
    for name, (stage, status, reason) in _CAPABILITY_STATUSES.items():
        if name == "local_macos_continuity":
            enabled = local_enabled
        elif name == "desktop_runtime":
            enabled = desktop_enabled
        else:
            enabled = (
                status == "stable"
                or enable_unaccepted_stages
                or dedicated.get(name, False)
            )
        capabilities[name] = StageCapability(
            stage=stage,
            status=status,
            enabled=enabled,
            reason=(
                "enabled by local macOS flag"
                if status != "stable"
                and local_enabled
                and name == "local_macos_continuity"
                and not enable_stage_e_continuous_inputs
                else "enabled by desktop runtime flag"
                if status != "stable"
                and desktop_enabled
                and name == "desktop_runtime"
                else "enabled by dedicated stage flag"
                if status != "stable" and dedicated.get(name, False)
                else (
                    "enabled by unaccepted-stage override"
                    if status != "stable" and enable_unaccepted_stages
                    else reason
                )
            ),
        )
    return capabilities
