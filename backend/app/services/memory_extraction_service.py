"""记忆提取服务

从文档内容中提取结构化记忆实体（人物、事件、事实、承诺、决策、风险、机会、行动）。
AI 提取为候选记忆，用户确认后才进入正式记忆。

设计原则：
- 每条记忆必须有来源文档和原文引用
- AI 提取为候选，人工确认后才进入正式记忆
- local_only 记忆不进入云端 AI 上下文
"""

from __future__ import annotations

import json
from hashlib import sha256
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Mapping
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.document import Document
from app.models.ingestion import IngestionJob
from app.models.memory import MEMORY_TYPES, RELATION_TYPES, Memory, MemoryEvidence, MemoryRelation
from app.models.organization import OrganizationMember
from app.product_capabilities import stage_capabilities
from app.schemas.document import DocumentAnalysisState
from app.services.ai_policy import (
    AIExecutionPolicy,
    AIProviderRequestFailed,
    CloudExportForbidden,
    InvalidAIExecutionPolicy,
    effective_document_content_policy,
    require_cloud_export_allowed,
    resolve_ai_execution_policy,
)
from app.services.ai_input_budget import AIInputTooLarge, validate_analysis_input
from app.services.ai_service import AIService
from app.services.document_access import document_access_condition, document_is_accessible

logger = logging.getLogger("mdos.memory_extraction")

# Legacy helper threshold. Stage B extraction never auto-confirms candidates.
AUTO_CONFIRM_THRESHOLD = 0.8

# ── 后台自动提取 ────────────────────────────────────────────────

_MEMORY_JOB_SNAPSHOT_FIELDS = (
    "expected_content_hash",
    "expected_version",
    "expected_title",
    "expected_updated_at",
    "expected_active_generation",
)


class MemoryExtractionDocumentNotFound(ValueError):
    """Hide documents outside the caller's organization or document ACL."""


class MemoryEvidenceValidationError(AIProviderRequestFailed):
    """The provider could not return source-verifiable memory evidence."""

    def __init__(self) -> None:
        super().__init__("AI 原文引用未通过校验，未保存，请重试")


@dataclass(frozen=True)
class MemoryExtractionSource:
    id: UUID
    organization_id: UUID
    title: str
    content: str
    version: int
    content_hash: str
    active_index_generation: UUID


@dataclass(frozen=True)
class MemoryExtractionDraft:
    source: MemoryExtractionSource
    raw_memories: tuple[Mapping[str, Any], ...]
    raw_relations: tuple[Mapping[str, Any], ...]
    extraction_model: str


@dataclass(frozen=True)
class MemoryPersistenceResult:
    memories: tuple[Memory, ...]
    skipped_non_candidate_keys: tuple[str, ...]


def _memory_job_payload(document: Document) -> dict:
    return {
        "expected_content_hash": document.content_hash,
        "expected_version": document.version,
        "expected_title": document.title,
        "expected_updated_at": (
            document.updated_at.isoformat()
            if document.updated_at is not None
            else None
        ),
        "expected_active_generation": (
            str(document.active_index_generation)
            if document.active_index_generation is not None
            else None
        ),
    }


def _matches_memory_job_snapshot(document: Document, payload: Mapping[str, Any]) -> bool:
    expected = _memory_job_payload(document)
    return all(
        payload.get(field) == expected.get(field)
        for field in _MEMORY_JOB_SNAPSHOT_FIELDS
    )


def memory_extraction_job_matches(document: Document, job: IngestionJob) -> bool:
    return _matches_memory_job_snapshot(document, dict(job.result or {}))


async def ensure_memory_extraction_job(
    db: AsyncSession,
    *,
    document: Document,
    organization_id: UUID,
    requested_by: UUID,
) -> tuple[IngestionJob, bool]:
    """Reuse one active extraction job for the exact document snapshot."""

    payload = _memory_job_payload(document)
    active_jobs = (
        await db.execute(
            select(IngestionJob)
            .where(
                IngestionJob.organization_id == organization_id,
                IngestionJob.document_id == document.id,
                IngestionJob.job_kind == "memory_extract",
                IngestionJob.status.in_(("queued", "running")),
            )
            .order_by(IngestionJob.created_at.desc())
        )
    ).scalars().all()
    for job in active_jobs:
        if all(
            (job.result or {}).get(field) == payload.get(field)
            for field in _MEMORY_JOB_SNAPSHOT_FIELDS
        ):
            return job, False

    job = IngestionJob(
        organization_id=organization_id,
        document_id=document.id,
        job_kind="memory_extract",
        requested_by=requested_by,
        status="queued",
        discovered_count=1,
        result=payload,
    )
    db.add(job)
    await db.flush()
    return job, True


def memory_extraction_error_code(exc: BaseException) -> str:
    if isinstance(exc, AIInputTooLarge):
        return "analysis_input_too_large"
    if isinstance(exc, CloudExportForbidden):
        return "cloud_export_forbidden"
    if isinstance(exc, MemoryEvidenceValidationError):
        return "memory_evidence_invalid"
    if isinstance(exc, AIProviderRequestFailed):
        return "ai_provider_unavailable"
    if isinstance(exc, MemoryExtractionDocumentNotFound):
        return "document_unavailable"
    if isinstance(exc, ValueError):
        return "memory_source_changed"
    return "memory_extraction_failed"


_NON_RETRYABLE_MEMORY_EXTRACTION_ERRORS = frozenset({"analysis_input_too_large"})


def memory_extraction_failure_retryable(job: IngestionJob) -> bool:
    error_code = str((job.result or {}).get("error_code") or "")
    return (
        job.status == "failed"
        and error_code not in _NON_RETRYABLE_MEMORY_EXTRACTION_ERRORS
        and job.attempt < job.max_attempts
    )


def document_analysis_state(
    document: Document,
    job: IngestionJob | None = None,
) -> DocumentAnalysisState:
    if job is None:
        if document.active_index_generation is None or not document.is_processed:
            return DocumentAnalysisState(status="waiting_for_index")
        return DocumentAnalysisState(status="not_scheduled")

    payload = dict(job.result or {})
    error_code = payload.get("error_code")
    candidate_count = int(payload.get("candidate_count") or 0)
    if job.status in {"queued", "running"}:
        status = "processing"
    elif job.status == "failed":
        status = "failed"
    elif payload.get("outcome") == "stale":
        status = "stale"
    elif candidate_count:
        status = "review_required"
    else:
        status = "ready"
    return DocumentAnalysisState(
        status=status,
        job_id=job.id,
        candidate_count=candidate_count,
        error_code=error_code,
        retryable=memory_extraction_failure_retryable(job),
    )


async def automatic_job_execution_options(db, job, document, payload):
    """Recheck queued automatic work immediately before any model/index I/O."""
    options = {}
    if payload.get("automatic_local_only"):
        policy = await _load_org_policy(db, document.organization_id)
        if policy.mode != "local":
            raise AIProviderRequestFailed("自动秘书仅允许本地模型，请检查 AI 模式后重试")
        options["execution_policy"] = policy
    if payload.get("automatic_reminder"):
        from app.models.reminder_source import ReminderItem, ReminderSource
        from app.models.continuity import ContinuityAccount
        permitted = await db.scalar(select(ReminderItem.id).join(ReminderSource,
            ReminderSource.id == ReminderItem.reminder_source_id).join(ContinuityAccount,
            ContinuityAccount.id == ReminderSource.continuity_account_id).where(
                ReminderItem.document_id == document.id, ReminderItem.content_status.in_(("available", "completed")),
                ReminderItem.is_deleted.is_(False), ReminderSource.organization_id == job.organization_id,
                ReminderSource.created_by == job.requested_by, ReminderSource.analysis_enabled.is_(True),
                ReminderSource.sync_enabled.is_(True), ReminderSource.status == "connected",
                ContinuityAccount.status == "connected",
            ))
        if permitted is None:
            raise AIProviderRequestFailed("提醒事项的自动分析授权已改变，未调用模型")
        options["reminder_id"] = permitted
    return options


async def process_memory_extraction_job(
    db: AsyncSession,
    job: IngestionJob,
) -> dict:
    """Extract candidates only from the exact snapshot captured by the job."""

    now = datetime.now(timezone.utc)
    document = await _load_document_for_extraction(
        db,
        document_id=job.document_id,
        organization_id=job.organization_id,
        user_id=job.requested_by,
    )
    payload = dict(job.result or {})
    if not _matches_memory_job_snapshot(document, payload):
        return {
            "status": "completed",
            "processed_count": 0,
            "skipped_count": 1,
            "failed_count": 0,
            "last_success_at": now,
            "completed_at": now,
            "result": {**payload, "outcome": "stale", "candidate_count": 0},
            "error_summary": None,
        }

    execution_options = await automatic_job_execution_options(db, job, document, payload)
    if payload.get("automatic_reminder"):
        from app.services.continuity_analysis_service import analyze_reminder_item
        analysis = await analyze_reminder_item(db, reminder_id=execution_options["reminder_id"],
            organization_id=job.organization_id, user_id=job.requested_by, role=None, automatic=True)
        if analysis.status != "completed":
            raise AIProviderRequestFailed("提醒事项自动分析未完成，请检查来源授权与本地模型")
        memories = analysis.memories
    else:
        memories = await extract_memories_from_document(db, document_id=document.id,
            organization_id=document.organization_id, user_id=job.requested_by, **execution_options)
    completed_at = datetime.now(timezone.utc)
    return {
        "status": "completed",
        "processed_count": 1,
        "skipped_count": 0,
        "failed_count": 0,
        "last_success_at": completed_at,
        "completed_at": completed_at,
        "result": {
            **payload,
            "outcome": "candidates_created",
            "candidate_count": len(memories),
            "error_code": None,
        },
        "error_summary": None,
    }


def automatic_memory_extraction_enabled() -> bool:
    """Use the same server-owned capability gate as the memories API."""

    return stage_capabilities(
        settings.ENABLE_UNACCEPTED_STAGES,
        enable_stage_b_memories=settings.ENABLE_STAGE_B_MEMORIES,
    )["memories"].enabled


async def schedule_memory_extraction(
    db: AsyncSession,
    document_id: UUID,
    organization_id: UUID,
    user_id: UUID,
) -> IngestionJob | None:
    """Persist one extraction job, commit it, then hand it to the worker.

    文档上传、创建、云盘/本地同步完成后调用此函数。Stage B 未开放时
    不创建任务；AI 执行与错误状态由持久 worker 负责。"""
    if not automatic_memory_extraction_enabled():
        return None

    document = await db.get(Document, document_id)
    if (
        document is None
        or document.organization_id != organization_id
        or document.deleted_at is not None
    ):
        logger.warning("memory_extraction_enqueue_skipped document=%s", document_id)
        return None
    # A prior index commit may leave the identity-mapped document expired.
    # Refresh through the async session before the synchronous snapshot helper
    # reads any attributes, otherwise SQLAlchemy attempts implicit async I/O.
    await db.refresh(document)

    try:
        policy = await _load_org_policy(db, organization_id)
    except InvalidAIExecutionPolicy:
        logger.warning(
            "memory_extraction_enqueue_blocked organization=%s reason=ai_policy_invalid",
            organization_id,
        )
        return None
    if policy.mode == "disabled":
        logger.info(
            "memory_extraction_enqueue_blocked organization=%s reason=ai_disabled",
            organization_id,
        )
        return None

    job, _created = await ensure_memory_extraction_job(
        db,
        document=document,
        organization_id=organization_id,
        requested_by=user_id,
    )
    await db.commit()
    if job.status == "queued":
        from app.services.ingestion_service import enqueue_ingestion_job

        enqueue_ingestion_job(job.id)
    logger.info("memory_extraction_enqueued document=%s job=%s", document_id, job.id)
    return job



# ── 提取 Prompt ──────────────────────────────────────────────────

EXTRACTION_SYSTEM_PROMPT = """你是 OPC 创业者的记忆提取器。从企业文档中提取结构化记忆。

规则：
1. 只提取文档中明确提到的信息，不要推断或编造。
2. 每条记忆的 source_quote 必须是文档原文中逐字一致的、单个连续非空子串；不得用斜杠、省略号或其他分隔符拼接两处原文，不得改写空白或标点。
3. “必须”、“要求”、“负责”、“需要完成”等任务分派归为 action，不是 promise。只有原文明确表达当事人已承诺、答应或确认将完成时才归为 promise。
4. 所有 action 或回复事项若原文明确给出截止时间，必须填入 deadline；不只是 promise 需要 deadline。无可靠时间时填 null，不得推算。
5. 日程或事件的实际发生时间填入 event_time。提醒的 due/deadline 只是到期时间，不得冒充事实的状态观测时间；无明确观测时间时 event_time 填 null。
6. 风险必须是原文直接描述的具体威胁。由多处信息组合推断的跨来源或跨句风险属于后续研究建议，不得作为已提取事实或风险返回。
7. 事实必须可由单条 source_quote 直接证明。
8. 置信度（confidence）反映你对该信息准确性的判断：0.9+ = 原文明确提到，0.7-0.9 = 原文暗示但不明确，< 0.7 = 不确定。
9. 日期格式统一为 ISO 8601（YYYY-MM-DD 或 YYYY-MM-DDTHH:MM:SS，可带 Z/±HH:MM 偏移）。原文明示时区时必须在输出中保留该时区偏移，不得改写为无时区时间。

返回严格 JSON，不要输出任何解释文本。"""

EXTRACTION_USER_PROMPT = """从以下文档中提取结构化记忆。

文档标题：{title}
文档内容：
{content}

请提取以下类型的记忆（每种类型可以没有，没有就返回空数组）：

1. person（人物）：谁被提到了？角色/职位是什么？
2. organization（组织）：哪些公司/组织？关系？
3. project（项目）：哪个项目？状态？目标？
4. event（事件）：发生了什么？什么时候？
5. fact（事实）：可验证的陈述（数据、结论、状态）
6. promise（承诺）：谁承诺了什么？给谁？截止日期？
7. decision（决策）：做了什么决定？依据？假设？
8. risk（风险）：什么可能出问题？影响？触发条件？
9. opportunity（机会）：什么值得跟进？窗口期？
10. action（行动）：需要做什么？谁负责？截止日期？

返回格式：
{{
  "memories": [
    {{
      "type": "promise",
      "title": "John 承诺 8/22 前提交合同",
      "content": "结构化描述",
      "source_quote": "原文片段",
      "confidence": 0.85,
      "deadline": "2026-08-22",
      "event_time": null,
      "related_person": "John",
      "related_organization": null,
      "related_project": "Alpha",
      "related_goal": null
    }}
  ],
  "relations": [
    {{
      "source_index": 0,
      "target_index": 1,
      "relation_type": "depends_on",
      "confidence": 0.8,
      "evidence": "因为 A 所以 B"
    }}
  ]
}}"""


# ── 提取逻辑 ──────────────────────────────────────────────────────


async def _load_document_for_extraction(
    db: AsyncSession,
    *,
    document_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    expected_role: Any | None = None,
) -> Document:
    membership = (
        await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if (
        membership is None
        or membership.organization_id != organization_id
        or membership.user_id != user_id
        or (expected_role is not None and membership.role != expected_role)
    ):
        raise MemoryExtractionDocumentNotFound("文档不存在或无权访问")

    document = (
        await db.execute(
            select(Document).where(
                document_access_condition(
                    organization_id,
                    user_id,
                    membership.role,
                    document_id=document_id,
                ),
                Document.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if (
        document is None
        or document.id != document_id
        or document.organization_id != organization_id
        or document.deleted_at is not None
        or not document_is_accessible(document, user_id, membership.role)
    ):
        raise MemoryExtractionDocumentNotFound("文档不存在或无权访问")
    return document


async def extract_memories_from_document(
    db: AsyncSession,
    document_id: UUID,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any | None = None,
    execution_policy: AIExecutionPolicy | None = None,
    ai_service: AIService | None = None,
) -> list[Memory]:
    """从单篇文档提取候选记忆。

    返回新创建的 Memory 列表（status='candidate'）。
    """
    # The membership is resolved again inside this service so both request and
    # independent background sessions enforce the same organization and ACL.
    # ``role`` is only a consistency check; the freshly loaded membership is
    # always the authorization source.
    doc = await _load_document_for_extraction(
        db,
        document_id=document_id,
        organization_id=organization_id,
        user_id=user_id,
        expected_role=role,
    )
    if not doc.content or not doc.content.strip():
        raise ValueError("文档内容为空，无法提取记忆")

    policy = execution_policy or await _load_org_policy(db, doc.organization_id)
    if policy.mode == "disabled":
        raise AIProviderRequestFailed("AI 功能已禁用，无法提取记忆")

    # Resolve the canonical document/folder/source policy before constructing
    # any AI client or issuing any provider request.
    content_policy = await effective_document_content_policy(db, doc)
    require_cloud_export_allowed(content_policy, mode=policy)

    source = memory_extraction_source_from_document(doc)
    draft = await prepare_memory_extraction(
        source=source,
        execution_policy=policy,
        ai_service=ai_service or AIService(),
    )
    try:
        result = await persist_memory_extraction_draft(
            db,
            draft=draft,
            document=doc,
            creator_id=user_id,
            commit=True,
        )
    except Exception:
        await db.rollback()
        raise
    logger.info(
        "memory_extraction_completed document=%s memories=%d",
        document_id,
        len(result.memories),
    )
    return list(result.memories)


def memory_extraction_source_from_document(document: Document) -> MemoryExtractionSource:
    content = document.content or ""
    return MemoryExtractionSource(
        id=document.id,
        organization_id=document.organization_id,
        title=document.title,
        content=content,
        version=document.version,
        content_hash=document.content_hash,
        active_index_generation=document.active_index_generation,
    )


async def prepare_memory_extraction(
    *,
    source: MemoryExtractionSource,
    execution_policy: AIExecutionPolicy,
    ai_service: AIService,
    unexpected_error_policy: Literal["default", "caller_sanitized"] = "default",
) -> MemoryExtractionDraft:
    """Call AI using an immutable source snapshot and perform no database I/O."""

    validated_content = validate_analysis_input(source.content)
    prompt = EXTRACTION_USER_PROMPT.format(
        title=source.title,
        content=validated_content,
    )
    previous_output = ""
    validation_errors: tuple[str, ...] = ()
    for attempt in range(2):
        request_prompt = prompt
        if attempt:
            request_prompt = _memory_evidence_repair_prompt(
                prompt=prompt,
                previous_output=previous_output,
                validation_errors=validation_errors,
            )
        try:
            response = await ai_service.chat(
                messages=[{"role": "user", "content": request_prompt}],
                system_prompt=EXTRACTION_SYSTEM_PROMPT,
                temperature=0.1,
                execution_policy=execution_policy,
            )
            previous_output = response["content"]
            data = _parse_json_response(previous_output)
        except AIProviderRequestFailed:
            raise
        except Exception as exc:
            if unexpected_error_policy == "caller_sanitized":
                raise
            logger.exception("memory_extraction_failed document=%s", source.id)
            raise AIProviderRequestFailed(f"记忆提取失败: {exc}") from exc
        raw_memories = data.get("memories", [])
        raw_relations = data.get("relations", [])
        if not isinstance(raw_memories, list) or not isinstance(raw_relations, list):
            raise AIProviderRequestFailed("记忆提取失败: invalid_response_shape")
        if any(not isinstance(item, Mapping) for item in raw_relations):
            raise AIProviderRequestFailed("记忆提取失败: invalid_response_shape")
        validation_errors = _memory_evidence_validation_errors(
            raw_memories,
            validated_content,
        )
        if not validation_errors:
            return MemoryExtractionDraft(
                source=source,
                raw_memories=tuple(raw_memories),
                raw_relations=tuple(raw_relations),
                extraction_model=response.get("model", "unknown"),
            )

    raise MemoryEvidenceValidationError()


def _memory_evidence_validation_errors(
    raw_memories: list[Any],
    source_content: str,
) -> tuple[str, ...]:
    errors: list[str] = []
    for index, item in enumerate(raw_memories):
        if not isinstance(item, Mapping):
            errors.append(f"memories[{index}] 必须是 JSON 对象")
            continue
        source_quote = item.get("source_quote")
        if not isinstance(source_quote, str) or not source_quote:
            errors.append(f"memories[{index}].source_quote 必须是非空字符串")
        elif verified_quote_span(source_content, source_quote) is None:
            errors.append(f"memories[{index}].source_quote 不是原文连续子串")
    return tuple(errors)


def _memory_evidence_repair_prompt(
    *,
    prompt: str,
    previous_output: str,
    validation_errors: tuple[str, ...],
) -> str:
    reasons = "\n".join(f"- {reason}" for reason in validation_errors)
    return f"""{prompt}

上次返回未通过原文证据校验：
{reasons}

上次完整输出：
{previous_output[:12_000]}

请根据上方同一份完整原文修正后，重新返回完整 JSON。不得只返回单条修补。
保留 memories 与 relations 数组及其索引关系；若调整 memories 顺序，必须同步修正所有 relation 索引。
每个 source_quote 都必须是上方文档内容中逐字一致的单个连续非空子串。"""


async def persist_memory_extraction_draft(
    db: AsyncSession,
    *,
    draft: MemoryExtractionDraft,
    document: Document,
    creator_id: UUID,
    commit: bool,
) -> MemoryPersistenceResult:
    """Persist a prepared draft; callers may own the surrounding transaction."""

    source = draft.source
    if (
        document.id != source.id
        or document.organization_id != source.organization_id
        or document.deleted_at is not None
        or document.version != source.version
        or document.content_hash != source.content_hash
        or document.active_index_generation != source.active_index_generation
    ):
        raise ValueError("文档内容身份已变化，无法保存记忆证据")

    memories: list[Memory] = []
    indexed_memories: list[Memory | None] = []
    skipped: list[str] = []

    # Persist only source-backed statements. Provider confidence never changes
    # the candidate status.
    for item in draft.raw_memories:
        memory_type = item.get("type", "")
        if memory_type not in MEMORY_TYPES:
            indexed_memories.append(None)
            continue

        title = (item.get("title") or "")[:500]
        content_text = item.get("content") or ""
        source_quote = item.get("source_quote") or ""
        confidence = _clamp_confidence(item.get("confidence", 0.5))

        if not title or not content_text:
            indexed_memories.append(None)
            continue
        quote_span = verified_quote_span(source.content, source_quote)
        if quote_span is None:
            indexed_memories.append(None)
            continue

        memory = await _upsert_memory_with_evidence(
            db,
            document=document,
            creator_id=creator_id,
            item=item,
            title=title,
            content_text=content_text,
            source_quote=source_quote,
            quote_span=quote_span,
            confidence=confidence,
            extraction_model=draft.extraction_model,
        )
        indexed_memories.append(memory)
        if memory is None:
            skipped.append(canonical_memory_key(item))
            continue
        if memory.id not in {existing.id for existing in memories}:
            memories.append(memory)
        await _link_deterministic_conflicts(db, memory)

    try:
        if memories and draft.raw_relations:
            await _create_relations(db, indexed_memories, list(draft.raw_relations))
        if commit:
            await db.commit()
    except Exception:
        await db.rollback()
        raise
    return MemoryPersistenceResult(
        memories=tuple(memories),
        skipped_non_candidate_keys=tuple(skipped),
    )


async def extract_memories_from_text(
    db: AsyncSession,
    *,
    organization_id: UUID,
    title: str,
    content: str,
    source_type: str = "manual",
    execution_policy: AIExecutionPolicy | None = None,
) -> list[Memory]:
    """从任意文本提取候选记忆（用于邮件、聊天等非文档来源）。"""
    raise ValueError("缺少可验证的文档或连接器证据，不能创建正式记忆候选")


def verified_quote_span(document_content: str, source_quote: str) -> tuple[int, int] | None:
    """Return the exact provider quote span or reject unsupported evidence."""

    if not isinstance(source_quote, str) or not source_quote:
        return None
    start = document_content.find(source_quote)
    if start < 0:
        return None
    return start, start + len(source_quote)


def _canonical_datetime(value: Any) -> str:
    parsed = _parse_datetime(value)
    return parsed.isoformat() if parsed else _normalized_identity_value(value)


def _normalized_identity_value(value: Any) -> str:
    if value is None:
        return ""
    normalized = unicodedata.normalize("NFKC", str(value))
    return " ".join(normalized.split()).casefold()


def canonical_memory_key(item: Mapping[str, Any]) -> str:
    """Build a deterministic semantic identity without using provider confidence."""

    identity = {
        "type": _normalized_identity_value(item.get("type")),
        "title": _normalized_identity_value(item.get("title")),
        "content": _normalized_identity_value(item.get("content")),
        "related_person": _normalized_identity_value(item.get("related_person")),
        "related_organization": _normalized_identity_value(
            item.get("related_organization")
        ),
        "related_project": _normalized_identity_value(item.get("related_project")),
        "related_goal": _normalized_identity_value(item.get("related_goal")),
        "event_time": _canonical_datetime(item.get("event_time")),
        "deadline": _canonical_datetime(item.get("deadline")),
    }
    encoded = json.dumps(identity, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


async def _upsert_memory_with_evidence(
    db: AsyncSession,
    *,
    document: Document,
    creator_id: UUID,
    item: Mapping[str, Any],
    title: str,
    content_text: str,
    source_quote: str,
    quote_span: tuple[int, int],
    confidence: float,
    extraction_model: str,
) -> Memory | None:
    content_hash = document.content_hash
    if not content_hash:
        raise ValueError("文档内容身份不一致，无法保存记忆证据")
    if not document.version or document.version < 1:
        raise ValueError("文档版本无效，无法保存记忆证据")

    canonical_key = canonical_memory_key(item)
    memory_values = {
        "organization_id": document.organization_id,
        "document_id": document.id,
        "canonical_key": canonical_key,
        "created_by": creator_id,
        "memory_type": item.get("type"),
        "title": title,
        "content": content_text,
        "source_quote": source_quote,
        "confidence": confidence,
        "status": "candidate",
        "event_time": _parse_datetime(item.get("event_time")),
        "deadline": _parse_datetime(item.get("deadline")),
        "related_person": _clean_str(item.get("related_person")),
        "related_organization": _clean_str(item.get("related_organization")),
        "related_project": _clean_str(item.get("related_project")),
        "related_goal": _clean_str(item.get("related_goal")),
        "metadata": {"extraction_model": extraction_model},
    }
    inserted_id = (
        await db.execute(
            pg_insert(Memory.__table__)
            .values(**memory_values)
            .on_conflict_do_nothing(
                index_elements=[Memory.organization_id, Memory.canonical_key],
                index_where=Memory.canonical_key.is_not(None),
            )
            .returning(Memory.__table__.c.id)
        )
    ).scalar_one_or_none()
    memory = (
        await db.execute(
            select(Memory).where(
                Memory.id == inserted_id
                if inserted_id is not None
                else (
                    (Memory.organization_id == document.organization_id)
                    & (Memory.canonical_key == canonical_key)
                )
            ).with_for_update()
        )
    ).scalar_one()

    # A canonical collision with a human-resolved or otherwise formal memory
    # is a stable no-change result. AI may only append pending evidence to an
    # existing candidate.
    if memory.status != "candidate":
        return None

    quote_hash = sha256(source_quote.encode("utf-8")).hexdigest()
    await db.execute(
        pg_insert(MemoryEvidence.__table__)
        .values(
            memory_id=memory.id,
            document_id=document.id,
            document_version=document.version,
            document_content_hash=content_hash,
            index_generation=document.active_index_generation,
            source_quote=source_quote,
            quote_start=quote_span[0],
            quote_end=quote_span[1],
            quote_hash=quote_hash,
        )
        .on_conflict_do_nothing(
            index_elements=[
                MemoryEvidence.memory_id,
                MemoryEvidence.document_id,
                MemoryEvidence.document_version,
                MemoryEvidence.quote_hash,
            ]
        )
    )
    return memory


def _same_conflict_subject(left: Memory, right: Memory) -> bool:
    return (
        left.memory_type == right.memory_type
        and _normalized_identity_value(left.title)
        == _normalized_identity_value(right.title)
        and _normalized_identity_value(left.related_person)
        == _normalized_identity_value(right.related_person)
        and _normalized_identity_value(left.related_organization)
        == _normalized_identity_value(right.related_organization)
        and _normalized_identity_value(left.related_project)
        == _normalized_identity_value(right.related_project)
        and _normalized_identity_value(left.related_goal)
        == _normalized_identity_value(right.related_goal)
    )


def _statements_conflict(left: Memory, right: Memory) -> bool:
    if not _same_conflict_subject(left, right):
        return False
    if left.deadline is not None and right.deadline is not None:
        if left.deadline != right.deadline:
            return True
    if left.event_time is not None and right.event_time is not None:
        if left.event_time != right.event_time:
            return True
    return (
        left.memory_type == "fact"
        and _normalized_identity_value(left.content)
        != _normalized_identity_value(right.content)
    )


async def _insert_relation_pair(
    db: AsyncSession,
    *,
    source_memory_id: UUID,
    target_memory_id: UUID,
    relation_type: str,
    confidence: float,
    evidence: str | None,
) -> None:
    await db.execute(
        pg_insert(MemoryRelation.__table__)
        .values(
            source_memory_id=source_memory_id,
            target_memory_id=target_memory_id,
            relation_type=relation_type,
            confidence=confidence,
            evidence=evidence,
        )
        .on_conflict_do_nothing(
            index_elements=[
                MemoryRelation.source_memory_id,
                MemoryRelation.target_memory_id,
            ]
        )
    )


async def _link_deterministic_conflicts(db: AsyncSession, memory: Memory) -> None:
    candidates = (
        await db.execute(
            select(Memory).where(
                Memory.organization_id == memory.organization_id,
                Memory.memory_type == memory.memory_type,
                Memory.id != memory.id,
                func.lower(func.trim(Memory.title)) == memory.title.strip().lower(),
            )
        )
    ).scalars().all()
    for candidate in candidates:
        if not _statements_conflict(memory, candidate):
            continue
        for source_id, target_id in (
            (memory.id, candidate.id),
            (candidate.id, memory.id),
        ):
            await _insert_relation_pair(
                db,
                source_memory_id=source_id,
                target_memory_id=target_id,
                relation_type="contradicts",
                confidence=min(memory.confidence, candidate.confidence),
                evidence="检测到同一主题的时间或事实陈述不一致",
            )


async def _load_org_policy(db: AsyncSession, org_id: UUID) -> AIExecutionPolicy:
    from app.services.ai_policy import load_ai_execution_policy
    return await load_ai_execution_policy(db, org_id)


async def _load_auto_confirm_threshold(db: AsyncSession, org_id: UUID) -> float:
    """从组织设置中加载自动确认阈值，默认 0.8。"""
    from app.models.organization_settings import OrganizationSettings
    result = await db.execute(
        select(OrganizationSettings.auto_confirm_threshold).where(
            OrganizationSettings.organization_id == org_id,
        )
    )
    threshold = result.scalar_one_or_none()
    return threshold if threshold is not None else AUTO_CONFIRM_THRESHOLD


def _parse_json_response(raw: str) -> dict:
    """从 LLM 输出中提取 JSON。"""
    match = re.search(r"\{.*\}", raw, re.S)
    if match:
        return json.loads(match.group(0))
    return json.loads(raw)


def _clamp_confidence(value: Any) -> float:
    """确保置信度在 [0.0, 1.0] 范围内。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.5
    return max(0.0, min(1.0, v))


def _parse_datetime(value: Any) -> datetime | None:
    """解析 ISO 格式日期时间。"""
    if not value or not isinstance(value, str):
        return None
    try:
        # 尝试多种格式
        for fmt in (
            "%Y-%m-%d",
            "%Y-%m-%dT%H:%M",
            "%Y-%m-%dT%H:%M%z",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%S%z",
        ):
            try:
                parsed = datetime.strptime(value, fmt)
                if parsed.tzinfo is None:
                    return parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone(timezone.utc)
            except ValueError:
                continue
        return None
    except Exception:
        return None


def _clean_str(value: Any) -> str | None:
    """清理字符串字段，空值返回 None。"""
    if not value or not isinstance(value, str):
        return None
    v = value.strip()
    return v[:255] if v else None


async def _auto_confirm_high_confidence(
    db: AsyncSession,
    memories: list[Memory],
    threshold: float | None = None,
) -> int:
    """自动确认高置信度候选记忆。

    confidence >= threshold 的记忆直接标记为 confirmed，
    在 metadata 中标记 auto_confirmed=true 以便前端区分。
    threshold 为 None 时使用默认值 AUTO_CONFIRM_THRESHOLD。
    返回自动确认的数量。
    """
    t = threshold if threshold is not None else AUTO_CONFIRM_THRESHOLD
    now = datetime.now(timezone.utc)
    count = 0
    for memory in memories:
        if memory.status != "candidate":
            continue
        if memory.confidence < t:
            continue
        memory.status = "confirmed"
        memory.confirmed_by = None  # AI 自动确认，非人工
        memory.confirmed_at = now
        memory.updated_at = now
        memory.metadata_ = {
            **(memory.metadata_ or {}),
            "auto_confirmed": True,
            "auto_confirmed_at": now.isoformat(),
        }
        count += 1
    if count:
        await db.commit()
    return count


async def _create_relations(
    db: AsyncSession,
    memories: list[Memory | None],
    raw_relations: list[dict],
) -> None:
    """根据索引引用创建记忆关系。"""
    for rel in raw_relations:
        src_idx = rel.get("source_index")
        tgt_idx = rel.get("target_index")
        rel_type = rel.get("relation_type", "")

        if (
            not isinstance(src_idx, int)
            or not isinstance(tgt_idx, int)
            or src_idx < 0
            or src_idx >= len(memories)
            or tgt_idx < 0
            or tgt_idx >= len(memories)
            or memories[src_idx] is None
            or memories[tgt_idx] is None
            or rel_type not in RELATION_TYPES
            or src_idx == tgt_idx
        ):
            continue
        source = memories[src_idx]
        target = memories[tgt_idx]
        confidence = _clamp_confidence(rel.get("confidence", 0.5))
        evidence = (rel.get("evidence") or "")[:2000] or None
        await _insert_relation_pair(
            db,
            source_memory_id=source.id,
            target_memory_id=target.id,
            relation_type=rel_type,
            confidence=confidence,
            evidence=evidence,
        )
        if rel_type == "contradicts":
            await _insert_relation_pair(
                db,
                source_memory_id=target.id,
                target_memory_id=source.id,
                relation_type=rel_type,
                confidence=confidence,
                evidence=evidence,
            )
