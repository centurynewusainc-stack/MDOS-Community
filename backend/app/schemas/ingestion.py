from datetime import datetime
from uuid import UUID
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class DataSourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    root_path: str = Field(min_length=1, max_length=2000)
    include_patterns: list[str] = Field(default_factory=lambda: ["**/*.md", "**/*.txt"])
    exclude_patterns: list[str] = Field(default_factory=list)


class DataSourceResponse(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    kind: str
    root_path: str
    display_path: str | None = None
    device_id: str | None
    sync_mode: str
    last_heartbeat_at: datetime | None
    ai_content_policy: Literal["inherit", "allow_cloud", "local_only"]
    include_patterns: list[str] | None
    exclude_patterns: list[str] | None
    read_only: bool
    enabled: bool
    status: str
    last_scan_at: datetime | None
    last_error: str | None
    connection_config: dict | None
    credential_expires_at: datetime | None
    auto_sync: bool
    sync_interval_minutes: int
    next_sync_at: datetime | None
    connected_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class CloudProviderResponse(BaseModel):
    provider: str
    name: str
    status: str
    auth_type: str
    supports_incremental_sync: bool


class ConnectorCapabilityResponse(BaseModel):
    available: bool
    status: Literal[
        "available",
        "unavailable_in_saas",
        "disabled",
        "safe_traversal_unavailable",
        "needs_authorized_root",
        "authorized_root_registry_unavailable",
        "unknown_deployment_profile",
    ]
    reason: Literal[
        "desktop_profile",
        "private_profile",
        "development_profile",
        "saas_forbidden",
    ]
    rescan_seconds: int | None = None


class CloudAuthorizeRequest(BaseModel):
    name: str = Field(default="OneDrive / SharePoint", min_length=1, max_length=255)


class CloudAuthorizeResponse(BaseModel):
    provider: str
    authorization_url: str
    expires_in: int


class CloudSiteResponse(BaseModel):
    id: str
    name: str
    display_name: str
    web_url: str | None = None


class CloudDriveResponse(BaseModel):
    id: str
    name: str
    drive_type: str
    web_url: str | None = None
    owner_name: str | None = None


class CloudScopeUpdate(BaseModel):
    drive_id: str = Field(min_length=1, max_length=255)
    site_id: str | None = Field(default=None, max_length=500)


class CloudScheduleUpdate(BaseModel):
    enabled: bool
    interval_minutes: int = Field(default=60, ge=15, le=1440)


class SourcePreviewItem(BaseModel):
    relative_path: str
    historical_path: str | None = None
    size_bytes: int
    status: str


class SourcePreviewResponse(BaseModel):
    source_id: UUID
    total: int
    new_count: int
    changed_count: int
    unchanged_count: int
    moved_count: int = 0
    missing_count: int = 0
    collision_count: int = 0
    warning_count: int = 0
    incomplete: bool = False
    items: list[SourcePreviewItem]


class SourceFileResponse(BaseModel):
    id: UUID
    document_id: UUID | None
    relative_path: str
    remote_item_id: str | None
    remote_etag: str | None
    content_hash: str
    size_bytes: int
    modified_ns: int
    status: str
    missing_since: datetime | None
    failure_count: int
    last_error: dict | None
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_seen_at: datetime
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class IngestionJobResponse(BaseModel):
    id: UUID
    source_id: UUID | None
    document_id: UUID | None
    job_kind: Literal["source_sync", "document_process"] = "source_sync"

    @field_validator("job_kind", mode="before")
    @classmethod
    def normalize_legacy_job_kind(cls, value):
        return value or "source_sync"
    retry_of_id: UUID | None
    root_job_id: UUID | None
    attempt: int
    status: str
    discovered_count: int
    processed_count: int
    skipped_count: int
    failed_count: int
    result: dict | None
    error_summary: str | None
    attempt_count: int
    max_attempts: int
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    duration_ms: int | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ParseArtifactResponse(BaseModel):
    id: UUID
    document_id: UUID | None
    source_file_id: UUID | None
    ingestion_job_id: UUID | None
    status: str
    parser_name: str
    parser_version: str
    source_extension: str
    source_mime_type: str | None
    content_hash: str
    metadata_: dict | None
    warnings: list | None
    quality_score: float
    duration_ms: int | None
    error: dict | None
    created_at: datetime

    model_config = {"from_attributes": True}
