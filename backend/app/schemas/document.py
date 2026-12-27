from pydantic import BaseModel, Field, field_validator
from uuid import UUID
from datetime import datetime
from typing import Literal


DocumentVisibility = Literal["organization", "private"]
DocumentProcessingStatus = Literal[
    "ready",
    "processing",
    "index_pending",
    "parse_failed",
    "index_failed",
]
DocumentAnalysisStatus = Literal[
    "waiting_for_index",
    "not_scheduled",
    "processing",
    "review_required",
    "ready",
    "stale",
    "failed",
]


def _deduplicate_user_ids(values: list[UUID] | None) -> list[UUID] | None:
    if values is None:
        return None
    return list(dict.fromkeys(values))


class FolderCreate(BaseModel):
    name: str
    parent_id: UUID | None = None
    icon: str | None = None


class FolderResponse(BaseModel):
    id: UUID
    name: str
    parent_id: UUID | None = None
    icon: str | None = None
    sort_order: int
    ai_content_policy: Literal["inherit", "allow_cloud", "local_only"]
    created_at: datetime

    model_config = {"from_attributes": True}


class DocumentProcessingState(BaseModel):
    status: DocumentProcessingStatus
    job_id: UUID | None = None
    error_code: str | None = None
    retryable: bool = False


class DocumentAnalysisState(BaseModel):
    status: DocumentAnalysisStatus
    job_id: UUID | None = None
    candidate_count: int = 0
    error_code: str | None = None
    retryable: bool = False


class DocumentResponse(BaseModel):
    id: UUID
    organization_id: UUID
    folder_id: UUID | None = None
    uploaded_by: UUID
    visibility: DocumentVisibility
    allowed_user_ids: list[UUID]
    project_id: UUID | None = None
    department: str | None = None
    ai_content_policy: Literal["inherit", "allow_cloud", "local_only"]
    effective_ai_content_policy: Literal["inherit", "allow_cloud", "local_only"]
    title: str
    file_type: str
    file_size: int
    content: str | None = None
    summary: str | None = None
    tags: dict | None = None
    chunk_count: int
    is_processed: bool
    version: int
    deleted_at: datetime | None = None
    deletion_reason: str | None = None
    merged_into_id: UUID | None = None
    processing: DocumentProcessingState | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class DocumentUploadResponse(BaseModel):
    id: UUID | None = None
    title: str
    file_type: str | None = None
    file_size: int | None = None
    message: str
    duplicate: bool = False
    existing_doc_id: UUID | None = None
    existing_title: str | None = None
    similarity: float | None = None
    processing: DocumentProcessingState | None = None


class DocumentCreate(BaseModel):
    title: str
    folder_id: UUID | None = None
    content: str = ""
    file_type: str = "md"
    tags: dict | None = None
    visibility: DocumentVisibility = "organization"
    allowed_user_ids: list[UUID] = Field(default_factory=list)

    _deduplicate_allowed_user_ids = field_validator("allowed_user_ids")(
        _deduplicate_user_ids
    )


class DocumentUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    folder_id: UUID | None = None
    tags: dict | None = None
    summary: str | None = None
    ai_content_policy: Literal["inherit", "allow_cloud", "local_only"] | None = None
    visibility: DocumentVisibility | None = None
    allowed_user_ids: list[UUID] | None = None

    _deduplicate_allowed_user_ids = field_validator("allowed_user_ids")(
        _deduplicate_user_ids
    )


class DocumentLockUpdate(BaseModel):
    locked: bool


class DocumentChunkStructure(BaseModel):
    id: UUID
    index: int
    heading: str = ""
    heading_path: list[str] = Field(default_factory=list)
    line_start: int | None = None
    line_end: int | None = None
    block_types: list[str] = Field(default_factory=list)
    token_count: int
    content_preview: str


class DocumentStructureResponse(BaseModel):
    document_id: UUID
    status: str
    chunk_count: int
    total_tokens: int
    parser_name: str | None = None
    parser_version: str | None = None
    parse_quality_score: float | None = None
    parse_warnings: list[str] = Field(default_factory=list)
    embedding_provider: str | None = None
    embedding_model: str | None = None
    chunks: list[DocumentChunkStructure] = Field(default_factory=list)


class DocumentStructureUpgradeItem(BaseModel):
    document_id: UUID
    title: str
    file_type: str
    version: int
    status: Literal["ready", "legacy", "empty"]
    current_chunk_count: int
    has_parse_artifact: bool
    provenance_after_upgrade: Literal["parse_artifact", "legacy_content"]
    locked: bool = False
    source_read_only: bool = False


class DocumentStructureUpgradePlan(BaseModel):
    total_documents: int
    ready_count: int
    legacy_count: int
    empty_count: int
    upgradeable_count: int
    items: list[DocumentStructureUpgradeItem] = Field(default_factory=list)


class DocumentStructureUpgradeRequest(BaseModel):
    document_ids: list[UUID] = Field(min_length=1, max_length=50)


class DocumentStructureUpgradeResult(BaseModel):
    upgraded: list[DocumentStructureUpgradeItem] = Field(default_factory=list)
    skipped: list[dict] = Field(default_factory=list)
    failed: list[dict] = Field(default_factory=list)
    plan: DocumentStructureUpgradePlan


class DocumentRelationReview(BaseModel):
    status: Literal["confirmed", "dismissed"]


class DocumentRelationResponse(BaseModel):
    id: UUID
    document_id: UUID
    related_document_id: UUID
    related_document_title: str
    relation_type: Literal["support", "complementary", "contradiction", "duplicate"]
    confidence: float
    summary: str
    evidence: list[dict] = Field(default_factory=list)
    status: Literal["pending", "confirmed", "dismissed"]
    stale: bool
    analysis_model: str | None = None
    source_version: int
    target_version: int
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DocumentVersionResponse(BaseModel):
    id: UUID
    document_id: UUID
    version: int
    title: str
    content: str | None = None
    file_size: int
    created_by: UUID | None = None
    note: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class OrganizeDuplicate(BaseModel):
    id: str
    title: str
    similarity: float = 0.0
    reason: str = ""


class OrganizeGroup(BaseModel):
    group_id: str
    master: dict
    duplicates: list[OrganizeDuplicate]
    merged_content: str
    add_count: int = 0
    del_count: int = 0
    note: str = ""
    classification: dict


class OrganizePlanResponse(BaseModel):
    summary: str
    groups: list[OrganizeGroup]
    title_suggestions: list[dict] = []


class OrganizeApplyGroup(BaseModel):
    group_id: str
    master: dict
    duplicates: list[OrganizeDuplicate]
    merged_content: str = ""
    note: str = ""
    classification: dict = {}


class OrganizeApplyRequest(BaseModel):
    groups: list[OrganizeApplyGroup]
