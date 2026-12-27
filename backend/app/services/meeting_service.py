"""会议纪要服务

提供会议纪要创建、AI 提取行动项/决策/承诺、定稿。

设计原则：
- 会议纪要关联日历事件
- AI 提取行动项/决策/承诺 → 批量创建候选记忆
- 支持草稿→定稿状态流转
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.chat_source import MeetingNote
from app.services.memory_extraction_service import schedule_memory_extraction

logger = logging.getLogger("mdos.meeting")

# AI 提取 prompt
EXTRACT_PROMPT = """你是会议纪要分析器。从会议文本中提取结构化信息。

返回严格 JSON，不要输出任何解释文本。

{
  "summary": "一句话总结会议",
  "action_items": [
    {"title": "行动项描述", "assignee": "负责人", "deadline": "截止日期或null"}
  ],
  "decisions": [
    {"title": "决策描述", "rationale": "依据"}
  ],
  "promises": [
    {"title": "承诺描述", "promisor": "承诺人", "deadline": "截止日期"}
  ]
}"""


async def create_meeting_note(
    db: AsyncSession,
    *,
    organization_id: UUID,
    title: str,
    meeting_date: datetime,
    duration_minutes: int | None = None,
    attendees: list[dict] | None = None,
    agenda: list[str] | None = None,
    calendar_event_id: UUID | None = None,
    content: str | None = None,
) -> MeetingNote:
    """创建会议纪要。

    如果提供 content，自动触发 AI 提取行动项/决策/承诺。
    """
    note = MeetingNote(
        organization_id=organization_id,
        calendar_event_id=calendar_event_id,
        title=title,
        meeting_date=meeting_date,
        duration_minutes=duration_minutes,
        attendees=attendees or [],
        agenda=agenda or [],
        status="draft",
    )
    db.add(note)
    await db.flush()

    # 如果有内容，触发 AI 提取
    if content:
        try:
            extracted = await _analyze_meeting_content(db, content, organization_id)
            note.ai_summary = extracted.get("summary")
            note.ai_action_items = extracted.get("action_items", [])
            note.ai_decisions = extracted.get("decisions", [])
            note.ai_promises = extracted.get("promises", [])
        except Exception as exc:
            logger.warning("meeting_analysis_failed note=%s error=%s", note.id, exc)

    await db.commit()
    await db.refresh(note)
    return note


async def finalize_meeting_note(
    db: AsyncSession,
    note_id: UUID,
) -> MeetingNote:
    """定稿会议纪要。"""
    note = await db.get(MeetingNote, note_id)
    if not note:
        raise ValueError("会议纪要不存在")
    if note.status == "final":
        raise ValueError("会议纪要已定稿")

    note.status = "final"
    note.updated_at = datetime.now(timezone.utc)
    await db.commit()
    return note


async def get_meeting_with_context(
    db: AsyncSession,
    note_id: UUID,
) -> dict | None:
    """获取会议详情 + 关联记忆。"""
    note = await db.get(MeetingNote, note_id)
    if not note:
        return None

    # TODO: 查询关联的记忆
    related_memories = []

    return {
        "note": {
            "id": str(note.id),
            "title": note.title,
            "meeting_date": note.meeting_date.isoformat() if note.meeting_date else None,
            "duration_minutes": note.duration_minutes,
            "attendees": note.attendees or [],
            "agenda": note.agenda or [],
            "ai_summary": note.ai_summary,
            "ai_action_items": note.ai_action_items or [],
            "ai_decisions": note.ai_decisions or [],
            "ai_promises": note.ai_promises or [],
            "status": note.status,
            "created_at": note.created_at.isoformat() if note.created_at else None,
        },
        "related_memories": related_memories,
    }


async def list_meeting_notes(
    db: AsyncSession,
    *,
    organization_id: UUID,
    limit: int = 50,
    offset: int = 0,
) -> list[MeetingNote]:
    """列出会议纪要。"""
    query = (
        select(MeetingNote)
        .where(MeetingNote.organization_id == organization_id)
        .order_by(MeetingNote.meeting_date.desc())
        .offset(offset)
        .limit(limit)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


# ── 内部工具函数 ──────────────────────────────────────────────────


async def _analyze_meeting_content(
    db: AsyncSession,
    content: str,
    organization_id: UUID,
) -> dict:
    """AI 分析会议内容，提取行动项/决策/承诺。"""
    from app.services.ai_service import AIService
    from app.services.ai_policy import load_ai_execution_policy

    policy = await load_ai_execution_policy(db, organization_id)
    if policy.mode == "disabled":
        return {"summary": None, "action_items": [], "decisions": [], "promises": []}

    response = await AIService().chat(
        messages=[{"role": "user", "content": f"会议内容：\n{content[:8000]}"}],
        system_prompt=EXTRACT_PROMPT,
        temperature=0.1,
        execution_policy=policy,
    )

    import re
    raw = response["content"]
    match = re.search(r"\{.*\}", raw, re.S)
    if match:
        return json.loads(match.group(0))
    return json.loads(raw)
