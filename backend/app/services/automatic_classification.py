"""Conservative automatic document metadata, never memory/decision confirmation."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from collections.abc import Awaitable, Callable
import math
import logging
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, Folder
from app.models.ingestion import DataSource
from app.models.organization import Organization, OrganizationMember
from app.models.organization_settings import OrganizationSettings
from app.services.ai_policy import (
    AIProviderError,
    CloudExportForbidden,
    InvalidAIExecutionPolicy,
    effective_content_policy,
    effective_document_content_policy,
    load_ai_execution_policy,
    require_cloud_export_allowed,
)
from app.services.document_access import document_access_condition, document_is_accessible
from app.services.document_classifier import classify_document
from app.services.document_index import sync_document_access_payload


def classification_protection_reason(tags: dict | None) -> str | None:
    tags = tags or {}
    if tags.get("locked"):
        return "文档已锁定，保留现有分类"
    if tags.get("source_read_only"):
        return "只读来源文档，保留现有分类"
    if tags.get("confirmed"):
        return "文档分类已确认，保留现有分类"
    return None


def classification_metadata_values(
    tags: dict | None,
    classification: dict,
    folders: list[dict],
    *,
    ai_mode: str,
) -> dict:
    """Validate an AI result against caller-resolved organization folders.

    Disabled/heuristic results are suggestions only, regardless of confidence.
    No folder movement or summary overwrite is permitted for uncertain output.
    """
    if classification_protection_reason(tags):
        return {}
    result_tags = deepcopy(tags or {})
    result_tags.pop("confirmation_source", None)
    confidence = classification.get("confidence")
    folder = next((item for item in folders if str(item["id"]) == str(classification.get("folder_id"))), None)
    labels = classification.get("labels")
    category = classification.get("category")
    reason = classification.get("classification_review_reason")
    if not reason and (ai_mode not in {"local", "mdos_cloud"} or classification.get("reason") in {"keyword-match", "fallback"}):
        reason = "未获得真实 AI 分类，请检查 AI 设置后重试"
    if not reason and (isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not math.isfinite(confidence) or not .85 <= confidence <= 1):
        reason = "分类置信度不足或无效，请人工核对"
    if not reason and folder is None:
        reason = "AI 未选择当前组织的有效目录，请人工核对"
    if not reason and (not isinstance(category, str) or not category.strip() or not isinstance(labels, list) or not labels or any(not isinstance(label, str) or not label.strip() for label in labels)):
        reason = "AI 分类标签不完整，请人工核对"
    if reason:
        result_tags.update(confirmed=False, classification_review_reason=str(reason))
        return {"tags": result_tags}
    result_tags.pop("classification_review_reason", None)
    result_tags.update(
        category=category.strip(), labels=[label.strip() for label in labels],
        suggested_folder=folder["name"], confidence=str(confidence),
        confirmed=True, confirmation_source="ai",
    )
    values = {"tags": result_tags, "folder_id": UUID(str(folder["id"]))}
    summary = classification.get("summary")
    if isinstance(summary, str) and summary.strip():
        values["summary"] = summary.strip()
    return values


def classification_snapshot(document: Any) -> dict:
    """Detached identity/security/user-metadata fence; safe after ORM expiration."""
    return deepcopy({name: getattr(document, name, None) for name in (
        "id", "organization_id", "uploaded_by", "title", "content", "content_hash",
        "version", "updated_at", "folder_id", "summary", "tags", "visibility",
        "allowed_user_ids", "project_id", "department", "ai_content_policy",
        "deleted_at", "active_index_generation",
    )})


def _folder_candidates(folders: list[Folder]) -> list[dict]:
    by_id = {folder.id: folder for folder in folders}
    candidates = []
    for folder in folders:
        policies, seen, cursor = [], set(), folder
        while cursor is not None:
            if cursor.id in seen:
                policies.append("local_only")
                break
            seen.add(cursor.id)
            policies.append(cursor.ai_content_policy)
            if cursor.parent_id is not None and cursor.parent_id not in by_id:
                policies.append("local_only")
            cursor = by_id.get(cursor.parent_id)
        candidates.append({"id": str(folder.id), "name": folder.name, "ai_content_policy": effective_content_policy(*policies)})
    return candidates


async def _context(db, org_id, user_id, role, doc_id, *, locked=False):
    def query(model, *conditions):
        statement = select(model).where(*conditions).execution_options(populate_existing=True)
        return statement.with_for_update() if locked else statement

    member = await db.scalar(query(OrganizationMember, OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user_id))
    if member is None or str(getattr(member.role, "value", member.role)) != str(getattr(role, "value", role)):
        return None
    document = await db.scalar(query(Document, document_access_condition(org_id, user_id, role, document_id=doc_id), Document.deleted_at.is_(None)))
    if document is None or document.organization_id != org_id or document.id != doc_id or document.deleted_at is not None or not document_is_accessible(document, user_id, role):
        return None
    folders = list((await db.scalars(query(Folder, Folder.organization_id == org_id).order_by(Folder.id))).all())
    # Hold policy contributors through the final narrow write. The initial read
    # is released before model I/O; populate_existing defeats identity-map drift.
    policy_rows = []
    if locked:
        for model, condition in ((Organization, Organization.id == org_id), (OrganizationSettings, OrganizationSettings.organization_id == org_id)):
            policy_rows.append(await db.scalar(query(model, condition)))
        source_id = (document.tags or {}).get("source_id")
        if source_id:
            try:
                policy_rows.append(await db.scalar(query(DataSource, DataSource.organization_id == org_id, DataSource.id == UUID(str(source_id)))))
            except (ValueError, TypeError):
                return None
    policy = await load_ai_execution_policy(db, org_id)
    content_policy = await effective_document_content_policy(db, document)
    return document, _folder_candidates(folders), policy, content_policy, (member, folders, policy_rows)


async def _fence_cancelled_classification(db, snapshot: dict, values: dict) -> None:
    """Resolve an uncertain SQL commit and isolate only the touched generation."""
    await db.rollback()
    try:
        document = await db.scalar(select(Document).where(
            Document.id == snapshot["id"],
            Document.organization_id == snapshot["organization_id"],
        ).with_for_update().execution_options(populate_existing=True))
        if document is None or document.active_index_generation != snapshot["active_index_generation"]:
            return  # Deleted/reindexed elsewhere: never invalidate a new owner.
        current = classification_snapshot(document)
        expected = {**snapshot, **values}
        # Commit cancellation can mean our SQL already landed. Undo only an
        # exact match to our write, never another user's later metadata edits.
        if all(current[key] == value for key, value in expected.items() if key != "updated_at"):
            for key in values:
                setattr(document, key, deepcopy(snapshot[key]))
        document.active_index_generation = None
        document.is_processed = False
        reason = "分类已取消，索引同步状态待修复，请重试索引后再分类"
        if not classification_protection_reason(document.tags):
            document.tags = {**(document.tags or {}), "confirmed": False,
                "classification_review_reason": reason}
        else:
            # A human may have changed/locked metadata after our rollback.
            # Preserve those tags while recording the derived repair state.
            document.metadata_ = {**(document.metadata_ or {}),
                "classification_index_repair": {"error_code": "index_pending", "reason": reason}}
        await db.commit()
    finally:
        await db.rollback()


async def classify_pending_document(
    db: AsyncSession, org_id: UUID, user_id: UUID, role: Any, doc_id: UUID,
    *, preserve_folder: bool = False, preserve_tags: bool = False,
    preserve_summary: bool = False, classifier=None,
    on_progress: Callable[[dict], Awaitable[None]] | None = None,
) -> dict:
    """Classify one pending document, committing only its validated metadata.

    Caller must first commit its own work. All values used during external I/O
    are detached, and every exit ends the helper's read/write transaction.
    """
    if any(getattr(db, name, ()) for name in ("new", "dirty", "deleted")):
        raise ValueError("请先保存当前修改，再执行自动分类")
    result = {"document_id": str(doc_id)}
    vector_write_started = False
    cancelled_cleanup_finished = False
    try:
        if on_progress is not None:
            await db.rollback()
            await on_progress({"step": "checking", "message": "正在检查文档权限、版本与分类策略"})
        context = await _context(db, org_id, user_id, role, doc_id)
        if context is None:
            return {**result, "status": "skipped", "reason": "文档不存在或当前无权访问"}
        document, folders, policy, content_policy, _rows = context
        protection = classification_protection_reason(document.tags)
        if protection or preserve_tags:
            return {**result, "status": "skipped", "reason": protection or "保留已设置的分类标签"}
        snapshot = classification_snapshot(document)
        if not (snapshot["content"] or "").strip():
            return {**result, "status": "review", "reason": "文档尚无可分析正文，请先完成解析"}
        await db.rollback()

        failure = None
        try:
            if policy.mode == "disabled":
                classification = {"classification_review_reason": "AI 已禁用，请启用后重试分类"}
            else:
                require_cloud_export_allowed(content_policy, mode=policy)
                if on_progress is not None:
                    await on_progress({"step": "model", "message": "正在请求 AI 生成简短分类结果"})
                classification = await (classifier or classify_document)(snapshot["title"], snapshot["content"], folders, execution_policy=policy, content_policy=content_policy)
        except (AIProviderError, CloudExportForbidden, InvalidAIExecutionPolicy) as exc:
            error_code = "policy_blocked" if isinstance(exc, CloudExportForbidden) else getattr(exc, "error_code", "model_unavailable")
            if error_code not in {"model_timeout", "model_unavailable", "invalid_response", "policy_blocked"}:
                error_code = "model_unavailable"
            failure = {
                "model_timeout": "分类模型响应超时，请稍后重试",
                "model_unavailable": "AI 分类未完成，请检查服务与内容策略后重试",
                "invalid_response": "分类模型未返回有效的最终结果，请重试或人工核对",
                "policy_blocked": "本地专用内容不能发送到云端 AI，请使用本地模型分类",
            }[error_code]
            result["error_code"] = error_code
            classification = {"classification_review_reason": failure}

        if on_progress is not None:
            await on_progress({"step": "saving", "message": "正在复核最新状态并保存分类结果"})
        current = await _context(db, org_id, user_id, role, doc_id, locked=True)
        if current is None:
            return {**result, "status": "stale", "reason": "文档权限或归属已变化，请刷新后重试"}
        document, current_folders, current_policy, current_content_policy, locked_rows = current
        if classification_snapshot(document) != snapshot or current_folders != folders or current_policy != policy or current_content_policy != content_policy:
            return {**result, "status": "stale", "reason": "文档、目录或 AI 策略已变化，旧分类结果未写入"}
        values = classification_metadata_values(document.tags, classification, folders, ai_mode=policy.mode)
        if not values:
            return {**result, "status": "skipped", "reason": "文档分类已受保护"}
        if preserve_folder:
            values.pop("folder_id", None)
        if preserve_summary:
            values.pop("summary", None)
        if values["tags"]["confirmed"]:
            values["ai_content_policy"] = content_policy
        if "folder_id" in values:
            destination = next(folder for folder in folders if folder["id"] == str(values["folder_id"]))
            values["ai_content_policy"] = effective_content_policy(content_policy, destination["ai_content_policy"])
        if values["tags"]["confirmed"] and document.active_index_generation is not None:
            desired = SimpleNamespace(**{**snapshot, **values})
            # Folder/policy filtering uses vector payloads too. Update only this
            # active generation; no embedding/model call or content mutation.
            try:
                vector_write_started = True
                await sync_document_access_payload(desired, include_classification=True)
            except Exception:
                # A failed payload write may have partially succeeded. Fence its
                # generation out of retrieval, retain canonical content/folder,
                # and expose a repairable indexing failure instead of success.
                document.active_index_generation = None
                document.is_processed = False
                document.tags = {**(snapshot["tags"] or {}), "confirmed": False,
                    "classification_review_reason": "分类索引同步未完成，请重试索引后再分类"}
                await db.commit()
                return {**result, "status": "failed", "error_code": "index_pending",
                    "reason": "分类索引同步未完成，请重试索引后再分类"}
        for key, value in values.items():
            setattr(document, key, value)
        confirmed = values["tags"]["confirmed"]
        result.update(status="classified" if confirmed else "failed" if failure else "review", reason="已由 AI 自动分类" if confirmed else values["tags"]["classification_review_reason"])
        if confirmed:
            rationale = classification.get("reason")
            result.update(category=values["tags"]["category"], labels=list(values["tags"]["labels"]),
                folder_name=values["tags"]["suggested_folder"], confidence=classification["confidence"],
                folder_id=str(document.folder_id) if document.folder_id else None,
                reason=rationale[:300] if isinstance(rationale, str) and rationale.strip() else "已由 AI 自动分类")
        await db.commit()
        del locked_rows
        return result
    except asyncio.CancelledError as cancellation:
        if vector_write_started:
            # to_thread cannot stop an already-running Qdrant write. Retain a
            # strong task reference and shield SQL isolation until it finishes,
            # even when disconnect/outer timeout sends another cancellation.
            cleanup_task = asyncio.create_task(_fence_cancelled_classification(db, snapshot, values))
            try:
                while not cleanup_task.done():
                    try:
                        await asyncio.shield(cleanup_task)
                    except asyncio.CancelledError:
                        continue
                cleanup_task.result()
            except Exception as cleanup_error:
                logging.getLogger(__name__).error(
                    "classification_cancel_cleanup_failed document_id=%s error=%s",
                    doc_id, type(cleanup_error).__name__,
                )
                raise cancellation from cleanup_error
            finally:
                cancelled_cleanup_finished = True
        raise
    except (AIProviderError, CloudExportForbidden, InvalidAIExecutionPolicy):
        return {**result, "status": "failed", "reason": "AI 设置或内容策略暂不可用，请检查后重试"}
    finally:
        if not cancelled_cleanup_finished:
            await db.rollback()
