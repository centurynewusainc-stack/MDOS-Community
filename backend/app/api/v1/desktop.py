import logging
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request

from app.core.deps import permissions_for
from app.core.security import create_access_token
from app.database import get_db
from app.schemas.auth import UserResponse
from app.schemas.desktop import (
    DesktopBootstrapRequest,
    DesktopBootstrapResponse,
    DesktopRevokePreviewResponse,
    DesktopRevokeRequest,
    DesktopRuntimeStatusResponse,
    DesktopSourcePreviewRequest,
    DesktopSourcePreviewResponse,
    DesktopSourceRegisterRequest,
    DesktopSourceStateRequest,
    DesktopSourceSummary,
)
from app.schemas.organization import OrganizationResponse
from app.services.desktop_auth import (
    DesktopWorkspaceConflict,
    bootstrap_local_workspace,
    desktop_token_matches,
    load_local_workspace,
)
from app.services.desktop_source_lifecycle import (
    DesktopSourceLifecycleError,
    desktop_source_summary,
    preview_desktop_root,
    preview_desktop_source_revoke,
    register_desktop_source,
    revoke_desktop_source,
    set_desktop_source_enabled,
)
from app.services.rag_service import cleanup_document_generation
from app.services.desktop_runtime import desktop_runtime_report


router = APIRouter(prefix="/desktop", tags=["desktop"])
logger = logging.getLogger("mdos.desktop")


async def require_desktop_token(
    x_mdos_desktop_token: str | None = Header(
        default=None,
        alias="X-MDOS-Desktop-Token",
    ),
) -> None:
    if not desktop_token_matches(x_mdos_desktop_token):
        logger.warning("desktop_auth_failed")
        raise HTTPException(status_code=401, detail="desktop_auth_failed")


async def require_installation_id(
    x_mdos_installation_id: Annotated[
        UUID | None,
        Header(alias="X-MDOS-Installation-ID"),
    ] = None,
) -> UUID:
    if x_mdos_installation_id is None:
        raise HTTPException(status_code=401, detail="desktop_installation_required")
    return x_mdos_installation_id


def _desktop_lifecycle_http_error(exc: DesktopSourceLifecycleError) -> HTTPException:
    code = str(exc)
    if code == "desktop source was not found":
        return HTTPException(status_code=404, detail="desktop_source_not_found")
    if "active ingestion job" in code:
        return HTTPException(status_code=409, detail="desktop_source_job_active")
    if "confirmation" in code:
        return HTTPException(status_code=409, detail="desktop_revoke_confirmation_invalid")
    if "authorization was revoked but database" in code:
        return HTTPException(status_code=503, detail="desktop_source_repair_required")
    return HTTPException(status_code=409, detail="desktop_source_operation_failed")


def _cleanup_revoked_generation(document_id: UUID, generation: UUID) -> None:
    try:
        cleanup_document_generation(str(document_id), str(generation))
    except Exception:
        logger.exception(
            "desktop_source_vector_cleanup_failed document_id=%s", document_id
        )


@router.post("/bootstrap", response_model=DesktopBootstrapResponse)
async def bootstrap(
    data: DesktopBootstrapRequest,
    _desktop_auth: None = Depends(require_desktop_token),
    db=Depends(get_db),
) -> DesktopBootstrapResponse:
    try:
        workspace = await bootstrap_local_workspace(db, data.installation_id)
    except DesktopWorkspaceConflict as exc:
        logger.error("desktop_workspace_conflict code=%s", str(exc))
        raise HTTPException(
            status_code=409,
            detail="desktop_workspace_conflict",
        ) from exc

    access_token = create_access_token(
        {
            "sub": str(workspace.user.id),
            "org_id": str(workspace.organization.id),
        }
    )
    return DesktopBootstrapResponse(
        access_token=access_token,
        user=UserResponse.model_validate(workspace.user),
        organization=OrganizationResponse.model_validate(workspace.organization),
        role=workspace.membership.role.value,
        permissions=permissions_for(workspace.membership.role),
    )


@router.get("/runtime-status", response_model=DesktopRuntimeStatusResponse)
async def runtime_status(
    request: Request,
    _desktop_auth: None = Depends(require_desktop_token),
) -> DesktopRuntimeStatusResponse:
    local_agent_task = getattr(
        request.app.state,
        "desktop_local_agent_task",
        None,
    )
    configured_agent_status = getattr(
        request.app.state,
        "desktop_local_agent_status",
        "disabled",
    )
    local_agent_status = (
        "unavailable"
        if local_agent_task is not None and local_agent_task.done()
        else configured_agent_status
    )
    return DesktopRuntimeStatusResponse.model_validate(
        await desktop_runtime_report(
            schema_status=getattr(
                request.app.state,
                "desktop_schema_status",
                "unavailable",
            ),
            registry_status=getattr(
                request.app.state,
                "desktop_root_registry_status",
                "unavailable",
            ),
            local_agent_status=local_agent_status,
            bridge_status=getattr(
                request.app.state,
                "desktop_bridge_status",
                "unavailable",
            ),
        )
    )


@router.post(
    "/local-sources/preview",
    response_model=DesktopSourcePreviewResponse,
)
async def preview_local_folder(
    data: DesktopSourcePreviewRequest,
    _desktop_auth: None = Depends(require_desktop_token),
) -> DesktopSourcePreviewResponse:
    try:
        payload = await preview_desktop_root(
            Path(data.candidate_path),
            include_patterns=data.include_patterns,
            exclude_patterns=data.exclude_patterns,
        )
    except DesktopSourceLifecycleError as exc:
        raise HTTPException(
            status_code=400,
            detail="desktop_source_preview_failed",
        ) from exc
    return DesktopSourcePreviewResponse.model_validate(payload)


@router.post(
    "/local-sources/register",
    response_model=DesktopSourceSummary,
)
async def register_local_folder(
    data: DesktopSourceRegisterRequest,
    installation_id: UUID = Depends(require_installation_id),
    _desktop_auth: None = Depends(require_desktop_token),
    db=Depends(get_db),
) -> DesktopSourceSummary:
    try:
        workspace = await load_local_workspace(db, installation_id)
        source = await register_desktop_source(
            db,
            workspace=workspace,
            registry=None,
            candidate_path=Path(data.candidate_path),
            name=data.name,
            include_patterns=data.include_patterns,
            exclude_patterns=data.exclude_patterns,
            ai_content_policy=data.ai_content_policy,
        )
    except DesktopWorkspaceConflict as exc:
        raise HTTPException(
            status_code=409,
            detail="desktop_workspace_bootstrap_required",
        ) from exc
    except DesktopSourceLifecycleError as exc:
        raise _desktop_lifecycle_http_error(exc) from exc
    return DesktopSourceSummary.model_validate(desktop_source_summary(source))


@router.post(
    "/local-sources/{source_id}/state",
    response_model=DesktopSourceSummary,
)
async def set_local_source_state(
    source_id: UUID,
    data: DesktopSourceStateRequest,
    installation_id: UUID = Depends(require_installation_id),
    _desktop_auth: None = Depends(require_desktop_token),
    db=Depends(get_db),
) -> DesktopSourceSummary:
    try:
        workspace = await load_local_workspace(db, installation_id)
        source = await set_desktop_source_enabled(
            db,
            organization_id=workspace.organization.id,
            source_id=source_id,
            enabled=data.enabled,
        )
    except DesktopWorkspaceConflict as exc:
        raise HTTPException(
            status_code=409,
            detail="desktop_workspace_bootstrap_required",
        ) from exc
    except DesktopSourceLifecycleError as exc:
        raise _desktop_lifecycle_http_error(exc) from exc
    return DesktopSourceSummary.model_validate(desktop_source_summary(source))


@router.get(
    "/local-sources/{source_id}/revoke-preview",
    response_model=DesktopRevokePreviewResponse,
)
async def preview_local_source_revoke(
    source_id: UUID,
    retention_mode: Annotated[
        str,
        Query(pattern="^(keep_imported|delete_imported)$"),
    ],
    installation_id: UUID = Depends(require_installation_id),
    _desktop_auth: None = Depends(require_desktop_token),
    db=Depends(get_db),
) -> DesktopRevokePreviewResponse:
    try:
        workspace = await load_local_workspace(db, installation_id)
        payload = await preview_desktop_source_revoke(
            db,
            organization_id=workspace.organization.id,
            source_id=source_id,
            retention_mode=retention_mode,
        )
    except DesktopWorkspaceConflict as exc:
        raise HTTPException(
            status_code=409,
            detail="desktop_workspace_bootstrap_required",
        ) from exc
    except DesktopSourceLifecycleError as exc:
        raise _desktop_lifecycle_http_error(exc) from exc
    return DesktopRevokePreviewResponse.model_validate(payload)


@router.post(
    "/local-sources/{source_id}/revoke",
    response_model=DesktopSourceSummary,
)
async def revoke_local_folder(
    source_id: UUID,
    data: DesktopRevokeRequest,
    background_tasks: BackgroundTasks,
    installation_id: UUID = Depends(require_installation_id),
    _desktop_auth: None = Depends(require_desktop_token),
    db=Depends(get_db),
) -> DesktopSourceSummary:
    try:
        workspace = await load_local_workspace(db, installation_id)
        source, generations = await revoke_desktop_source(
            db,
            organization_id=workspace.organization.id,
            actor_id=workspace.user.id,
            source_id=source_id,
            retention_mode=data.retention_mode,
            confirmation_token=data.confirmation_token,
        )
    except DesktopWorkspaceConflict as exc:
        raise HTTPException(
            status_code=409,
            detail="desktop_workspace_bootstrap_required",
        ) from exc
    except DesktopSourceLifecycleError as exc:
        raise _desktop_lifecycle_http_error(exc) from exc
    for document_id, generation in generations:
        background_tasks.add_task(
            _cleanup_revoked_generation,
            document_id,
            generation,
        )
    return DesktopSourceSummary.model_validate(desktop_source_summary(source))
