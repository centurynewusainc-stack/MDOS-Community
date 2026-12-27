from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import UserResponse
from app.schemas.organization import OrganizationResponse


class DesktopBootstrapRequest(BaseModel):
    installation_id: UUID


class DesktopBootstrapResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    user: UserResponse
    organization: OrganizationResponse
    role: str
    permissions: dict[str, bool]
    workspace_kind: Literal["local"] = "local"


class ClosedDesktopModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DesktopRuntimeComponent(ClosedDesktopModel):
    status: Literal["ready", "unavailable", "mismatch", "disabled"]
    hint: str


class DesktopRuntimeStatusResponse(ClosedDesktopModel):
    status: Literal["ready", "not_ready"]
    components: dict[str, DesktopRuntimeComponent]
class DesktopSourcePreviewRequest(ClosedDesktopModel):
    candidate_path: str = Field(min_length=1, max_length=2000)
    include_patterns: list[str] = Field(default_factory=list, max_length=64)
    exclude_patterns: list[str] = Field(default_factory=list, max_length=64)


class DesktopSourceRegisterRequest(DesktopSourcePreviewRequest):
    name: str = Field(min_length=1, max_length=255)
    ai_content_policy: Literal["local_only", "allow_cloud"] = "local_only"


class DesktopSourcePreviewItem(ClosedDesktopModel):
    relative_path: str
    historical_path: str | None = None
    size_bytes: int = Field(ge=0)
    status: str


class DesktopSourcePreviewResponse(ClosedDesktopModel):
    display_path: str
    supported_extensions: list[str]
    excluded_patterns: list[str]
    total: int = Field(ge=0)
    new_count: int = Field(ge=0)
    changed_count: int = Field(ge=0)
    unchanged_count: int = Field(ge=0)
    moved_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    collision_count: int = Field(ge=0)
    warning_count: int = Field(ge=0)
    incomplete: bool
    limit_reached: bool
    traversal_limit_reached: bool
    items: list[DesktopSourcePreviewItem]


class DesktopSourceSummary(ClosedDesktopModel):
    id: UUID
    name: str
    display_path: str
    enabled: bool
    status: str
    read_only: bool
    sync_mode: Literal["local_only"]
    ai_content_policy: Literal["local_only", "allow_cloud"]


class DesktopSourceStateRequest(ClosedDesktopModel):
    enabled: bool


class DesktopRevokePreviewResponse(ClosedDesktopModel):
    source_id: UUID
    retention_mode: Literal["keep_imported", "delete_imported"]
    source_files: int = Field(ge=0)
    eligible_documents: int = Field(ge=0)
    retained_documents: int = Field(ge=0)
    retained_user_modified: int = Field(ge=0)
    retained_merged: int = Field(ge=0)
    retained_multi_source: int = Field(ge=0)
    retained_evidence_linked: int = Field(ge=0)
    active_jobs: int = Field(ge=0)
    confirmation_token: str = Field(min_length=32, max_length=512)
    expires_at: datetime


class DesktopRevokeRequest(ClosedDesktopModel):
    retention_mode: Literal["keep_imported", "delete_imported"]
    confirmation_token: str = Field(min_length=32, max_length=512)
