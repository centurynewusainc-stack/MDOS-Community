import logging
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID, uuid4
from app.database import get_db
from app.models.conversation import Conversation, Message
from app.models.agent import Agent
from app.models.organization import OrganizationMember
from app.models.organization_settings import OrganizationSettings
from app.models.billing import Subscription, Plan
from app.models.user import User
from app.schemas.chat import ChatRequest, ChatResponse, ConversationResponse, MessageResponse, SourceReference
from app.core.deps import get_current_user, require_member, get_current_membership
from app.services.ai_service import AIService
from app.services.ai_grounding import GroundingError, validate_chat_grounding
from app.services.retrieval_service import cited_evidence, retrieve_evidence
from app.services import research_jobs
from app.api.v1.research_jobs import router as research_router
from app.services.ai_policy import (
    AIExecutionDisabled,
    AIProviderError,
    CloudExportForbidden,
    InvalidAIExecutionPolicy,
    effective_content_policy,
    require_cloud_export_allowed,
    resolve_ai_execution_policy,
)
from app.services.context_provenance import (
    message_context_provenance,
    revalidate_context_provenance,
)

router = APIRouter(prefix="/chat", tags=["chat"])
router.include_router(research_router)
ai_service = AIService()
logger = logging.getLogger("mdos.chat")

_REDACTED_HISTORY_CONTENT = "该历史回答引用的知识已失效或无权访问"
_UNVERIFIABLE_HISTORY_DETAIL = "历史 AI 回答缺少可复核来源，不能发送到 MDOS 云端 AI"
_GROUNDING_FALLBACK = (
    "现有文档不足以判断。AI 回答未通过证据校验，请补充资料或缩小问题范围。"
)
_HISTORY_CITATION_PATTERN = re.compile(r"\s*\[S\d+\]")
_QUOTA_KEY = "_ai_quota_reservation"
_QUOTA_ACTIVE_SECONDS = 1800


def _combined_token_count(*responses: dict) -> int | None:
    values = [item.get("token_count") for item in responses]
    numeric = [int(value) for value in values if isinstance(value, int)]
    return sum(numeric) if numeric else None


async def _generate_grounded_answer(
    *,
    messages: list[dict],
    system_prompt: str | None,
    context_docs: list[dict],
    model: str | None,
    execution_policy,
) -> dict:
    if not context_docs:
        return {
            "content": _GROUNDING_FALLBACK,
            "model": model or execution_policy.model or "unknown",
            "token_count": None,
        }
    response = await ai_service.chat(
        messages=messages,
        system_prompt=system_prompt,
        context_docs=context_docs,
        model=model,
        execution_policy=execution_policy,
    )
    allowed_ids = {item["citation_id"] for item in context_docs}
    try:
        validate_chat_grounding(
            response.get("content", ""),
            allowed_ids=allowed_ids,
            evidence_available=bool(context_docs),
        )
        return response
    except GroundingError as first_error:
        repair = await ai_service.chat(
            messages=[
                *messages,
                {"role": "assistant", "content": response.get("content", "")},
                {
                    "role": "user",
                    "content": (
                        "上一个回答未通过证据校验。请保持原问题不变并修正回答："
                        "所有文档事实必须引用本次允许的 [S#]；不得使用不存在的编号；"
                        "如果资料不足，请明确写“现有文档不足以判断”。"
                        f"校验原因：{first_error}"
                    ),
                },
            ],
            system_prompt=system_prompt,
            context_docs=context_docs,
            model=model,
            temperature=0.1,
            execution_policy=execution_policy,
        )
        repair["token_count"] = _combined_token_count(response, repair)
        try:
            validate_chat_grounding(
                repair.get("content", ""),
                allowed_ids=allowed_ids,
                evidence_available=bool(context_docs),
            )
            return repair
        except GroundingError:
            return {
                "content": _GROUNDING_FALLBACK,
                "model": repair.get("model") or response.get("model") or execution_policy.model,
                "token_count": repair.get("token_count"),
            }


def _public_sources(sources: list[dict]) -> list[dict]:
    return [
        {key: value for key, value in source.items() if key != "ai_content_policy"}
        for source in sources
    ]


def _dedupe_context_provenance(sources: list[dict]) -> list[dict]:
    deduped: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for source in sources:
        key = (str(source.get("document_id")), str(source.get("chunk_id")))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(source)
    return deduped


def _relabel_context_evidence(sources: list[dict]) -> list[dict]:
    """Give all evidence in this request one unambiguous citation namespace."""

    return [
        {**source, "citation_id": f"S{index}"}
        for index, source in enumerate(_dedupe_context_provenance(sources), 1)
    ]


async def _reserve_ai_call(
    db: AsyncSession,
    organization_id: UUID,
    *,
    limit: int | None,
) -> None:
    statement = (
        update(OrganizationSettings)
        .where(OrganizationSettings.organization_id == organization_id)
        .values(ai_calls_used=OrganizationSettings.ai_calls_used + 1)
    )
    if limit is not None:
        statement = statement.where(OrganizationSettings.ai_calls_used < limit)
    result = await db.execute(statement)
    if result.rowcount != 1:
        raise HTTPException(
            status_code=429,
            detail="AI call limit reached for current plan",
        )


async def _settle_ai_reservation(db, organization_id, message_id, *, state):
    """Claim once; ledger and counter change in the caller's short transaction."""
    result = await db.execute(select(Message).where(Message.id == message_id,
        Message.role == "user").with_for_update().execution_options(populate_existing=True))
    message = result.scalar_one_or_none()
    metadata = (message.metadata_ or {}) if message is not None else {}
    quota = metadata.get(_QUOTA_KEY)
    if not isinstance(quota, dict) or quota.get("state") != "reserved" or quota.get("organization_id") != str(organization_id):
        return False
    result = await db.execute(update(Message).where(Message.id == message_id,
        Message.metadata_[_QUOTA_KEY]["state"].as_string() == "reserved").values(
            metadata_={**metadata, _QUOTA_KEY:{**quota,"state":state}}
        ).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        return False
    if state == "refunded":
        await db.execute(update(OrganizationSettings).where(
            OrganizationSettings.organization_id == organization_id,
            OrganizationSettings.ai_calls_used > 0).values(
                ai_calls_used=OrganizationSettings.ai_calls_used - 1))
    return True


@router.get("/conversations", response_model=list[ConversationResponse])
async def list_conversations(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Conversation)
        .where(
            Conversation.organization_id == org_id,
            Conversation.user_id == current_user.id,
        )
        .order_by(Conversation.updated_at.desc())
    )
    conversations = result.scalars().all()
    return [ConversationResponse.model_validate(c) for c in conversations]


@router.get("/conversations/{conv_id}/messages", response_model=list[MessageResponse])
async def get_messages(
    conv_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Conversation).where(
            Conversation.id == conv_id,
            Conversation.organization_id == org_id,
            Conversation.user_id == current_user.id,
        )
    )
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Conversation not found")

    membership_result = await db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == current_user.id,
        )
    )
    membership = membership_result.scalar_one_or_none()
    if membership is None:
        raise HTTPException(status_code=403, detail="Not a member of this organization")

    result = await db.execute(
        select(Message).where(Message.conversation_id == conv_id).order_by(Message.created_at)
    )
    messages = result.scalars().all()
    responses: list[MessageResponse] = []
    for message in messages:
        response = MessageResponse.model_validate(message)
        if message.role == "assistant":
            provenance = message_context_provenance(message)
            validated_provenance = (
                await revalidate_context_provenance(
                    db,
                    org_id,
                    current_user.id,
                    membership.role,
                    provenance,
                )
                if provenance is not None
                else []
            )
            if provenance is None or len(validated_provenance) != len(provenance):
                response = response.model_copy(update={
                    "content": _REDACTED_HISTORY_CONTENT,
                    "sources": [],
                })
            elif message.sources:
                validated_sources = await revalidate_context_provenance(
                    db,
                    org_id,
                    current_user.id,
                    membership.role,
                    message.sources,
                )
                if len(validated_sources) != len(message.sources):
                    response = response.model_copy(update={
                        "content": _REDACTED_HISTORY_CONTENT,
                        "sources": [],
                    })
                else:
                    response = response.model_copy(update={
                        "sources": [
                            SourceReference(**item)
                            for item in _public_sources(validated_sources)
                        ],
                    })
            elif provenance:
                response = response.model_copy(update={"sources": []})
        responses.append(response)
    return responses


@router.post("/send", response_model=ChatResponse)
async def send_message(
    data: ChatRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    user_id = current_user.id
    if data.analysis_mode == "research":
        row = await research_jobs.start_job(db, organization_id=org_id, user_id=user_id,
            request_id=data.research_request_id or uuid4(), message=data.message,
            conversation_id=data.conversation_id, agent_id=data.agent_id,
            document_id=data.document_id, model=data.model)
        return await research_jobs.run_job(db, job_id=row.id, organization_id=org_id, user_id=user_id)
    reservation = {}
    try:
        return await _send_answer(data, org_id, current_user, db, membership, reservation)
    except BaseException:
        await db.rollback()
        if reservation.get("message_id") is not None:
            await _settle_ai_reservation(db, org_id, reservation["message_id"], state="refunded")
            await db.commit()
        raise


async def _send_answer(data, org_id, current_user, db, membership, reservation):
    user_id, role = current_user.id, membership.role
    settings_result = await db.execute(
        select(OrganizationSettings).where(OrganizationSettings.organization_id == org_id)
    )
    org_settings = settings_result.scalar_one_or_none()
    try:
        execution_policy = resolve_ai_execution_policy(org_settings)
    except InvalidAIExecutionPolicy as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if execution_policy.mode == "disabled":
        raise HTTPException(
            status_code=409,
            detail="AI 功能已禁用；知识库搜索仍可使用",
        )

    sub_result = await db.execute(select(Subscription).where(Subscription.organization_id == org_id))
    subscription = sub_result.scalar_one_or_none()
    ai_call_limit: int | None = None
    if subscription:
        plan_result = await db.execute(select(Plan).where(Plan.id == subscription.plan_id))
        plan = plan_result.scalar_one_or_none()
        if plan:
            ai_call_limit = plan.ai_call_limit_monthly

    historical_messages: list[Message] = []
    if data.conversation_id:
        result = await db.execute(
            select(Conversation).where(
                Conversation.id == data.conversation_id,
                Conversation.organization_id == org_id,
                Conversation.user_id == current_user.id,
            )
        )
        conversation = result.scalar_one_or_none()
        if not conversation:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if data.agent_id is not None and data.agent_id != conversation.agent_id:
            raise HTTPException(
                status_code=409,
                detail="Conversation agent cannot be changed",
            )
        effective_agent_id = conversation.agent_id
    else:
        conversation = None
        effective_agent_id = data.agent_id

    system_prompt = None
    agent_model = data.model
    if effective_agent_id is not None:
        result = await db.execute(
            select(Agent).where(
                Agent.id == effective_agent_id,
                Agent.organization_id == org_id,
            )
        )
        agent = result.scalar_one_or_none()
        if agent is None:
            raise HTTPException(status_code=404, detail="Agent not found")
        system_prompt = agent.system_prompt
        agent_model = agent.model

    if conversation is not None:
        result = await db.execute(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at)
        )
        historical_messages = list(result.scalars().all())
    else:
        conversation = Conversation(
            organization_id=org_id,
            user_id=current_user.id,
            agent_id=effective_agent_id,
            title=data.message[:100],
            context_type=(
                "research"
                if data.analysis_mode == "research"
                else ("document" if data.document_id else "general")
            ),
            context_document_id=data.document_id,
        )
        db.add(conversation)
        await db.flush()

    history_for_ai: list[dict] = []
    historical_provenance: list[dict] = []
    for message in historical_messages:
        history_content = message.content
        if message.role == "assistant":
            provenance = message_context_provenance(message)
            if provenance is None:
                if execution_policy.mode == "mdos_cloud":
                    raise HTTPException(status_code=409, detail=_UNVERIFIABLE_HISTORY_DETAIL)
                continue
            validated = await revalidate_context_provenance(
                db,
                org_id,
                current_user.id,
                membership.role,
                provenance,
            )
            if len(validated) != len(provenance):
                if execution_policy.mode == "mdos_cloud":
                    raise HTTPException(
                        status_code=409,
                        detail="历史 AI 回答来源已失效或无权访问",
                    )
                continue
            for source in validated:
                try:
                    require_cloud_export_allowed(
                        source.get("ai_content_policy", "inherit"),
                        mode=execution_policy,
                    )
                except CloudExportForbidden as exc:
                    raise HTTPException(status_code=409, detail=str(exc)) from exc
            historical_provenance.extend(validated)
            history_content = _HISTORY_CITATION_PATTERN.sub("", history_content)
        history_for_ai.append({"role": message.role, "content": history_content})

    user_message = Message(
        conversation_id=conversation.id,
        role="user",
        content=data.message,
        metadata_={_QUOTA_KEY:{"organization_id":str(org_id), "state":"reserved",
            "created_at":time.time()}} if org_settings is not None else None,
    )
    db.add(user_message)
    await db.flush()
    history_for_ai.append({"role": "user", "content": data.message})

    if org_settings is not None:
        await _reserve_ai_call(db, org_id, limit=ai_call_limit)
        reservation["message_id"] = user_message.id

    embedding_key = org_settings.openai_api_key if org_settings and org_settings.openai_api_key else None
    conversation_id = conversation.id
    await db.commit()  # Persist quota+user ledger, releasing the organization row lock before external work.
    try:
        retrieved_evidence = await retrieve_evidence(db, org_id, data.message,
            document_id=data.document_id, top_k=5, api_key=embedding_key, user_id=user_id, role=role,
            before_external=db.commit)
        evidence = _relabel_context_evidence([*historical_provenance, *retrieved_evidence])
        context_docs = [{
            "citation_id": item["citation_id"], "title": item["document_title"],
            "content": item["chunk_content"], "id": item["document_id"],
            "heading": item["chunk_heading"], "line_start": item.get("line_start"),
            "line_end": item.get("line_end"), "ai_content_policy": item.get("ai_content_policy", "inherit"),
        } for item in evidence]
        answer_content_policy = effective_content_policy(*(
            source.get("ai_content_policy", "inherit") for source in [*historical_provenance, *evidence]))
        require_cloud_export_allowed(answer_content_policy, mode=execution_policy)
        await db.commit()  # Retrieval opens a read transaction; neither generation nor repair keeps it.
        ai_response = await _generate_grounded_answer(messages=history_for_ai,
            system_prompt=system_prompt, context_docs=context_docs, model=agent_model,
            execution_policy=execution_policy)
    except (AIExecutionDisabled, CloudExportForbidden) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GroundingError as exc:
        logger.warning(
            "ai_grounding_failed organization=%s mode=%s reason=%s",
            org_id,
            data.analysis_mode,
            exc,
        )
        raise HTTPException(
            status_code=502,
            detail="AI 输出未通过证据校验，请重试或缩小问题范围",
        ) from exc
    except AIProviderError as exc:
        raise HTTPException(
            status_code=502,
            detail="AI provider request failed",
        ) from exc

    answer_provenance = list(evidence)
    answer_content_policy = effective_content_policy(*(
        source.get("ai_content_policy", "inherit")
        for source in answer_provenance
    ))
    try:
        require_cloud_export_allowed(answer_content_policy, mode=execution_policy)
    except CloudExportForbidden as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    sources = [
        SourceReference(**{**item, "chunk_content": item["chunk_content"][:500]})
        for item in cited_evidence(ai_response["content"], evidence)
    ]

    assistant_metadata = {
        "context_provenance": [
            {**item, "chunk_content": item["chunk_content"][:500]}
            for item in answer_provenance
        ],
    }
    assistant_message = Message(
        conversation_id=conversation_id,
        role="assistant",
        content=ai_response["content"],
        model=ai_response["model"],
        token_count=ai_response.get("token_count"),
        sources=[s.model_dump() for s in sources] if sources else None,
        metadata_=assistant_metadata,
    )
    if reservation.get("message_id") is not None and not await _settle_ai_reservation(
            db, org_id, reservation["message_id"], state="consumed"):
        raise HTTPException(status_code=409, detail="聊天请求已失效，请重新发送")
    db.add(assistant_message)
    await db.flush()

    response = ChatResponse(
        conversation_id=conversation_id,
        message_id=assistant_message.id,
        content=ai_response["content"],
        model=ai_response["model"],
        sources=sources,
        token_count=ai_response.get("token_count"),
    )
    await db.commit()  # Publication and consumed marker are one atomic outcome.
    return response


@router.delete("/conversations/{conv_id}", status_code=204)
async def delete_conversation(
    conv_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Conversation).where(
            Conversation.id == conv_id,
            Conversation.organization_id == org_id,
            Conversation.user_id == current_user.id,
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    await research_jobs.prepare_conversation_deletion(db, conversation_id=conv_id,
        organization_id=org_id, user_id=current_user.id)
    result = await db.execute(select(Message).where(Message.conversation_id == conv_id,
        Message.role == "user").with_for_update().execution_options(populate_existing=True))
    for message in result.scalars().all():
        quota = (message.metadata_ or {}).get(_QUOTA_KEY)
        if not isinstance(quota, dict) or quota.get("state") != "reserved":
            continue
        created_at = quota.get("created_at")
        if type(created_at) not in (int, float) or time.time() - created_at < _QUOTA_ACTIVE_SECONDS:
            raise HTTPException(status_code=409, detail="聊天仍在处理中，请稍后删除会话")
        await _settle_ai_reservation(db, org_id, message.id, state="refunded")
    await db.delete(conv)


@router.get("/search")
async def search_knowledge(
    query: str = Query(...),
    org_id: UUID = Query(...),
    top_k: int = Query(5, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    """Search across all documents using RAG."""
    try:
        results = await retrieve_evidence(
            db,
            org_id,
            query,
            top_k=top_k,
            user_id=current_user.id,
            role=membership.role,
        )
        return {"results": results, "query": query}
    except CloudExportForbidden as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AIProviderError as exc:
        raise HTTPException(
            status_code=502,
            detail="AI provider request failed",
        ) from exc
    except Exception as exc:
        logger.exception("knowledge_search_failed org=%s", org_id)
        raise HTTPException(status_code=500, detail="Search failed") from exc
