import base64
import hashlib
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import DeploymentProfile, settings
from app.connectors.registry import get_connector, provider_catalog
from app.core.deps import get_current_user, get_current_membership, require_admin, role_ge
from app.database import get_db
from app.models.ingestion import ConnectorOAuthState, DataSource, IngestionJob, SourceFile
from app.models.organization import MemberRole, OrganizationMember
from app.models.user import User
from app.schemas.ingestion import (
    CloudAuthorizeRequest,
    CloudAuthorizeResponse,
    ConnectorCapabilityResponse,
    CloudDriveResponse,
    CloudProviderResponse,
    CloudScheduleUpdate,
    CloudScopeUpdate,
    CloudSiteResponse,
    DataSourceCreate,
    DataSourceResponse,
    IngestionJobResponse,
    SourceFileResponse,
    SourcePreviewResponse,
)
from app.services.ingestion_service import (
    cloud_access_context,
    enqueue_ingestion_job,
    preview_source,
    retry_job_fields,
)
from app.services.local_source import LocalSourceError, validate_source_root

router = APIRouter(prefix="/sources", tags=["sources"])
logger = logging.getLogger("mdos.sources")


def _source_response(source: DataSource) -> DataSourceResponse:
    """Local host paths are never an API disclosure, including to members."""

    payload = DataSourceResponse.model_validate(source).model_dump()
    if source.kind == "local_directory":
        payload["root_path"] = "<local-authorized-root>"
        config = source.connection_config if isinstance(source.connection_config, dict) else {}
        display_path = config.get("display_path")
        payload["display_path"] = (
            display_path
            if isinstance(display_path, str)
            and display_path.startswith(("~/", "…/"))
            and not any(ord(character) < 32 or ord(character) == 127 for character in display_path)
            else None
        )
        payload["connection_config"] = {
            key: value
            for key, value in config.items()
            if key not in {"desktop_authorization_id", "display_path"}
        } or None
    return DataSourceResponse.model_validate(payload)


async def _get_source(db: AsyncSession, source_id: UUID, org_id: UUID) -> DataSource:
    result = await db.execute(
        select(DataSource).where(DataSource.id == source_id, DataSource.organization_id == org_id)
    )
    source = result.scalar_one_or_none()
    if not source:
        raise HTTPException(status_code=404, detail="数据源不存在")
    return source


@router.get("", response_model=list[DataSourceResponse])
async def list_sources(
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(DataSource).where(DataSource.organization_id == org_id).order_by(DataSource.created_at.desc())
    )
    return [_source_response(source) for source in result.scalars().all()]


@router.get("/connector-capabilities", response_model=dict[str, ConnectorCapabilityResponse])
async def get_connector_capabilities(
    _user: User = Depends(get_current_user),
):
    from app.local_connector import connector_capabilities

    return connector_capabilities()


@router.get("/providers", response_model=list[CloudProviderResponse])
async def list_cloud_providers(
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    _membership=Depends(get_current_membership),
):
    return [CloudProviderResponse.model_validate(item) for item in provider_catalog()]


async def _get_microsoft_source(
    db: AsyncSession,
    source_id: UUID,
    org_id: UUID,
) -> DataSource:
    source = await _get_source(db, source_id, org_id)
    if source.kind != "microsoft_graph":
        raise HTTPException(status_code=409, detail="该数据源不是 Microsoft 云盘")
    if not source.enabled or source.status in {"disabled", "disconnected"}:
        raise HTTPException(status_code=409, detail="云盘连接已断开，请重新授权")
    return source


@router.get("/{source_id}/scope/sites", response_model=list[CloudSiteResponse])
async def search_microsoft_sites(
    source_id: UUID,
    query: str = Query(min_length=1, max_length=120),
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_admin),
):
    source = await _get_microsoft_source(db, source_id, org_id)
    connector, access_token, _drive_id = await cloud_access_context(db, source)
    try:
        sites = await connector.search_sites(access_token, query)
    except Exception as exc:
        logger.warning("microsoft_site_search_failed source_id=%s error=%s", source.id, type(exc).__name__)
        raise HTTPException(status_code=502, detail="读取 SharePoint 站点失败") from exc
    return [CloudSiteResponse(**site.__dict__) for site in sites]


@router.get("/{source_id}/scope/drives", response_model=list[CloudDriveResponse])
async def list_microsoft_drives(
    source_id: UUID,
    org_id: UUID = Query(...),
    site_id: str | None = Query(default=None, max_length=500),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_admin),
):
    source = await _get_microsoft_source(db, source_id, org_id)
    connector, access_token, _drive_id = await cloud_access_context(db, source)
    try:
        drives = await connector.list_drives(access_token, site_id)
    except Exception as exc:
        logger.warning("microsoft_drive_list_failed source_id=%s error=%s", source.id, type(exc).__name__)
        raise HTTPException(status_code=502, detail="读取 Microsoft 文档库失败") from exc
    return [CloudDriveResponse(**drive.__dict__) for drive in drives]


@router.put("/{source_id}/scope", response_model=DataSourceResponse)
async def update_microsoft_scope(
    source_id: UUID,
    data: CloudScopeUpdate,
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_admin),
):
    source = await _get_microsoft_source(db, source_id, org_id)
    current_drive_id = (source.connection_config or {}).get("drive_id")
    if current_drive_id == data.drive_id:
        return DataSourceResponse.model_validate(source)
    file_count = await db.scalar(select(func.count(SourceFile.id)).where(SourceFile.source_id == source.id))
    if file_count:
        raise HTTPException(status_code=409, detail="已有同步文档，暂不允许切换文档库；请新建连接")
    running_count = await db.scalar(
        select(func.count(IngestionJob.id)).where(
            IngestionJob.source_id == source.id,
            IngestionJob.status.in_(["queued", "running"]),
        )
    )
    if running_count:
        raise HTTPException(status_code=409, detail="同步任务运行中，不能切换文档库")
    connector, access_token, _drive_id = await cloud_access_context(db, source)
    try:
        candidates = await connector.list_drives(access_token, data.site_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="验证 Microsoft 文档库失败") from exc
    drive = next((item for item in candidates if item.id == data.drive_id), None)
    if not drive:
        raise HTTPException(status_code=400, detail="所选文档库不可访问或不属于当前范围")
    locator = f"graph://drives/{drive.id}"
    duplicate = await db.scalar(
        select(func.count(DataSource.id)).where(
            DataSource.organization_id == org_id,
            DataSource.kind == "microsoft_graph",
            DataSource.root_path == locator,
            DataSource.id != source.id,
        )
    )
    if duplicate:
        raise HTTPException(status_code=409, detail="该文档库已经连接")
    source.root_path = locator
    source.sync_cursor = None
    source.status = "connected"
    source.last_error = None
    source.connection_config = {
        "drive_id": drive.id,
        "drive_name": drive.name,
        "drive_type": drive.drive_type,
        "web_url": drive.web_url,
        "owner_name": drive.owner_name,
        "site_id": data.site_id,
    }
    await db.commit()
    await db.refresh(source)
    return DataSourceResponse.model_validate(source)


@router.put("/{source_id}/schedule", response_model=DataSourceResponse)
async def update_cloud_schedule(
    source_id: UUID,
    data: CloudScheduleUpdate,
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_admin),
):
    source = await _get_microsoft_source(db, source_id, org_id)
    source.auto_sync = data.enabled
    source.sync_interval_minutes = data.interval_minutes
    source.next_sync_at = (
        datetime.now(timezone.utc) + timedelta(minutes=data.interval_minutes)
        if data.enabled
        else None
    )
    await db.commit()
    await db.refresh(source)
    return DataSourceResponse.model_validate(source)


@router.post(
    "/providers/microsoft_graph/authorize",
    response_model=CloudAuthorizeResponse,
)
async def authorize_microsoft_graph(
    data: CloudAuthorizeRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_admin),
):
    connector = get_connector("microsoft_graph")
    if not connector.configured:
        raise HTTPException(status_code=503, detail="OneDrive / SharePoint 尚未配置服务端应用")
    code_verifier = secrets.token_urlsafe(64)
    now = datetime.now(timezone.utc)
    await db.execute(
        delete(ConnectorOAuthState).where(ConnectorOAuthState.expires_at < now)
    )
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    oauth_state = ConnectorOAuthState(
        organization_id=org_id,
        user_id=current_user.id,
        provider=connector.provider,
        source_name=data.name.strip(),
        code_verifier=code_verifier,
        expires_at=now + timedelta(minutes=10),
    )
    db.add(oauth_state)
    await db.commit()
    await db.refresh(oauth_state)
    return CloudAuthorizeResponse(
        provider=connector.provider,
        authorization_url=connector.authorization_url(str(oauth_state.id), code_challenge),
        expires_in=600,
    )


@router.get("/oauth/microsoft/callback", include_in_schema=False)
async def microsoft_graph_callback(
    code: str | None = Query(default=None),
    state_token: str | None = Query(default=None, alias="state"),
    error: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    if not state_token:
        raise HTTPException(status_code=400, detail="缺少 OAuth state")
    try:
        oauth_state_id = UUID(state_token)
    except ValueError:
        raise HTTPException(status_code=400, detail="OAuth state 无效或已过期") from None
    state_result = await db.execute(
        select(ConnectorOAuthState)
        .where(
            ConnectorOAuthState.id == oauth_state_id,
            ConnectorOAuthState.provider == "microsoft_graph",
        )
        .with_for_update()
    )
    oauth_state = state_result.scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if not oauth_state or oauth_state.consumed_at is not None or oauth_state.expires_at <= now:
        raise HTTPException(status_code=400, detail="OAuth state 无效或已过期")
    org_id = oauth_state.organization_id
    user_id = oauth_state.user_id
    membership_result = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == user_id,
        )
    )
    membership = membership_result.scalar_one_or_none()
    if not membership or not role_ge(membership.role, MemberRole.ADMIN):
        raise HTTPException(status_code=403, detail="当前用户不再具备连接云盘的权限")

    redirect_base = settings.FRONTEND_URL.rstrip("/") + "/knowledge"
    code_verifier = oauth_state.code_verifier
    source_name = oauth_state.source_name
    oauth_state.consumed_at = now
    await db.commit()
    if error or not code:
        return RedirectResponse(f"{redirect_base}?{urlencode({'source_error': error or 'authorization_failed'})}")

    connector = get_connector("microsoft_graph")
    try:
        tokens = await connector.exchange_code(code, code_verifier)
        drive = await connector.get_default_drive(tokens.access_token)
    except Exception as exc:
        logger.warning(
            "microsoft_graph_connection_failed org_id=%s user_id=%s error=%s",
            org_id,
            user_id,
            type(exc).__name__,
        )
        return RedirectResponse(f"{redirect_base}?source_error=microsoft_connection_failed")

    locator = f"graph://drives/{drive.id}"
    existing_result = await db.execute(
        select(DataSource).where(
            DataSource.organization_id == org_id,
            DataSource.kind == connector.provider,
            DataSource.root_path == locator,
        )
    )
    source = existing_result.scalar_one_or_none()
    if source is None:
        source = DataSource(
            organization_id=org_id,
            created_by=user_id,
            name=source_name or drive.name,
            kind=connector.provider,
            root_path=locator,
            include_patterns=["**/*.md", "**/*.txt", "**/*.pdf", "**/*.docx", "**/*.xlsx", "**/*.pptx"],
            exclude_patterns=[],
            read_only=True,
        )
        db.add(source)
    source.status = "connected"
    source.enabled = True
    source.last_error = None
    source.connection_config = {
        "drive_id": drive.id,
        "drive_name": drive.name,
        "drive_type": drive.drive_type,
        "web_url": drive.web_url,
        "owner_name": drive.owner_name,
    }
    source.credential = json.dumps(
        {
            "access_token": tokens.access_token,
            "refresh_token": tokens.refresh_token,
            "scope": tokens.scope,
            "token_type": tokens.token_type,
        }
    )
    source.credential_expires_at = datetime.now(timezone.utc) + timedelta(seconds=tokens.expires_in)
    source.connected_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(source)
    return RedirectResponse(f"{redirect_base}?{urlencode({'source_connected': str(source.id)})}")


@router.post("", response_model=DataSourceResponse, status_code=status.HTTP_201_CREATED)
async def create_source(
    data: DataSourceCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_admin),
):
    if settings.DEPLOYMENT_PROFILE == DeploymentProfile.DESKTOP:
        raise HTTPException(
            status_code=409,
            detail="请使用桌面应用的原生文件夹选择器",
        )
    from app.local_connector import local_directory_available

    if not local_directory_available():
        raise HTTPException(status_code=409, detail="当前部署不提供本地目录连接器")
    try:
        root = validate_source_root(data.root_path)
    except LocalSourceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    source = DataSource(
        organization_id=org_id,
        created_by=current_user.id,
        name=data.name,
        kind="local_directory",
        root_path=str(root),
        device_id=settings.LOCAL_DEVICE_ID,
        include_patterns=data.include_patterns,
        exclude_patterns=data.exclude_patterns,
        read_only=True,
    )
    db.add(source)
    await db.flush()
    await db.refresh(source)
    return _source_response(source)


@router.post("/{source_id}/preview", response_model=SourcePreviewResponse)
async def preview_local_source(
    source_id: UUID,
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_admin),
):
    source = await _get_source(db, source_id, org_id)
    if source.kind != "local_directory":
        raise HTTPException(status_code=409, detail="预览只支持本地目录数据源")
    from app.local_connector import local_directory_available

    if not local_directory_available():
        raise HTTPException(status_code=409, detail="当前部署不提供本地目录连接器")
    try:
        return await preview_source(db, source)
    except LocalSourceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{source_id}/sync", response_model=IngestionJobResponse, status_code=status.HTTP_202_ACCEPTED)
async def sync_source(
    source_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_admin),
):
    source = await _get_source(db, source_id, org_id)
    locked_source = await db.execute(
        select(DataSource).where(DataSource.id == source.id).with_for_update()
    )
    source = locked_source.scalar_one()
    if not source.enabled:
        raise HTTPException(status_code=409, detail="数据源已停用")
    if source.kind not in {"microsoft_graph", "local_directory"}:
        raise HTTPException(status_code=409, detail="该云盘连接器尚未开放同步")
    if source.kind == "local_directory":
        from app.local_connector import local_directory_available

        if not local_directory_available():
            raise HTTPException(status_code=409, detail="当前部署不提供本地目录连接器")
        if (
            settings.DEPLOYMENT_PROFILE == DeploymentProfile.DESKTOP
            and settings.ENABLE_DESKTOP_RUNTIME
        ):
            from app.services.desktop_source_lifecycle import (
                DesktopSourceLifecycleError,
                validate_desktop_source_authorization,
            )

            try:
                validate_desktop_source_authorization(source)
            except DesktopSourceLifecycleError as exc:
                raise HTTPException(
                    status_code=409,
                    detail="桌面目录授权已撤销或不可用",
                ) from exc
    running_result = await db.execute(
        select(IngestionJob).where(
            IngestionJob.source_id == source.id,
            IngestionJob.status.in_(["queued", "running"]),
        )
    )
    if running_result.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="该数据源已有进行中的同步任务")
    job = IngestionJob(
        organization_id=org_id,
        source_id=source.id,
        requested_by=current_user.id,
        status="queued",
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)
    enqueue_ingestion_job(job.id)
    return IngestionJobResponse.model_validate(job)


@router.get("/{source_id}/jobs/latest", response_model=IngestionJobResponse | None)
async def get_latest_source_job(
    source_id: UUID,
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """Return the persisted latest job so reopening the panel restores truthful state."""

    source = await _get_source(db, source_id, org_id)
    result = await db.execute(
        select(IngestionJob)
        .where(
            IngestionJob.source_id == source.id,
            IngestionJob.organization_id == org_id,
        )
        .order_by(IngestionJob.created_at.desc())
        .limit(1)
    )
    job = result.scalar_one_or_none()
    return IngestionJobResponse.model_validate(job) if job is not None else None


@router.get("/{source_id}/files", response_model=list[SourceFileResponse])
async def list_source_files(
    source_id: UUID,
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    source = await _get_source(db, source_id, org_id)
    result = await db.execute(
        select(SourceFile)
        .where(SourceFile.source_id == source.id)
        .order_by(SourceFile.relative_path)
    )
    return [
        SourceFileResponse.model_validate(item).model_copy(
            update={"relative_path": item.historical_path or item.relative_path}
        )
        for item in result.scalars().all()
    ]


@router.get("/jobs/{job_id}", response_model=IngestionJobResponse)
async def get_ingestion_job(
    job_id: UUID,
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(IngestionJob).where(IngestionJob.id == job_id, IngestionJob.organization_id == org_id)
    )
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="摄取任务不存在")
    return IngestionJobResponse.model_validate(job)


@router.post("/jobs/{job_id}/retry", response_model=IngestionJobResponse, status_code=status.HTTP_202_ACCEPTED)
async def retry_ingestion_job(
    job_id: UUID,
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_admin),
):
    result = await db.execute(
        select(IngestionJob).where(
            IngestionJob.id == job_id,
            IngestionJob.organization_id == org_id,
        )
    )
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="摄取任务不存在")
    if job.status not in {"failed", "completed_with_errors"}:
        raise HTTPException(status_code=409, detail="只有失败或部分失败的任务可以重试")
    if job.attempt >= job.max_attempts:
        raise HTTPException(status_code=409, detail="该任务已达到最大尝试次数")
    source = await _get_source(db, job.source_id, org_id) if job.source_id else None
    if not source or not source.enabled:
        raise HTTPException(status_code=409, detail="数据源不存在或已停用")
    locked_source = await db.execute(
        select(DataSource).where(DataSource.id == source.id).with_for_update()
    )
    source = locked_source.scalar_one()
    running_result = await db.execute(
        select(IngestionJob).where(
            IngestionJob.source_id == source.id,
            IngestionJob.id != job.id,
            IngestionJob.status.in_(["queued", "running"]),
        )
    )
    if running_result.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="该数据源已有进行中的同步任务")
    retry = IngestionJob(**retry_job_fields(previous=job))
    db.add(retry)
    await db.commit()
    await db.refresh(retry)
    enqueue_ingestion_job(retry.id)
    return IngestionJobResponse.model_validate(retry)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect_source(
    source_id: UUID,
    org_id: UUID = Query(...),
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_admin),
):
    source = await _get_source(db, source_id, org_id)
    if (
        source.kind == "local_directory"
        and settings.DEPLOYMENT_PROFILE == DeploymentProfile.DESKTOP
    ):
        raise HTTPException(
            status_code=409,
            detail="请使用桌面应用的数据源撤销流程",
        )
    running_count = await db.scalar(
        select(func.count(IngestionJob.id)).where(
            IngestionJob.source_id == source.id,
            IngestionJob.status.in_(["queued", "running"]),
        )
    )
    if running_count:
        raise HTTPException(status_code=409, detail="同步任务运行中，暂时不能断开连接")
    source.enabled = False
    if source.kind != "microsoft_graph":
        source.status = "disabled"
        return
    source.status = "disconnected"
    source.credential = None
    source.credential_expires_at = None
    source.sync_cursor = None
    source.auto_sync = False
    source.next_sync_at = None
    source.connected_at = None
    source.last_error = None
