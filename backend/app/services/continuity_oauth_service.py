"""OAuth authorization-code + PKCE lifecycle for continuity accounts."""

import base64
import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import OAuthTokens
from app.connectors.continuity_base import Channel
from app.connectors.continuity_registry import get_continuity_provider
from app.connectors.microsoft_continuity import microsoft_scopes
from app.models.continuity import ContinuityAccount, ContinuityOAuthState
from app.models.organization import OrganizationMember
from app.schemas.continuity import AuthorizationStart


class ContinuityOAuthError(RuntimeError):
    code = "continuity_oauth_failed"

    def __init__(self, code: str | None = None):
        self.code = code or self.code
        super().__init__(self.code)


class ContinuityOAuthStateInvalid(ContinuityOAuthError):
    code = "oauth_state_invalid"


class ContinuityMembershipRequired(ContinuityOAuthError):
    code = "membership_required"


class ContinuityCredentialInvalid(ContinuityOAuthError):
    code = "authentication_required"


class ContinuityOAuthScopeMissing(ContinuityOAuthError):
    code = "consent_scope_missing"


class ContinuityDisconnectCleanupIncomplete(ContinuityOAuthError):
    code = "disconnect_cleanup_incomplete"


_REQUIRED_CHANNEL_SCOPES: dict[Channel, str] = {
    "email": "Mail.Read",
    "calendar": "Calendars.Read",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_code_verifier() -> str:
    return secrets.token_urlsafe(64)


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _validate_channels(channels: tuple[Channel, ...]) -> tuple[Channel, ...]:
    normalized = tuple(dict.fromkeys(channels))
    if not normalized or set(normalized).difference({"email", "calendar"}):
        raise ContinuityOAuthError("invalid_channels")
    return normalized


def _channels_from_token_scopes(
    tokens: OAuthTokens,
    *,
    requested_channels: tuple[Channel, ...],
) -> tuple[Channel, ...]:
    normalized_scopes = {scope.casefold() for scope in tokens.scope.split()}
    missing = tuple(
        channel
        for channel in requested_channels
        if _REQUIRED_CHANNEL_SCOPES[channel].casefold() not in normalized_scopes
    )
    if missing:
        raise ContinuityOAuthScopeMissing()
    # Token metadata may include scopes granted during older consent flows.
    # Only this authorization's explicit channel selection becomes active.
    return requested_channels


async def _assert_current_member(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
) -> None:
    result = await db.execute(
        select(OrganizationMember.id).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user_id,
        )
    )
    if result.scalar_one_or_none() is None:
        raise ContinuityMembershipRequired()


async def create_authorization(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    channels: tuple[Channel, ...],
) -> AuthorizationStart:
    channels = _validate_channels(channels)
    await _assert_current_member(db, organization_id=organization_id, user_id=user_id)
    provider = get_continuity_provider("microsoft_graph")
    verifier = _new_code_verifier()
    state_id = UUID(bytes=secrets.token_bytes(16), version=4)
    state_value = str(state_id)
    state = ContinuityOAuthState(
        id=state_id,
        organization_id=organization_id,
        user_id=user_id,
        provider=provider.provider,
        state_hash=hashlib.sha256(state_value.encode("ascii")).hexdigest(),
        state=state_value,
        code_verifier=verifier,
        requested_channels=list(channels),
        requested_scopes=list(microsoft_scopes(channels)),
        expires_at=_now() + timedelta(minutes=10),
    )
    db.add(state)
    await db.flush()
    authorization_url = provider.authorization_url(
        state=state_value,
        code_challenge=_pkce_challenge(verifier),
        channels=channels,
    )
    await db.commit()
    return AuthorizationStart(
        authorization_url=authorization_url,
        expires_in=600,
        state_id=state.id,
    )


async def _consume_valid_state(
    db: AsyncSession,
    *,
    state_id: UUID,
) -> ContinuityOAuthState:
    result = await db.execute(
        select(ContinuityOAuthState)
        .where(ContinuityOAuthState.id == state_id)
        .with_for_update()
    )
    state = result.scalar_one_or_none()
    if state is None or state.consumed_at is not None:
        raise ContinuityOAuthStateInvalid()
    expires_at = state.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= _now():
        raise ContinuityOAuthStateInvalid()
    expected_hash = hashlib.sha256(str(state_id).encode("ascii")).hexdigest()
    if not secrets.compare_digest(state.state_hash, expected_hash):
        raise ContinuityOAuthStateInvalid()
    state.consumed_at = _now()
    return state


def _credential_envelope(tokens: OAuthTokens) -> str:
    return json.dumps(
        {
            "version": 1,
            "access_token": tokens.access_token,
            "refresh_token": tokens.refresh_token,
            "token_type": tokens.token_type,
        },
        separators=(",", ":"),
        sort_keys=True,
    )


def credential_payload(account: ContinuityAccount) -> dict[str, object]:
    try:
        payload = json.loads(account.credential or "")
    except (TypeError, ValueError, json.JSONDecodeError):
        raise ContinuityCredentialInvalid() from None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != 1
        or not isinstance(payload.get("access_token"), str)
    ):
        # Raw passwords and legacy credential strings are intentionally unsupported.
        raise ContinuityCredentialInvalid()
    refresh_token = payload.get("refresh_token")
    if refresh_token is not None and not isinstance(refresh_token, str):
        raise ContinuityCredentialInvalid()
    return payload


async def _upsert_connected_account(
    db: AsyncSession,
    *,
    state: ContinuityOAuthState,
    identity,
    tokens: OAuthTokens,
    granted_channels: tuple[Channel, ...],
) -> ContinuityAccount:
    result = await db.execute(
        select(ContinuityAccount).where(
            ContinuityAccount.organization_id == state.organization_id,
            ContinuityAccount.created_by == state.user_id,
            ContinuityAccount.provider == state.provider,
            ContinuityAccount.external_account_id == identity.provider_account_id,
        ).with_for_update()
    )
    account = result.scalar_one_or_none()
    if account is None:
        account = ContinuityAccount(
            organization_id=state.organization_id,
            created_by=state.user_id,
            provider=state.provider,
            external_account_id=identity.provider_account_id,
        )
        db.add(account)
    elif (
        account.disconnect_policy == "delete_imported"
        and (
            account.disconnect_cleanup_status != "completed"
            or account.disconnect_cleanup_error_code is not None
            or getattr(account, "disconnect_cleanup_lease_owner", None) is not None
            or getattr(account, "disconnect_cleanup_lease_expires_at", None) is not None
        )
    ):
        # The callback has already exchanged a one-time authorization code, but
        # no new secret or connected state may overwrite a destructive cleanup
        # generation until that generation has durably converged.
        raise ContinuityDisconnectCleanupIncomplete()
    account.primary_email = identity.email
    account.display_name = identity.display_name
    account.channels = list(granted_channels)
    account.granted_scopes = tokens.scope.split()
    account.credential = _credential_envelope(tokens)
    account.credential_expires_at = _now() + timedelta(seconds=max(0, tokens.expires_in))
    account.status = "connected"
    account.last_error_code = None
    account.connected_at = _now()
    account.disconnected_at = None
    account.disconnect_policy = None
    account.disconnect_requested_by = None
    account.disconnect_cleanup_status = None
    account.disconnect_cleanup_started_at = None
    account.disconnect_cleanup_completed_at = None
    account.disconnect_cleanup_error_code = None
    account.disconnect_cleanup_lease_owner = None
    account.disconnect_cleanup_lease_expires_at = None
    account.disconnect_cleanup_heartbeat_at = None
    # Preserve the monotonic cleanup generation. Connection state and the
    # running/owner checks already fence any obsolete worker; incrementing here
    # would make a never-cleaned account look like durable recovery state and
    # unnecessarily block a safe migration downgrade.
    account.disconnect_cleanup_fence = int(
        getattr(account, "disconnect_cleanup_fence", 0) or 0
    )
    account.provider_revoke_status = None
    account.provider_revoke_attempted_at = None
    account.provider_revoke_completed_at = None
    account.provider_revoke_error_code = None
    await db.flush()
    return account


async def complete_authorization(
    db: AsyncSession,
    *,
    state_id: UUID,
    code: str,
) -> ContinuityAccount:
    state = await _consume_valid_state(db, state_id=state_id)
    try:
        await _assert_current_member(
            db,
            organization_id=state.organization_id,
            user_id=state.user_id,
        )
    except ContinuityMembershipRequired:
        await db.commit()
        raise
    # Commit the consumed marker before any external exchange. A failed exchange
    # cannot make the state replayable through transaction rollback.
    await db.commit()
    provider = get_continuity_provider(state.provider)
    channels = _validate_channels(tuple(state.requested_channels))
    tokens = await provider.exchange_code(code, state.code_verifier, channels)
    granted_channels = _channels_from_token_scopes(
        tokens,
        requested_channels=channels,
    )
    identity = await provider.account_identity(tokens.access_token)
    account = await _upsert_connected_account(
        db,
        state=state,
        identity=identity,
        tokens=tokens,
        granted_channels=granted_channels,
    )
    await db.commit()
    return account


async def refresh_account_tokens(
    db: AsyncSession,
    *,
    account: ContinuityAccount,
    commit: bool = True,
) -> ContinuityAccount:
    payload = credential_payload(account)
    refresh_token = payload.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise ContinuityCredentialInvalid()
    channels = _validate_channels(tuple(account.channels))
    provider = get_continuity_provider(account.provider)
    tokens = await provider.refresh_tokens(refresh_token, channels)
    account.credential = _credential_envelope(tokens)
    account.credential_expires_at = _now() + timedelta(seconds=max(0, tokens.expires_in))
    account.granted_scopes = tokens.scope.split() if tokens.scope else account.granted_scopes
    account.status = "connected"
    account.last_error_code = None
    if commit:
        await db.commit()
    return account
