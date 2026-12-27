from enum import Enum
from pathlib import Path
from typing import Optional, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings


class DeploymentProfile(str, Enum):
    DEVELOPMENT = "development"
    SAAS = "saas"
    DESKTOP = "desktop"
    PRIVATE = "private"


class Settings(BaseSettings):
    APP_NAME: str = "MDOS - AI Operating System"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    ENABLE_UNACCEPTED_STAGES: bool = False
    ENABLE_STAGE_B_MEMORIES: bool = True
    ENABLE_STAGE_C_DAILY_ACTIONS: bool = True
    # Local-model-only preparation and internal suggestions, never auto-accept.
    WORK_SECRETARY_AUTOMATION_ENABLED: bool = False
    WORK_SECRETARY_SCAN_SECONDS: int = Field(default=300, ge=60, le=86400)
    ENABLE_STAGE_D_DECISIONS: bool = True
    ENABLE_STAGE_E_CONTINUOUS_INPUTS: bool = False
    ENABLE_MACOS_CONTINUITY_SOURCES: bool = False
    ENABLE_DESKTOP_RUNTIME: bool = False
    # Automatic Stage E enqueue remains an explicit second opt-in.  Manual
    # sync processing is available whenever Stage E itself is enabled.
    CONTINUITY_SYNC_SCHEDULER_ENABLED: bool = False

    DATABASE_URL: str
    REDIS_URL: str = "redis://127.0.0.1:6379/0"

    SECRET_KEY: str = Field(min_length=32)
    SETTINGS_ENCRYPTION_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24

    S3_ENDPOINT: Optional[str] = None
    S3_ACCESS_KEY: str = ""
    S3_SECRET_KEY: str = ""
    S3_BUCKET: str = "mdos-documents"
    S3_REGION: str = "us-east-1"

    QDRANT_URL: str = "http://127.0.0.1:6333"
    QDRANT_COLLECTION: str = "mdos_community_documents"
    QDRANT_TRUST_ENV: bool = False
    QDRANT_CHECK_COMPATIBILITY: bool = False

    OPENAI_API_KEY: str = ""
    OPENAI_BASE_URL: Optional[str] = None
    ANTHROPIC_API_KEY: str = ""
    DEEPSEEK_API_KEY: str = ""
    DEEPSEEK_BASE_URL: str = "https://api.deepseek.com"

    EMBEDDING_MODEL: str = "text-embedding-3-small"
    EMBEDDING_DIMENSION: int = 1536

    DEFAULT_LLM_MODEL: str = "deepseek-chat"
    DEFAULT_LLM_PROVIDER: str = "deepseek"

    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "mdos@example.invalid"
    SMTP_TLS: bool = True
    DIGEST_HOUR: int = 8
    DIGEST_ENABLED: bool = False
    DAILY_ACTION_REMINDERS_ENABLED: bool = False
    DAILY_ACTION_REMINDER_SCAN_SECONDS: int = Field(default=300, ge=30, le=3600)

    # Local filesystem access is always rooted in an operator-controlled allow
    # list. Browser/API input may select within these roots, never replace it.
    ENABLE_LOCAL_SOURCES: Optional[bool] = False
    DEPLOYMENT_PROFILE: DeploymentProfile = DeploymentProfile.DEVELOPMENT
    LOCAL_SOURCE_ROOTS: str = ""
    LOCAL_SOURCE_WHOLE_COMPUTER: bool = False
    LOCAL_SOURCE_RESCAN_SECONDS: int = Field(default=300, gt=0)
    LOCAL_DEVICE_ID: str = "MDOS Local Device"
    DESKTOP_AUTH_TOKEN: SecretStr = SecretStr("")
    DESKTOP_STATE_DIR: str = ""
    DESKTOP_ALLOWED_ORIGINS: str = ""
    MACOS_CONTINUITY_BRIDGE_PATH: str = ""
    MACOS_CONTINUITY_TIMEOUT_SECONDS: int = Field(default=30, ge=1, le=120)
    LOCAL_SOURCE_MAX_FILE_MB: int = 20
    UPLOAD_DIR: str = "../storage/uploads"
    UPLOAD_MAX_FILE_MB: int = 25

    FRONTEND_URL: str = "http://127.0.0.1:8080"
    MS_GRAPH_CLIENT_ID: str = ""
    MS_GRAPH_CLIENT_SECRET: str = ""
    MS_GRAPH_TENANT: str = "organizations"
    MS_GRAPH_REDIRECT_URI: str = "http://127.0.0.1:8000/api/v1/sources/oauth/microsoft/callback"
    MS_CONTINUITY_TENANT: str = "common"
    MS_CONTINUITY_REDIRECT_URI: str = "http://localhost:8000/api/v1/continuity/oauth/microsoft/callback"

    @field_validator("LOCAL_SOURCE_ROOTS")
    @classmethod
    def validate_local_source_roots(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("LOCAL_SOURCE_ROOTS must be comma-separated paths")
        for raw_root in value.split(","):
            raw_root = raw_root.strip()
            if not raw_root:
                continue
            root = Path(raw_root)
            if not root.is_absolute() or ".." in root.parts:
                raise ValueError("LOCAL_SOURCE_ROOTS entries must be absolute without parent traversal")
        return value

    @field_validator("LOCAL_DEVICE_ID")
    @classmethod
    def validate_local_device_id(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized or len(normalized) > 120 or any(ord(char) < 32 for char in normalized):
            raise ValueError("LOCAL_DEVICE_ID must be a stable display name")
        return normalized

    @field_validator("DESKTOP_AUTH_TOKEN", mode="before")
    @classmethod
    def validate_desktop_auth_token(cls, value: object) -> object:
        raw_value = value.get_secret_value() if isinstance(value, SecretStr) else value
        if not isinstance(raw_value, str):
            raise ValueError("DESKTOP_AUTH_TOKEN must be a string")
        if raw_value and (
            raw_value != raw_value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in raw_value)
        ):
            raise ValueError("DESKTOP_AUTH_TOKEN contains unsafe characters")
        return raw_value

    @field_validator("DESKTOP_STATE_DIR")
    @classmethod
    def validate_desktop_state_dir(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("DESKTOP_STATE_DIR must be an absolute path")
        if not value:
            return value
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("DESKTOP_STATE_DIR contains control characters")
        state_dir = Path(value)
        if not state_dir.is_absolute() or ".." in state_dir.parts:
            raise ValueError(
                "DESKTOP_STATE_DIR must be absolute without parent traversal"
            )
        return value

    @field_validator("DESKTOP_ALLOWED_ORIGINS")
    @classmethod
    def validate_desktop_allowed_origins(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("DESKTOP_ALLOWED_ORIGINS must be comma-separated origins")
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("DESKTOP_ALLOWED_ORIGINS contains control characters")
        origins = tuple(origin.strip() for origin in value.split(",") if origin.strip())
        supported_origins = {"tauri://localhost", "http://tauri.localhost"}
        if any(origin not in supported_origins for origin in origins):
            raise ValueError("DESKTOP_ALLOWED_ORIGINS contains an unsupported origin")
        if len(origins) != len(set(origins)):
            raise ValueError("DESKTOP_ALLOWED_ORIGINS contains duplicate origins")
        return ",".join(origins)

    @model_validator(mode="after")
    def validate_desktop_runtime(self) -> Self:
        if not self.ENABLE_DESKTOP_RUNTIME:
            return self
        if self.DEPLOYMENT_PROFILE is not DeploymentProfile.DESKTOP:
            raise ValueError("ENABLE_DESKTOP_RUNTIME requires the desktop profile")
        if not self.DESKTOP_AUTH_TOKEN.get_secret_value():
            raise ValueError("DESKTOP_AUTH_TOKEN is required for desktop runtime")
        if not self.DESKTOP_STATE_DIR:
            raise ValueError("DESKTOP_STATE_DIR is required for desktop runtime")
        if not self.desktop_allowed_origins():
            raise ValueError("DESKTOP_ALLOWED_ORIGINS is required for desktop runtime")
        if (
            self.SECRET_KEY == "change-this-to-a-secure-random-string-in-production"
            or len(self.SECRET_KEY) < 32
        ):
            raise ValueError("desktop runtime requires an installation-specific secret")
        return self

    def local_source_roots(self) -> tuple[Path, ...]:
        return tuple(
            Path(raw_root.strip())
            for raw_root in self.LOCAL_SOURCE_ROOTS.split(",")
            if raw_root.strip()
        )

    def desktop_allowed_origins(self) -> tuple[str, ...]:
        if not self.DESKTOP_ALLOWED_ORIGINS:
            return ()
        return tuple(self.DESKTOP_ALLOWED_ORIGINS.split(","))

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()


_DEVELOPMENT_CORS_ORIGINS = (
    "http://localhost:3000",
    "http://localhost:3001",
    "http://localhost:8080",
    "http://localhost:8081",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:3001",
    "http://127.0.0.1:8080",
    "http://127.0.0.1:8081",
)


def cors_allowed_origins(config: Settings) -> tuple[str, ...]:
    if config.DEPLOYMENT_PROFILE is DeploymentProfile.DEVELOPMENT:
        return _DEVELOPMENT_CORS_ORIGINS
    if (
        config.DEPLOYMENT_PROFILE is DeploymentProfile.DESKTOP
        and config.ENABLE_DESKTOP_RUNTIME
    ):
        return config.desktop_allowed_origins()
    return ()
