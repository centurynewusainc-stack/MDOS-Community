from contextlib import asynccontextmanager
import asyncio
import logging
import os
import time
import uuid
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.config import Config
from app.config import cors_allowed_origins, settings
from app.database import engine
from app.api.v1.router import api_router
from app.product_capabilities import stage_capabilities
from app.services.digest_service import digest_scheduler_loop
from app.services.daily_action_reminders import daily_action_reminder_scheduler_loop
from app.services.work_secretary_runtime import work_secretary_scheduler_loop
from app.services.continuity_sync_service import (
    continuity_sync_scheduler_loop,
    continuity_sync_worker_loop,
)
from app.services.continuity_disconnect_service import (
    continuity_disconnect_recovery_loop,
)
from app.services.system_health import readiness_report
from app.api_errors import install_business_error_handlers
from app.local_connector import local_agent_loop
from app.services.desktop_root_registry import DesktopRootRegistry, DesktopRootRegistryError

logger = logging.getLogger("mdos.api")


def _read_schema_revisions(sync_connection) -> tuple[str | None, str | None]:
    current = MigrationContext.configure(sync_connection).get_current_revision()
    alembic_config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    scripts = ScriptDirectory.from_config(alembic_config)
    return current, scripts.get_current_head()


@asynccontextmanager
async def lifespan(app: FastAPI):
    capabilities = stage_capabilities(
        settings.ENABLE_UNACCEPTED_STAGES,
        enable_stage_b_memories=settings.ENABLE_STAGE_B_MEMORIES,
        enable_stage_c_daily_actions=settings.ENABLE_STAGE_C_DAILY_ACTIONS,
        enable_stage_d_decisions=settings.ENABLE_STAGE_D_DECISIONS,
        enable_stage_e_continuous_inputs=settings.ENABLE_STAGE_E_CONTINUOUS_INPUTS,
        enable_macos_continuity_sources=settings.ENABLE_MACOS_CONTINUITY_SOURCES,
        enable_desktop_runtime=settings.ENABLE_DESKTOP_RUNTIME,
        deployment_profile=settings.DEPLOYMENT_PROFILE,
    )
    desktop_enabled = capabilities["desktop_runtime"].enabled
    current_revision = None
    head_revision = None
    database_available = True
    try:
        async with engine.connect() as conn:
            current_revision, head_revision = await conn.run_sync(_read_schema_revisions)
    except Exception as exc:
        if not desktop_enabled:
            raise
        database_available = False
        logger.error(
            "desktop_database_unavailable error_type=%s",
            type(exc).__name__,
        )
    background_tasks = []
    app.state.desktop_schema_status = (
        "ready"
        if database_available and current_revision == head_revision
        else ("mismatch" if database_available else "unavailable")
    )
    app.state.desktop_root_registry_status = "disabled"
    app.state.desktop_local_agent_status = "disabled"
    app.state.desktop_local_agent_task = None
    bridge_path = os.environ.get("MDOS_DESKTOP_BRIDGE_PATH", "")
    app.state.desktop_bridge_status = (
        "ready"
        if bridge_path
        and Path(bridge_path).is_absolute()
        and Path(bridge_path).suffix == ".app"
        and Path(bridge_path).is_dir()
        and not Path(bridge_path).is_symlink()
        else "unavailable"
    )
    registry_safe = False
    if desktop_enabled:
        try:
            DesktopRootRegistry().active_roots()
            registry_safe = True
            app.state.desktop_root_registry_status = "ready"
        except DesktopRootRegistryError:
            app.state.desktop_root_registry_status = "unavailable"
            logger.error("desktop_root_registry_unavailable")
    if capabilities["email_delivery"].enabled and settings.DIGEST_ENABLED:
        background_tasks.append(asyncio.create_task(digest_scheduler_loop()))
    if not database_available or current_revision != head_revision:
        logger.warning(
            "database_revision_mismatch current=%s expected=%s; startup DDL is disabled",
            current_revision,
            head_revision,
        )
    else:
        from app.services.ingestion_service import cloud_sync_scheduler_loop, resume_incomplete_jobs

        if (
            capabilities["daily_actions"].enabled
            and settings.ENABLE_STAGE_C_DAILY_ACTIONS
            and settings.DAILY_ACTION_REMINDERS_ENABLED
        ):
            background_tasks.append(
                asyncio.create_task(daily_action_reminder_scheduler_loop())
            )

        resumed_cloud = await resume_incomplete_jobs(source_kind="microsoft_graph")
        if capabilities["daily_actions"].enabled and settings.ENABLE_STAGE_C_DAILY_ACTIONS and settings.WORK_SECRETARY_AUTOMATION_ENABLED:
            background_tasks.append(asyncio.create_task(work_secretary_scheduler_loop()))
        resumed_documents = await resume_incomplete_jobs(job_kind="document_process")
        resumed_memories = await resume_incomplete_jobs(job_kind="memory_extract")
        if resumed_cloud or resumed_documents or resumed_memories:
            logger.info(
                "resumed_ingestion_jobs cloud=%d documents=%d memories=%d",
                resumed_cloud,
                resumed_documents,
                resumed_memories,
            )
        background_tasks.append(asyncio.create_task(cloud_sync_scheduler_loop()))
        if desktop_enabled and registry_safe:
            local_agent_task = asyncio.create_task(local_agent_loop())
            background_tasks.append(local_agent_task)
            app.state.desktop_local_agent_task = local_agent_task
            app.state.desktop_local_agent_status = "ready"
        if (
            capabilities["continuity"].enabled
            or capabilities["local_macos_continuity"].enabled
        ):
            # The worker makes manually queued jobs usable even while automatic
            # scheduling is disabled.  It claims work through the existing
            # durable lease/fence protocol.
            background_tasks.append(asyncio.create_task(continuity_sync_worker_loop()))
            # Cleanup/revoke recovery is a safety lifecycle, not an opt-in
            # source synchronization policy. It always runs for an accepted
            # Stage E schema even when automatic source scheduling is off.
            background_tasks.append(
                asyncio.create_task(continuity_disconnect_recovery_loop())
            )
            if settings.CONTINUITY_SYNC_SCHEDULER_ENABLED:
                background_tasks.append(
                    asyncio.create_task(continuity_sync_scheduler_loop())
                )
    try:
        yield
    finally:
        for task in background_tasks:
            task.cancel()
        await asyncio.gather(*background_tasks, return_exceptions=True)


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    lifespan=lifespan,
)
install_business_error_handlers(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_allowed_origins(settings),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_observability(request, call_next):
    """Small, dependency-free trace trail for local development and production logs."""
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("request_failed id=%s method=%s path=%s", request_id, request.method, request.url.path)
        raise
    response.headers["X-Request-ID"] = request_id
    logger.info("request_completed id=%s method=%s path=%s status=%s duration_ms=%d", request_id, request.method, request.url.path, response.status_code, (time.perf_counter() - started) * 1000)
    return response

app.include_router(api_router)


@app.get("/health")
async def health():
    return {"status": "ok", "version": settings.APP_VERSION}


@app.get("/health/live")
async def health_live():
    """Process liveness only; never contact an external dependency."""

    return {"status": "alive", "version": settings.APP_VERSION}


@app.get("/health/ready")
async def health_ready():
    """Bounded dependency readiness with sanitized failure states."""

    report = await readiness_report()
    return JSONResponse(report, status_code=200 if report["status"] == "ready" else 503)
