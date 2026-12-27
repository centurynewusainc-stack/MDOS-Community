from dataclasses import asdict

from fastapi import APIRouter, Depends

from app.core.deps import get_current_user
from app.product_capabilities import stage_capabilities


def build_capabilities_router(
    *,
    enable_unaccepted_stages: bool,
    enable_stage_b_memories: bool = False,
    enable_stage_c_daily_actions: bool = False,
    enable_stage_d_decisions: bool = False,
    enable_stage_e_continuous_inputs: bool = False,
    enable_macos_continuity_sources: bool = False,
    enable_desktop_runtime: bool = False,
    deployment_profile: object = "development",
) -> APIRouter:
    router = APIRouter(prefix="/capabilities", tags=["capabilities"])

    @router.get("")
    async def get_capabilities(_user=Depends(get_current_user)):
        return {
            name: asdict(capability)
            for name, capability in stage_capabilities(
                enable_unaccepted_stages,
                enable_stage_b_memories=enable_stage_b_memories,
                enable_stage_c_daily_actions=enable_stage_c_daily_actions,
                enable_stage_d_decisions=enable_stage_d_decisions,
                enable_stage_e_continuous_inputs=enable_stage_e_continuous_inputs,
                enable_macos_continuity_sources=enable_macos_continuity_sources,
                enable_desktop_runtime=enable_desktop_runtime,
                deployment_profile=deployment_profile,
            ).items()
        }

    return router
