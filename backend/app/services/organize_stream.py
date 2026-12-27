"""Request-scoped, backpressured progress; disconnect stops future work."""
import asyncio
from contextlib import suppress
import json
import logging
import time

from sqlalchemy import select

from app.database import async_session
from app.models.document import Document
from app.services.document_access import document_access_condition
from app.services.organize_service import (
    OrganizeAccessError, OrganizeValidationError,
    build_organize_plan, validate_organize_documents,
)

logger = logging.getLogger(__name__)
HEARTBEAT_SECONDS = 5
DOCUMENT_SECONDS = 75


async def stream_events(run):
    queue = asyncio.Queue(maxsize=20)
    last_step_at = time.monotonic()

    async def emit(event):
        nonlocal last_step_at
        last_step_at = time.monotonic()
        await queue.put(event)

    async def work():
        try:
            result = await run(emit)
            await queue.put({"type": "complete", **result})
        except asyncio.CancelledError:
            raise
        except (OrganizeAccessError, OrganizeValidationError) as exc:
            await queue.put({"type": "error", "message": str(exc)})
        except Exception:
            logger.warning("organize_stream_failed", exc_info=False)
            await queue.put({"type": "error", "message": "整理中断：模型或处理服务未能完成。已保存的分类保留，未确认的标题和合并未应用。"})

    task = asyncio.create_task(work())
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
            except asyncio.TimeoutError:
                event = {"type": "heartbeat", "elapsed_seconds": round(time.monotonic() - last_step_at),
                         "message": "整理服务仍连接，当前步骤尚未返回；可停止后续整理"}
            yield json.dumps(event, ensure_ascii=False) + "\n"
            if event["type"] in {"complete", "error"}:
                break
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def run_organize(org_id, user_id, role, emit):
    from app.services.automatic_classification import classify_pending_document

    stats = {key: 0 for key in ("classified", "review", "skipped", "stale", "failed")}
    await emit({"type": "progress", "stage": "loading", "message": "正在读取你可访问的文档", "documents": []})
    async with async_session() as db:
        rows = (await db.execute(select(Document.id, Document.title).where(
            document_access_condition(org_id, user_id, role), Document.deleted_at.is_(None),
        ).order_by(Document.created_at.asc()))).all()
        documents = [{"id": row.id, "title": row.title} for row in rows]
        await db.rollback()
        consecutive_failures = 0
        for index, doc in enumerate(documents):
            visible = await validate_organize_documents(db, org_id, user_id, role, [doc["id"]])
            current = [{"id": str(doc["id"]), "title": visible[doc["id"]]["title"]}]
            started = time.monotonic()
            await emit({"type": "progress", "stage": "classifying", "step": "checking", "message": "检查文档权限、锁定状态和分类策略",
                        "documents": current, "completed": index, "total": len(documents), "stats": dict(stats)})
            async def document_progress(event):
                # Progress is emitted only between transactions. Recheck access
                # before sending document identity, including after model I/O.
                visible = await validate_organize_documents(db, org_id, user_id, role, [doc["id"]])
                await emit({"type": "progress", "stage": "classifying", **event,
                            "documents": [{"id": str(doc["id"]), "title": visible[doc["id"]]["title"]}],
                            "elapsed_seconds": round(time.monotonic() - started),
                            "completed": index, "total": len(documents), "stats": dict(stats)})
            try:
                async with asyncio.timeout(DOCUMENT_SECONDS):
                    result = await classify_pending_document(db, org_id, user_id, role, doc["id"],
                        preserve_summary=True, on_progress=document_progress)
            except TimeoutError:
                result = {"status": "failed", "error_code": "document_timeout",
                          "reason": "本篇处理超过时限，后续操作已取消；可稍后重试"}
            status = result["status"]
            stats[status] = stats.get(status, 0) + 1
            visible = await validate_organize_documents(db, org_id, user_id, role, [doc["id"]])
            current = [{"id": str(doc["id"]), "title": visible[doc["id"]]["title"]}]
            await emit({"type": "progress", "stage": "classifying", "step": "done", "message": result.get("reason") or status,
                        "documents": current, "completed": index + 1, "total": len(documents),
                        "outcome": status, "stats": dict(stats), "elapsed_seconds": round(time.monotonic() - started),
                        "details": {key: result[key] for key in ("category", "labels", "folder_name", "reason", "error_code") if key in result}})
            unavailable = result.get("error_code") in {"model_timeout", "model_unavailable", "document_timeout"}
            consecutive_failures = consecutive_failures + 1 if unavailable else 0
            if consecutive_failures >= 3:
                raise OrganizeValidationError("连续 3 篇因模型或处理服务超时/不可用而失败，本轮已停止，避免全库重复等待。已保存的分类保留；请检查本地模型负载后再试。")
        plan = await build_organize_plan(db, org_id, user_id, role, on_progress=emit)
    return {"plan": plan, "stats": stats}
