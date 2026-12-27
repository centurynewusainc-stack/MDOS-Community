from fastapi import APIRouter
from app.config import DeploymentProfile, settings
from app.product_capabilities import stage_capabilities
from app.api.v1.auth import router as auth_router
from app.api.v1.organizations import router as org_router
from app.api.v1.documents import router as doc_router
from app.api.v1.agents import router as agent_router
from app.api.v1.dashboard import router as dashboard_router
from app.api.v1.comments import router as comment_router
from app.api.v1.organization_settings import router as organization_settings_router
from app.api.v1.projects import router as project_router
from app.api.v1.workflows import router as workflow_router
from app.api.v1.search import router as search_router
from app.api.v1.billing import router as billing_router
from app.api.v1.analytics import router as analytics_router
from app.api.v1.notifications import router as notifications_router
from app.api.v1.sources import router as sources_router
from app.api.v1.memories import router as memories_router
from app.api.v1.daily_actions import router as daily_actions_router
from app.api.v1.work_secretary import router as work_secretary_router
from app.api.v1.daily_action_delivery import router as daily_action_delivery_router
from app.api.v1.decisions import router as decisions_router
from app.api.v1.email import (
    legacy_email_actions_router,
    legacy_email_sources_router,
    read_only_email_router,
)
from app.api.v1.calendar import legacy_calendar_sources_router, read_only_calendar_router
from app.api.v1.chat import router as ai_chat_router
from app.api.v1.chat_sources import (
    router as chat_sources_router,
    chat_messages_router,
)
from app.api.v1.meetings import router as meetings_router
from app.api.v1.executions import router as executions_router
from app.api.v1.growth import router as growth_router
from app.api.v1.executive import router as executive_router
from app.api.v1.timeline import router as timeline_router
from app.api.v1.capabilities import build_capabilities_router
from app.api.v1.continuity import router as continuity_router
from app.api.v1.local_continuity import router as local_continuity_router
from app.api.v1.reminders import router as reminders_router
from app.api.v1.desktop import router as desktop_router


_LOCAL_CONTINUITY_ROUTES = frozenset(
    {
        ("GET", "/continuity/accounts"),
        ("GET", "/continuity/accounts/{account_id}"),
        ("GET", "/continuity/accounts/{account_id}/collections"),
        ("GET", "/continuity/accounts/{account_id}/scope"),
        ("PUT", "/continuity/accounts/{account_id}/scope"),
        ("POST", "/continuity/accounts/{account_id}/sync"),
        ("GET", "/continuity/sync-jobs/{job_id}"),
        ("GET", "/continuity/accounts/{account_id}/disconnect-preview"),
        ("POST", "/continuity/accounts/{account_id}/disconnect"),
    }
)
_MEMORY_PIPELINE_ROUTES = frozenset({("GET", "/continuity/pipeline-status")})
_LOCAL_EMAIL_ROUTES = frozenset(
    {
        ("GET", "/email/messages"),
        ("GET", "/email/messages/{message_id}"),
        ("GET", "/email/threads/{conversation_id}"),
    }
)
_LOCAL_CALENDAR_ROUTES = frozenset(
    {
        ("GET", "/calendar/events"),
        ("GET", "/calendar/events/{event_id}"),
    }
)
_LOCAL_REMINDER_ROUTES = frozenset(
    {
        ("GET", "/reminders"),
        ("GET", "/reminders/{reminder_id}"),
    }
)
_STAGE_E_REMINDER_ROUTES = frozenset(
    {
        ("POST", "/reminders/{reminder_id}/analyze"),
    }
)
_LOCAL_MACOS_ROUTES = frozenset(
    {
        ("GET", "/continuity/local-macos/status"),
        ("POST", "/continuity/local-macos/connect"),
        ("POST", "/continuity/local-macos/preview"),
        ("POST", "/continuity/local-macos/permissions/{source_kind}/request"),
        ("GET", "/continuity/local-macos/accounts/{account_id}/channels"),
        (
            "PUT",
            "/continuity/local-macos/accounts/{account_id}/channels/{source_kind}",
        ),
        (
            "POST",
            "/continuity/local-macos/accounts/{account_id}/channels/{source_kind}/rescan",
        ),
    }
)


def _explicit_routes(
    source: APIRouter, allowed: frozenset[tuple[str, str]]
) -> APIRouter:
    """Copy only reviewed path/method pairs; future routes remain closed."""

    selected = APIRouter()
    selected.routes.extend(
        route
        for route in source.routes
        if route.methods
        and all((method, route.path) in allowed for method in route.methods)
    )
    return selected


def build_api_router(
    *,
    enable_unaccepted_stages: bool,
    enable_stage_b_memories: bool = False,
    enable_stage_c_daily_actions: bool = False,
    enable_stage_d_decisions: bool = False,
    enable_stage_e_continuous_inputs: bool = False,
    enable_macos_continuity_sources: bool = False,
    enable_desktop_runtime: bool = False,
    deployment_profile: object = DeploymentProfile.DEVELOPMENT,
) -> APIRouter:
    api_router = APIRouter(prefix="/api/v1")
    router_groups = (
        ("auth", (auth_router,)),
        ("organizations", (org_router,)),
        ("documents", (doc_router,)),
        ("agents", (agent_router,)),
        ("dashboard", (dashboard_router,)),
        ("comments", (comment_router,)),
        ("organization_settings", (organization_settings_router,)),
        ("projects", (project_router,)),
        ("workflows", (workflow_router,)),
        ("search", (search_router,)),
        ("billing", (billing_router,)),
        ("analytics", (analytics_router,)),
        ("notifications", (notifications_router,)),
        ("sources", (sources_router,)),
        ("memories", (memories_router,)),
        ("daily_actions", (daily_actions_router, work_secretary_router)),
        ("decisions", (decisions_router,)),
        ("email", (read_only_email_router,)),
        ("calendar", (read_only_calendar_router,)),
        ("email_delivery", (daily_action_delivery_router,)),
        ("chat", (ai_chat_router,)),
        ("chat_sources", (chat_sources_router, chat_messages_router)),
        ("meetings", (meetings_router,)),
        ("executions", (executions_router,)),
        ("growth", (growth_router,)),
        ("executive", (executive_router,)),
        ("timeline", (timeline_router,)),
    )
    capabilities = stage_capabilities(
        enable_unaccepted_stages,
        enable_stage_b_memories=enable_stage_b_memories,
        enable_stage_c_daily_actions=enable_stage_c_daily_actions,
        enable_stage_d_decisions=enable_stage_d_decisions,
        enable_stage_e_continuous_inputs=enable_stage_e_continuous_inputs,
        enable_macos_continuity_sources=enable_macos_continuity_sources,
        enable_desktop_runtime=enable_desktop_runtime,
        deployment_profile=deployment_profile,
    )
    for capability, routers in router_groups:
        if capabilities[capability].enabled:
            for router in routers:
                api_router.include_router(router)
    if (
        capabilities["memories"].enabled
        and not capabilities["microsoft_continuity_oauth"].enabled
    ):
        api_router.include_router(
            _explicit_routes(continuity_router, _MEMORY_PIPELINE_ROUTES)
        )
    if capabilities["microsoft_continuity_oauth"].enabled:
        api_router.include_router(continuity_router)
    if capabilities["continuity"].enabled:
        api_router.include_router(
            _explicit_routes(reminders_router, _STAGE_E_REMINDER_ROUTES)
        )
    if capabilities["local_macos_continuity"].enabled:
        if not capabilities["microsoft_continuity_oauth"].enabled:
            api_router.include_router(
                _explicit_routes(continuity_router, _LOCAL_CONTINUITY_ROUTES)
            )
            api_router.include_router(
                _explicit_routes(read_only_email_router, _LOCAL_EMAIL_ROUTES)
            )
            api_router.include_router(
                _explicit_routes(read_only_calendar_router, _LOCAL_CALENDAR_ROUTES)
            )
        api_router.include_router(
            _explicit_routes(reminders_router, _LOCAL_REMINDER_ROUTES)
        )
        api_router.include_router(
            _explicit_routes(local_continuity_router, _LOCAL_MACOS_ROUTES)
        )
    if capabilities["desktop_runtime"].enabled:
        api_router.include_router(desktop_router)
    if (
        enable_unaccepted_stages
        and settings.DEPLOYMENT_PROFILE
        in {DeploymentProfile.DEVELOPMENT, DeploymentProfile.PRIVATE}
    ):
        api_router.include_router(legacy_email_sources_router)
        api_router.include_router(legacy_email_actions_router)
        api_router.include_router(legacy_calendar_sources_router)
    api_router.include_router(
        build_capabilities_router(
            enable_unaccepted_stages=enable_unaccepted_stages,
            enable_stage_b_memories=enable_stage_b_memories,
            enable_stage_c_daily_actions=enable_stage_c_daily_actions,
            enable_stage_d_decisions=enable_stage_d_decisions,
            enable_stage_e_continuous_inputs=enable_stage_e_continuous_inputs,
            enable_macos_continuity_sources=enable_macos_continuity_sources,
            enable_desktop_runtime=enable_desktop_runtime,
            deployment_profile=deployment_profile,
        )
    )
    return api_router


api_router = build_api_router(
    enable_unaccepted_stages=settings.ENABLE_UNACCEPTED_STAGES,
    enable_stage_b_memories=settings.ENABLE_STAGE_B_MEMORIES,
    enable_stage_c_daily_actions=settings.ENABLE_STAGE_C_DAILY_ACTIONS,
    enable_stage_d_decisions=settings.ENABLE_STAGE_D_DECISIONS,
    enable_stage_e_continuous_inputs=settings.ENABLE_STAGE_E_CONTINUOUS_INPUTS,
    enable_macos_continuity_sources=settings.ENABLE_MACOS_CONTINUITY_SOURCES,
    enable_desktop_runtime=settings.ENABLE_DESKTOP_RUNTIME,
    deployment_profile=settings.DEPLOYMENT_PROFILE,
)
