"""学习与成长服务

提供反思记录、经验沉淀、判断偏差检测、成长仪表盘。

设计原则：
- 反思 → AI 分析 → 经验提取 → 可复用方法论
- 决策结果 → 偏差检测 → 规避建议
- 区分用户原则与 AI 猜测
- 学习建议与当前目标和项目直接相关
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.growth import (
    BIAS_TYPES,
    EXPERIENCE_TYPES,
    REFLECTION_TYPES,
    Experience,
    JudgmentPattern,
    Reflection,
)

logger = logging.getLogger("mdos.growth")

# AI 分析 prompt
ANALYZE_PROMPT = """你是一个个人成长分析器。分析以下反思内容，提取洞察和建议。

返回严格 JSON，不要输出任何解释文本。

{
  "insights": "对反思内容的深度分析（3-5 句话）",
  "patterns": [
    {"pattern": "识别到的模式", "type": "positive/negative/neutral"}
  ],
  "suggestions": [
    {"suggestion": "具体可执行的成长建议", "priority": "high/medium/low"}
  ]
}"""


# ── 反思记录 ──────────────────────────────────────────────────────


async def create_reflection(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    reflection_type: str,
    title: str,
    content: str,
    period_start: datetime | None = None,
    period_end: datetime | None = None,
    related_projects: list[str] | None = None,
    related_decisions: list[str] | None = None,
) -> Reflection:
    """创建反思记录。"""
    if reflection_type not in REFLECTION_TYPES:
        raise ValueError(f"无效的反思类型: {reflection_type}")

    reflection = Reflection(
        organization_id=organization_id,
        user_id=user_id,
        reflection_type=reflection_type,
        title=title,
        content=content,
        period_start=period_start,
        period_end=period_end,
        related_projects=related_projects,
        related_decisions=related_decisions,
    )
    db.add(reflection)
    await db.flush()

    # AI 分析
    try:
        analyzed = await _analyze_reflection(db, content, organization_id)
        reflection.ai_insights = analyzed.get("insights")
        reflection.ai_patterns = analyzed.get("patterns", [])
        reflection.ai_suggestions = analyzed.get("suggestions", [])
    except Exception as exc:
        logger.warning("reflection_analysis_failed id=%s error=%s", reflection.id, exc)

    await db.commit()
    await db.refresh(reflection)
    return reflection


async def list_reflections(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None = None,
    reflection_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Reflection]:
    """列出反思记录。"""
    conditions = [Reflection.organization_id == organization_id]
    if user_id:
        conditions.append(Reflection.user_id == user_id)
    if reflection_type:
        conditions.append(Reflection.reflection_type == reflection_type)

    query = (
        select(Reflection)
        .where(*conditions)
        .order_by(Reflection.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


# ── 经验沉淀 ──────────────────────────────────────────────────────


async def generate_experiences(
    db: AsyncSession,
    *,
    reflection_id: UUID,
) -> list[Experience]:
    """从反思中提取可复用经验。"""
    reflection = await db.get(Reflection, reflection_id)
    if not reflection:
        raise ValueError("反思记录不存在")

    # AI 提取经验
    experiences = []
    try:
        extracted = await _extract_experiences(db, reflection.content, reflection.organization_id)
        for item in extracted:
            exp = Experience(
                organization_id=reflection.organization_id,
                user_id=reflection.user_id,
                title=item.get("title", ""),
                experience_type=item.get("type", "lesson"),
                content=item.get("content", ""),
                source_type="reflection",
                source_id=reflection.id,
                confidence=item.get("confidence", 0.6),
            )
            db.add(exp)
            experiences.append(exp)
    except Exception as exc:
        logger.warning("experience_extraction_failed reflection=%s error=%s", reflection_id, exc)

    await db.commit()
    return experiences


async def apply_experience(
    db: AsyncSession,
    experience_id: UUID,
) -> Experience:
    """标记经验已被应用。"""
    exp = await db.get(Experience, experience_id)
    if not exp:
        raise ValueError("经验不存在")

    exp.times_applied = (exp.times_applied or 0) + 1
    exp.updated_at = datetime.now(timezone.utc)
    await db.commit()
    return exp


async def list_experiences(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None = None,
    experience_type: str | None = None,
    status: str = "active",
    limit: int = 50,
) -> list[Experience]:
    """列出经验。"""
    conditions = [
        Experience.organization_id == organization_id,
        Experience.status == status,
    ]
    if user_id:
        conditions.append(Experience.user_id == user_id)
    if experience_type:
        conditions.append(Experience.experience_type == experience_type)

    query = (
        select(Experience)
        .where(*conditions)
        .order_by(Experience.confidence.desc(), Experience.times_applied.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


# ── 判断偏差 ──────────────────────────────────────────────────────


async def detect_patterns(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
) -> list[JudgmentPattern]:
    """分析决策结果，识别重复判断偏差。"""
    # 获取用户的决策结果
    from app.models.decision import Decision

    result = await db.execute(
        select(Decision).where(
            Decision.organization_id == organization_id,
            Decision.status.in_(["decided", "retrospected"]),
        ).order_by(Decision.created_at.desc()).limit(50)
    )
    decisions = result.scalars().all()

    if not decisions:
        return []

    # 简单模式检测（生产环境应使用 LLM）
    patterns = []
    bias_indicators = {
        "overconfidence": ["过于乐观", "低估风险", "高估成功率"],
        "anchoring": ["第一个数字", "初始估计", "锚定"],
        "availability": ["最近的", "印象深刻的", "容易想到的"],
        "confirmation": ["只看支持", "忽略反对", "确认偏误"],
    }

    for bias_type, keywords in bias_indicators.items():
        count = 0
        for d in decisions:
            text = (d.title or "") + (d.description or "") + (d.outcome or "")
            if any(kw in text for kw in keywords):
                count += 1

        if count >= 2:
            pattern = JudgmentPattern(
                organization_id=organization_id,
                user_id=user_id,
                pattern_name=f"{bias_type} 偏差",
                description=f"在 {count} 个决策中检测到 {bias_type} 偏差迹象",
                frequency=count,
                bias_type=bias_type,
                impact_level="medium" if count < 5 else "high",
                mitigation_suggestion=_get_mitigation(bias_type),
            )
            db.add(pattern)
            patterns.append(pattern)

    if patterns:
        await db.commit()

    return patterns


# ── 多来源经验提取 ───────────────────────────────────────────────


EXTRACT_FROM_OUTCOMES_PROMPT = """你是经验提取器。从以下工作结果中提取可复用经验。

每条经验包含：
- title: 经验标题（简洁）
- type: lesson（教训）/ principle（原则）/ anti_pattern（反模式）/ method（方法）
- content: 经验内容（2-3 句话，可直接执行）
- confidence: 置信度 0.0-1.0
- source: 来源描述

返回严格 JSON 数组，不要其他文字。"""


async def extract_experiences_from_outcomes(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    limit: int = 10,
) -> list[Experience]:
    """从已完成的行动和已复盘的决策中批量提取经验。

    收集来源：
    1. 已完成的 DailyAction（status=completed）
    2. 已复盘的 Decision（status=retrospected）
    3. 已确认的高影响力 Memory
    """
    from app.models.daily_action import DailyAction
    from app.models.decision import Decision
    from app.models.memory import Memory

    sources = []

    # 1. 已完成的行动
    actions_result = await db.execute(
        select(DailyAction).where(
            DailyAction.organization_id == organization_id,
            DailyAction.user_id == user_id,
            DailyAction.status == "completed",
        ).order_by(DailyAction.completed_at.desc()).limit(limit)
    )
    completed_actions = actions_result.scalars().all()
    for a in completed_actions:
        sources.append({
            "type": "action",
            "title": a.title,
            "detail": a.reason or "",
            "result": a.completion_result or "",
        })

    # 2. 已复盘的决策
    decisions_result = await db.execute(
        select(Decision).where(
            Decision.organization_id == organization_id,
            Decision.status == "retrospected",
        ).order_by(Decision.created_at.desc()).limit(limit)
    )
    retrospected = decisions_result.scalars().all()
    for d in retrospected:
        sources.append({
            "type": "decision",
            "title": d.title,
            "detail": d.description or "",
            "result": d.outcome or "",
        })

    # 3. 高影响力记忆（风险已发生/机会已实现）
    memory_result = await db.execute(
        select(Memory).where(
            Memory.organization_id == organization_id,
            Memory.status == "confirmed",
            Memory.memory_type.in_(["risk", "opportunity", "decision"]),
            Memory.confidence >= 0.8,
        ).order_by(Memory.created_at.desc()).limit(limit)
    )
    high_memories = memory_result.scalars().all()
    for m in high_memories:
        sources.append({
            "type": "memory",
            "title": m.title,
            "detail": m.content or "",
            "result": "",
        })

    if not sources:
        return []

    # 构建 prompt
    source_text = "\n\n".join(
        f"[{s['type'].upper()}] {s['title']}\n{s['detail']}\n结果: {s['result']}"
        for s in sources[:15]
    )

    # AI 提取
    experiences = []
    try:
        from app.services.ai_service import AIService
        from app.services.ai_policy import load_ai_execution_policy
        import json as _json

        policy = await load_ai_execution_policy(db, organization_id)
        if policy.mode == "disabled":
            return []

        prompt = f"从以下工作结果中提取可复用经验：\n\n{source_text}"
        response = await AIService().chat(
            messages=[{"role": "user", "content": prompt}],
            system_prompt=EXTRACT_FROM_OUTCOMES_PROMPT,
            temperature=0.2,
            execution_policy=policy,
        )

        raw = response["content"]
        match = re.search(r"\[.*\]", raw, re.S)
        if match:
            items = _json.loads(match.group(0))
        else:
            items = []

        for item in items:
            exp = Experience(
                organization_id=organization_id,
                user_id=user_id,
                title=item.get("title", ""),
                experience_type=item.get("type", "lesson"),
                content=item.get("content", ""),
                source_type="outcome_extraction",
                confidence=min(max(float(item.get("confidence", 0.6)), 0.0), 1.0),
            )
            db.add(exp)
            experiences.append(exp)

    except Exception as exc:
        logger.warning("outcome_experience_extraction_failed org=%s error=%s", organization_id, exc)

    if experiences:
        await db.commit()

    return experiences


# ── 成长仪表盘 ──────────────────────────────────────────────────


async def get_growth_dashboard(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
) -> dict:
    """获取成长仪表盘数据。"""
    # 统计反思
    reflection_count = (await db.execute(
        select(func.count(Reflection.id)).where(
            Reflection.organization_id == organization_id,
            Reflection.user_id == user_id,
        )
    )).scalar() or 0

    # 统计经验
    experience_count = (await db.execute(
        select(func.count(Experience.id)).where(
            Experience.organization_id == organization_id,
            Experience.user_id == user_id,
            Experience.status == "active",
        )
    )).scalar() or 0

    # 统计偏差
    pattern_count = (await db.execute(
        select(func.count(JudgmentPattern.id)).where(
            JudgmentPattern.organization_id == organization_id,
            JudgmentPattern.user_id == user_id,
            JudgmentPattern.status == "active",
        )
    )).scalar() or 0

    # 最近反思
    recent_reflections = await list_reflections(
        db, organization_id=organization_id, user_id=user_id, limit=5,
    )

    # 最高置信度经验
    top_experiences = await list_experiences(
        db, organization_id=organization_id, user_id=user_id, limit=5,
    )

    # 活跃偏差
    result = await db.execute(
        select(JudgmentPattern).where(
            JudgmentPattern.organization_id == organization_id,
            JudgmentPattern.user_id == user_id,
            JudgmentPattern.status == "active",
        ).order_by(JudgmentPattern.frequency.desc()).limit(5)
    )
    patterns = list(result.scalars().all())

    return {
        "stats": {
            "total_reflections": reflection_count,
            "total_experiences": experience_count,
            "active_patterns": pattern_count,
        },
        "recent_reflections": [
            {
                "id": str(r.id),
                "title": r.title,
                "type": r.reflection_type,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in recent_reflections
        ],
        "top_experiences": [
            {
                "id": str(e.id),
                "title": e.title,
                "type": e.experience_type,
                "confidence": e.confidence,
                "times_applied": e.times_applied,
            }
            for e in top_experiences
        ],
        "patterns": [
            {
                "id": str(p.id),
                "name": p.pattern_name,
                "bias_type": p.bias_type,
                "frequency": p.frequency,
                "impact_level": p.impact_level,
                "mitigation": p.mitigation_suggestion,
            }
            for p in patterns
        ],
    }


# ── 内部工具函数 ──────────────────────────────────────────────────


async def _analyze_reflection(
    db: AsyncSession,
    content: str,
    organization_id: UUID,
) -> dict:
    """AI 分析反思内容。"""
    from app.services.ai_service import AIService
    from app.services.ai_policy import load_ai_execution_policy

    policy = await load_ai_execution_policy(db, organization_id)
    if policy.mode == "disabled":
        return {"insights": None, "patterns": [], "suggestions": []}

    response = await AIService().chat(
        messages=[{"role": "user", "content": f"反思内容：\n{content[:4000]}"}],
        system_prompt=ANALYZE_PROMPT,
        temperature=0.3,
        execution_policy=policy,
    )

    raw = response["content"]
    match = re.search(r"\{.*\}", raw, re.S)
    if match:
        return json.loads(match.group(0))
    return json.loads(raw)


async def _extract_experiences(
    db: AsyncSession,
    content: str,
    organization_id: UUID,
) -> list[dict]:
    """AI 从反思中提取经验。"""
    from app.services.ai_service import AIService
    from app.services.ai_policy import load_ai_execution_policy

    policy = await load_ai_execution_policy(db, organization_id)
    if policy.mode == "disabled":
        return []

    prompt = f"""从以下反思内容中提取可复用经验。每条经验包含 title, type(lesson/principle/anti_pattern/method), content, confidence。

反思内容：
{content[:4000]}

返回严格 JSON 数组，不要其他文字。"""

    response = await AIService().chat(
        messages=[{"role": "user", "content": prompt}],
        system_prompt="你是经验提取器。返回 JSON 数组。",
        temperature=0.2,
        execution_policy=policy,
    )

    raw = response["content"]
    match = re.search(r"\[.*\]", raw, re.S)
    if match:
        return json.loads(match.group(0))
    return []


def _get_mitigation(bias_type: str) -> str:
    """获取偏差规避建议。"""
    mitigations = {
        "overconfidence": "在做决策前，主动寻找反对意见和失败案例。设置'预验尸'环节：假设决策已失败，分析可能的原因。",
        "anchoring": "避免以第一个数字作为参考点。独立估算后再看外部数据。使用范围估计而非点估计。",
        "availability": "不要只依赖最近或印象深刻的案例。系统性地收集数据，包括不那么显眼的信息。",
        "confirmation": "主动寻找与自己观点相反的证据。指定一个人专门负责提出反对意见。",
    }
    return mitigations.get(bias_type, "请咨询专业人士获取针对性建议。")
