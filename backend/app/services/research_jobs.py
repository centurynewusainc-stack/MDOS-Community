"""Private, resumable research in existing Message JSON; no model work on reads.

Each accepted run has a fenced lease. Quota and checkpoint transitions commit
together, before inference. Provider retries reuse one logical reservation;
terminal failures refund it once. External calls are at-least-once after an
unknown transport failure, bounded to three accepted runs per job.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import time
from uuid import UUID, uuid4, uuid5

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.models.billing import Subscription, Plan
from app.models.agent import Agent
from app.models.conversation import Conversation, Message
from app.models.document import Document, DocumentChunk
from app.models.organization import OrganizationMember, MemberRole
from app.models.organization_settings import OrganizationSettings
from app.models.project import Project
from app.models.user import User
from app.schemas.chat import ChatResponse, SourceReference
from app.services.ai_grounding import GroundingError
from app.services.ai_policy import (AIProviderError, AIExecutionDisabled,
    CloudExportForbidden, InvalidAIExecutionPolicy, resolve_ai_execution_policy,
    effective_document_content_policy, require_cloud_export_allowed)
from app.services.document_access import document_is_accessible
from app.services.document_structure import chunk_document
from app.services.internal_research_service import run_internal_research, ResearchPlanningError
from app.services.research_task_planning import research_report_hash
from app.services.retrieval_service import cited_evidence, retrieve_evidence

KEY = "_research_job"
NAMESPACE = UUID("630b7250-6871-4c4a-bb4a-a9a15b81b957")
LEASE_SECONDS = 1800
MAX_RUNS = 3


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), default=str).encode()).hexdigest()


def _error(code, job_id, *, retryable=False, status=409):
    messages = {
        "research_in_progress":"研究仍在处理中，请稍后查看，不会重复启动。",
        "research_retry_required":"研究中断，已保存进度，可继续未完成步骤。",
        "research_stale":"研究来源、权限或 AI 设置已变化，请重新研究。",
        "research_failed":"研究未通过校验或恢复次数已用完，请调整问题后重新研究。",
        "research_lease_lost":"研究处理权已变化，请刷新查看当前状态。",
        "research_request_conflict":"同一研究请求不能更换问题或目标项目。",
    }
    return HTTPException(status_code=status, detail={"code":code,
        "message":messages[code], "retryable":retryable, "research_job_id":str(job_id)})


def _state(row):
    value = (row.metadata_ or {}).get(KEY)
    if not isinstance(value, dict) or value.get("version") != 1:
        raise HTTPException(status_code=404, detail="Research not found")
    return deepcopy(value)


def _save(row, state):
    row.metadata_ = {**(row.metadata_ or {}), KEY:deepcopy(state)}


def _elapsed(state, now):
    elapsed = float(state.get("elapsed_seconds", 0))
    if state["status"] == "running":
        elapsed += max(0, min(now, state["lease_expires_at"]) - state["run_started_at"])
    return elapsed


def job_status(row):
    """An explicit allowlist: never publish cached prompts, drafts or leases."""
    state, now = _state(row), time.time()
    status = state["status"]
    if status == "running" and state["lease_expires_at"] <= now:
        status = "retryable"
    return {"id":row.id, "organization_id":state["organization_id"],
        "user_id":state["user_id"], "conversation_id":row.conversation_id,
        "project_id":state["project_id"], "question":row.content,
        "status":status, "stage":state["stage"],
        "started_at":datetime.fromtimestamp(state["started_at"], timezone.utc),
        "updated_at":datetime.fromtimestamp(state["updated_at"], timezone.utc),
        "elapsed_seconds":int(_elapsed(state, now)),
        "retryable":status in {"ready", "retryable"},
        "error_code":state.get("error_code"), "message_id":state.get("message_id")}


async def load_job(db, *, job_id, organization_id, user_id, lock=False):
    statement = select(Message).join(Conversation).where(Message.id == job_id,
        Message.role == "user", Conversation.organization_id == organization_id,
        Conversation.user_id == user_id).execution_options(populate_existing=True)
    if lock:
        statement = statement.with_for_update(of=Message)
    row = await db.scalar(statement)
    if row is None:
        raise HTTPException(status_code=404, detail="Research not found")
    _state(row)
    return row


async def _context(db, organization_id, user_id, project_id):
    if not await db.scalar(select(User.is_active).where(User.id == user_id)):
        raise HTTPException(status_code=403,detail="User is inactive")
    member = await db.scalar(select(OrganizationMember).where(
        OrganizationMember.organization_id == organization_id,
        OrganizationMember.user_id == user_id).execution_options(populate_existing=True))
    if member is None or member.role == MemberRole.VIEWER:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    if project_id is not None:
        project = await db.scalar(select(Project).where(Project.id == UUID(str(project_id)),
            Project.organization_id == organization_id).execution_options(populate_existing=True))
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
    settings = await db.scalar(select(OrganizationSettings).where(
        OrganizationSettings.organization_id == organization_id).execution_options(populate_existing=True))
    try:
        policy = resolve_ai_execution_policy(settings)
    except InvalidAIExecutionPolicy as exc:
        raise HTTPException(status_code=409, detail="AI 设置已不可用") from exc
    if policy.mode == "disabled":
        raise HTTPException(status_code=409, detail="AI 功能已禁用")
    binding = _hash({"mode":policy.mode, "model":policy.model,
        "endpoint":policy.base_url, "allow_cloud":policy.allow_mdos_cloud,
        "role":member.role})
    return policy, binding, member.role, settings


async def start_job(db, *, organization_id, user_id, request_id, message,
                    project_id=None, document_id=None, conversation_id=None,
                    agent_id=None, model=None):
    job_id = uuid5(NAMESPACE, f"{organization_id}:{user_id}:{request_id}")
    identity = _hash({"message":message,"project_id":project_id,"document_id":document_id,
        "conversation_id":conversation_id,"agent_id":agent_id,"model":model})
    existing = await db.scalar(select(Message).where(Message.id == job_id))
    if existing is not None:
        row = await load_job(db,job_id=job_id,organization_id=organization_id,user_id=user_id)
        if _state(row)["request_hash"] != identity:
            raise _error("research_request_conflict",job_id)
        return row
    _, binding, _, _ = await _context(db,organization_id,user_id,project_id)
    conversation = None
    if conversation_id is not None:
        conversation = await db.scalar(select(Conversation).where(Conversation.id == conversation_id,
            Conversation.organization_id == organization_id,Conversation.user_id == user_id))
        if conversation is None:
            raise HTTPException(status_code=404,detail="Conversation not found")
        if agent_id is not None and agent_id != conversation.agent_id:
            raise HTTPException(status_code=409,detail="Conversation agent cannot be changed")
        agent_id = conversation.agent_id
    if agent_id is not None:
        agent = await db.scalar(select(Agent).where(Agent.id == agent_id,Agent.organization_id == organization_id))
        if agent is None:
            raise HTTPException(status_code=404,detail="Agent not found")
    if conversation is None:
        conversation = Conversation(id=uuid4(),organization_id=organization_id,
            user_id=user_id,title=message[:100],context_type="research",
            context_document_id=document_id,agent_id=agent_id)
    now = time.time()
    state = {"version":1,"organization_id":str(organization_id),"user_id":str(user_id),
        "project_id":str(project_id) if project_id else None,
        "document_id":str(document_id) if document_id else None,
        "request_hash":identity,"binding":binding,"status":"ready","stage":"ready",
        "started_at":now,"updated_at":now,"elapsed_seconds":0,"attempts":0,
        "quota_reserved":False,"checkpoint":None}
    row = Message(id=job_id,conversation_id=conversation.id,role="user",content=message,
        metadata_={KEY:state})
    db.add(conversation)
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        row = await load_job(db,job_id=job_id,organization_id=organization_id,user_id=user_id)
        if _state(row)["request_hash"] != identity:
            raise _error("research_request_conflict",job_id)
    return row


async def list_jobs(db, *, organization_id, user_id):
    result = await db.execute(select(Message).join(Conversation).where(
        Conversation.organization_id == organization_id, Conversation.user_id == user_id,
        Message.role == "user", Message.metadata_[KEY]["project_id"].as_string().is_not(None))
        .order_by(Message.created_at.desc()).limit(30))
    return [row for row in result.scalars().all()
        if isinstance((row.metadata_ or {}).get(KEY),dict)
        and _state(row).get("project_id") is not None][:30]


async def _validate_evidence(db, evidence, organization_id, user_id, role, policy, job_id,
                             fingerprints=None):
    fingerprints = dict(fingerprints or {})
    for source in evidence:
        try:
            document_id = UUID(source["document_id"])
            chunk_id = UUID(source["chunk_id"]) if source.get("chunk_id") else None
            generation = UUID(source["index_generation"]) if source.get("index_generation") else None
        except (KeyError, TypeError, ValueError, AttributeError):
            raise _error("research_stale",job_id)
        document = await db.scalar(select(Document).where(Document.id == document_id,
            Document.organization_id == organization_id,Document.deleted_at.is_(None))
            .execution_options(populate_existing=True))
        if document is None or not document_is_accessible(document,user_id,role):
            raise _error("research_stale",job_id)
        if chunk_id is not None:
            chunk = await db.scalar(select(DocumentChunk).where(DocumentChunk.id == chunk_id,
                DocumentChunk.document_id == document_id).execution_options(populate_existing=True))
            if chunk is None or chunk.index_generation != generation:
                raise _error("research_stale",job_id)
            content = chunk.content
        else:
            # Preserve existing per-document lexical fallback before indexing.
            chunks = chunk_document(document.content or "",file_type=document.file_type)
            content = next((item["content"] for item in chunks
                if item["index"] == source.get("chunk_index")),None)
        if (document.active_index_generation != generation
            or content != source.get("chunk_content")
            or document.title != source.get("document_title")):
            raise _error("research_stale",job_id)
        content_policy = await effective_document_content_policy(db,document)
        if content_policy != source.get("ai_content_policy","inherit"):
            raise _error("research_stale",job_id)
        require_cloud_export_allowed(content_policy,mode=policy)
        key = f"{document_id}:{chunk_id}:{source.get('chunk_index')}"
        fingerprint = _hash({"version":document.version,"content_hash":document.content_hash,
            "generation":document.active_index_generation,"visibility":document.visibility,
            "allowed_user_ids":sorted(str(v) for v in (document.allowed_user_ids or [])),
            "uploaded_by":document.uploaded_by,"policy":content_policy,"title":document.title})
        if key in fingerprints and fingerprints[key] != fingerprint:
            raise _error("research_stale",job_id)
        fingerprints[key] = fingerprint
    return fingerprints


async def _reserve(db, organization_id):
    subscription = await db.scalar(select(Subscription).where(Subscription.organization_id == organization_id))
    plan = await db.scalar(select(Plan).where(Plan.id == subscription.plan_id)) if subscription else None
    statement = update(OrganizationSettings).where(OrganizationSettings.organization_id == organization_id)
    if plan is not None and plan.ai_call_limit_monthly is not None:
        statement = statement.where(OrganizationSettings.ai_calls_used < plan.ai_call_limit_monthly)
    result = await db.execute(statement.values(ai_calls_used=OrganizationSettings.ai_calls_used+1))
    if result.rowcount != 1:
        raise HTTPException(status_code=429,detail="AI call limit reached for current plan")


async def refund_job(db, state, organization_id):
    """Caller holds the Message row lock; refund and marker share its transaction."""
    if state.get("quota_reserved"):
        await db.execute(update(OrganizationSettings).where(
            OrganizationSettings.organization_id == organization_id,
            OrganizationSettings.ai_calls_used > 0)
            .values(ai_calls_used=OrganizationSettings.ai_calls_used-1))
        state["quota_reserved"] = False


async def prepare_conversation_deletion(db, conversation_id, organization_id, user_id):
    rows = (await db.execute(select(Message).join(Conversation).where(
        Message.conversation_id == conversation_id,Conversation.organization_id == organization_id,
        Conversation.user_id == user_id).with_for_update(of=Message)
        .execution_options(populate_existing=True))).scalars().all()
    for row in rows:
        if KEY not in (row.metadata_ or {}):
            continue
        state = _state(row)
        if state["status"] == "running" and state["lease_expires_at"] > time.time():
            raise _error("research_in_progress",row.id,retryable=True)
        await refund_job(db,state,organization_id)
        _save(row,state)


def _fence(state, owner, job_id):
    if state.get("owner") != owner or state.get("lease_expires_at",0) <= time.time():
        raise _error("research_lease_lost",job_id,retryable=True)


def _response(message):
    return ChatResponse(conversation_id=message.conversation_id,message_id=message.id,
        content=message.content,model=message.model,sources=message.sources or [],
        token_count=message.token_count)


def _assistant(job, result):
    research = {"subquestions":result.subquestions,"insufficient_evidence":result.insufficient_evidence,
        "quality_repaired":result.quality_repaired,"audit_issues":result.audit_issues or []}
    if result.report is not None:
        research.update(schema_version=1,report=result.report,report_hash=research_report_hash(result.report),
            evidence_hashes={s["citation_id"]:hashlib.sha256(s["chunk_content"].encode()).hexdigest()
                for s in result.evidence})
        if result.claim_audit is not None:
            research["claim_audit"] = result.claim_audit
    sources = [SourceReference(**{**s,"chunk_content":s["chunk_content"][:500]}).model_dump()
        for s in cited_evidence(result.content,result.evidence)]
    return Message(id=uuid5(job.id,"approved-answer"),conversation_id=job.conversation_id,
        role="assistant",content=result.content,model=result.model,token_count=result.token_count,
        sources=sources,metadata_={"research":research,"context_provenance":[
            {**s,"chunk_content":s["chunk_content"][:500]} for s in result.evidence]})


async def run_job(db, *, job_id, organization_id, user_id):
    owner = str(uuid4())
    args = dict(job_id=job_id,organization_id=organization_id,user_id=user_id)
    row = await load_job(db,**args,lock=True)
    state = _state(row)
    now = time.time()
    if state["status"] == "running" and state["lease_expires_at"] > now:
        await db.rollback()
        raise _error("research_in_progress",job_id,retryable=True)
    if state["status"] in {"failed","stale"}:
        await db.rollback()
        raise _error("research_"+state["status"],job_id)
    try:
        policy,binding,role,settings = await _context(db,organization_id,user_id,state["project_id"])
        if binding != state["binding"]:
            raise _error("research_stale",job_id)
        state["source_fingerprints"] = await _validate_evidence(db,
            (state.get("checkpoint") or {}).get("evidence",[]),
            organization_id,user_id,role,policy,job_id,state.get("source_fingerprints"))
    except (HTTPException,CloudExportForbidden):
        state.update(status="stale",error_code="research_stale",updated_at=now)
        await refund_job(db,state,organization_id)
        _save(row,state)
        await db.commit()
        raise _error("research_stale",job_id)
    if state["status"] == "completed":
        message = await db.scalar(select(Message).where(Message.id == UUID(state["message_id"])))
        if message is None:
            await db.rollback()
            raise _error("research_stale",job_id)
        response = _response(message)
        await db.commit()
        return response
    if state["attempts"] >= MAX_RUNS:
        await refund_job(db,state,organization_id)
        state.update(status="failed",error_code="research_failed",updated_at=now)
        _save(row,state)
        await db.commit()
        raise _error("research_failed",job_id)
    if not state["quota_reserved"] and settings is not None:
        await _reserve(db,organization_id)
        state["quota_reserved"] = True
    state.update(elapsed_seconds=_elapsed(state,now),status="running",owner=owner,
        run_started_at=now,lease_expires_at=now+LEASE_SECONDS,updated_at=now,
        attempts=state["attempts"]+1,error_code=None)
    checkpoint, query = deepcopy(state["checkpoint"]), row.content
    embedding_key = settings.openai_api_key if settings else None
    document_id = UUID(state["document_id"]) if state["document_id"] else None
    _save(row,state)
    await db.commit()

    async def persist(snapshot):
        current = await load_job(db,**args,lock=True)
        latest = _state(current)
        _fence(latest,owner,job_id)
        current_policy,current_binding,current_role,_ = await _context(
            db,organization_id,user_id,latest["project_id"])
        if current_binding != latest["binding"]:
            raise _error("research_stale",job_id)
        latest["source_fingerprints"] = await _validate_evidence(db,snapshot.get("evidence",[]),
            organization_id,user_id,current_role,current_policy,job_id,latest.get("source_fingerprints"))
        latest.update(checkpoint=deepcopy(snapshot),stage=snapshot["stage"],updated_at=time.time(),
            lease_expires_at=time.time()+LEASE_SECONDS)
        _save(current,latest)
        await db.commit()

    async def retrieve(*retrieval_args, **retrieval_kwargs):
        return await retrieve_evidence(*retrieval_args, **retrieval_kwargs,before_external=db.commit)

    try:
        result = await run_internal_research(db,organization_id=organization_id,user_id=user_id,
            role=role,query=query,execution_policy=policy,api_key=embedding_key,
            document_id=document_id,checkpoint=checkpoint,on_checkpoint=persist,retriever=retrieve)
        current = await load_job(db,**args,lock=True)
        latest = _state(current)
        _fence(latest,owner,job_id)
        current_policy,current_binding,current_role,_ = await _context(
            db,organization_id,user_id,latest["project_id"])
        if current_binding != latest["binding"]:
            raise _error("research_stale",job_id)
        latest["source_fingerprints"] = await _validate_evidence(db,result.evidence,organization_id,
            user_id,current_role,current_policy,job_id,latest.get("source_fingerprints"))
        # Keep only full source snapshots after completion, never raw model drafts.
        assistant = _assistant(current,result)
        db.add(assistant)
        finished = time.time()
        latest.update(elapsed_seconds=_elapsed(latest,finished),status="completed",stage="completed",
            updated_at=finished,message_id=str(assistant.id),owner=None,quota_reserved=False,
            checkpoint={"evidence":deepcopy(result.evidence)})
        _save(current,latest)
        await db.commit()
        return _response(assistant)
    except BaseException as exc:
        await db.rollback()
        try:
            current = await load_job(db,**args,lock=True)
            latest = _state(current)
            _fence(latest,owner,job_id)
        except HTTPException:
            await db.rollback()
            raise _error("research_lease_lost",job_id,retryable=True) from exc
        retryable = isinstance(exc,(AIProviderError,TimeoutError)) or not isinstance(exc,Exception)
        stale = isinstance(exc,(CloudExportForbidden,AIExecutionDisabled,HTTPException))
        status = "retryable" if retryable and latest["attempts"] < MAX_RUNS else "stale" if stale else "failed"
        if status != "retryable":
            await refund_job(db,latest,organization_id)
        latest.update(elapsed_seconds=_elapsed(latest,time.time()),status=status,
            updated_at=time.time(),owner=None,error_code="research_retry_required" if status=="retryable" else "research_"+status)
        _save(current,latest)
        await db.commit()
        if not isinstance(exc,Exception):
            raise
        raise _error(latest["error_code"],job_id,retryable=status=="retryable",
            status=503 if status=="retryable" else 409 if status=="stale" else 502) from exc
