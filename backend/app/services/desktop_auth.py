from dataclasses import dataclass
import hashlib
import secrets
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.core.security import hash_password
from app.models.organization import (
    MemberRole,
    Organization,
    OrganizationMember,
)
from app.models.user import User


class DesktopWorkspaceConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class DesktopWorkspace:
    user: User
    organization: Organization
    membership: OrganizationMember


def desktop_token_matches(candidate: str | None) -> bool:
    expected = settings.DESKTOP_AUTH_TOKEN.get_secret_value()
    if not candidate or not expected:
        return False
    return secrets.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def desktop_workspace_identity(installation_id: UUID) -> tuple[str, str]:
    suffix = hashlib.sha256(installation_id.bytes).hexdigest()[:12]
    return f"desktop-{suffix}@mdos.local", f"mdos-local-{suffix}"


async def _load_workspace(db, *, email: str, slug: str) -> DesktopWorkspace | None:
    user = (
        await db.execute(select(User).where(User.email == email))
    ).scalar_one_or_none()
    organization = (
        await db.execute(select(Organization).where(Organization.slug == slug))
    ).scalar_one_or_none()
    if user is None and organization is None:
        return None
    if user is None or organization is None:
        raise DesktopWorkspaceConflict("desktop_workspace_partial_state")
    membership = (
        await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization.id,
                OrganizationMember.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if (
        membership is None
        or membership.role != MemberRole.OWNER
        or organization.plan != "local"
        or not user.is_active
    ):
        raise DesktopWorkspaceConflict("desktop_workspace_identity_conflict")
    return DesktopWorkspace(
        user=user,
        organization=organization,
        membership=membership,
    )


async def bootstrap_local_workspace(db, installation_id: UUID) -> DesktopWorkspace:
    email, slug = desktop_workspace_identity(installation_id)
    existing = await _load_workspace(db, email=email, slug=slug)
    if existing is not None:
        return existing

    user = User(
        email=email,
        password_hash=hash_password(secrets.token_urlsafe(48)),
        full_name="MDOS Local User",
        is_active=True,
    )
    organization = Organization(
        name="MDOS Local Workspace",
        slug=slug,
        plan="local",
        max_users=1,
        max_storage_mb=0,
        ai_credits_monthly=0,
    )
    db.add(user)
    db.add(organization)
    try:
        await db.flush()
        membership = OrganizationMember(
            organization_id=organization.id,
            user_id=user.id,
            role=MemberRole.OWNER,
        )
        db.add(membership)
        await db.flush()
    except IntegrityError:
        await db.rollback()
        concurrent = await _load_workspace(db, email=email, slug=slug)
        if concurrent is None:
            raise DesktopWorkspaceConflict("desktop_workspace_concurrent_conflict")
        return concurrent

    return DesktopWorkspace(
        user=user,
        organization=organization,
        membership=membership,
    )


async def load_local_workspace(db, installation_id: UUID) -> DesktopWorkspace:
    """Load an already bootstrapped local workspace without creating state."""

    email, slug = desktop_workspace_identity(installation_id)
    workspace = await _load_workspace(db, email=email, slug=slug)
    if workspace is None:
        raise DesktopWorkspaceConflict("desktop_workspace_bootstrap_required")
    return workspace
