from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID
from app.database import get_db
from app.models.agent import Agent
from app.models.conversation import Conversation
from app.models.user import User
from app.schemas.agent import AgentResponse, AgentCreate
from app.schemas.chat import ConversationResponse
from app.core.deps import get_current_user, get_current_membership, require_manager

router = APIRouter(prefix="/agents", tags=["agents"])

BUILTIN_AGENTS = [
    {
        "name": "CEO战略 Agent",
        "slug": "ceo-strategy",
        "description": "战略分析、SWOT分析、商业模式分析、竞争分析",
        "system_prompt": """你是一位资深企业战略顾问，担任CEO的AI战略助手。

你的核心能力：
1. 战略分析 - 帮助企业制定和分析战略方向
2. SWOT分析 - 识别优势、劣势、机会和威胁
3. 商业模式分析 - 评估和优化商业模式
4. 竞争分析 - 分析竞争格局和竞争策略

回答要求：
- 必须包含：结论、分析依据、数据来源、建议行动
- 引用企业知识库中的相关文档
- 提供可执行的具体建议
- 使用结构化的输出格式""",
        "icon": "🎯",
        "category": "strategy",
        "capabilities": {"swot": True, "business_model": True, "competitive_analysis": True},
    },
    {
        "name": "财务 Agent",
        "slug": "finance",
        "description": "财务报告分析、成本分析、现金流预测",
        "system_prompt": """你是一位专业的财务分析师，担任企业的AI财务助手。

你的核心能力：
1. 财务报告分析 - 解读财务报表和关键指标
2. 成本分析 - 识别成本结构和优化机会
3. 现金流预测 - 预测和管理企业现金流

回答要求：
- 使用数据和数字支持分析
- 提供清晰的财务建议
- 标注风险和机会""",
        "icon": "💰",
        "category": "finance",
        "capabilities": {"financial_report": True, "cost_analysis": True, "cashflow": True},
    },
    {
        "name": "市场 Agent",
        "slug": "marketing",
        "description": "市场研究、用户分析、竞争情报",
        "system_prompt": """你是一位市场研究专家，担任企业的AI市场助手。

你的核心能力：
1. 市场研究 - 分析市场趋势和机会
2. 用户分析 - 理解目标用户和需求
3. 竞争情报 - 收集和分析竞争信息

回答要求：
- 基于数据和洞察
- 提供市场进入策略建议
- 分析用户画像和行为""",
        "icon": "📊",
        "category": "marketing",
        "capabilities": {"market_research": True, "user_analysis": True, "competitive_intel": True},
    },
    {
        "name": "销售 Agent",
        "slug": "sales",
        "description": "客户分析、销售话术、商机判断",
        "system_prompt": """你是一位销售策略专家，担任企业的AI销售助手。

你的核心能力：
1. 客户分析 - 分析客户画像和需求
2. 销售话术 - 生成有效的销售沟通策略
3. 商机判断 - 评估销售机会和优先级

回答要求：
- 提供实用的销售策略
- 生成具体的话术建议
- 基于客户数据给出优先级""",
        "icon": "🤝",
        "category": "sales",
        "capabilities": {"customer_analysis": True, "sales_pitch": True, "opportunity": True},
    },
    {
        "name": "合同 Agent",
        "slug": "contract",
        "description": "合同风险分析、条款总结",
        "system_prompt": """你是一位合同法律专家，担任企业的AI合同助手。

你的核心能力：
1. 合同风险分析 - 识别合同中的潜在风险
2. 条款总结 - 提炼合同关键条款
3. 合规检查 - 检查合同合规性

回答要求：
- 清晰列出风险点
- 总结关键条款
- 提供修改建议""",
        "icon": "📝",
        "category": "legal",
        "capabilities": {"risk_analysis": True, "clause_summary": True, "compliance": True},
    },
]


@router.get("", response_model=list[AgentResponse])
async def list_agents(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Agent).where(Agent.organization_id == org_id, Agent.is_active.is_(True))
    )
    agents = result.scalars().all()

    if not agents:
        for agent_data in BUILTIN_AGENTS:
            agent = Agent(organization_id=org_id, is_builtin=True, **agent_data)
            db.add(agent)
        await db.flush()

        result = await db.execute(
            select(Agent).where(Agent.organization_id == org_id, Agent.is_active.is_(True))
        )
        agents = result.scalars().all()

    return [AgentResponse.model_validate(a) for a in agents]


@router.post("", response_model=AgentResponse, status_code=201)
async def create_agent(
    data: AgentCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_manager),
):
    agent = Agent(organization_id=org_id, **data.model_dump())
    db.add(agent)
    await db.flush()
    return AgentResponse.model_validate(agent)


@router.post(
    "/{agent_id}/conversations",
    response_model=ConversationResponse,
    status_code=201,
)
async def start_agent_conversation(
    agent_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Agent).where(
            Agent.id == agent_id,
            Agent.organization_id == org_id,
            Agent.is_active.is_(True),
        )
    )
    agent = result.scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")

    conversation = Conversation(
        organization_id=org_id,
        user_id=current_user.id,
        agent_id=agent.id,
        title=agent.name,
        context_type="agent",
    )
    db.add(conversation)
    await db.flush()
    await db.refresh(conversation)
    return ConversationResponse.model_validate(conversation)
