from sqlalchemy import String
from sqlalchemy.types import TypeDecorator

from app.core.secret_store import decrypt_secret, encrypt_secret


class EncryptedString(TypeDecorator):
    impl = String
    cache_ok = True

    def __init__(self, length: int = 1200):
        super().__init__(length=length)

    def process_bind_param(self, value, dialect):
        return encrypt_secret(value)

    def process_result_value(self, value, dialect):
        return decrypt_secret(value)
