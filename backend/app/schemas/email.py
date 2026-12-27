"""Closed response contracts for Stage E read-only email evidence."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


AwaitingParty = Literal["self", "other", "none", "uncertain"]
EvidenceStatus = Literal["available", "evidence_unavailable"]


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmailAttachmentResponse(ClosedModel):
    id: UUID
    provider_attachment_id: str | None
    name: str | None
    mime_type: str | None
    size_bytes: int | None
    is_inline: bool | None
    status: str
    document_id: UUID | None
    evidence_status: EvidenceStatus


class EmailMessageSummary(ClosedModel):
    id: UUID
    email_source_id: UUID
    account_id: UUID
    provider_message_id: str
    conversation_id: str | None
    subject: str | None
    from_address: str | None
    sent_at: datetime | None
    received_at: datetime | None
    direction: Literal["inbound", "outbound", "self"] | None
    folder: str | None
    category: str | None
    awaiting_party: AwaitingParty | None
    evidence_status: EvidenceStatus
    web_url: str | None
    document_id: UUID


class EmailMessagePage(ClosedModel):
    items: tuple[EmailMessageSummary, ...]
    next_cursor: str | None
    page_size: int = Field(ge=1, le=100)


class EmailMessageDetail(EmailMessageSummary):
    internet_message_id: str | None
    to_addresses: tuple[str, ...]
    cc_addresses: tuple[str, ...]
    markdown: str
    content_hash: str
    attachments: tuple[EmailAttachmentResponse, ...]


class EmailThreadMessage(ClosedModel):
    id: UUID
    provider_message_id: str
    subject: str | None
    from_address: str | None
    sent_at: datetime | None
    direction: Literal["inbound", "outbound", "self"] | None
    evidence_status: EvidenceStatus
    markdown: str | None
    document_id: UUID | None


class EmailThreadDetail(ClosedModel):
    email_source_id: UUID
    conversation_id: str
    awaiting_party: AwaitingParty
    latest_message_id: UUID | None
    messages: tuple[EmailThreadMessage, ...]
