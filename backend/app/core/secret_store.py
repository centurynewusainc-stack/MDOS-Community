import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


PREFIX = "enc:v1:"


def _fernet() -> Fernet:
    material = settings.SETTINGS_ENCRYPTION_KEY or settings.SECRET_KEY
    key = base64.urlsafe_b64encode(hashlib.sha256(material.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_secret(value: str | None) -> str | None:
    if not value:
        return None
    if value.startswith(PREFIX):
        return value
    token = _fernet().encrypt(value.encode("utf-8")).decode("ascii")
    return PREFIX + token


def decrypt_secret(value: str | None) -> str | None:
    if not value or not value.startswith(PREFIX):
        # Compatibility for settings written before field encryption.  A
        # separate audited command migrates them after database authorization.
        return value
    try:
        return _fernet().decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
    except InvalidToken:
        raise ValueError("无法解密组织密钥；请检查 SETTINGS_ENCRYPTION_KEY") from None


def masked_secret(value: str | None) -> str | None:
    return "••••••••" if value else None
