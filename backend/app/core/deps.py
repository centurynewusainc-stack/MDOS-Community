from typing import Annotated
from uuid import UUID
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.core.security import decode_access_token
from app.models.user import User
from app.models.organization import Organization, OrganizationMember, MemberRole

security = HTTPBearer()

ROLE_HIERARCHY = {
    MemberRole.VIEWER: 0,
    MemberRole.MEMBER: 1,
    MemberRole.MANAGER: 2,
    MemberRole.ADMIN: 3,
    MemberRole.OWNER: 4,
}

# Permission flags per role (skeleton): READ is implicit for all members.
ROLE_PERMISSIONS = {
    MemberRole.VIEWER: {"can_write": False, "can_manage": False, "can_manage_members": False, "is_owner": False},
    MemberRole.MEMBER: {"can_write": True, "can_manage": False, "can_manage_members": False, "is_owner": False},
    MemberRole.MANAGER: {"can_write": True, "can_manage": True, "can_manage_members": False, "is_owner": False},
    MemberRole.ADMIN: {"can_write": True, "can_manage": True, "can_manage_members": True, "is_owner": False},
    MemberRole.OWNER: {"can_write": True, "can_manage": True, "can_manage_members": True, "is_owner": True},
}


def role_ge(role: MemberRole, min_role: MemberRole) -> bool:
    return ROLE_HIERARCHY.get(role, 0) >= ROLE_HIERARCHY.get(min_role, 0)


def permissions_for(role: MemberRole) -> dict:
    return ROLE_PERMISSIONS.get(role, ROLE_PERMISSIONS[MemberRole.VIEWER])


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    payload = decode_access_token(credentials.credentials)
    if payload is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    user_id = payload.get("sub")
    if user_id is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    result = await db.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


async def get_current_membership(
    org_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> OrganizationMember:
    """Resolve the current user's membership for an org. Works for both path and query org_id."""
    result = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == current_user.id,
        )
    )
    membership = result.scalar_one_or_none()
    if membership is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this organization")
    return membership


async def get_current_org_context(
    org_id: UUID,
    membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> tuple[Organization, OrganizationMember]:
    result = await db.execute(select(Organization).where(Organization.id == membership.organization_id))
    org = result.scalar_one_or_none()
    if org is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    return org, membership


def require_role(min_role: MemberRole):
    """Dependency factory: requires membership with role >= min_role."""

    async def role_checker(
        membership: Annotated[OrganizationMember, Depends(get_current_membership)],
    ) -> OrganizationMember:
        if not role_ge(membership.role, min_role):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
        return membership

    return role_checker


require_member = require_role(MemberRole.MEMBER)
require_manager = require_role(MemberRole.MANAGER)
require_admin = require_role(MemberRole.ADMIN)
require_owner = require_role(MemberRole.OWNER)
