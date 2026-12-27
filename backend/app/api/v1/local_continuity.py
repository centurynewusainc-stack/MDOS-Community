"""Authenticated local-only macOS continuity connection endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.continuity_base import ProviderError
from app.core.deps import get_current_membership, get_current_user
from app.database import get_db
from app.models.organization import OrganizationMember
from app.models.user import User
from app.schemas.local_continuity import (
    LocalContinuityAccountResponse,
    LocalContinuityConnectRequest,
    LocalContinuityPreviewRequest,
    LocalContinuityPreviewResponse,
    LocalContinuityStatusResponse,
    LocalChannelAccountStatusResponse,
    LocalChannelRescanResponse,
    LocalChannelStatus,
    LocalChannelToggleRequest,
    LocalPermissionRequestResponse,
    LocalSourceKind,
)
from app.services.continuity_account_service import (
    ContinuityAccountDisconnected,
    ContinuityAccountNotFound,
)
from app.services.local_continuity_account_service import (
    LocalContinuityInvalidTime,
    LocalContinuityCleanupIncomplete,
    LocalContinuityChannelNotConfigured,
    LocalContinuityChannelPaused,
    LocalContinuityPermissionRequired,
    LocalContinuityUnavailable,
    connect_local_macos_account,
    local_macos_status,
    preview_local_macos_collections,
    request_local_macos_permission,
    get_local_macos_channel_status,
    rescan_local_macos_channel,
    set_local_macos_channel_enabled,
)


router = APIRouter(prefix="/continuity/local-macos", tags=["local-continuity"])


def _require_owner_membership(
    *, organization_id: UUID, current_user: User, membership: OrganizationMember
) -> None:
    if (
        membership.organization_id != organization_id
        or membership.user_id != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="local_continuity_not_found",
        )


@router.get("/status", response_model=LocalContinuityStatusResponse)
async def status_local_macos(
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
) -> LocalContinuityStatusResponse:
    _require_owner_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    return await local_macos_status()


@router.post(
    "/permissions/{source_kind}/request",
    response_model=LocalPermissionRequestResponse,
)
async def request_local_macos_permission_route(
    source_kind: LocalSourceKind,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
) -> LocalPermissionRequestResponse:
    _require_owner_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        return await request_local_macos_permission(source_kind=source_kind)
    except LocalContinuityUnavailable:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="bridge_unavailable",
        ) from None


def _raise_local_channel_error(exc: RuntimeError) -> None:
    if isinstance(exc, ContinuityAccountNotFound):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="continuity_account_not_found",
        ) from None
    if isinstance(exc, ContinuityAccountDisconnected):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="continuity_account_disconnected",
        ) from None
    if isinstance(exc, LocalContinuityChannelNotConfigured):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="local_channel_not_configured",
        ) from None
    if isinstance(exc, LocalContinuityChannelPaused):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="local_channel_paused",
        ) from None
    raise exc


@router.get(
    "/accounts/{account_id}/channels",
    response_model=LocalChannelAccountStatusResponse,
)
async def local_macos_channels(
    account_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> LocalChannelAccountStatusResponse:
    _require_owner_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        return await get_local_macos_channel_status(
            db,
            account_id=account_id,
            organization_id=org_id,
            user_id=current_user.id,
        )
    except RuntimeError as exc:
        _raise_local_channel_error(exc)


@router.put(
    "/accounts/{account_id}/channels/{source_kind}",
    response_model=LocalChannelStatus,
)
async def update_local_macos_channel(
    account_id: UUID,
    source_kind: LocalSourceKind,
    payload: LocalChannelToggleRequest,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> LocalChannelStatus:
    _require_owner_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        return await set_local_macos_channel_enabled(
            db,
            account_id=account_id,
            organization_id=org_id,
            user_id=current_user.id,
            source_kind=source_kind,
            sync_enabled=payload.sync_enabled,
        )
    except RuntimeError as exc:
        _raise_local_channel_error(exc)


@router.post(
    "/accounts/{account_id}/channels/{source_kind}/rescan",
    response_model=LocalChannelRescanResponse,
)
async def rescan_local_macos_channel_route(
    account_id: UUID,
    source_kind: LocalSourceKind,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> LocalChannelRescanResponse:
    _require_owner_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        return await rescan_local_macos_channel(
            db,
            account_id=account_id,
            organization_id=org_id,
            user_id=current_user.id,
            source_kind=source_kind,
        )
    except RuntimeError as exc:
        _raise_local_channel_error(exc)


@router.post("/connect", response_model=LocalContinuityAccountResponse)
async def connect_local_macos(
    _payload: LocalContinuityConnectRequest,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> LocalContinuityAccountResponse:
    _require_owner_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        account = await connect_local_macos_account(
            db,
            organization_id=org_id,
            user_id=current_user.id,
        )
    except LocalContinuityUnavailable:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="bridge_unavailable",
        ) from None
    except LocalContinuityPermissionRequired:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="permission_required",
        ) from None
    except LocalContinuityCleanupIncomplete:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="disconnect_cleanup_incomplete",
        ) from None
    return LocalContinuityAccountResponse(
        id=account.id,
        device_id=account.external_account_id,
        display_name=account.display_name,
        channels=tuple(account.channels),
        status=account.status,
        connected_at=account.connected_at,
    )


@router.post("/preview", response_model=LocalContinuityPreviewResponse)
async def preview_local_macos(
    payload: LocalContinuityPreviewRequest,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> LocalContinuityPreviewResponse:
    _require_owner_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        return await preview_local_macos_collections(
            db,
            account_id=payload.account_id,
            organization_id=org_id,
            user_id=current_user.id,
            initial_sync_since=payload.initial_sync_since,
        )
    except ContinuityAccountNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="continuity_account_not_found",
        ) from None
    except ContinuityAccountDisconnected:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="continuity_account_disconnected",
        ) from None
    except LocalContinuityInvalidTime:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="invalid_initial_sync_since",
        ) from None
    except ProviderError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="bridge_unavailable",
        ) from None
