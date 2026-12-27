from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
import pyotp
from datetime import datetime, timezone
import hashlib
from app.database import get_db
from app.models.user import User
from app.models.organization import Organization, OrganizationMember, MemberRole
from app.models.invitation import OrganizationInvitation
from app.schemas.auth import (
    UserCreate,
    UserResponse,
    TokenResponse,
    LoginRequest,
    TotpSetupResponse,
    TotpVerifyRequest,
    InvitationAcceptRequest,
)
from app.schemas.organization import OrganizationResponse
from app.schemas.user import UserUpdate, PasswordChange
from app.core.security import hash_password, verify_password, create_access_token
from app.core.deps import get_current_user

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/invitations/accept", response_model=TokenResponse)
async def accept_invitation(data: InvitationAcceptRequest, db: AsyncSession = Depends(get_db)):
    token_hash = hashlib.sha256(data.token.encode("utf-8")).hexdigest()
    result = await db.execute(
        select(OrganizationInvitation).where(OrganizationInvitation.token_hash == token_hash)
    )
    invitation = result.scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if not invitation or invitation.accepted_at is not None or invitation.expires_at <= now:
        raise HTTPException(status_code=400, detail="邀请链接无效或已过期")

    result = await db.execute(select(User).where(User.email == invitation.email))
    user = result.scalar_one_or_none()
    if not user:
        user = User(
            email=invitation.email,
            password_hash=hash_password(data.password),
            full_name=data.full_name,
            is_active=True,
        )
        db.add(user)
        await db.flush()

    membership_result = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == invitation.organization_id,
            OrganizationMember.user_id == user.id,
        )
    )
    if not membership_result.scalar_one_or_none():
        db.add(OrganizationMember(
            organization_id=invitation.organization_id,
            user_id=user.id,
            role=MemberRole(invitation.role),
            department=invitation.department,
        ))
    invitation.accepted_at = now
    await db.flush()
    token = create_access_token({"sub": str(user.id), "org_id": str(invitation.organization_id)})
    return TokenResponse(access_token=token, user=UserResponse.model_validate(user))


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(data: UserCreate, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == data.email))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        email=data.email,
        password_hash=hash_password(data.password),
        full_name=data.full_name,
    )
    db.add(user)
    await db.flush()

    org_name = data.organization_name or f"{data.full_name}'s Workspace"
    slug = org_name.lower().replace(" ", "-")[:100]
    org = Organization(name=org_name, slug=slug)
    db.add(org)
    await db.flush()

    membership = OrganizationMember(
        organization_id=org.id,
        user_id=user.id,
        role=MemberRole.OWNER,
    )
    db.add(membership)
    await db.flush()

    token = create_access_token({"sub": str(user.id), "org_id": str(org.id)})
    return TokenResponse(access_token=token, user=UserResponse.model_validate(user))


@router.post("/login", response_model=TokenResponse)
async def login(data: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == data.email))
    user = result.scalar_one_or_none()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account disabled")

    if user.totp_secret:
        if not data.totp_code or not verify_totp(user.totp_secret, data.totp_code):
            raise HTTPException(status_code=401, detail="TOTP code is invalid")
    elif data.totp_code:
        raise HTTPException(status_code=401, detail="2FA is not enabled for this account")

    result = await db.execute(
        select(OrganizationMember).where(OrganizationMember.user_id == user.id).limit(1)
    )
    membership = result.scalar_one_or_none()
    org_id = str(membership.organization_id) if membership else None

    token = create_access_token({"sub": str(user.id), "org_id": org_id})
    return TokenResponse(access_token=token, user=UserResponse.model_validate(user))


@router.get("/me", response_model=UserResponse)
async def get_me(user: User = Depends(get_current_user)):
    return UserResponse.model_validate(user)


@router.put("/me", response_model=UserResponse)
async def update_me(
    data: UserUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if data.full_name is not None:
        user.full_name = data.full_name
    if data.position is not None:
        user.position = data.position
    if data.phone is not None:
        user.phone = data.phone
    await db.flush()
    await db.refresh(user)
    return UserResponse.model_validate(user)


@router.put("/password")
async def change_password(
    data: PasswordChange,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    if len(data.new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters")

    user.password_hash = hash_password(data.new_password)
    await db.flush()
    return {"message": "Password updated successfully"}


def verify_totp(secret: str, code: str) -> bool:
    try:
        return pyotp.TOTP(secret).verify(code, valid_window=1)
    except Exception:
        return False


@router.get("/2fa/setup", response_model=TotpSetupResponse)
async def setup_totp(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Generate a new TOTP secret for the current user."""
    secret = pyotp.random_base32()
    user.totp_secret = secret
    await db.flush()
    issuer = "MDOS"
    otpauth_url = pyotp.totp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=issuer)
    return TotpSetupResponse(secret=secret, otpauth_url=otpauth_url)


@router.post("/2fa/verify")
async def verify_totp_enable(
    data: TotpVerifyRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Confirm the current TOTP code to enable 2FA."""
    if not user.totp_secret:
        raise HTTPException(status_code=400, detail="2FA not initialized. Call setup first.")
    if not verify_totp(user.totp_secret, data.code.strip()):
        raise HTTPException(status_code=400, detail="Invalid TOTP code")
    return {"message": "2FA enabled", "enabled": True}


@router.post("/2fa/disable")
async def disable_totp(
    data: TotpVerifyRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Disable 2FA after verifying the current TOTP code."""
    if not user.totp_secret:
        return {"message": "2FA already disabled", "enabled": False}
    if not verify_totp(user.totp_secret, data.code.strip()):
        raise HTTPException(status_code=400, detail="Invalid TOTP code")
    user.totp_secret = None
    await db.flush()
    return {"message": "2FA disabled", "enabled": False}


@router.get("/2fa/status")
async def totp_status(
    user: User = Depends(get_current_user),
):
    return {"enabled": bool(user.totp_secret)}


@router.get("/organizations", response_model=list[OrganizationResponse])
async def get_my_organizations(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Organization)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(OrganizationMember.user_id == user.id)
    )
    orgs = result.scalars().all()
    return [OrganizationResponse.model_validate(org) for org in orgs]
