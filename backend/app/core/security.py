from datetime import datetime, timedelta, timezone
from typing import Optional
from jose import JWTError, jwt
from passlib.context import CryptContext
from app.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def create_access_token(
    data: dict,
    expires_delta: Optional[timedelta] = None,
    *,
    secret_key: str | None = None,
) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    signing_key = settings.SECRET_KEY if secret_key is None else secret_key
    return jwt.encode(to_encode, signing_key, algorithm=settings.ALGORITHM)


def decode_access_token(token: str) -> Optional[dict]:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return payload
    except JWTError:
        return None


def create_sse_ticket(user_id: str, org_id: str, scope: str, resource_id: str | None = None) -> str:
    payload = {
        "sub": user_id,
        "org_id": org_id,
        "scope": scope,
        "resource_id": resource_id,
        "token_type": "sse_ticket",
    }
    return create_access_token(payload, expires_delta=timedelta(seconds=60))


def decode_sse_ticket(
    ticket: str,
    *,
    org_id: str,
    scope: str,
    resource_id: str | None = None,
) -> Optional[dict]:
    payload = decode_access_token(ticket)
    if not payload or payload.get("token_type") != "sse_ticket":
        return None
    if payload.get("org_id") != org_id or payload.get("scope") != scope:
        return None
    if payload.get("resource_id") != resource_id:
        return None
    return payload
