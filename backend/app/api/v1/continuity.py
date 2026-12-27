"""Stage E account management and human-controlled continuity APIs."""

from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.connectors.continuity_base import ProviderError
from app.connectors.continuity_registry import get_continuity_provider
from app.core.deps import get_current_membership, get_current_user
from app.database import get_db
from app.models.continuity import ContinuityAccount, ContinuitySyncJob
from app.models.organization import OrganizationMember
from app.models.user import User
from app.schemas.continuity import (
    AuthorizationStart,
    ContinuityAccountResponse,
    ContinuityAuthorizeRequest,
    ContinuityCollectionResponse,
    ContinuityDisconnectPreviewResponse,
    ContinuityDisconnectRequest,
    ContinuityDisconnectResponse,
    ContinuityLinkCandidatePageResponse,
    ContinuityLinkCandidateResponse,
    MemoryPipelineStatus,
    ContinuityProviderResponse,
    ContinuityScopeResponse,
    ContinuityScopeResult,
    ContinuityScopeUpdate,
    ContinuitySyncJobResponse,
)
from app.services.continuity_link_candidate_service import (
    LinkCandidateKind,
    list_continuity_link_candidates,
)
from app.services.continuity_account_service import (
    ContinuityAccountDisconnected,
    ContinuityAccountNotFound,
    ContinuityCollectionInvalid,
    ContinuityScopeConflict,
    ContinuityScopeInvalidTime,
    get_account_scope,
    list_account_collections,
    list_owned_accounts,
    load_owned_account,
    update_account_scope,
)
from app.services.continuity_oauth_service import (
    ContinuityOAuthError,
    complete_authorization,
    create_authorization,
)
from app.services.continuity_sync_service import enqueue_account_continuity_syncs
from app.services.memory_pipeline_status import load_memory_pipeline_status
from app.services.continuity_disconnect_service import (
    ContinuityDisconnectNotFound,
    MICROSOFT_AUTHORIZATION_MANAGEMENT_URL,
    disconnect_cleanup_retryable,
    disconnect_continuity_account,
    provider_authorization_management_url,
    preview_continuity_disconnect,
)
from app.services.continuity_thread_service import (
    ContinuityThreadConflict,
    ContinuityThreadMutationDenied,
    ContinuityThreadNotFound,
    add_continuity_item,
    confirm_continuity_thread,
    list_visible_continuity_thread_page,
    load_visible_continuity_thread,
    reject_continuity_thread,
    remove_continuity_item,
    serialize_continuity_thread,
    update_continuity_thread_access,
)


router = APIRouter(prefix="/continuity", tags=["continuity"])


@router.get("/pipeline-status", response_model=MemoryPipelineStatus)
async def memory_pipeline_status(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    return await load_memory_pipeline_status(
        db,
        org_id,
        current_user.id,
        membership.role,
    )


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContinuityThreadSummary(ClosedModel):
    id: UUID
    title: str
    project_id: UUID | None
    status: str
    visibility: str
    created_by: UUID | None
    confirmed_at: datetime | None
    updated_at: datetime | None


class ContinuityThreadPageResponse(ClosedModel):
    items: tuple[ContinuityThreadSummary, ...]
    next_cursor: str | None
    page_size: int = Field(ge=1, le=100)


class ContinuityTimelineItem(ClosedModel):
    id: UUID
    source_kind: str
    occurred_at: datetime | None
    evidence_status: Literal["available", "evidence_unavailable"]
    source_record_id: UUID | None
    document_id: UUID | None
    document_title: str | None
    open_target: str | None


class ContinuityThreadDetail(ContinuityThreadSummary):
    allowed_user_ids: tuple[UUID, ...]
    confirmed_by: UUID | None
    archived_at: datetime | None
    created_at: datetime | None
    items: tuple[ContinuityTimelineItem, ...]
    next_cursor: str | None
    page_size: int = Field(ge=1, le=100)


class ContinuityThreadItemCreate(ClosedModel):
    source_kind: Literal[
        "document", "email", "calendar", "reminder", "memory", "action", "decision"
    ]
    source_record_id: UUID
    document_id: UUID
    occurred_at: datetime | None = None


class ContinuityThreadItemResponse(ClosedModel):
    id: UUID
    source_kind: str
    source_record_id: UUID
    document_id: UUID | None
    occurred_at: datetime | None


class ContinuityThreadAccessUpdate(ClosedModel):
    visibility: Literal["private", "organization"] = "private"
    allowed_user_ids: tuple[UUID, ...] = Field(default=(), max_length=200)

_SAFE_CALLBACK_CODES = {
    "authentication_required",
    "consent_denied",
    "consent_scope_missing",
    "membership_required",
    "oauth_state_invalid",
    "permission_denied",
    "provider_not_configured",
    "provider_request_failed",
    "provider_timeout",
    "provider_unavailable",
    "disconnect_cleanup_incomplete",
}


def _account_response(account: ContinuityAccount) -> ContinuityAccountResponse:
    return ContinuityAccountResponse(
        id=account.id,
        provider=account.provider,
        primary_email=account.primary_email,
        display_name=account.display_name,
        channels=tuple(account.channels),
        status=account.status,
        connected_at=account.connected_at,
        disconnect_policy=account.disconnect_policy,
        disconnect_cleanup_status=account.disconnect_cleanup_status,
        disconnect_cleanup_started_at=account.disconnect_cleanup_started_at,
        disconnect_cleanup_completed_at=account.disconnect_cleanup_completed_at,
        disconnect_cleanup_error_code=account.disconnect_cleanup_error_code,
        disconnect_cleanup_retryable=disconnect_cleanup_retryable(account),
        provider_revoke_status=account.provider_revoke_status,
        provider_revoke_attempted_at=account.provider_revoke_attempted_at,
        provider_revoke_completed_at=account.provider_revoke_completed_at,
        provider_revoke_error_code=account.provider_revoke_error_code,
        provider_authorization_management_url=provider_authorization_management_url(
            account
        ),
    )


def _callback_redirect(parameter: str, value: str) -> RedirectResponse:
    separator = "&" if "?" in settings.FRONTEND_URL else "?"
    return RedirectResponse(
        f"{settings.FRONTEND_URL}{separator}{urlencode({parameter: value})}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


def _stable_callback_error(exc: BaseException) -> str:
    code = getattr(exc, "code", "provider_request_failed")
    return code if code in _SAFE_CALLBACK_CODES else "provider_request_failed"


@router.get("/providers", response_model=tuple[ContinuityProviderResponse, ...])
async def list_providers(
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
) -> tuple[ContinuityProviderResponse, ...]:
    if membership.organization_id != org_id or membership.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not a member of this organization",
        )
    provider = get_continuity_provider("microsoft_graph")
    configured = bool(getattr(provider, "configured", False))
    return (
        ContinuityProviderResponse(
            availability="available" if configured else "needs_configuration",
            configured=configured,
        ),
    )


@router.post("/oauth/microsoft/authorize", response_model=AuthorizationStart)
async def authorize_microsoft(
    payload: ContinuityAuthorizeRequest,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthorizationStart:
    # Membership existence is sufficient; no admin role is required.
    if membership.organization_id != org_id or membership.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this organization")
    try:
        return await create_authorization(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            channels=payload.channels,
        )
    except (ContinuityOAuthError, ProviderError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_stable_callback_error(exc),
        ) from None


@router.get("/oauth/microsoft/callback")
async def microsoft_callback(
    db: Annotated[AsyncSession, Depends(get_db)],
    state: str | None = None,
    code: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    if error is not None or code is None:
        return _callback_redirect("continuity_error", "consent_denied")
    if state is None:
        return _callback_redirect("continuity_error", "oauth_state_invalid")
    try:
        state_id = UUID(state)
        account = await complete_authorization(db, state_id=state_id, code=code)
    except ValueError:
        return _callback_redirect("continuity_error", "oauth_state_invalid")
    except (ContinuityOAuthError, ProviderError) as exc:
        return _callback_redirect("continuity_error", _stable_callback_error(exc))
    return _callback_redirect("continuity_connected", str(account.id))


@router.get("/accounts", response_model=tuple[ContinuityAccountResponse, ...])
async def accounts(
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> tuple[ContinuityAccountResponse, ...]:
    rows = await list_owned_accounts(
        db,
        organization_id=org_id,
        user_id=current_user.id,
    )
    return tuple(_account_response(row) for row in rows)


@router.get("/accounts/{account_id}", response_model=ContinuityAccountResponse)
async def account_detail(
    account_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContinuityAccountResponse:
    row = await load_owned_account(
        db,
        account_id=account_id,
        organization_id=org_id,
        user_id=current_user.id,
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Continuity account not found")
    return _account_response(row)


@router.get(
    "/accounts/{account_id}/collections",
    response_model=tuple[ContinuityCollectionResponse, ...],
)
async def account_collections(
    account_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> tuple[ContinuityCollectionResponse, ...]:
    try:
        rows = await list_account_collections(
            db,
            account_id=account_id,
            organization_id=org_id,
            user_id=current_user.id,
        )
    except ContinuityAccountNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Continuity account not found") from None
    except ContinuityAccountDisconnected:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="continuity_account_disconnected",
        ) from None
    except (ContinuityOAuthError, ProviderError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_stable_callback_error(exc),
        ) from None
    return tuple(
        ContinuityCollectionResponse(
            account_id=account_id,
            id=row.id,
            name=row.name,
            channel=row.channel,
            web_url=row.web_url,
            local_source_id=row.local_source_id,
        )
        for row in rows
    )


@router.get(
    "/link-candidates",
    response_model=ContinuityLinkCandidatePageResponse,
)
async def continuity_link_candidates(
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
    source_kind: Annotated[
        LinkCandidateKind | None,
        Query(pattern="^(document|email|calendar|reminder)$"),
    ] = None,
    search: Annotated[
        str | None,
        Query(min_length=1, max_length=100, pattern=r".*\S.*"),
    ] = None,
    cursor: Annotated[str | None, Query(min_length=1, max_length=1000)] = None,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> ContinuityLinkCandidatePageResponse:
    _require_request_membership(
        organization_id=org_id,
        current_user=current_user,
        membership=membership,
    )
    try:
        page = await list_continuity_link_candidates(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
            source_kind=source_kind,
            search=search,
            cursor=cursor,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None
    return ContinuityLinkCandidatePageResponse(
        items=tuple(
            ContinuityLinkCandidateResponse(
                source_kind=item.source_kind,
                source_record_id=item.source_record_id,
                document_id=item.document_id,
                label=item.label,
                occurred_at=item.occurred_at,
            )
            for item in page.items
        ),
        next_cursor=page.next_cursor,
    )


@router.get(
    "/accounts/{account_id}/scope",
    response_model=ContinuityScopeResponse,
)
async def account_scope(
    account_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContinuityScopeResponse:
    try:
        return await get_account_scope(
            db,
            account_id=account_id,
            organization_id=org_id,
            user_id=current_user.id,
        )
    except ContinuityAccountNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Continuity account not found",
        ) from None


@router.put("/accounts/{account_id}/scope", response_model=ContinuityScopeResult)
async def update_scope(
    account_id: UUID,
    payload: ContinuityScopeUpdate,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContinuityScopeResult:
    try:
        return await update_account_scope(
            db,
            account_id=account_id,
            organization_id=org_id,
            user_id=current_user.id,
            scope=payload,
        )
    except ContinuityAccountNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Continuity account not found") from None
    except ContinuityCollectionInvalid:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid collection selection") from None
    except ContinuityScopeConflict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="continuity_scope_changed",
        ) from None
    except ContinuityAccountDisconnected:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="continuity_account_disconnected",
        ) from None
    except ContinuityScopeInvalidTime as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None
    except (ContinuityOAuthError, ProviderError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_stable_callback_error(exc),
        ) from None


@router.post("/accounts/{account_id}/sync", status_code=status.HTTP_202_ACCEPTED)
async def sync_account(
    account_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str | list[str]]:
    """Enqueue owned-account work; provider I/O never runs in this request."""

    account = await load_owned_account(
        db,
        account_id=account_id,
        organization_id=org_id,
        user_id=current_user.id,
    )
    if account is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Continuity account not found")
    try:
        jobs = await enqueue_account_continuity_syncs(
            db,
            account=account,
            requested_by=current_user.id,
        )
    except ValueError as exc:
        if str(exc) != "continuity_account_disconnected":
            raise
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="continuity_account_disconnected",
        ) from None
    if not jobs:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No enabled continuity sources")
    job_ids = [str(job.id) for job in jobs]
    return {"job_id": job_ids[0], "job_ids": job_ids}


@router.get("/sync-jobs/{job_id}", response_model=ContinuitySyncJobResponse)
async def continuity_sync_job(
    job_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContinuitySyncJobResponse:
    if membership.organization_id != org_id or membership.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="continuity_job_not_found")
    row = (
        await db.execute(
            select(ContinuitySyncJob)
            .join(ContinuityAccount, ContinuityAccount.id == ContinuitySyncJob.account_id)
            .where(
                ContinuitySyncJob.id == job_id,
                ContinuitySyncJob.organization_id == org_id,
                ContinuityAccount.organization_id == org_id,
                ContinuityAccount.created_by == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="continuity_job_not_found")
    return ContinuitySyncJobResponse(
        id=row.id,
        status=row.status,
        source_kind=row.source_kind,
        discovered_count=row.discovered_count,
        created_count=row.created_count,
        updated_count=row.updated_count,
        deleted_count=row.deleted_count,
        skipped_count=row.skipped_count,
        failed_count=row.failed_count,
        retry_count=row.retry_count,
        error_code=row.error_summary,
        started_at=row.started_at,
        completed_at=row.completed_at,
    )


@router.get(
    "/accounts/{account_id}/disconnect-preview",
    response_model=ContinuityDisconnectPreviewResponse,
)
async def continuity_disconnect_preview(
    account_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContinuityDisconnectPreviewResponse:
    if membership.organization_id != org_id or membership.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="continuity_account_not_found")
    try:
        preview = await preview_continuity_disconnect(
            db,
            account_id=account_id,
            organization_id=org_id,
            actor_id=current_user.id,
            actor_role=membership.role,
        )
    except ContinuityDisconnectNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="continuity_account_not_found") from None
    return ContinuityDisconnectPreviewResponse(**preview.__dict__)


@router.post(
    "/accounts/{account_id}/disconnect",
    response_model=ContinuityDisconnectResponse,
)
async def continuity_disconnect(
    account_id: UUID,
    payload: ContinuityDisconnectRequest,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContinuityDisconnectResponse:
    if membership.organization_id != org_id or membership.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="continuity_account_not_found")
    try:
        result = await disconnect_continuity_account(
            db,
            account_id=account_id,
            organization_id=org_id,
            actor_id=current_user.id,
            actor_role=membership.role,
            policy=payload.policy,
        )
    except ContinuityDisconnectNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="continuity_account_not_found") from None
    except ValueError as exc:
        if str(exc) != "disconnect_policy_conflict":
            raise
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="disconnect_policy_conflict",
        ) from None
    return ContinuityDisconnectResponse(
        status=result.status,
        policy=result.policy,
        cleanup_status=result.cleanup_status,
        cleanup_error_code=result.cleanup_error_code,
        provider_revoke_status=result.provider_revoke_status,
        provider_revoke_error_code=result.provider_revoke_error_code,
        provider_authorization_management_url=(
            MICROSOFT_AUTHORIZATION_MANAGEMENT_URL
            if result.provider_revoke_status
            in {"unsupported", "failed", "needs_user_action"}
            else None
        ),
    )


def _thread_summary(row) -> ContinuityThreadSummary:
    return ContinuityThreadSummary(
        id=row.id,
        title=row.title,
        project_id=row.project_id,
        status=row.status,
        visibility=row.visibility,
        created_by=row.created_by,
        confirmed_at=row.confirmed_at,
        updated_at=row.updated_at,
    )


def _require_request_membership(
    *, organization_id: UUID, current_user: User, membership: OrganizationMember
) -> None:
    if (
        membership.organization_id != organization_id
        or membership.user_id != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="continuity_thread_not_found",
        )


def _raise_thread_error(exc: BaseException) -> None:
    if isinstance(exc, ContinuityThreadNotFound):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from None
    if isinstance(exc, ContinuityThreadConflict):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from None
    if isinstance(exc, ContinuityThreadMutationDenied):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="continuity_thread_not_found",
        ) from None
    if isinstance(exc, ValueError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from None
    raise exc


@router.get("/threads", response_model=ContinuityThreadPageResponse)
async def continuity_threads(
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
    thread_status: Annotated[
        str | None, Query(alias="status", pattern="^(candidate|confirmed|archived)$")
    ] = None,
    search: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ContinuityThreadPageResponse:
    _require_request_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        page = await list_visible_continuity_thread_page(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
            status=thread_status,
            search=search,
            cursor=cursor,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None
    return ContinuityThreadPageResponse(
        items=tuple(_thread_summary(row) for row in page.items),
        next_cursor=page.next_cursor,
        page_size=page.page_size,
    )


@router.get("/threads/{thread_id}", response_model=ContinuityThreadDetail)
async def continuity_thread_detail(
    thread_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
    cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ContinuityThreadDetail:
    _require_request_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    row = await load_visible_continuity_thread(
        db,
        thread_id=thread_id,
        organization_id=org_id,
        user_id=current_user.id,
        role=membership.role,
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="continuity_thread_not_found",
        )
    try:
        payload = await serialize_continuity_thread(
            db,
            thread=row,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
            cursor=cursor,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None
    return ContinuityThreadDetail.model_validate(payload)


@router.post("/threads/{thread_id}/confirm", response_model=ContinuityThreadSummary)
async def confirm_thread(
    thread_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContinuityThreadSummary:
    _require_request_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        row = await confirm_continuity_thread(
            db,
            thread_id=thread_id,
            organization_id=org_id,
            actor_id=current_user.id,
            role=membership.role,
        )
    except (
        ContinuityThreadNotFound,
        ContinuityThreadConflict,
        ContinuityThreadMutationDenied,
        ValueError,
    ) as exc:
        _raise_thread_error(exc)
    return _thread_summary(row)


@router.post("/threads/{thread_id}/reject", response_model=ContinuityThreadSummary)
async def reject_thread(
    thread_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContinuityThreadSummary:
    _require_request_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        row = await reject_continuity_thread(
            db,
            thread_id=thread_id,
            organization_id=org_id,
            actor_id=current_user.id,
            role=membership.role,
        )
    except (
        ContinuityThreadNotFound,
        ContinuityThreadConflict,
        ContinuityThreadMutationDenied,
        ValueError,
    ) as exc:
        _raise_thread_error(exc)
    return _thread_summary(row)


@router.put("/threads/{thread_id}/access", response_model=ContinuityThreadSummary)
async def update_thread_access(
    thread_id: UUID,
    payload: ContinuityThreadAccessUpdate,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContinuityThreadSummary:
    _require_request_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        row = await update_continuity_thread_access(
            db,
            thread_id=thread_id,
            organization_id=org_id,
            actor_id=current_user.id,
            role=membership.role,
            visibility=payload.visibility,
            allowed_user_ids=payload.allowed_user_ids,
        )
    except (
        ContinuityThreadNotFound,
        ContinuityThreadConflict,
        ContinuityThreadMutationDenied,
        ValueError,
    ) as exc:
        _raise_thread_error(exc)
    return _thread_summary(row)


@router.post(
    "/threads/{thread_id}/items", response_model=ContinuityThreadItemResponse
)
async def add_thread_item(
    thread_id: UUID,
    payload: ContinuityThreadItemCreate,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ContinuityThreadItemResponse:
    _require_request_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        row = await add_continuity_item(
            db,
            thread_id=thread_id,
            organization_id=org_id,
            actor_id=current_user.id,
            role=membership.role,
            source_kind=payload.source_kind,
            source_record_id=payload.source_record_id,
            document_id=payload.document_id,
            occurred_at=payload.occurred_at,
        )
    except (
        ContinuityThreadNotFound,
        ContinuityThreadConflict,
        ContinuityThreadMutationDenied,
        ValueError,
    ) as exc:
        _raise_thread_error(exc)
    return ContinuityThreadItemResponse(
        id=row.id,
        source_kind=row.source_kind,
        source_record_id=row.source_record_id,
        document_id=row.document_id,
        occurred_at=row.occurred_at,
    )


@router.delete(
    "/threads/{thread_id}/items/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_thread_item(
    thread_id: UUID,
    item_id: UUID,
    org_id: Annotated[UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    _require_request_membership(
        organization_id=org_id, current_user=current_user, membership=membership
    )
    try:
        await remove_continuity_item(
            db,
            thread_id=thread_id,
            item_id=item_id,
            organization_id=org_id,
            actor_id=current_user.id,
            role=membership.role,
        )
    except (
        ContinuityThreadNotFound,
        ContinuityThreadConflict,
        ContinuityThreadMutationDenied,
        ValueError,
    ) as exc:
        _raise_thread_error(exc)
