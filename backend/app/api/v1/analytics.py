from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func, case
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID
from app.database import get_db
from app.models.document import Document
from app.models.conversation import Conversation, Message
from app.models.agent import Agent
from app.models.organization import OrganizationMember
from app.models.project import Project, ProjectTask
from app.models.comment import Comment
from app.models.user import User
from app.core.deps import get_current_user, get_current_membership, require_member
from app.services.digest_service import run_digest_for_org
from app.services.ai_service import AIService
from app.services.ai_policy import load_ai_execution_policy
from app.models.business_metric import BusinessMetric
from pydantic import BaseModel, Field

ai_service = AIService()

router = APIRouter(prefix="/analytics", tags=["analytics"])

TASK_STATUS_LABELS = {
    "backlog": "待规划",
    "todo": "待启动",
    "doing": "进行中",
    "review": "评审中",
    "done": "已完成",
}
PROJECT_HEALTH_LABELS = {
    "on_track": "健康",
    "at_risk": "关注",
    "off_track": "偏离",
}


class BusinessMetricInput(BaseModel):
    metric_key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    value: float
    unit: str = ""
    period: str = "当前"


@router.get("/business-metrics")
async def list_business_metrics(org_id: UUID = Query(...), current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db), _membership=Depends(get_current_membership)):
    result = await db.execute(select(BusinessMetric).where(BusinessMetric.organization_id == org_id).order_by(BusinessMetric.created_at.desc()).limit(60))
    return {"items": [{"id": str(m.id), "metric_key": m.metric_key, "label": m.label, "value": float(m.value), "unit": m.unit, "period": m.period, "created_at": m.created_at} for m in result.scalars().all()]}


@router.post("/business-metrics")
async def create_business_metric(data: BusinessMetricInput, org_id: UUID = Query(...), current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db), _membership=Depends(require_member)):
    metric = BusinessMetric(organization_id=org_id, **data.model_dump())
    db.add(metric)
    await db.flush()
    return {"id": str(metric.id), "metric_key": metric.metric_key, "label": metric.label, "value": float(metric.value), "unit": metric.unit, "period": metric.period, "created_at": metric.created_at}


@router.get("/overview")
async def get_analytics_overview(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    doc_result = await db.execute(
        select(func.count(Document.id)).where(Document.organization_id == org_id)
    )
    doc_count = doc_result.scalar() or 0

    conv_result = await db.execute(
        select(func.count(Conversation.id)).where(Conversation.organization_id == org_id)
    )
    conv_count = conv_result.scalar() or 0

    msg_result = await db.execute(
        select(func.count(Message.id)).join(Conversation).where(Conversation.organization_id == org_id)
    )
    msg_count = msg_result.scalar() or 0

    agent_result = await db.execute(
        select(func.count(Agent.id)).where(Agent.organization_id == org_id)
    )
    agent_count = agent_result.scalar() or 0

    member_result = await db.execute(
        select(func.count(OrganizationMember.id)).where(OrganizationMember.organization_id == org_id)
    )
    member_count = member_result.scalar() or 0

    comment_result = await db.execute(
        select(func.count(Comment.id)).join(Document).where(Document.organization_id == org_id)
    )
    comment_count = comment_result.scalar() or 0

    project_result = await db.execute(
        select(func.count(Project.id)).where(Project.organization_id == org_id)
    )
    project_count = project_result.scalar() or 0

    task_result = await db.execute(
        select(func.count(ProjectTask.id))
        .join(Project)
        .where(Project.organization_id == org_id)
    )
    task_count = task_result.scalar() or 0

    task_done_result = await db.execute(
        select(func.count(ProjectTask.id))
        .join(Project)
        .where(Project.organization_id == org_id, ProjectTask.status == "done")
    )
    task_done = task_done_result.scalar() or 0

    # Tasks by status
    task_status_result = await db.execute(
        select(ProjectTask.status, func.count(ProjectTask.id))
        .join(Project)
        .where(Project.organization_id == org_id)
        .group_by(ProjectTask.status)
    )
    status_map = dict(task_status_result.all())
    task_status = [
        {"key": s, "label": TASK_STATUS_LABELS.get(s, s), "count": status_map.get(s, 0)}
        for s in ["backlog", "todo", "doing", "review", "done"]
    ]

    # Tasks by priority
    task_priority_result = await db.execute(
        select(ProjectTask.priority, func.count(ProjectTask.id))
        .join(Project)
        .where(Project.organization_id == org_id)
        .group_by(ProjectTask.priority)
    )
    priority_map = dict(task_priority_result.all())
    task_priority = [
        {"key": p, "count": priority_map.get(p, 0)}
        for p in ["P0", "P1", "P2", "P3"]
    ]

    # Projects by health
    project_health_result = await db.execute(
        select(Project.health, func.count(Project.id))
        .where(Project.organization_id == org_id)
        .group_by(Project.health)
    )
    health_map = dict(project_health_result.all())
    project_health = [
        {"key": h, "label": PROJECT_HEALTH_LABELS.get(h, h), "count": health_map.get(h, 0)}
        for h in ["on_track", "at_risk", "off_track"]
    ]

    # Documents by file type
    doc_type_result = await db.execute(
        select(Document.file_type, func.count(Document.id))
        .where(Document.organization_id == org_id)
        .group_by(Document.file_type)
    )
    doc_types = [{"type": t, "count": c} for t, c in doc_type_result.all()]

    # Agents
    agent_list_result = await db.execute(
        select(Agent).where(Agent.organization_id == org_id).order_by(Agent.is_builtin.desc())
    )
    agents = [
        {"id": str(a.id), "name": a.name, "category": a.category, "is_builtin": a.is_builtin}
        for a in agent_list_result.scalars().all()
    ]

    # Message activity by day (last 14 days)
    msg_day_result = await db.execute(
        select(func.date(Message.created_at).label("d"), func.count(Message.id))
        .join(Conversation)
        .where(Conversation.organization_id == org_id)
        .group_by(func.date(Message.created_at))
        .order_by(func.date(Message.created_at))
    )
    activity = [{"date": str(d), "count": c} for d, c in msg_day_result.all()]

    # Projects with task counts
    project_rows_result = await db.execute(
        select(Project, func.count(ProjectTask.id))
        .outerjoin(ProjectTask)
        .where(Project.organization_id == org_id)
        .group_by(Project.id)
        .order_by(Project.created_at.desc())
    )
    projects = []
    for p, tc in project_rows_result.all():
        projects.append(
            {
                "id": str(p.id),
                "code": p.code,
                "name": p.name,
                "health": p.health,
                "progress": p.progress,
                "tasks": tc,
                "quarter": p.quarter,
            }
        )

    return {
        "kpis": {
            "documents": doc_count,
            "conversations": conv_count,
            "messages": msg_count,
            "agents": agent_count,
            "members": member_count,
            "comments": comment_count,
            "projects": project_count,
            "tasks": task_count,
            "tasks_done": task_done,
        },
        "task_status": task_status,
        "task_priority": task_priority,
        "project_health": project_health,
        "doc_types": doc_types,
        "agents": agents,
        "activity": activity,
        "projects": projects,
    }


@router.get("/insights")
async def get_analytics_insights(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """Derive CEO-level insights from real organization data."""
    insights: list[dict] = []

    # Risky projects
    risky_result = await db.execute(
        select(Project)
        .where(Project.organization_id == org_id, Project.health != "on_track")
        .order_by(Project.health)
    )
    risky_projects = risky_result.scalars().all()

    # Unfinished P0 tasks
    p0_result = await db.execute(
        select(ProjectTask, Project.name, Project.code)
        .join(Project)
        .where(
            Project.organization_id == org_id,
            ProjectTask.priority == "P0",
            ProjectTask.status != "done",
        )
    )
    p0_tasks = p0_result.all()

    # Task completion
    task_stats_result = await db.execute(
        select(
            func.count(ProjectTask.id),
            func.sum(case((ProjectTask.status == "done", 1), else_=0)),
        )
        .join(Project)
        .where(Project.organization_id == org_id)
    )
    total_tasks, done_tasks = task_stats_result.one()
    total_tasks = total_tasks or 0
    done_tasks = done_tasks or 0
    completion_rate = int((done_tasks / total_tasks * 100)) if total_tasks else 0

    # Document count
    doc_result = await db.execute(
        select(func.count(Document.id)).where(Document.organization_id == org_id)
    )
    doc_count = doc_result.scalar() or 0

    # Conversation / message activity
    conv_result = await db.execute(
        select(func.count(Conversation.id)).where(Conversation.organization_id == org_id)
    )
    conv_count = conv_result.scalar() or 0
    msg_result = await db.execute(
        select(func.count(Message.id)).join(Conversation).where(Conversation.organization_id == org_id)
    )
    msg_count = msg_result.scalar() or 0

    if risky_projects:
        names = "、".join([f"{p.code} {p.name}" for p in risky_projects[:3]])
        insights.append(
            {
                "tone": "danger",
                "title": "项目健康度承压",
                "body": f"当前有 {len(risky_projects)} 个项目偏离健康轨道：{names}。建议召开专项复盘，明确资源缺口与负责人。",
                "sources": [p.name for p in risky_projects[:3]],
                "kind": "project",
            }
        )

    if p0_tasks:
        insights.append(
            {
                "tone": "warning",
                "title": f"{len(p0_tasks)} 项 P0 任务待处理",
                "body": "高优先级任务积压可能影响关键里程碑，建议优先分配资源推进。",
                "sources": [t.title for t, _, _ in p0_tasks[:3]],
                "kind": "task",
            }
        )

    if doc_count > 0:
        insights.append(
            {
                "tone": "success",
                "title": "知识资产持续沉淀",
                "body": f"知识库已有 {doc_count} 篇文档、{conv_count} 个 AI 对话会话（{msg_count} 条消息）。持续沉淀可提升 AI 洞察质量。",
                "sources": ["知识库", "AI 对话"],
                "kind": "knowledge",
            }
        )

    if total_tasks > 0:
        insights.append(
            {
                "tone": "success" if completion_rate >= 30 else "warning",
                "title": f"任务完成率 {completion_rate}%",
                "body": f"共 {total_tasks} 项任务，已完成 {done_tasks} 项。{'执行节奏健康，继续保持。' if completion_rate >= 30 else '完成率偏低，建议复盘阻塞原因。'}",
                "sources": ["项目空间"],
                "kind": "execution",
            }
        )

    return {"insights": insights[:4]}


@router.post("/llm-insight")
async def generate_llm_insight(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """Generate a CEO-level narrative insight report using the LLM."""
    from app.services.digest_service import build_org_digest

    digest = await build_org_digest(db, org_id)
    if not digest:
        raise HTTPException(status_code=404, detail="Organization not found")

    project_lines = ", ".join(
        "{}({}%)".format(p["name"], p["progress"]) for p in digest["projects"]
    ) or "无"
    risky_lines = ", ".join(p["name"] for p in digest["risky_projects"]) or "无"
    p0_lines = ", ".join(digest["open_p0"]) or "无"

    prompt_lines = [
        f"组织：{digest['org_name']}",
        f"任务总数：{digest['total_tasks']}，已完成：{digest['done_tasks']}，完成率：{digest['completion_rate']}%",
        f"风险项目：{risky_lines}",
        f"未完成 P0 任务：{p0_lines}",
        f"项目进度：{project_lines}",
        f"知识文档 {digest['doc_count']} 篇，AI 会话 {digest['conv_count']} 个（{digest['msg_count']} 条消息），智能体 {digest['agent_count']} 个",
    ]
    data_block = "\n".join(prompt_lines)

    response = await ai_service.chat(
        messages=[{"role": "user", "content": data_block}],
        system_prompt=(
            "你是一位资深企业 CEO 顾问。基于提供的经营数据，生成一份简洁的中文经营洞察报告，"
            "包含：1) 整体经营状态判断；2) 最需要 CEO 关注的风险点（如有）；3) 3-5 条具体可执行建议。"
            "控制在 300 字以内，用 markdown 编号，语气专业务实。"
        ),
        model=None,
        context_docs=[{
            "title": "organization metrics",
            "content": data_block,
            "ai_content_policy": "inherit",
        }],
        execution_policy=await load_ai_execution_policy(db, org_id),
    )
    return {"content": response["content"]}


@router.post("/digest")
async def trigger_daily_digest(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    _membership=Depends(get_current_membership),
    db: AsyncSession = Depends(get_db),
):
    """Manually trigger the CEO daily digest for an organization."""
    if current_user.id != _membership.user_id:
        raise HTTPException(status_code=403, detail="仅组织成员可触发")
    digest = await run_digest_for_org(org_id)
    return digest
