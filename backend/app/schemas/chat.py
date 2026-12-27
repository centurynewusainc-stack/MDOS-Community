from pydantic import BaseModel, Field, field_validator
from uuid import UUID
from datetime import datetime
from typing import Literal


class ChatRequest(BaseModel):
    message: str
    conversation_id: UUID | None = None
    agent_id: UUID | None = None
    document_id: UUID | None = None
    model: str | None = None
    stream: bool = False
    analysis_mode: Literal["answer", "research"] = "answer"
    research_request_id: UUID | None = None


class ResearchJobStart(BaseModel):
    request_id: UUID
    message: str = Field(min_length=1, max_length=20000)
    project_id: UUID


class ResearchJobResponse(BaseModel):
    id: UUID
    organization_id: UUID
    user_id: UUID
    conversation_id: UUID
    project_id: UUID | None
    question: str
    status: Literal["ready", "running", "retryable", "failed", "completed", "stale"]
    stage: str
    started_at: datetime
    updated_at: datetime
    elapsed_seconds: int
    retryable: bool
    error_code: str | None
    message_id: UUID | None


class SourceReference(BaseModel):
    citation_id: str
    document_id: str
    document_title: str
    chunk_index: int
    chunk_id: str | None = None
    index_generation: str | None = None
    chunk_heading: str = ""
    heading_path: list[str] = Field(default_factory=list)
    chunk_content: str
    line_start: int | None = None
    line_end: int | None = None
    parser_name: str | None = None
    parser_version: str | None = None
    embedding_provider: str | None = None
    embedding_model: str | None = None
    relevance_score: float


class ChatResponse(BaseModel):
    conversation_id: UUID
    message_id: UUID
    content: str
    model: str
    sources: list[SourceReference] = Field(default_factory=list)
    token_count: int | None = None


class MessageResponse(BaseModel):
    id: UUID
    conversation_id: UUID
    role: str
    content: str
    model: str | None = None
    sources: list[SourceReference] | dict | None = None
    created_at: datetime

    @field_validator("sources", mode="before")
    @classmethod
    def normalize_legacy_sources(cls, value):
        """Keep historical messages readable after citation fields were expanded."""

        if not isinstance(value, list):
            return value
        normalized = []
        for index, source in enumerate(value, 1):
            if not isinstance(source, dict):
                normalized.append(source)
                continue
            normalized.append(
                {
                    **source,
                    "citation_id": source.get("citation_id") or f"S{index}",
                    "chunk_index": source.get("chunk_index", 0),
                }
            )
        return normalized

    model_config = {"from_attributes": True}


class ConversationResponse(BaseModel):
    id: UUID
    title: str
    agent_id: UUID | None = None
    context_type: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
