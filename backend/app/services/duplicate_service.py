"""
Duplicate detection for uploaded documents.
Combines exact content-hash matching with AI near-duplicate detection.
"""
import hashlib
import json
import os
import re
from difflib import SequenceMatcher
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.document import Document

DUPLICATE_THRESHOLD = 0.9
EXCERPT_LIMIT = 2000
CANDIDATE_LIMIT = 6


def normalize(content: str) -> str:
    return re.sub(r"\s+", "", content or "").strip().lower()


def content_hash(content: str) -> str:
    return hashlib.sha256(normalize(content).encode("utf-8")).hexdigest()


def _candidate_score(title: str, content: str, doc: Document) -> float:
    score = 0.0
    base = os.path.splitext(title or "")[0].strip().lower()
    other = os.path.splitext(doc.title or "")[0].strip().lower()
    if base and other and (base == other or base in other or other in base):
        score += 5.0
    if doc.content:
        score += min(len(content or ""), len(doc.content)) / max(1, max(len(content or ""), len(doc.content))) * 3.0
    return score


async def _exact_match(db: AsyncSession, org_id: UUID, content: str, exclude_doc_id: UUID | None = None) -> Document | None:
    h = content_hash(content)
    result = await db.execute(
        select(Document)
        .where(
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
            Document.content_hash == h,
            Document.content.is_not(None),
        )
        .order_by(Document.created_at.asc())
    )
    for doc in result.scalars().all():
        if exclude_doc_id and doc.id == exclude_doc_id:
            continue
        return doc
    return None


async def _ai_near_duplicates(title: str, content: str, candidates: list[Document]) -> list[dict]:
    if not settings.DEEPSEEK_API_KEY or not candidates:
        return []

    prompt = f"""
你是企业知识库文档查重专家。请判断"新上传文档"是否与"已有文档"内容重复（同一份文档被重复上传，可能只是排版、标题或措辞有轻微差异）。

新上传文档标题：{title}
新上传文档内容（节选）：
{content[:EXCERPT_LIMIT]}

已有文档列表：
{json.dumps([{"doc_id": str(d.id), "title": d.title, "content": (d.content or "")[:EXCERPT_LIMIT]} for d in candidates], ensure_ascii=False)}

请返回严格 JSON：
{{"matches": [{{"doc_id": "已有文档id", "similarity": 0.0, "reason": "一句话说明"}}]}}

要求：
1. 只列出与新上传文档内容实质重复的文档（similarity >= 0.9）。
2. similarity 为 0-1 的内容相似度，内容完全一致为 1.0。
3. 若无重复，返回 {{"matches": []}}。
""".strip()

    payload = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "你只输出 JSON，不要输出任何解释文本。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": 300,
    }
    headers = {
        "Authorization": f"Bearer {settings.DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{settings.DEEPSEEK_BASE_URL}/chat/completions", json=payload, headers=headers
            )
            response.raise_for_status()
            raw = response.json()["choices"][0]["message"]["content"]

        match = re.search(r"\{.*\}", raw, re.S)
        data = json.loads(match.group(0) if match else raw)
        return [
            {"doc_id": m["doc_id"], "similarity": float(m.get("similarity", 0)), "reason": m.get("reason", "")}
            for m in data.get("matches", [])
            if m.get("doc_id") and float(m.get("similarity", 0)) >= DUPLICATE_THRESHOLD
        ]
    except Exception:
        return []


async def detect_duplicates(
    db: AsyncSession,
    org_id: UUID,
    title: str,
    content: str,
    exclude_doc_id: UUID | None = None,
) -> list[dict]:
    """Return duplicate matches: [{"doc_id": UUID, "title": str, "similarity": float, "reason": str}]."""
    if not content or not content.strip():
        return []

    exact = await _exact_match(db, org_id, content, exclude_doc_id)
    if exact:
        return [{"doc_id": exact.id, "title": exact.title, "similarity": 1.0, "reason": "内容完全一致"}]

    result = await db.execute(
        select(Document)
        .where(
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
            Document.content.is_not(None),
            Document.content != "",
        )
        .order_by(Document.created_at.desc())
        .limit(CANDIDATE_LIMIT * 3)
    )
    existing = [d for d in result.scalars().all() if not (exclude_doc_id and d.id == exclude_doc_id)]
    if not existing:
        return []

    for d in existing:
        if d.content and content_hash(d.content) == content_hash(content):
            return [{"doc_id": d.id, "title": d.title, "similarity": 1.0, "reason": "内容完全一致"}]

    ranked = sorted(existing, key=lambda d: _candidate_score(title, content, d), reverse=True)[:CANDIDATE_LIMIT]
    matches = await _ai_near_duplicates(title, content, ranked)
    if not matches:
        normalized = normalize(content)[:20_000]
        matches = []
        for candidate in ranked:
            candidate_text = normalize(candidate.content or "")[:20_000]
            if not normalized or not candidate_text:
                continue
            ratio = SequenceMatcher(None, normalized, candidate_text).ratio()
            if ratio >= DUPLICATE_THRESHOLD:
                matches.append({
                    "doc_id": str(candidate.id),
                    "similarity": ratio,
                    "reason": "本地内容相似度匹配",
                })
    by_id = {str(d.id): d for d in existing}
    return [
        {"doc_id": by_id[m["doc_id"]].id, "title": by_id[m["doc_id"]].title, "similarity": m["similarity"], "reason": m.get("reason", "")}
        for m in matches
        if m["doc_id"] in by_id
    ]
