import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from difflib import SequenceMatcher
from uuid import UUID

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentChunk
from app.models.document_relation import DocumentRelation
from app.models.organization_settings import OrganizationSettings
from app.services.ai_service import AIService
from app.services.document_access import document_access_condition
from app.services.ai_policy import (
    AIExecutionDisabled,
    CloudExportForbidden,
    effective_document_content_policy,
    load_ai_execution_policy,
    require_cloud_export_allowed,
)

RELATION_TYPES = {"support", "complementary", "contradiction", "duplicate"}
MAX_CANDIDATES = 8
MAX_CHUNKS_PER_DOCUMENT = 24
MIN_CANDIDATE_SCORE = 0.015
MIN_RELATION_CONFIDENCE = 0.6


class RelationAnalysisError(Exception):
    pass


def _grams(text: str) -> set[str]:
    normalized = re.sub(r"\s+", "", (text or "").lower())
    normalized = re.sub(r"[^\w\u4e00-\u9fff]", "", normalized)
    if len(normalized) < 2:
        return {normalized} if normalized else set()
    return {normalized[index:index + 2] for index in range(len(normalized) - 1)}


def _text_similarity(left: str, right: str) -> float:
    left_grams, right_grams = _grams(left), _grams(right)
    if not left_grams or not right_grams:
        return 0.0
    union = left_grams | right_grams
    return len(left_grams & right_grams) / len(union) if union else 0.0


def _pair_ids(left: UUID, right: UUID) -> tuple[UUID, UUID]:
    return (left, right) if str(left) < str(right) else (right, left)


def _labels(document: Document) -> set[str]:
    values = (document.tags or {}).get("labels", [])
    if not isinstance(values, list):
        return set()
    return {str(value) for value in values if str(value).strip()}


def _best_chunk_pair(
    current_chunks: list[DocumentChunk],
    candidate_chunks: list[DocumentChunk],
) -> tuple[float, DocumentChunk, DocumentChunk] | None:
    best: tuple[float, DocumentChunk, DocumentChunk] | None = None
    for current in current_chunks[:MAX_CHUNKS_PER_DOCUMENT]:
        for candidate in candidate_chunks[:MAX_CHUNKS_PER_DOCUMENT]:
            score = _text_similarity(current.content, candidate.content)
            if best is None or score > best[0]:
                best = (score, current, candidate)
    return best


async def _load_ai_configuration(db: AsyncSession, org_id: UUID):
    org_settings = await db.scalar(
        select(OrganizationSettings).where(OrganizationSettings.organization_id == org_id)
    )
    return await load_ai_execution_policy(db, org_id), org_settings


async def analyze_document_relations(
    db: AsyncSession,
    document: Document,
    actor_id: UUID,
    *,
    role: object,
) -> list[DocumentRelation]:
    current_chunks = list((await db.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
        .order_by(DocumentChunk.chunk_index)
    )).all())
    if not current_chunks:
        raise RelationAnalysisError("当前文档还没有可追溯分块，请先重建结构与索引")

    candidates = list((await db.scalars(
        select(Document)
        .where(
            document_access_condition(
                document.organization_id,
                actor_id,
                role,
            ),
            Document.id != document.id,
            Document.deleted_at.is_(None),
            Document.content.is_not(None),
            Document.content != "",
        )
        .order_by(Document.updated_at.desc())
        .limit(100)
    )).all())
    if not candidates:
        return []

    candidate_ids = [candidate.id for candidate in candidates]
    all_chunks = list((await db.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.document_id.in_(candidate_ids))
        .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
    )).all())
    chunks_by_document: dict[UUID, list[DocumentChunk]] = defaultdict(list)
    for chunk in all_chunks:
        chunks_by_document[chunk.document_id].append(chunk)

    current_labels = _labels(document)
    ranked: list[dict] = []
    for candidate in candidates:
        pair = _best_chunk_pair(current_chunks, chunks_by_document.get(candidate.id, []))
        if pair is None:
            continue
        chunk_score, current_chunk, candidate_chunk = pair
        title_score = SequenceMatcher(None, document.title.lower(), candidate.title.lower()).ratio()
        candidate_labels = _labels(candidate)
        label_score = len(current_labels & candidate_labels) / max(len(current_labels | candidate_labels), 1)
        score = chunk_score * 0.75 + title_score * 0.15 + label_score * 0.10
        if score >= MIN_CANDIDATE_SCORE:
            ranked.append({
                "document": candidate,
                "score": score,
                "current_chunk": current_chunk,
                "candidate_chunk": candidate_chunk,
            })
    ranked.sort(key=lambda item: item["score"], reverse=True)
    ranked = ranked[:MAX_CANDIDATES]
    if not ranked:
        await db.execute(delete(DocumentRelation).where(
            DocumentRelation.status == "pending",
            or_(
                DocumentRelation.source_document_id == document.id,
                DocumentRelation.target_document_id == document.id,
            ),
        ))
        return []

    execution_policy, org_settings = await _load_ai_configuration(
        db,
        document.organization_id,
    )
    if execution_policy.mode == "disabled":
        raise RelationAnalysisError("AI 模型尚未配置，无法判断文档关系")
    content_policies = [
        await effective_document_content_policy(db, document),
        *[
            await effective_document_content_policy(db, item["document"])
            for item in ranked
        ],
    ]
    try:
        for content_policy in content_policies:
            require_cloud_export_allowed(content_policy, mode=execution_policy)
    except CloudExportForbidden as exc:
        raise RelationAnalysisError(str(exc)) from exc

    prompt_candidates = []
    for index, item in enumerate(ranked, 1):
        candidate = item["document"]
        prompt_candidates.append({
            "candidate_id": str(candidate.id),
            "candidate_title": candidate.title,
            "candidate_excerpt_id": f"B{index}",
            "candidate_heading": (item["candidate_chunk"].metadata_ or {}).get("heading", ""),
            "candidate_excerpt": item["candidate_chunk"].content[:1800],
            "current_excerpt_id": f"A{index}",
            "current_heading": (item["current_chunk"].metadata_ or {}).get("heading", ""),
            "current_excerpt": item["current_chunk"].content[:1800],
        })
    prompt = (
        "判断当前文档与候选文档是否存在明确的知识关系。只允许四种关系："
        "support（相互印证）、complementary（提供不同但互补的信息）、"
        "contradiction（关键事实或结论冲突）、duplicate（核心内容重复）。"
        "没有充分证据就不要返回；不得仅凭标题判断。confidence 必须是 0 到 1。"
        "summary 用一句中文说明具体关系，不得编造摘录外事实。"
        "只返回严格 JSON：{\"relationships\":[{\"candidate_id\":\"...\","
        "\"relation_type\":\"support\",\"confidence\":0.8,\"summary\":\"...\"}]}。\n"
        f"当前文档：{document.title}\n候选证据：{json.dumps(prompt_candidates, ensure_ascii=False)}"
    )
    try:
        result = await AIService().chat(
            messages=[{"role": "user", "content": prompt}],
            system_prompt="你是谨慎的企业知识审校员，只根据给定原文比较文档，并只输出 JSON。",
            temperature=0.1,
            execution_policy=execution_policy,
        )
    except (AIExecutionDisabled, CloudExportForbidden) as exc:
        raise RelationAnalysisError(str(exc)) from exc
    except Exception as exc:
        raise RelationAnalysisError("AI 关系分析调用失败，请检查模型配置后重试") from exc
    raw = result.get("content", "")
    match = re.search(r"\{.*\}", raw, re.S)
    try:
        parsed = json.loads(match.group(0) if match else raw)
    except (json.JSONDecodeError, AttributeError) as exc:
        raise RelationAnalysisError("AI 未返回可解析的关系结果，请稍后重试") from exc

    if not isinstance(parsed, dict) or not isinstance(parsed.get("relationships", []), list):
        raise RelationAnalysisError("AI 返回的关系结果格式不正确，请稍后重试")

    ranked_by_id = {str(item["document"].id): item for item in ranked}
    accepted: dict[tuple[UUID, UUID], dict] = {}
    for finding in parsed.get("relationships", []):
        if not isinstance(finding, dict):
            continue
        candidate_id = str(finding.get("candidate_id", ""))
        relation_type = str(finding.get("relation_type", ""))
        try:
            confidence = max(0.0, min(1.0, float(finding.get("confidence", 0))))
        except (TypeError, ValueError):
            continue
        item = ranked_by_id.get(candidate_id)
        summary = str(finding.get("summary", "")).strip()[:1000]
        if item is None or relation_type not in RELATION_TYPES or confidence < MIN_RELATION_CONFIDENCE or not summary:
            continue
        candidate = item["document"]
        source_id, target_id = _pair_ids(document.id, candidate.id)
        source_doc = document if source_id == document.id else candidate
        target_doc = candidate if target_id == candidate.id else document
        source_chunk = item["current_chunk"] if source_id == document.id else item["candidate_chunk"]
        target_chunk = item["candidate_chunk"] if target_id == candidate.id else item["current_chunk"]
        accepted[(source_id, target_id)] = {
            "source_doc": source_doc,
            "target_doc": target_doc,
            "source_chunk": source_chunk,
            "target_chunk": target_chunk,
            "relation_type": relation_type,
            "confidence": confidence,
            "summary": summary,
        }

    existing_rows = list((await db.scalars(
        select(DocumentRelation).where(
            DocumentRelation.organization_id == document.organization_id,
            or_(
                DocumentRelation.source_document_id == document.id,
                DocumentRelation.target_document_id == document.id,
            ),
        )
    )).all())
    existing_by_pair = {(row.source_document_id, row.target_document_id): row for row in existing_rows}
    for row in existing_rows:
        pair = (row.source_document_id, row.target_document_id)
        if row.status == "pending" and pair not in accepted:
            await db.delete(row)

    saved: list[DocumentRelation] = []
    for pair, finding in accepted.items():
        row = existing_by_pair.get(pair)
        same_versions = row and row.source_version == finding["source_doc"].version and row.target_version == finding["target_doc"].version
        if row and same_versions and row.status in {"confirmed", "dismissed"}:
            saved.append(row)
            continue
        evidence = [{
            "source_document_id": str(finding["source_doc"].id),
            "source_document_title": finding["source_doc"].title,
            "source_chunk_id": str(finding["source_chunk"].id),
            "source_heading": (finding["source_chunk"].metadata_ or {}).get("heading", ""),
            "source_line_start": (finding["source_chunk"].metadata_ or {}).get("line_start"),
            "source_line_end": (finding["source_chunk"].metadata_ or {}).get("line_end"),
            "source_excerpt": finding["source_chunk"].content[:500],
            "target_document_id": str(finding["target_doc"].id),
            "target_document_title": finding["target_doc"].title,
            "target_chunk_id": str(finding["target_chunk"].id),
            "target_heading": (finding["target_chunk"].metadata_ or {}).get("heading", ""),
            "target_line_start": (finding["target_chunk"].metadata_ or {}).get("line_start"),
            "target_line_end": (finding["target_chunk"].metadata_ or {}).get("line_end"),
            "target_excerpt": finding["target_chunk"].content[:500],
        }]
        if row is None:
            row = DocumentRelation(
                organization_id=document.organization_id,
                source_document_id=pair[0],
                target_document_id=pair[1],
                created_by=actor_id,
                source_version=finding["source_doc"].version,
                target_version=finding["target_doc"].version,
            )
            db.add(row)
        row.relation_type = finding["relation_type"]
        row.confidence = finding["confidence"]
        row.summary = finding["summary"]
        row.evidence = evidence
        row.status = "pending"
        row.analysis_model = result.get("model", execution_policy.model)
        row.source_version = finding["source_doc"].version
        row.target_version = finding["target_doc"].version
        row.reviewed_by = None
        row.reviewed_at = None
        saved.append(row)

    if org_settings:
        org_settings.ai_calls_used = (org_settings.ai_calls_used or 0) + 1
    await db.flush()
    return saved


async def review_document_relation(
    db: AsyncSession,
    relation: DocumentRelation,
    status: str,
    reviewer_id: UUID,
) -> DocumentRelation:
    relation.status = status
    relation.reviewed_by = reviewer_id
    relation.reviewed_at = datetime.now(timezone.utc)
    await db.flush()
    return relation
