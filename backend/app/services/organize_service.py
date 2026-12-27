"""
One-click knowledge base organize.

Scans an organization's documents for duplicate groups (exact hash + AI
near-duplicate), then uses the LLM to produce a merge plan: a merged markdown
document where added text is wrapped in <span class="ai-add"> and removed text
in <span class="ai-del">, plus a note and a classification suggestion.
"""
import asyncio
import json
import asyncio
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from difflib import SequenceMatcher
from types import SimpleNamespace
from typing import Any, Awaitable, Callable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentVersion, Folder
from app.models.ingestion import DataSource
from app.models.organization import OrganizationMember
from app.services.ai_policy import (
    AIExecutionPolicy,
    AIProviderRequestFailed,
    effective_content_policy,
    effective_document_content_policies,
    load_ai_execution_policy,
)
from app.services.ai_service import AIService
from app.services.document_access import document_access_condition
from app.services.duplicate_service import DUPLICATE_THRESHOLD, content_hash, normalize
from app.services.document_index import (
    DocumentIndexPromotionConflict,
    capture_document_index_expectation,
    cleanup_promoted_index,
    cleanup_staged_index,
    cleanup_staged_index_if_inactive,
    commit_promoted_index,
    promote_document_index,
    refresh_document_index,
)

EXCERPT_LIMIT = 4000
MAX_GROUPS = 10
MAX_DUPS_PER_GROUP = 4
MERGE_TEMPERATURE = 0.2
MAX_NEAR_DUPLICATE_COMPARISONS = 2_000
TITLE_BATCH_SIZE = 10
ProgressCallback = Callable[[dict], Awaitable[None]]


async def validate_organize_documents(db, org_id, user_id, role, ids, *, snapshots=None,
                                      execution_policy=None, content_policies=None):
    """Recheck before exposing a title or sending another batch to a model."""
    from app.services.automatic_classification import classification_snapshot
    try:
        member = await db.scalar(select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user_id,
        ).execution_options(populate_existing=True))
        if member is None or str(getattr(member.role, "value", member.role)) != str(getattr(role, "value", role)):
            raise OrganizeAccessError("成员权限已变化，整理已停止")
        rows = list((await db.scalars(select(Document).where(
            document_access_condition(org_id, user_id, role), Document.id.in_(ids),
            Document.deleted_at.is_(None),
        ).execution_options(populate_existing=True))).all())
        if {d.id for d in rows} != set(ids):
            raise OrganizeAccessError("文档权限已变化，整理已停止")
        current = {d.id: classification_snapshot(d) for d in rows}
        if snapshots is not None and any(current[key] != snapshots[key] for key in ids):
            raise OrganizeValidationError("文档已变化，旧整理结果未继续使用")
        if execution_policy is not None and await load_ai_execution_policy(db, org_id) != execution_policy:
            raise OrganizeValidationError("AI 执行策略已变化，整理已停止")
        if content_policies is not None:
            policies = await effective_document_content_policies(db, rows)
            if any(policies.get(key) != content_policies.get(key) for key in ids):
                raise OrganizeValidationError("文档 AI 数据边界已变化，整理已停止")
        return current
    finally:
        await db.rollback()


async def _progress(callback: ProgressCallback | None, stage: str, message: str, **values):
    if callback:
        await callback({"type": "progress", "stage": stage, "message": message, **values})


class OrganizeAccessError(ValueError):
    """A requested document is absent, deleted, or outside the actor's ACL."""


class OrganizeFolderScopeError(ValueError):
    """A requested destination folder is outside the organization."""


class OrganizeLockedError(ValueError):
    """A requested document is locked."""


class OrganizeSourceReadOnlyError(ValueError):
    """A requested document is controlled by a local read-only source."""


class OrganizeValidationError(ValueError):
    """The requested group set is internally inconsistent."""


@dataclass(frozen=True)
class _PreparedOrganizeGroup:
    master: Document
    expected: Any
    duplicate_documents: tuple[Document, ...]
    content_changed: bool
    desired_content: str | None
    desired_content_hash: str | None
    desired_file_size: int
    desired_version: int
    desired_folder_id: UUID | None
    desired_ai_content_policy: str
    desired_tags: dict

    @property
    def duplicate_ids(self) -> tuple[UUID, ...]:
        return tuple(document.id for document in self.duplicate_documents)


@dataclass(frozen=True)
class _DocumentSecuritySnapshot:
    version: int
    content_hash: str | None
    active_index_generation: UUID | None
    visibility: str
    allowed_user_ids: tuple[str, ...]
    locked: bool
    source_read_only: bool
    ai_content_policy: str
    folder_id: UUID | None
    source_id: str | None
    effective_policy: str


async def _ai_call(
    prompt: str,
    system: str,
    *,
    execution_policy: AIExecutionPolicy,
    context_docs: list[dict],
) -> dict | None:
    """Call only the organization-selected OpenAI-compatible provider."""

    if execution_policy.mode == "disabled":
        return None
    try:
        options = {}
        if execution_policy.mode == "local" and (execution_policy.model or "").lower().startswith("qwen"):
            options["reasoning_effort"] = "none"
        async with asyncio.timeout(120):
            response = await AIService().chat(
                messages=[{"role": "user", "content": prompt}],
                system_prompt=system,
                context_docs=context_docs,
                temperature=MERGE_TEMPERATURE,
                execution_policy=execution_policy,
                **options,
            )
        raw = response["content"]
        match = re.search(r"\{.*\}", raw, re.S)
        return json.loads(match.group(0) if match else raw)
    except TimeoutError as exc:
        raise OrganizeValidationError("当前标题或合并建议生成超过 120 秒，本轮已停止。已保存的分类保留，未确认的标题和正文未修改。") from exc
    except AIProviderRequestFailed:
        raise
    except Exception as exc:
        raise AIProviderRequestFailed("AI organize response was invalid") from exc


async def _load_docs(
    db: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    role: Any,
) -> list[Document]:
    result = await db.execute(
        select(Document)
        .where(
            document_access_condition(org_id, user_id, role),
            Document.deleted_at.is_(None),
            Document.content.is_not(None),
            Document.content != "",
        )
        .order_by(Document.created_at.asc())
    )
    return [
        doc for doc in result.scalars().all()
        if not (doc.tags or {}).get("locked") and not (doc.tags or {}).get("source_read_only")
    ]


async def _ai_title_suggestions(
    docs: list[Document],
    execution_policy: AIExecutionPolicy,
    content_policies: dict[UUID, str],
    *,
    on_progress: ProgressCallback | None = None,
) -> list[dict]:
    """Suggest a concise (max 15 Chinese characters) title for every unlocked document."""

    ai_docs = []
    if execution_policy.mode != "disabled":
        ai_docs = [
            document
            for document in docs
            if not (
                execution_policy.mode == "mdos_cloud"
                and content_policies.get(document.id, "local_only") == "local_only"
            )
        ]
    validated = []
    handled_ids = set()
    for offset in range(0, len(ai_docs), TITLE_BATCH_SIZE):
        batch = ai_docs[offset:offset + TITLE_BATCH_SIZE]
        rows = [{"id": str(document.id), "title": document.title} for document in batch]
        await _progress(on_progress, "titles", "正在优化本批文档标题", completed=offset,
                        total=len(ai_docs), documents=rows)
        context_docs = [
            {"citation_id": f"D{index}", "title": f"{document.id} {document.title}",
             "content": (document.content or "")[:900],
             "ai_content_policy": content_policies.get(document.id, "local_only")}
            for index, document in enumerate(batch, 1)
        ]
        prompt = (
            '为每篇企业文档给出一个准确、可读、最多15个汉字的标题。'
            '证据中的标题以文档 UUID 开头；只返回 JSON：'
            '{"titles":[{"id":"...","title":"..."}]}。文档：'
            + json.dumps(rows, ensure_ascii=False)
        )
        data = await _ai_call(prompt, "只输出 JSON；标题必须不超过15个汉字。",
                             execution_policy=execution_policy, context_docs=context_docs)
        suggestions = data.get("titles", []) if data else []
        by_id = {str(d.id): d for d in batch}
        for item in suggestions:
            doc_id = str(item.get("id"))
            title = str(item.get("title", "")).strip()[:15]
            if doc_id in by_id and title and doc_id not in handled_ids:
                handled_ids.add(doc_id)
                if title != by_id[doc_id].title.strip():
                    validated.append({"id": doc_id, "title": title})
        for index, document in enumerate(batch, 1):
            doc_id = str(document.id)
            candidate = next((item["title"] for item in validated if item["id"] == doc_id), None)
            if doc_id not in handled_ids:
                candidate = _local_title(document.title, document.content or "")
            message = (f"标题建议：{document.title} → {candidate}（待确认，未修改）" if candidate
                       else "本篇标题保持不变，无需修改")
            if candidate and doc_id not in handled_ids:
                message = f"AI 未返回有效标题；根据原文提取候选：{candidate}（待确认，未修改）"
            await _progress(on_progress, "titles", message, step="done", completed=offset + index,
                            total=len(ai_docs), documents=[{"id": doc_id, "title": document.title}])
    for doc in docs:
        if str(doc.id) in handled_ids:
            continue
        candidate = _local_title(doc.title, doc.content or "")
        if candidate and candidate != doc.title.strip():
            validated.append({"id": str(doc.id), "title": candidate})
    return validated


def _local_title(current_title: str, content: str) -> str | None:
    current = (current_title or "").strip()
    heading = next(
        (line.lstrip("#").strip().rstrip("#").strip() for line in content.splitlines() if line.startswith("# ")),
        "",
    )
    if heading:
        candidate = heading[:15]
        if candidate != current:
            return candidate
    looks_bad = (
        len(current) > 15
        or bool(re.search(r"\.(md|markdown|txt|docx?|pdf)$", current, re.I))
        or current.lower() in {"untitled", "未命名", "新建文档"}
    )
    if not looks_bad:
        return None
    first = next((line.strip(" #-*\t") for line in content.splitlines() if line.strip(" #-*\t")), "")
    return re.split(r"[。！？!?\n]", first)[0][:15] or current.rsplit(".", 1)[0][:15]


def _local_merge(master: Document, dup_docs: list[dict]) -> dict:
    merged = master.content or ""
    additions = []
    normalized_master = re.sub(r"\s+", "", merged).lower()
    for index, duplicate in enumerate(dup_docs, 2):
        content = duplicate.get("content", "").strip()
        normalized = re.sub(r"\s+", "", content).lower()
        if not content or normalized == normalized_master:
            continue
        additions.append(
            f"## 来自《{duplicate['title']}》的补充\n\n"
            f"<span class=\"ai-source-{index}\">{content}</span>"
        )
    if additions:
        merged = f"{merged.rstrip()}\n\n" + "\n\n".join(additions)
    tags = master.tags or {}
    return {
        "content": merged,
        "add_count": len(additions),
        "del_count": 0,
        "note": "本地保守合并：保留母版并追加差异内容",
        "category": tags.get("category", "团队知识"),
        "labels": tags.get("labels", [tags.get("category", "团队知识")]),
        "folder_name": tags.get("suggested_folder", ""),
    }


def _find_groups_sync(docs: list[Document]) -> list[dict]:
    """Group exact hashes first, then spend a bounded near-match budget."""

    claimed: set[UUID] = set()
    groups: list[dict] = []
    records = [
        (
            document,
            normalize(document.content or "")[:20_000],
            content_hash(document.content or ""),
        )
        for document in docs
    ]
    exact_buckets: dict[str, list[Document]] = {}
    for document, normalized, digest in records:
        if normalized:
            exact_buckets.setdefault(digest, []).append(document)

    for bucket in exact_buckets.values():
        remaining = [document for document in bucket if document.id not in claimed]
        while len(remaining) > 1 and len(groups) < MAX_GROUPS:
            master = remaining[0]
            duplicates = remaining[1 : 1 + MAX_DUPS_PER_GROUP]
            groups.append({
                "master": master,
                "dups": [
                    {
                        "doc_id": document.id,
                        "title": document.title,
                        "similarity": 1.0,
                        "reason": "内容完全一致",
                    }
                    for document in duplicates
                ],
            })
            claimed.add(master.id)
            claimed.update(document.id for document in duplicates)
            remaining = remaining[1 + MAX_DUPS_PER_GROUP :]
        if len(groups) >= MAX_GROUPS:
            return groups

    comparisons = 0
    for position, (doc, normalized, _digest) in enumerate(records):
        if doc.id in claimed:
            continue
        if not normalized:
            continue
        dups: list[dict] = []
        for candidate, candidate_text, _candidate_digest in records[position + 1 :]:
            if candidate.id in claimed:
                continue
            if not candidate_text:
                continue
            if comparisons >= MAX_NEAR_DUPLICATE_COMPARISONS:
                break
            comparisons += 1
            similarity = SequenceMatcher(
                None,
                normalized,
                candidate_text,
            ).ratio()
            if similarity < DUPLICATE_THRESHOLD:
                continue
            dups.append({
                "doc_id": candidate.id,
                "title": candidate.title,
                "similarity": similarity,
                "reason": "本地内容相似度匹配",
            })
            if len(dups) >= MAX_DUPS_PER_GROUP:
                break
        if not dups:
            continue
        groups.append({"master": doc, "dups": dups})
        claimed.add(doc.id)
        claimed.update(m["doc_id"] for m in dups)
        if len(groups) >= MAX_GROUPS:
            break
        if comparisons >= MAX_NEAR_DUPLICATE_COMPARISONS:
            break
    return groups


async def _find_groups(docs: list[Document]) -> list[dict]:
    """Keep CPU-bound normalization and similarity matching off the event loop."""

    return await asyncio.to_thread(_find_groups_sync, docs)


async def _ai_merge(
    master: Document,
    dup_docs: list[dict],
    folder_names: list[str],
    *,
    execution_policy: AIExecutionPolicy,
    content_policies: dict[UUID, str],
) -> dict | None:
    if execution_policy.mode == "disabled":
        return None
    group_documents = [master, *[item["document"] for item in dup_docs]]
    if (
        execution_policy.mode == "mdos_cloud"
        and any(
            content_policies.get(document.id, "local_only") == "local_only"
            for document in group_documents
        )
    ):
        return None
    context_docs = [
        {
            "citation_id": f"D{index}",
            "title": document.title,
            "content": (document.content or "")[:EXCERPT_LIMIT],
            "ai_content_policy": content_policies.get(document.id, "local_only"),
        }
        for index, document in enumerate(group_documents, 1)
    ]
    folder_hint = "、".join(folder_names) if folder_names else "无"
    prompt = f"""
你是企业知识库文档整理专家。有两篇或多篇内容高度重复的文档，请合并为一篇。

【母版文档标题】：{master.title}
【文档证据】：系统上下文中的 D1 是母版，其余证据依次是待合并文档。

合并要求：
1. 以母版文档为主框架，保留其主体结构。
2. 保留的母版段落用 <span class="ai-source-1">文字</span> 包裹；每篇重复文档补入的独有内容分别用 <span class="ai-source-2">、<span class="ai-source-3"> 等包裹。每段都要保留来源颜色，方便人工编辑判断。
3. 母版中被更完整信息替代、重复或过时的段落，用 <span class="ai-del">删除内容</span> 包裹（保留少量即可，不要过度删除）。
4. 输出完整的合并后 markdown，保持标题层级清晰。
5. 给出合并备注 note（一句话），以及内容分类建议 category（如 战略/产品/市场/财务/人力/法务/团队知识）、labels（3-5 个标签）。

已有目录：{folder_hint}
folder_name 必须从上面"已有目录"中选择一个最合适的；若无法匹配则为空字符串。

请返回严格 JSON，不要输出解释：
{{
  "content": "合并后的完整 markdown，含 ai-add / ai-del span",
  "add_count": 新增块数,
  "del_count": 删除块数,
  "note": "一句话备注",
  "category": "分类",
  "labels": ["标签1", "标签2"],
  "folder_name": "从已有目录中选择"
}}
""".strip()
    data = await _ai_call(
        prompt,
        "你只输出 JSON，不要输出任何解释文本。",
        execution_policy=execution_policy,
        context_docs=context_docs,
    )
    if not data or not data.get("content"):
        return None
    return {
        "content": data.get("content", ""),
        "add_count": int(data.get("add_count", 0) or 0),
        "del_count": int(data.get("del_count", 0) or 0),
        "note": data.get("note", ""),
        "category": data.get("category", "团队知识"),
        "labels": data.get("labels", []) or [],
        "folder_name": data.get("folder_name", ""),
    }


def clean_merged(content: str) -> str:
    """Drop removed text but retain source-colour spans in the editable final document."""
    content = re.sub(r"<span\s+class=[\"']ai-del[\"'][^>]*>.*?</span>", "", content, flags=re.S)
    content = re.sub(
        r"<span\s+class=[\"']ai-add[\"'][^>]*>(.*?)</span>",
        r"\1",
        content,
        flags=re.S,
    )
    content = re.sub(r"\n{3,}", "\n\n", content).strip()
    return content


def _match_folder(folder_name: str, folders: list[dict]) -> str | None:
    name = (folder_name or "").strip().lower()
    if not name:
        return None
    for f in folders:
        if name == f["name"].lower() or name in f["name"].lower() or f["name"].lower() in name:
            return f["id"]
    return None


async def build_organize_plan(
    db: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    role: Any,
    *,
    on_progress: ProgressCallback | None = None,
) -> dict:
    """Detect duplicate groups and produce a merge + classification plan."""
    await _progress(on_progress, "loading", "读取可整理的文档；锁定和只读源将跳过")
    docs = await _load_docs(db, org_id, user_id, role)
    if not docs:
        return {
            "summary": "未检测到重复文档；已生成标题建议",
            "groups": [],
            "title_suggestions": [],
        }
    execution_policy = await load_ai_execution_policy(db, org_id)
    content_policies = await effective_document_content_policies(db, docs)
    from app.services.automatic_classification import classification_snapshot
    snapshots = {d.id: classification_snapshot(d) for d in docs}
    original_progress = on_progress
    async def guarded_progress(event):
        ids = [UUID(item["id"]) for item in event.get("documents", [])]
        if ids:
            await validate_organize_documents(db, org_id, user_id, role, ids,
                snapshots=snapshots, execution_policy=execution_policy, content_policies=content_policies)
        if original_progress is not None:
            await original_progress(event)
    on_progress = guarded_progress
    # Copy the preview inputs before ending the read transaction. Slow local
    # model calls must not retain a database connection for the entire library.
    docs = [SimpleNamespace(id=d.id, title=d.title, content=d.content, tags=d.tags) for d in docs]
    await db.rollback()
    title_suggestions = await _ai_title_suggestions(
        docs,
        execution_policy,
        content_policies,
        on_progress=on_progress,
    )
    await _progress(on_progress, "matching", "正在比对全库内容相似度（有界比较，不调用模型）",
                    documents=[], completed=0, total=len(docs))
    groups = await _find_groups(docs)
    if not groups:
        await validate_organize_documents(db, org_id, user_id, role, list(snapshots),
            snapshots=snapshots, execution_policy=execution_policy, content_policies=content_policies)
        return {"summary": "未检测到重复文档；已生成标题建议", "groups": [], "title_suggestions": title_suggestions}

    folder_result = await db.execute(
        select(Folder).where(Folder.organization_id == org_id, Folder.parent_id.is_(None)).order_by(Folder.sort_order)
    )
    folders = [{"id": str(f.id), "name": f.name} for f in folder_result.scalars().all()]
    await db.rollback()

    accessible_documents = {str(document.id): document for document in docs}

    plan_groups: list[dict] = []
    for idx, g in enumerate(groups):
        await _progress(on_progress, "merging", "正在生成本组合并建议，尚未修改正文",
                        completed=idx, total=len(groups), documents=[
                            {"id": str(g["master"].id), "title": g["master"].title},
                            *[{"id": str(d["doc_id"]), "title": d["title"]} for d in g["dups"]]])
        dup_docs = []
        for m in g["dups"]:
            key = str(m["doc_id"])
            d = accessible_documents.get(key)
            if d is not None:
                dup_docs.append({
                    "document": d,
                    "doc_id": d.id,
                    "title": d.title,
                    "content": d.content or "",
                    "similarity": m.get("similarity", 0),
                    "reason": m.get("reason", ""),
                })

        merge = await _ai_merge(
            g["master"],
            dup_docs,
            [f["name"] for f in folders],
            execution_policy=execution_policy,
            content_policies=content_policies,
        ) or _local_merge(g["master"], dup_docs)

        folder_id = _match_folder(merge.get("folder_name", ""), folders)
        plan_groups.append(
            {
                "group_id": f"grp-{idx + 1}",
                "master": {"id": str(g["master"].id), "title": g["master"].title},
                "duplicates": [
                    {"id": str(m["doc_id"]), "title": m["title"], "similarity": m.get("similarity", 0), "reason": m.get("reason", "")}
                    for m in g["dups"]
                ],
                "merged_content": merge["content"],
                "add_count": merge.get("add_count", 0),
                "del_count": merge.get("del_count", 0),
                "note": merge.get("note", ""),
                "classification": {
                    "folder_id": folder_id,
                    "folder_name": merge.get("folder_name", ""),
                    "category": merge.get("category", "团队知识"),
                    "labels": merge.get("labels", []),
                    "confidence": 0.9,
                },
            }
        )

    await _progress(on_progress, "merging", "合并建议已生成，等待你确认", completed=len(groups),
                    total=len(groups), documents=[])
    total_dups = sum(len(g["duplicates"]) for g in plan_groups)
    await validate_organize_documents(db, org_id, user_id, role, list(snapshots),
        snapshots=snapshots, execution_policy=execution_policy, content_policies=content_policies)
    summary = f"检测到 {len(plan_groups)} 组重复文档，共 {total_dups} 篇可合并，建议以每组的母版为准整理并优化分类。"
    return {"summary": summary, "groups": plan_groups, "title_suggestions": title_suggestions}


def _destination_folder_id(
    classification: dict,
    folders: list[dict],
) -> UUID | None:
    allowed = {UUID(str(folder["id"])) for folder in folders}
    requested = classification.get("folder_id")
    if requested:
        try:
            folder_id = UUID(str(requested))
        except (TypeError, ValueError) as exc:
            raise OrganizeFolderScopeError("目标文件夹不存在或不属于当前组织") from exc
        if folder_id not in allowed:
            raise OrganizeFolderScopeError("目标文件夹不存在或不属于当前组织")
        return folder_id
    matched = _match_folder(classification.get("folder_name", ""), folders)
    return UUID(matched) if matched else None


async def _prepare_organize_group(
    db: AsyncSession,
    org_id: UUID,
    group: dict,
    user_id: UUID,
    role: Any,
    folders: list[dict],
    claimed_document_ids: set[UUID],
) -> _PreparedOrganizeGroup:
    """Validate one group completely, then apply only pending SQL mutations."""
    try:
        master_id = UUID(str(group["master"]["id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise OrganizeValidationError("母版文档 ID 无效") from exc
    if master_id in claimed_document_ids:
        raise OrganizeValidationError("同一文档不能出现在多个整理组中")
    with db.no_autoflush:
        master_result = await db.execute(
            select(Document).where(
                document_access_condition(
                    org_id,
                    user_id,
                    role,
                    document_id=master_id,
                ),
                Document.deleted_at.is_(None),
            )
        )
    master = master_result.scalar_one_or_none()
    if not master:
        raise OrganizeAccessError("母版文档不存在、已删除或无权访问")
    if (master.tags or {}).get("locked"):
        raise OrganizeLockedError("母版文档已锁定")
    if (master.tags or {}).get("source_read_only"):
        raise OrganizeSourceReadOnlyError("母版文档由本地只读数据源管理")

    duplicate_documents: list[Document] = []
    duplicate_ids: list[UUID] = []
    for duplicate in group.get("duplicates", []):
        try:
            duplicate_id = UUID(str(duplicate["id"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise OrganizeValidationError("待合并文档 ID 无效") from exc
        if duplicate_id == master_id or duplicate_id in claimed_document_ids or duplicate_id in duplicate_ids:
            raise OrganizeValidationError("同一文档不能在整理请求中重复使用")
        with db.no_autoflush:
            duplicate_result = await db.execute(
                select(Document).where(
                    document_access_condition(
                        org_id,
                        user_id,
                        role,
                        document_id=duplicate_id,
                    ),
                    Document.deleted_at.is_(None),
                )
            )
        duplicate_document = duplicate_result.scalar_one_or_none()
        if duplicate_document is None:
            raise OrganizeAccessError("待合并文档不存在、已删除或无权访问")
        if (duplicate_document.tags or {}).get("locked"):
            raise OrganizeLockedError("待合并文档已锁定")
        if (duplicate_document.tags or {}).get("source_read_only"):
            raise OrganizeSourceReadOnlyError("待合并文档由本地只读数据源管理")
        duplicate_ids.append(duplicate_id)
        duplicate_documents.append(duplicate_document)

    classification = group.get("classification") or {}
    folder_id = _destination_folder_id(classification, folders)
    index_expected = capture_document_index_expectation(master)

    clean_content = clean_merged(group.get("merged_content", "") or "")
    content_changed = bool(clean_content)
    desired_content = clean_content if content_changed else master.content
    desired_content_hash = (
        content_hash(clean_content) if content_changed else master.content_hash
    )
    desired_file_size = (
        len(clean_content.encode("utf-8")) if content_changed else master.file_size
    )
    desired_version = master.version + 1 if content_changed else master.version
    category = classification.get("category", "团队知识")
    labels = classification.get("labels", [category])
    desired_tags = {
        **(master.tags or {}),
        "category": category,
        "labels": labels,
        "confirmed": True,
        "organize_note": group.get("note", ""),
    }
    if classification.get("folder_name"):
        desired_tags["suggested_folder"] = classification["folder_name"]

    claimed_document_ids.add(master_id)
    claimed_document_ids.update(duplicate_ids)
    return _PreparedOrganizeGroup(
        master=master,
        expected=index_expected,
        duplicate_documents=tuple(duplicate_documents),
        content_changed=content_changed,
        desired_content=desired_content,
        desired_content_hash=desired_content_hash,
        desired_file_size=desired_file_size,
        desired_version=desired_version,
        desired_folder_id=folder_id,
        desired_ai_content_policy=master.ai_content_policy or "inherit",
        desired_tags=desired_tags,
    )


def _staging_document(item: _PreparedOrganizeGroup) -> Any:
    """Detached desired state used for external staging before SQL mutation."""

    master = item.master
    return SimpleNamespace(
        id=master.id,
        organization_id=master.organization_id,
        folder_id=item.desired_folder_id or master.folder_id,
        uploaded_by=master.uploaded_by,
        visibility=master.visibility,
        allowed_user_ids=list(master.allowed_user_ids or []),
        project_id=master.project_id,
        department=master.department,
        ai_content_policy=item.desired_ai_content_policy,
        title=master.title,
        file_type=master.file_type,
        content=item.desired_content,
        content_hash=item.desired_content_hash,
        file_size=item.desired_file_size,
        version=item.desired_version,
        tags=dict(item.desired_tags),
        active_index_generation=master.active_index_generation,
    )


def _apply_prepared_mutations(
    db: AsyncSession,
    item: _PreparedOrganizeGroup,
    user_id: UUID,
) -> dict:
    """Apply prevalidated ORM mutations after every CAS promotion succeeds."""

    master = item.master
    if item.content_changed:
        db.add(DocumentVersion(
            document_id=master.id,
            version=master.version,
            title=master.title,
            content=master.content,
            file_size=master.file_size,
            created_by=user_id,
            note="AI 一键整理前快照",
        ))
        master.content = item.desired_content
        master.content_hash = item.desired_content_hash
        master.file_size = item.desired_file_size
        master.version = item.desired_version
    if item.desired_folder_id is not None:
        master.folder_id = item.desired_folder_id
    master.ai_content_policy = item.desired_ai_content_policy
    master.tags = dict(item.desired_tags)

    deleted_at = datetime.now(timezone.utc)
    for duplicate_document in item.duplicate_documents:
        duplicate_document.deleted_at = deleted_at
        duplicate_document.deleted_by = user_id
        duplicate_document.deletion_reason = "AI 整理合并"
        duplicate_document.merged_into_id = master.id

    return {
        "master_id": str(master.id),
        "master_title": master.title,
        "version": master.version,
        "removed_ids": [str(document_id) for document_id in item.duplicate_ids],
    }


async def _cleanup_failed_staging(
    staged_indexes: list[Any],
    *,
    commit_uncertain: bool,
) -> None:
    """Clean known-uncommitted staging; probe SQL after uncertain commits."""
    for staged in staged_indexes:
        if commit_uncertain:
            await cleanup_staged_index_if_inactive(staged)
        else:
            await cleanup_staged_index(staged)


def _snapshot_document(
    document: Document,
    effective_policy: str,
) -> _DocumentSecuritySnapshot:
    tags = document.tags or {}
    return _DocumentSecuritySnapshot(
        version=document.version,
        content_hash=document.content_hash,
        active_index_generation=document.active_index_generation,
        visibility=document.visibility or "organization",
        allowed_user_ids=tuple(sorted(str(value) for value in (document.allowed_user_ids or []))),
        locked=bool(tags.get("locked")),
        source_read_only=bool(tags.get("source_read_only")),
        ai_content_policy=document.ai_content_policy or "inherit",
        folder_id=document.folder_id,
        source_id=str(tags.get("source_id")) if tags.get("source_id") else None,
        effective_policy=effective_policy,
    )


def _group_documents(item: _PreparedOrganizeGroup) -> tuple[Document, ...]:
    return (item.master, *item.duplicate_documents)


async def _freeze_organize_policies(
    db: AsyncSession,
    prepared: list[_PreparedOrganizeGroup],
) -> tuple[list[_PreparedOrganizeGroup], dict[UUID, _DocumentSecuritySnapshot]]:
    documents = [document for item in prepared for document in _group_documents(item)]
    policies = await effective_document_content_policies(db, documents)
    snapshots = {
        document.id: _snapshot_document(
            document,
            policies.get(document.id, "local_only"),
        )
        for document in documents
    }
    frozen = [
        replace(
            item,
            desired_ai_content_policy=effective_content_policy(
                *(snapshots[document.id].effective_policy for document in _group_documents(item))
            ),
        )
        for item in prepared
    ]
    destination_policies = await effective_document_content_policies(
        db,
        [_staging_document(item) for item in frozen],
    )
    return (
        [
            replace(
                item,
                desired_ai_content_policy=effective_content_policy(
                    item.desired_ai_content_policy,
                    destination_policies.get(item.master.id, "local_only"),
                ),
            )
            for item in frozen
        ],
        snapshots,
    )


async def _lock_and_revalidate_prepared(
    db: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    role: Any,
    prepared: list[_PreparedOrganizeGroup],
    snapshots: dict[UUID, _DocumentSecuritySnapshot],
) -> tuple[list[_PreparedOrganizeGroup], list[Any]]:
    ordered_ids = sorted(snapshots, key=str)
    with db.no_autoflush:
        result = await db.execute(
            select(Document)
            .where(
                document_access_condition(org_id, user_id, role),
                Document.id.in_(ordered_ids),
                Document.deleted_at.is_(None),
            )
            .order_by(Document.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    locked_documents = result.scalars().all()
    locked_by_id = {document.id: document for document in locked_documents}
    if sorted(locked_by_id, key=str) != ordered_ids:
        raise DocumentIndexPromotionConflict("organize documents changed during staging")

    policy_rows = await _lock_organize_policy_rows(
        db,
        org_id,
        prepared,
        snapshots,
    )

    locked_policies = await effective_document_content_policies(db, locked_documents)
    for document_id in ordered_ids:
        document = locked_by_id[document_id]
        current = _snapshot_document(
            document,
            locked_policies.get(document_id, "local_only"),
        )
        if current != snapshots[document_id]:
            raise DocumentIndexPromotionConflict(
                f"document {document_id} changed while organize vectors were staged"
            )

    refreshed = [
        replace(
            item,
            master=locked_by_id[item.master.id],
            duplicate_documents=tuple(
                locked_by_id[document.id] for document in item.duplicate_documents
            ),
        )
        for item in prepared
    ]
    destination_policies = await effective_document_content_policies(
        db,
        [_staging_document(item) for item in refreshed],
    )
    for item in refreshed:
        current_strictest = effective_content_policy(
            *(locked_policies[document.id] for document in _group_documents(item)),
            destination_policies.get(item.master.id, "local_only"),
        )
        if current_strictest != item.desired_ai_content_policy:
            raise DocumentIndexPromotionConflict(
                f"document {item.master.id} policy changed while organize vectors were staged"
            )
    return refreshed, policy_rows


async def _lock_organize_policy_rows(
    db: AsyncSession,
    org_id: UUID,
    prepared: list[_PreparedOrganizeGroup],
    snapshots: dict[UUID, _DocumentSecuritySnapshot],
) -> list[Any]:
    """Lock every source and folder ancestry that contributes to policy."""

    source_ids: set[UUID] = set()
    for snapshot in snapshots.values():
        if snapshot.source_id is None:
            continue
        try:
            source_ids.add(UUID(snapshot.source_id))
        except (TypeError, ValueError):
            continue

    folder_ids = {
        folder_id
        for folder_id in (
            *(snapshot.folder_id for snapshot in snapshots.values()),
            *(item.desired_folder_id for item in prepared),
        )
        if folder_id is not None
    }
    folder_graph = dict((await db.execute(
        select(Folder.id, Folder.parent_id).where(Folder.organization_id == org_id)
    )).all())
    frontier = list(folder_ids)
    while frontier:
        folder_id = frontier.pop()
        parent_id = folder_graph.get(folder_id)
        if parent_id is not None and parent_id not in folder_ids:
            folder_ids.add(parent_id)
            frontier.append(parent_id)

    lock_targets = sorted(
        [
            *((DataSource.__tablename__, source_id, DataSource) for source_id in source_ids),
            *((Folder.__tablename__, folder_id, Folder) for folder_id in folder_ids),
        ],
        key=lambda item: (item[0], str(item[1])),
    )
    locked_rows: list[Any] = []
    for _table_name, row_id, model in lock_targets:
        row = (await db.execute(
            select(model)
            .where(model.organization_id == org_id, model.id == row_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )).scalar_one_or_none()
        if row is not None:
            locked_rows.append(row)

    locked_folders = {
        row.id: row for row in locked_rows if isinstance(row, Folder)
    }
    for folder in locked_folders.values():
        if folder.parent_id is not None and folder.parent_id not in locked_folders:
            raise DocumentIndexPromotionConflict(
                "organize folder ancestry changed during policy locking"
            )
    return locked_rows


async def apply_organize_groups(
    db: AsyncSession,
    org_id: UUID,
    groups: list[dict],
    user_id: UUID,
    role: Any,
    folders: list[dict],
) -> dict:
    """Apply a complete organize request with one SQL commit.

    New vector generations are staged before promotion. All SQL mutations and
    generation promotions commit together; prior and duplicate vectors are
    deleted only after that commit succeeds.
    """

    if not groups:
        return {
            "applied": [],
            "cleanup": {"status": "complete", "pending_document_ids": []},
        }

    prepared: list[_PreparedOrganizeGroup] = []
    staged_indexes: list[Any] = []
    claimed_document_ids: set[UUID] = set()
    snapshots: dict[UUID, _DocumentSecuritySnapshot] = {}
    commit_attempted = False
    try:
        for group in groups:
            prepared.append(await _prepare_organize_group(
                db,
                org_id,
                group,
                user_id,
                role,
                folders,
                claimed_document_ids,
            ))

        prepared, snapshots = await _freeze_organize_policies(db, prepared)

        # Finish every external write before acquiring promotion row locks.
        for item in prepared:
            staged_indexes.append(await refresh_document_index(
                db,
                _staging_document(item),
                expected=item.expected,
                api_key=None,
            ))

        # Retain the locked ORM rows strongly until this transaction commits or
        # rolls back; AsyncSession's identity map itself uses weak references.
        prepared, locked_policy_rows = await _lock_and_revalidate_prepared(
            db,
            org_id,
            user_id,
            role,
            prepared,
            snapshots,
        )

        for item, staged in zip(prepared, staged_indexes):
            await promote_document_index(db, item.master, staged)

        results = [
            _apply_prepared_mutations(db, item, user_id)
            for item in prepared
        ]

        # This is the request's only SQL commit. The helper also performs the
        # first exact-prior cleanup after, never before, that commit.
        commit_attempted = True
        first_cleaned = await commit_promoted_index(db, staged_indexes[0])
    except Exception:
        await db.rollback()
        await _cleanup_failed_staging(
            staged_indexes,
            commit_uncertain=commit_attempted,
        )
        raise
    del locked_policy_rows

    pending_cleanup: set[str] = set()
    if not first_cleaned:
        pending_cleanup.add(str(staged_indexes[0].document_id))
    for staged in staged_indexes[1:]:
        if not await cleanup_promoted_index(staged):
            pending_cleanup.add(str(staged.document_id))

    from app.services.rag_service import cleanup_document_generation

    for item in prepared:
        for duplicate_id in item.duplicate_ids:
            prior_generation = snapshots[duplicate_id].active_index_generation
            if prior_generation is None:
                pending_cleanup.add(str(duplicate_id))
                continue
            try:
                await asyncio.to_thread(
                    cleanup_document_generation,
                    str(duplicate_id),
                    str(prior_generation),
                )
            except Exception:
                pending_cleanup.add(str(duplicate_id))

    return {
        "applied": results,
        "cleanup": {
            "status": "pending" if pending_cleanup else "complete",
            "pending_document_ids": sorted(pending_cleanup),
        },
    }
