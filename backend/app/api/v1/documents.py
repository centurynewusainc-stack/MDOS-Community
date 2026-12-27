import os
from copy import deepcopy
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value
from uuid import UUID
from app.database import get_db
from app.models.document import Document, DocumentChunk, Folder, DocumentVersion
from app.models.audit import KnowledgeAuditEvent
from app.models.billing import Subscription, Plan
from app.models.user import User
from app.models.organization import OrganizationMember
from app.models.organization_settings import OrganizationSettings
from app.models.ingestion import IngestionJob, ParseArtifact
from app.models.document_relation import DocumentRelation
from app.schemas.document import DocumentResponse, DocumentProcessingState, DocumentAnalysisState, FolderCreate, FolderResponse, DocumentUploadResponse, DocumentCreate, DocumentUpdate, DocumentLockUpdate, DocumentVersionResponse, OrganizePlanResponse, OrganizeApplyRequest, DocumentStructureResponse, DocumentRelationResponse, DocumentRelationReview, DocumentStructureUpgradePlan, DocumentStructureUpgradeRequest, DocumentStructureUpgradeResult
from app.schemas.ingestion import ParseArtifactResponse
from app.core.deps import get_current_user, get_current_membership, require_member
from app.services.document_processor import (
    DocumentProcessingError,
    SUPPORTED_DOCUMENT_EXTENSIONS,
    process_document_artifact,
)
from app.services.duplicate_service import content_hash, detect_duplicates
from app.services.organize_service import (
    OrganizeAccessError,
    OrganizeFolderScopeError,
    OrganizeLockedError,
    OrganizeSourceReadOnlyError,
    OrganizeValidationError,
    apply_organize_groups,
    build_organize_plan,
)
from app.services.document_index import (
    DocumentIndexPromotionConflict,
    capture_document_index_expectation,
    commit_promoted_index,
    promote_document_index,
    refresh_and_commit_document_index,
    refresh_document_index,
    sync_document_access_payload,
)
from app.services.memory_extraction_service import (
    automatic_memory_extraction_enabled,
    document_analysis_state,
    ensure_memory_extraction_job,
    memory_extraction_failure_retryable,
    memory_extraction_job_matches,
    schedule_memory_extraction,
)
from app.services.ai_input_budget import AIInputTooLarge
from app.services.upload_storage import UploadValidationError, store_upload
from app.services.parse_artifacts import record_parse_artifact
from app.services.document_relation_service import RelationAnalysisError, analyze_document_relations, review_document_relation
from app.services.document_structure_upgrade import build_structure_upgrade_plan
from app.services.document_processing import (
    document_processing_state,
    enqueue_document_processing_job,
)
from app.services.ingestion_service import enqueue_ingestion_job, retry_job_fields
from app.services.document_access import (
    can_bypass_document_acl,
    document_access_condition,
    document_is_accessible,
)
from app.services.ai_policy import (
    AIProviderError,
    CloudExportForbidden,
    InvalidFolderScope,
    effective_document_content_policy,
    effective_document_content_policies,
    effective_folder_content_policy,
    load_ai_execution_policy,
)

router = APIRouter(prefix="/documents", tags=["documents"])


async def _schedule_memory_extraction_after_commit(
    db: AsyncSession,
    *,
    document_id: UUID,
    organization_id: UUID,
    user_id: UUID,
) -> None:
    """Commit the durable document before enabling its optional side effect."""

    if not automatic_memory_extraction_enabled():
        return
    await db.commit()
    await schedule_memory_extraction(
        db, document_id, organization_id, user_id
    )


async def _document_response(
    db: AsyncSession,
    document: Document,
    *,
    processing_job=None,
) -> DocumentResponse:
    return DocumentResponse.model_validate(
        {
            **{
                field: getattr(document, field)
                for field in DocumentResponse.model_fields
                if field not in {"effective_ai_content_policy", "processing"}
            },
            "effective_ai_content_policy": await effective_document_content_policy(db, document),
            "processing": document_processing_state(document, processing_job),
        }
    )


async def _document_responses(
    db: AsyncSession,
    documents: list[Document],
) -> list[DocumentResponse]:
    policies = await effective_document_content_policies(db, documents)
    return [
        DocumentResponse.model_validate(
            {
                **{
                field: getattr(document, field)
                for field in DocumentResponse.model_fields
                if field not in {"effective_ai_content_policy", "processing"}
            },
            "effective_ai_content_policy": policies[document.id],
            "processing": document_processing_state(document),
        }
        )
        for document in documents
    ]


def _document_acl(
    org_id: UUID,
    current_user: User,
    membership,
    *,
    document_id: UUID | None = None,
    folder_id: UUID | None = None,
):
    return document_access_condition(
        org_id,
        current_user.id,
        membership.role,
        document_id=document_id,
        folder_id=folder_id,
    )


async def _get_accessible_document(
    db: AsyncSession,
    org_id: UUID,
    current_user: User,
    membership,
    document_id: UUID,
    *,
    include_deleted: bool = False,
    for_update: bool = False,
) -> Document:
    restrictions = [
        Document.id == document_id,
        Document.organization_id == org_id,
        _document_acl(
            org_id,
            current_user,
            membership,
            document_id=document_id,
        ),
    ]
    if not include_deleted:
        restrictions.append(Document.deleted_at.is_(None))
    statement = select(Document).where(*restrictions)
    if for_update:
        statement = statement.with_for_update()
    execute = getattr(db, "execute", None)
    if execute is None:
        document = await db.scalar(statement)
    else:
        result = await execute(statement)
        document = result.scalar_one_or_none()
    if (
        document is None
        or document.id != document_id
        or document.organization_id != org_id
        or not document_is_accessible(
            document,
            current_user.id,
            membership.role,
        )
    ):
        raise HTTPException(status_code=404, detail="Document not found")
    return document


def _is_locked(doc: Document) -> bool:
    return bool((doc.tags or {}).get("locked"))


def _locked_error() -> HTTPException:
    return HTTPException(status_code=423, detail="该文档已锁定，解锁后才能修改")


def _is_source_read_only(doc: Document) -> bool:
    return bool((doc.tags or {}).get("source_read_only"))


def _source_read_only_error() -> HTTPException:
    return HTTPException(status_code=409, detail="该文档由本地只读数据源同步；请修改源文件后重新同步")


def _audit(db: AsyncSession, doc: Document, actor_id: UUID, action: str, detail: str, payload: dict | None = None):
    """Keep an append-only, compact activity trail; document versions hold full content rollback."""
    db.add(KnowledgeAuditEvent(
        organization_id=doc.organization_id,
        document_id=doc.id,
        actor_id=actor_id,
        action=action,
        detail=detail,
        payload=payload,
    ))


_DOCUMENT_MUTATION_FIELDS = (
    "folder_id",
    "visibility",
    "allowed_user_ids",
    "ai_content_policy",
    "title",
    "file_size",
    "content",
    "content_hash",
    "summary",
    "tags",
    "chunk_count",
    "is_processed",
    "active_index_generation",
    "version",
    "deleted_at",
    "deleted_by",
    "deletion_reason",
    "merged_into_id",
    "updated_at",
)


async def _validated_document_acl(
    db: AsyncSession,
    organization_id: UUID,
    visibility: str,
    allowed_user_ids: list[UUID],
) -> tuple[str, list[str]]:
    if visibility == "organization":
        return visibility, []
    unique_ids = list(dict.fromkeys(allowed_user_ids))
    if not unique_ids:
        return visibility, []
    member_ids = set((await db.scalars(
        select(OrganizationMember.user_id).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id.in_(unique_ids),
        )
    )).all())
    if member_ids != set(unique_ids):
        raise HTTPException(status_code=422, detail="授权用户必须属于当前组织")
    return visibility, [str(user_id) for user_id in unique_ids]


def _snapshot_document_mutation(doc: Document) -> dict:
    return {
        field: deepcopy(getattr(doc, field))
        for field in _DOCUMENT_MUTATION_FIELDS
    }


async def _rollback_document_mutation(
    db: AsyncSession,
    doc: Document,
    snapshot: dict,
) -> None:
    """Discard pending versions/audits/chunks and restore the loaded ORM row."""
    await db.rollback()
    for field, value in snapshot.items():
        set_committed_value(doc, field, deepcopy(value))


async def _embedding_key(db: AsyncSession, org_id: UUID) -> str | None:
    result = await db.execute(
        select(OrganizationSettings).where(OrganizationSettings.organization_id == org_id)
    )
    org_settings = result.scalar_one_or_none()
    return org_settings.openai_api_key if org_settings and org_settings.openai_api_key else None


async def _check_document_limit(db: AsyncSession, org_id: UUID):
    sub_result = await db.execute(select(Subscription).where(Subscription.organization_id == org_id))
    subscription = sub_result.scalar_one_or_none()
    if not subscription:
        return
    plan_result = await db.execute(select(Plan).where(Plan.id == subscription.plan_id))
    plan = plan_result.scalar_one_or_none()
    if not plan or not plan.document_limit:
        return
    doc_count_result = await db.execute(
        select(func.count(Document.id)).where(Document.organization_id == org_id)
    )
    current_docs = doc_count_result.scalar() or 0
    if current_docs >= plan.document_limit:
        raise HTTPException(status_code=403, detail="Document limit reached for current plan")


async def _document_structure_response(
    db: AsyncSession,
    document: Document,
) -> DocumentStructureResponse:
    chunk_result = await db.execute(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
        .order_by(DocumentChunk.chunk_index)
    )
    chunks = list(chunk_result.scalars().all())
    latest_metadata = (chunks[0].metadata_ or {}) if chunks else {}
    schema_current = bool(chunks) and all(
        (chunk.metadata_ or {}).get("chunk_schema_version") == "2" for chunk in chunks
    )
    status = "ready" if schema_current else ("legacy" if chunks else "empty")
    return DocumentStructureResponse(
        document_id=document.id,
        status=status,
        chunk_count=len(chunks),
        total_tokens=sum(chunk.token_count for chunk in chunks),
        parser_name=latest_metadata.get("parser_name"),
        parser_version=latest_metadata.get("parser_version"),
        parse_quality_score=latest_metadata.get("parse_quality_score"),
        parse_warnings=latest_metadata.get("parse_warnings", []),
        embedding_provider=latest_metadata.get("embedding_provider"),
        embedding_model=latest_metadata.get("embedding_model"),
        chunks=[
            {
                "id": chunk.id,
                "index": chunk.chunk_index,
                "heading": (chunk.metadata_ or {}).get("heading", ""),
                "heading_path": (chunk.metadata_ or {}).get("heading_path", []),
                "line_start": (chunk.metadata_ or {}).get("line_start"),
                "line_end": (chunk.metadata_ or {}).get("line_end"),
                "block_types": (chunk.metadata_ or {}).get("block_types", []),
                "token_count": chunk.token_count,
                "content_preview": chunk.content[:180],
            }
            for chunk in chunks
        ],
    )


async def _document_relations_response(
    db: AsyncSession,
    document: Document,
    current_user: User,
    membership,
) -> list[DocumentRelationResponse]:
    relations = list((await db.scalars(
        select(DocumentRelation)
        .where(
            DocumentRelation.organization_id == document.organization_id,
            or_(
                DocumentRelation.source_document_id == document.id,
                DocumentRelation.target_document_id == document.id,
            ),
        )
        .order_by(DocumentRelation.updated_at.desc())
    )).all())
    related_ids = {
        relation.target_document_id if relation.source_document_id == document.id else relation.source_document_id
        for relation in relations
    }
    related_docs = {}
    if related_ids:
        related_docs = {
            row.id: row for row in (await db.scalars(
                select(Document).where(
                    Document.id.in_(related_ids),
                    document_access_condition(
                        document.organization_id,
                        current_user.id,
                        membership.role,
                    ),
                    Document.deleted_at.is_(None),
                )
            )).all()
        }
    responses: list[DocumentRelationResponse] = []
    for relation in relations:
        related_id = relation.target_document_id if relation.source_document_id == document.id else relation.source_document_id
        related = related_docs.get(related_id)
        if related is None:
            continue
        source_version = document.version if relation.source_document_id == document.id else related.version
        target_version = related.version if relation.target_document_id == related.id else document.version
        responses.append(DocumentRelationResponse(
            id=relation.id,
            document_id=document.id,
            related_document_id=related.id,
            related_document_title=related.title,
            relation_type=relation.relation_type,
            confidence=relation.confidence,
            summary=relation.summary,
            evidence=relation.evidence or [],
            status=relation.status,
            stale=relation.source_version != source_version or relation.target_version != target_version,
            analysis_model=relation.analysis_model,
            source_version=relation.source_version,
            target_version=relation.target_version,
            reviewed_by=relation.reviewed_by,
            reviewed_at=relation.reviewed_at,
            created_at=relation.created_at,
            updated_at=relation.updated_at,
        ))
    return responses


@router.get("/folders", response_model=list[FolderResponse])
async def list_folders(
    org_id: UUID = Query(...),
    parent_id: UUID | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    query = select(Folder).where(Folder.organization_id == org_id)
    if parent_id:
        query = query.where(Folder.parent_id == parent_id)
    else:
        query = query.where(Folder.parent_id.is_(None))

    result = await db.execute(query.order_by(Folder.sort_order))
    folders = result.scalars().all()
    return [FolderResponse.model_validate(f) for f in folders]


@router.post("/folders", response_model=FolderResponse, status_code=201)
async def create_folder(
    data: FolderCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    folder = Folder(
        organization_id=org_id,
        parent_id=data.parent_id,
        name=data.name,
        icon=data.icon,
    )
    db.add(folder)
    await db.flush()
    return FolderResponse.model_validate(folder)


@router.get("", response_model=list[DocumentResponse])
async def list_documents(
    org_id: UUID = Query(...),
    folder_id: UUID | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    query = select(Document).where(
        _document_acl(org_id, current_user, membership, folder_id=folder_id),
        Document.deleted_at.is_(None),
    )
    if folder_id:
        query = query.where(Document.folder_id == folder_id)

    result = await db.execute(query.order_by(Document.created_at.desc()))
    docs = result.scalars().all()
    return await _document_responses(db, docs)


@router.post("", response_model=DocumentResponse, status_code=201)
async def create_document(
    data: DocumentCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    await _check_document_limit(db, org_id)
    visibility, allowed_user_ids = await _validated_document_acl(
        db,
        org_id,
        data.visibility,
        data.allowed_user_ids,
    )
    try:
        await effective_folder_content_policy(
            db,
            org_id,
            data.folder_id,
        )
    except InvalidFolderScope as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    resolved_folder_id = data.folder_id
    resolved_tags = data.tags or {
        "category": "待分类",
        "labels": [],
        "suggested_folder": "",
        "confidence": "0.0",
        "confirmed": False,
    }

    doc = Document(
        organization_id=org_id,
        folder_id=resolved_folder_id,
        uploaded_by=current_user.id,
        visibility=visibility,
        allowed_user_ids=allowed_user_ids,
        title=data.title,
        file_type=data.file_type,
        file_size=len(data.content.encode("utf-8")),
        content=data.content,
        content_hash=content_hash(data.content or ""),
        summary=None,
        tags=resolved_tags,
        is_processed=not bool(data.content),
    )
    db.add(doc)
    await db.flush()
    document_id = doc.id
    processing_job = None
    if doc.content:
        processing_job = await enqueue_document_processing_job(
            db,
            document=doc,
            organization_id=org_id,
            requested_by=current_user.id,
            operation="index",
            preserve_folder=data.folder_id is not None,
            preserve_tags=data.tags is not None,
        )
    processing_job_id = processing_job.id if processing_job is not None else None
    await db.commit()
    await db.refresh(doc)
    if processing_job is not None:
        await db.refresh(processing_job)
    if processing_job_id is not None:
        enqueue_ingestion_job(processing_job_id)
    return await _document_response(db, doc, processing_job=processing_job)


@router.put("/{doc_id}", response_model=DocumentResponse)
async def update_document(
    doc_id: UUID,
    data: DocumentUpdate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    doc = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
        for_update=True,
    )
    if _is_locked(doc):
        raise _locked_error()
    if _is_source_read_only(doc) and (data.content is not None or data.title is not None):
        raise _source_read_only_error()
    acl_changed = data.visibility is not None or data.allowed_user_ids is not None
    if acl_changed and not (
        doc.uploaded_by == current_user.id
        or can_bypass_document_acl(membership.role)
    ):
        raise HTTPException(status_code=403, detail="只有上传者或组织管理员可以修改文档权限")
    if acl_changed:
        visibility, allowed_user_ids = await _validated_document_acl(
            db,
            org_id,
            data.visibility if data.visibility is not None else doc.visibility,
            data.allowed_user_ids
            if data.allowed_user_ids is not None
            else [UUID(str(user_id)) for user_id in (doc.allowed_user_ids or [])],
        )
    if data.folder_id is not None:
        try:
            await effective_folder_content_policy(db, org_id, data.folder_id)
        except InvalidFolderScope as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    mutation_snapshot = _snapshot_document_mutation(doc)
    content_changed = data.content is not None and data.content != (doc.content or "")
    title_changed = data.title is not None and data.title != doc.title
    if content_changed or title_changed:
        db.add(DocumentVersion(
            document_id=doc.id,
            version=doc.version,
            title=doc.title,
            content=doc.content,
            file_size=doc.file_size,
            created_by=current_user.id,
            note="编辑前快照",
        ))

    if data.title is not None:
        doc.title = data.title
    if data.content is not None:
        doc.content = data.content
        doc.content_hash = content_hash(data.content or "")
        doc.file_size = len(data.content.encode("utf-8"))
        doc.version += 1
    elif title_changed:
        doc.version += 1
    if data.folder_id is not None:
        doc.folder_id = data.folder_id
        if doc.tags:
            doc.tags["confirmed"] = True
    if data.tags is not None:
        doc.tags = data.tags
        if doc.tags is not None and "confirmed" not in doc.tags:
            doc.tags["confirmed"] = True
    if data.summary is not None:
        doc.summary = data.summary
    if data.ai_content_policy is not None:
        doc.ai_content_policy = data.ai_content_policy
    if acl_changed:
        doc.visibility = visibility
        doc.allowed_user_ids = allowed_user_ids

    _audit(
        db,
        doc,
        current_user.id,
        "document.updated",
        "更新文档内容、标题、分类或 AI 数据边界",
        {"version": doc.version},
    )
    processing_job = None
    if data.content is not None or title_changed:
        doc.is_processed = False
        await db.flush()
        processing_job = await enqueue_document_processing_job(
            db,
            document=doc,
            organization_id=org_id,
            requested_by=current_user.id,
            operation="index",
            preserve_folder=data.folder_id is not None,
            preserve_tags=data.tags is not None,
            preserve_summary=data.summary is not None,
        )
        processing_job_id = processing_job.id
        await db.commit()
    else:
        await db.flush()
        if acl_changed:
            try:
                await sync_document_access_payload(doc)
                await db.commit()
            except Exception as exc:
                await _rollback_document_mutation(db, doc, mutation_snapshot)
                raise HTTPException(
                    status_code=503,
                    detail="文档权限索引同步失败，请稍后重试",
                ) from exc
    await db.refresh(doc)
    if processing_job is not None:
        await db.refresh(processing_job)
        enqueue_ingestion_job(processing_job_id)
    return await _document_response(db, doc, processing_job=processing_job)


@router.post("/{doc_id}/lock", response_model=DocumentResponse)
async def set_document_lock(
    doc_id: UUID,
    data: DocumentLockUpdate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    doc = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
        for_update=True,
    )
    doc.tags = {**(doc.tags or {}), "locked": data.locked}
    _audit(db, doc, current_user.id, "document.locked" if data.locked else "document.unlocked", "锁定文档" if data.locked else "解锁文档")
    await db.flush()
    await db.refresh(doc)
    return await _document_response(db, doc)


@router.get("/reviews/pending")
async def list_pending_reviews(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    """One review queue: documents whose AI category/tag still needs a human decision."""
    result = await db.execute(select(Document).where(
        _document_acl(org_id, current_user, membership),
        Document.deleted_at.is_(None),
    ).order_by(Document.updated_at.desc()))
    docs = [doc for doc in result.scalars().all() if not (doc.tags or {}).get("confirmed")]
    return {"items": [{
        "id": str(doc.id), "title": doc.title, "category": (doc.tags or {}).get("category", "团队知识"),
        "labels": (doc.tags or {}).get("labels", []), "updated_at": doc.updated_at,
    } for doc in docs]}


@router.post("/reviews/confirm-all")
async def confirm_all_pending_reviews(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """Confirm the current accessible review queue without changing AI suggestions."""
    result = await db.execute(
        select(Document)
        .where(
            _document_acl(org_id, current_user, membership),
            Document.deleted_at.is_(None),
        )
        .order_by(Document.id)
        .with_for_update()
    )
    pending = [
        document
        for document in result.scalars().all()
        if not (document.tags or {}).get("confirmed")
    ]
    confirmed = 0
    skipped_locked = 0
    for document in pending:
        if _is_locked(document):
            skipped_locked += 1
            continue
        document.tags = {
            **(document.tags or {}),
            "confirmed": True,
            "confirmation_source": "human",
        }
        _audit(
            db,
            document,
            current_user.id,
            "document.classification_confirmed",
            "批量确认 AI 分类与标签",
        )
        confirmed += 1
    await db.flush()
    return {
        "requested": len(pending),
        "confirmed": confirmed,
        "skipped_locked": skipped_locked,
    }


@router.get("/audit")
async def list_knowledge_audit(
    org_id: UUID = Query(...),
    limit: int = Query(30, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    result = await db.execute(select(KnowledgeAuditEvent).where(KnowledgeAuditEvent.organization_id == org_id).order_by(KnowledgeAuditEvent.created_at.desc()).limit(limit))
    return {"items": [{"id": str(e.id), "document_id": str(e.document_id) if e.document_id else None, "action": e.action, "detail": e.detail, "payload": e.payload, "created_at": e.created_at} for e in result.scalars().all()]}


_active_organize_runs: set[tuple[UUID, UUID]] = set()


@router.post("/organize/stream")
async def organize_with_progress(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """Auto-classify eligible documents, then preview titles/merges; never apply content."""
    from app.services.organize_stream import run_organize, stream_events
    actor_id, role = current_user.id, membership.role
    key = (org_id, actor_id)
    if key in _active_organize_runs:
        raise HTTPException(status_code=409, detail="已有整理正在运行，请查看原进度窗口")
    await db.rollback()
    # No await between check/add: prevent parallel clicks in this local worker.
    if key in _active_organize_runs:
        raise HTTPException(status_code=409, detail="已有整理正在运行，请查看原进度窗口")
    _active_organize_runs.add(key)

    async def events():
        try:
            async for event in stream_events(lambda emit: run_organize(org_id, actor_id, role, emit)):
                yield event
        finally:
            _active_organize_runs.discard(key)

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/organize", response_model=OrganizePlanResponse)
async def preview_organize(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """AI 一键整理：扫描重复文档，产出合并 + 分类 + 备注计划（不落库，仅预览）。"""
    try:
        return await build_organize_plan(
            db,
            org_id,
            current_user.id,
            membership.role,
        )
    except AIProviderError as exc:
        raise HTTPException(status_code=502, detail="AI provider request failed") from exc


@router.post("/organize/apply")
async def apply_organize(
    data: OrganizeApplyRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """执行一键整理：合并确认的文档组（更新母版内容/分类/备注，删除重复文档）。"""
    try:
        folder_result = await db.execute(
            select(Folder)
            .where(Folder.organization_id == org_id)
            .order_by(Folder.sort_order)
        )
        folders = [
            {"id": str(folder.id), "name": folder.name}
            for folder in folder_result.scalars().all()
        ]
        return await apply_organize_groups(
            db,
            org_id,
            [group.model_dump() for group in data.groups],
            current_user.id,
            membership.role,
            folders,
        )
    except (OrganizeAccessError, OrganizeFolderScopeError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizeLockedError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc
    except OrganizeSourceReadOnlyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OrganizeValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except DocumentIndexPromotionConflict as exc:
        raise HTTPException(status_code=409, detail="文档在索引期间已被更新，请重试") from exc
    except CloudExportForbidden as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AIProviderError as exc:
        raise HTTPException(status_code=502, detail="AI provider request failed") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="文档整理失败，未应用任何更改") from exc


@router.post("/upload", response_model=DocumentUploadResponse, status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    org_id: UUID = Query(...),
    folder_id: UUID | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member),
):
    await _check_document_limit(db, org_id)
    safe_filename = os.path.basename(file.filename or "Untitled")
    ext = os.path.splitext(safe_filename)[1].lower()
    if ext not in SUPPORTED_DOCUMENT_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"File type {ext} not supported")

    try:
        await effective_folder_content_policy(
            db,
            org_id,
            folder_id,
        )
    except InvalidFolderScope as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    file_path: str | None = None
    try:
        file_path, file_size = await store_upload(file, str(org_id), ext)
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail="文件保存失败") from exc

    try:
        doc = Document(
            organization_id=org_id,
            folder_id=folder_id,
            uploaded_by=current_user.id,
            title=safe_filename,
            file_type=ext[1:],
            file_size=file_size,
            file_path=file_path,
            content=None,
            content_hash=None,
            summary=None,
            tags={
                "category": "待处理",
                "labels": [],
                "suggested_folder": "",
                "confidence": "0.0",
                "confirmed": False,
            },
            is_processed=False,
        )
        db.add(doc)
        await db.flush()
        processing_job = await enqueue_document_processing_job(
            db,
            document=doc,
            organization_id=org_id,
            requested_by=current_user.id,
            operation="parse_and_index",
            preserve_folder=folder_id is not None,
        )
        processing_job.result = {
            **(processing_job.result or {}),
            "source_extension": ext,
            "source_mime_type": file.content_type,
        }
        processing_job_id = processing_job.id
        await db.commit()
        await db.refresh(doc)
        await db.refresh(processing_job)
    except Exception as exc:
        await db.rollback()
        if file_path:
            try:
                os.remove(file_path)
            except OSError:
                pass
        raise HTTPException(status_code=500, detail="文档上传记录保存失败") from exc

    enqueue_ingestion_job(processing_job_id)
    return DocumentUploadResponse(
        id=doc.id,
        title=doc.title,
        file_type=doc.file_type,
        file_size=doc.file_size,
        message="文件已保存，正在解析并建立索引",
        processing=document_processing_state(doc, processing_job),
    )


async def _latest_document_processing_job(
    db: AsyncSession,
    *,
    organization_id: UUID,
    document_id: UUID,
) -> IngestionJob | None:
    return (
        await db.execute(
            select(IngestionJob)
            .where(
                IngestionJob.organization_id == organization_id,
                IngestionJob.document_id == document_id,
                IngestionJob.job_kind == "document_process",
            )
            .order_by(IngestionJob.created_at.desc(), IngestionJob.attempt.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _latest_memory_extraction_job(
    db: AsyncSession,
    *,
    organization_id: UUID,
    document_id: UUID,
) -> IngestionJob | None:
    return (
        await db.execute(
            select(IngestionJob)
            .where(
                IngestionJob.organization_id == organization_id,
                IngestionJob.document_id == document_id,
                IngestionJob.job_kind == "memory_extract",
            )
            .order_by(IngestionJob.created_at.desc(), IngestionJob.attempt.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


@router.get("/{doc_id}/processing", response_model=DocumentProcessingState)
async def get_document_processing(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    doc = await _get_accessible_document(db, org_id, current_user, membership, doc_id)
    job = await _latest_document_processing_job(
        db,
        organization_id=org_id,
        document_id=doc.id,
    )
    return document_processing_state(doc, job)


@router.post("/{doc_id}/processing/retry", response_model=DocumentProcessingState)
async def retry_document_processing(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    doc = await _get_accessible_document(db, org_id, current_user, membership, doc_id)
    previous = await _latest_document_processing_job(
        db,
        organization_id=org_id,
        document_id=doc.id,
    )
    if previous is None or previous.status != "failed":
        raise HTTPException(status_code=409, detail="当前文档没有可重试的失败任务")
    if previous.attempt >= previous.max_attempts:
        raise HTTPException(status_code=409, detail="文档处理已达到最大重试次数")
    retry = IngestionJob(**retry_job_fields(previous=previous))
    db.add(retry)
    await db.flush()
    retry_id = retry.id
    await db.commit()
    await db.refresh(retry)
    enqueue_ingestion_job(retry_id)
    return document_processing_state(doc, retry)


@router.get("/{doc_id}/analysis", response_model=DocumentAnalysisState)
async def get_document_analysis(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    doc = await _get_accessible_document(db, org_id, current_user, membership, doc_id)
    job = await _latest_memory_extraction_job(
        db,
        organization_id=org_id,
        document_id=doc.id,
    )
    return document_analysis_state(doc, job)


@router.post("/{doc_id}/analysis/retry", response_model=DocumentAnalysisState)
async def retry_document_analysis(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    doc = await _get_accessible_document(db, org_id, current_user, membership, doc_id)
    previous = await _latest_memory_extraction_job(
        db,
        organization_id=org_id,
        document_id=doc.id,
    )
    if previous is None or previous.status != "failed":
        raise HTTPException(status_code=409, detail="当前文档没有可重试的分析任务")
    same_snapshot = memory_extraction_job_matches(doc, previous)
    if (
        same_snapshot
        and not memory_extraction_failure_retryable(previous)
    ):
        error_code = str((previous.result or {}).get("error_code") or "")
        if error_code == "analysis_input_too_large":
            raise HTTPException(status_code=409, detail=str(AIInputTooLarge()))
        if previous.attempt >= previous.max_attempts:
            raise HTTPException(status_code=409, detail="文档分析已达到最大重试次数")
        raise HTTPException(status_code=409, detail="当前分析失败不可重试，请修改文档后重新分析")
    if not automatic_memory_extraction_enabled():
        raise HTTPException(status_code=409, detail="文档记忆分析当前未启用")

    retry, created = await ensure_memory_extraction_job(
        db,
        document=doc,
        organization_id=org_id,
        requested_by=current_user.id,
    )
    if created and same_snapshot:
        identity = retry_job_fields(previous=previous)
        retry.retry_of_id = identity["retry_of_id"]
        retry.root_job_id = identity["root_job_id"]
        retry.attempt = identity["attempt"]
        retry.max_attempts = previous.max_attempts
    await db.commit()
    await db.refresh(retry)
    if retry.status == "queued":
        enqueue_ingestion_job(retry.id)
    return document_analysis_state(doc, retry)


@router.get("/trash", response_model=list[DocumentResponse])
async def list_deleted_documents(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    result = await db.execute(
        select(Document)
        .where(
            _document_acl(org_id, current_user, membership),
            Document.deleted_at.is_not(None),
        )
        .order_by(Document.deleted_at.desc())
    )
    return await _document_responses(db, list(result.scalars().all()))


@router.get("/structure-upgrade/plan", response_model=DocumentStructureUpgradePlan)
async def get_structure_upgrade_plan(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    """Preview legacy/empty document indexes without changing data."""
    return await build_structure_upgrade_plan(
        db,
        org_id,
        access_condition=_document_acl(org_id, current_user, membership),
    )


@router.post("/structure-upgrade/apply", response_model=DocumentStructureUpgradeResult)
async def apply_structure_upgrade(
    data: DocumentStructureUpgradeRequest,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    """Upgrade only explicitly selected documents after a human reviewed the plan."""
    requested_ids = list(dict.fromkeys(data.document_ids))
    access_condition = _document_acl(org_id, current_user, membership)
    before_plan = await build_structure_upgrade_plan(
        db,
        org_id,
        access_condition=access_condition,
    )
    before_by_id = {item["document_id"]: item for item in before_plan["items"]}
    upgraded_ids: list[UUID] = []
    skipped: list[dict] = []
    failed: list[dict] = []
    embedding_key: str | None = None
    embedding_key_loaded = False

    for document_id in requested_ids:
        try:
            document = await _get_accessible_document(
                db,
                org_id,
                current_user,
                membership,
                document_id,
            )
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            skipped.append({
                "document_id": str(document_id),
                "reason": "文档不存在、已删除或无权访问",
            })
            continue
        if _is_locked(document):
            skipped.append({
                "document_id": str(document_id),
                "title": document.title,
                "reason": _locked_error().detail,
            })
            continue
        if _is_source_read_only(document):
            skipped.append({
                "document_id": str(document_id),
                "title": document.title,
                "reason": _source_read_only_error().detail,
            })
            continue
        item = before_by_id.get(document_id)
        if item and item["status"] == "ready":
            skipped.append({"document_id": str(document_id), "title": document.title, "reason": "已经是最新结构"})
            continue
        document_title = document.title
        try:
            if not embedding_key_loaded:
                embedding_key = await _embedding_key(db, org_id)
                embedding_key_loaded = True
            expected = capture_document_index_expectation(document)
            staged = await refresh_document_index(
                db, document, expected=expected, api_key=embedding_key
            )
            await promote_document_index(db, document, staged)
            _audit(
                db,
                document,
                current_user.id,
                "document.structure_upgraded",
                "批量升级文档结构与知识索引",
                {
                    "previous_status": item["status"] if item else "unknown",
                    "chunk_count": staged.chunk_count,
                    "provenance": item["provenance_after_upgrade"] if item else "legacy_content",
                },
            )
            await commit_promoted_index(db, staged)
            upgraded_ids.append(document.id)
        except Exception as exc:
            await db.rollback()
            failed.append({
                "document_id": str(document_id),
                "title": document_title,
                "reason": f"索引升级失败（{type(exc).__name__}）",
            })

    final_plan = await build_structure_upgrade_plan(
        db,
        org_id,
        access_condition=access_condition,
    )
    final_by_id = {item["document_id"]: item for item in final_plan["items"]}
    return {
        "upgraded": [final_by_id[document_id] for document_id in upgraded_ids if document_id in final_by_id],
        "skipped": skipped,
        "failed": failed,
        "plan": final_plan,
    }


@router.get("/{doc_id}", response_model=DocumentResponse)
async def get_document(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    doc = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
    )
    return await _document_response(db, doc)


@router.get("/{doc_id}/versions", response_model=list[DocumentVersionResponse])
async def list_document_versions(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
    )

    version_result = await db.execute(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == doc_id)
        .order_by(DocumentVersion.version.desc())
        .limit(100)
    )
    versions = version_result.scalars().all()
    return [DocumentVersionResponse.model_validate(v) for v in versions]


@router.get("/{doc_id}/parse-artifacts", response_model=list[ParseArtifactResponse])
async def list_document_parse_artifacts(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
    )
    result = await db.execute(
        select(ParseArtifact)
        .where(
            ParseArtifact.organization_id == org_id,
            ParseArtifact.document_id == doc_id,
        )
        .order_by(ParseArtifact.created_at.desc())
    )
    return [ParseArtifactResponse.model_validate(item) for item in result.scalars().all()]


@router.get("/{doc_id}/structure", response_model=DocumentStructureResponse)
async def get_document_structure(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    document = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
    )
    return await _document_structure_response(db, document)


@router.post("/{doc_id}/structure/rebuild", response_model=DocumentStructureResponse)
async def rebuild_document_structure(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    document = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
    )
    if _is_locked(document):
        raise _locked_error()
    if _is_source_read_only(document):
        raise _source_read_only_error()
    expected = capture_document_index_expectation(document)
    staged = await refresh_document_index(
        db,
        document,
        expected=expected,
        api_key=await _embedding_key(db, org_id),
    )
    await promote_document_index(db, document, staged)
    _audit(
        db,
        document,
        current_user.id,
        "document.structure_rebuilt",
        "重建文档结构与知识索引",
        {"chunk_count": staged.chunk_count},
    )
    await commit_promoted_index(db, staged)
    return await _document_structure_response(db, document)


@router.get("/{doc_id}/relations", response_model=list[DocumentRelationResponse])
async def list_document_relations(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(get_current_membership),
):
    document = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
    )
    return await _document_relations_response(db, document, current_user, membership)


@router.post("/{doc_id}/relations/analyze", response_model=list[DocumentRelationResponse])
async def analyze_relations(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    document = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
    )
    try:
        findings = await analyze_document_relations(
            db,
            document,
            current_user.id,
            role=membership.role,
        )
    except RelationAnalysisError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(
        db,
        document,
        current_user.id,
        "document.relations_analyzed",
        "分析跨文档知识关系",
        {"finding_count": len(findings)},
    )
    await db.flush()
    return await _document_relations_response(db, document, current_user, membership)


@router.patch("/{doc_id}/relations/{relation_id}", response_model=DocumentRelationResponse)
async def review_relation(
    doc_id: UUID,
    relation_id: UUID,
    data: DocumentRelationReview,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    document = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
    )
    relation = await db.scalar(select(DocumentRelation).where(
        DocumentRelation.id == relation_id,
        DocumentRelation.organization_id == org_id,
        or_(
            DocumentRelation.source_document_id == doc_id,
            DocumentRelation.target_document_id == doc_id,
        ),
    ))
    if not relation:
        raise HTTPException(status_code=404, detail="Document relation not found")
    current = next(
        (
            item
            for item in await _document_relations_response(
                db, document, current_user, membership
            )
            if item.id == relation.id
        ),
        None,
    )
    if current is None:
        raise HTTPException(status_code=404, detail="Related document not found")
    if current.stale:
        raise HTTPException(status_code=409, detail="文档内容已变化，请重新分析后再审核")
    await review_document_relation(db, relation, data.status, current_user.id)
    _audit(
        db,
        document,
        current_user.id,
        f"document.relation_{data.status}",
        "确认文档关系" if data.status == "confirmed" else "忽略文档关系",
        {
            "relation_id": str(relation.id),
            "related_document_id": str(current.related_document_id),
            "relation_type": relation.relation_type,
        },
    )
    await db.flush()
    return next(
        item
        for item in await _document_relations_response(
            db, document, current_user, membership
        )
        if item.id == relation.id
    )


@router.post("/{doc_id}/versions/{version_id}/restore", response_model=DocumentResponse)
async def restore_document_version(
    doc_id: UUID,
    version_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    doc = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
    )
    if _is_locked(doc):
        raise _locked_error()
    if _is_source_read_only(doc):
        raise _source_read_only_error()

    version_result = await db.execute(
        select(DocumentVersion).where(DocumentVersion.id == version_id, DocumentVersion.document_id == doc_id)
    )
    version = version_result.scalar_one_or_none()
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")
    index_expected = capture_document_index_expectation(doc)
    embedding_key = await _embedding_key(db, org_id)
    mutation_snapshot = _snapshot_document_mutation(doc)

    # Snapshot current state before restoring so the restore itself is recoverable
    db.add(DocumentVersion(
        document_id=doc.id,
        version=doc.version,
        title=doc.title,
        content=doc.content,
        file_size=doc.file_size,
        created_by=current_user.id,
        note=f"恢复自 v{version.version}",
    ))

    doc.title = version.title
    doc.content = version.content
    doc.content_hash = content_hash(version.content or "")
    doc.file_size = version.file_size or 0
    doc.version += 1
    _audit(db, doc, current_user.id, "document.restored", f"恢复至版本 v{version.version}", {"from_version": version.version})

    try:
        await refresh_and_commit_document_index(
            db,
            doc,
            expected=index_expected,
            api_key=embedding_key,
        )
    except DocumentIndexPromotionConflict as exc:
        await _rollback_document_mutation(db, doc, mutation_snapshot)
        raise HTTPException(status_code=409, detail="文档在索引期间已被更新，请重试") from exc
    except AIProviderError as exc:
        await _rollback_document_mutation(db, doc, mutation_snapshot)
        raise HTTPException(status_code=502, detail="AI provider request failed") from exc
    except Exception as exc:
        await _rollback_document_mutation(db, doc, mutation_snapshot)
        raise HTTPException(status_code=500, detail="文档索引失败") from exc

    await db.refresh(doc)
    return await _document_response(db, doc)


@router.delete("/{doc_id}", status_code=204)
async def delete_document(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    doc = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
    )
    if _is_locked(doc):
        raise _locked_error()
    _audit(db, doc, current_user.id, "document.deleted", "删除文档", {"title": doc.title, "version": doc.version})

    # Soft deletion keeps content and uploaded files recoverable; only remove
    # the vector representation so deleted documents cannot enter AI context.
    try:
        from app.services.rag_service import delete_document as rag_delete_document
        rag_delete_document(str(doc_id))
    except Exception as e:
        print(f"RAG cleanup failed: {e}")
    doc.deleted_at = datetime.now(timezone.utc)
    doc.deleted_by = current_user.id
    doc.deletion_reason = "用户删除"


@router.post("/{doc_id}/restore-deleted", response_model=DocumentResponse)
async def restore_deleted_document(
    doc_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership=Depends(require_member),
):
    doc = await _get_accessible_document(
        db,
        org_id,
        current_user,
        membership,
        doc_id,
        include_deleted=True,
    )
    if doc.deleted_at is None:
        raise HTTPException(status_code=409, detail="文档不在回收站")
    index_expected = capture_document_index_expectation(doc)
    embedding_key = await _embedding_key(db, org_id)
    mutation_snapshot = _snapshot_document_mutation(doc)
    doc.deleted_at = None
    doc.deleted_by = None
    doc.deletion_reason = None
    doc.merged_into_id = None
    _audit(db, doc, current_user.id, "document.recovered", "从回收站恢复文档")
    try:
        await refresh_and_commit_document_index(
            db,
            doc,
            expected=index_expected,
            api_key=embedding_key,
        )
    except DocumentIndexPromotionConflict as exc:
        await _rollback_document_mutation(db, doc, mutation_snapshot)
        raise HTTPException(status_code=409, detail="文档在索引期间已被更新，请重试") from exc
    except AIProviderError as exc:
        await _rollback_document_mutation(db, doc, mutation_snapshot)
        raise HTTPException(status_code=502, detail="AI provider request failed") from exc
    except Exception as exc:
        await _rollback_document_mutation(db, doc, mutation_snapshot)
        raise HTTPException(status_code=500, detail="文档索引失败") from exc
    await db.refresh(doc)
    return await _document_response(db, doc)
