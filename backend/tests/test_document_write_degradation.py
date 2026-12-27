from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.api.v1.documents import create_document, update_document
from app.models.document import Document
from app.schemas.document import DocumentCreate, DocumentUpdate


class _Rows:
    def scalars(self):
        return self

    def all(self):
        return []


class _WriteDB:
    def __init__(self):
        self.added = []
        self.commit_count = 0
        self.rollback_count = 0
        self.no_autoflush = nullcontext()

    async def execute(self, statement):
        rendered = str(statement)
        if "FROM folders" in rendered:
            return _Rows()
        raise AssertionError(f"unexpected statement: {rendered}")

    def add(self, value):
        self.added.append(value)
        if isinstance(value, Document):
            value.id = value.id or uuid4()
            value.ai_content_policy = value.ai_content_policy or "inherit"
            value.chunk_count = value.chunk_count or 0
            value.version = value.version or 1
            value.created_at = value.created_at or datetime.now(timezone.utc)
            value.updated_at = value.updated_at or datetime.now(timezone.utc)

    async def flush(self):
        return None

    async def commit(self):
        self.commit_count += 1

    async def rollback(self):
        self.rollback_count += 1

    async def refresh(self, _value):
        return None


def _classification():
    return {
        "folder_id": None,
        "folder_name": None,
        "category": "团队知识",
        "labels": ["团队知识"],
        "summary": "summary",
        "confidence": 1.0,
    }


def _processing_job(document_id):
    return SimpleNamespace(
        id=uuid4(),
        document_id=document_id,
        status="queued",
        result={"operation": "index", "error_code": None},
        error_summary=None,
    )


class DocumentWriteDegradationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.org_id = uuid4()
        self.user_id = uuid4()
        self.user = SimpleNamespace(id=self.user_id)
        self.membership = SimpleNamespace(role="member")

    def _common_patches(self):
        return (
            patch("app.api.v1.documents._check_document_limit", new=AsyncMock()),
            patch(
                "app.api.v1.documents._validated_document_acl",
                new=AsyncMock(return_value=("organization", [])),
            ),
            patch(
                "app.api.v1.documents.effective_folder_content_policy",
                new=AsyncMock(return_value="inherit"),
            ),
            patch(
                "app.api.v1.documents.effective_document_content_policy",
                new=AsyncMock(return_value="inherit"),
            ),
            patch(
                "app.api.v1.documents._embedding_key",
                new=AsyncMock(return_value=None),
            ),
        )

    async def test_create_returns_saved_document_without_calling_index_inline(self):
        db = _WriteDB()
        job_holder = {}

        async def enqueue_job(_db, *, document, **_kwargs):
            job = _processing_job(document.id)
            job_holder["job"] = job
            return job

        inline_index = AsyncMock(side_effect=RuntimeError("qdrant offline"))
        background_enqueue = Mock()
        common = self._common_patches()
        with (
            common[0], common[1], common[2], common[3], common[4],
            patch(
                "app.api.v1.documents.enqueue_document_processing_job",
                new=AsyncMock(side_effect=enqueue_job),
                create=True,
            ) as enqueue,
            patch(
                "app.api.v1.documents.enqueue_ingestion_job",
                new=background_enqueue,
                create=True,
            ),
            patch(
                "app.api.v1.documents.refresh_and_commit_document_index",
                new=inline_index,
            ),
        ):
            try:
                response = await create_document(
                    DocumentCreate(
                        title="Qdrant offline",
                        content="canonical body",
                        file_type="md",
                    ),
                    self.org_id,
                    self.user,
                    db,
                    self.membership,
                )
            except HTTPException as exc:
                self.fail(f"canonical save must not fail with index dependency: {exc.detail}")

        self.assertEqual("canonical body", response.content)
        self.assertEqual("processing", response.processing.status)
        self.assertEqual(job_holder["job"].id, response.processing.job_id)
        self.assertEqual(1, db.commit_count)
        self.assertEqual(0, db.rollback_count)
        inline_index.assert_not_awaited()
        enqueue.assert_awaited_once()
        background_enqueue.assert_called_once_with(job_holder["job"].id)

    async def test_update_returns_new_canonical_version_without_calling_index_inline(self):
        existing = Document(
            id=uuid4(),
            organization_id=self.org_id,
            uploaded_by=self.user_id,
            title="existing.md",
            file_type="md",
            file_size=8,
            content="old body",
            content_hash="old-hash",
            visibility="organization",
            allowed_user_ids=[],
            ai_content_policy="inherit",
            tags={},
            chunk_count=1,
            is_processed=True,
            version=1,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db = _WriteDB()
        job = _processing_job(existing.id)
        inline_index = AsyncMock(side_effect=RuntimeError("qdrant offline"))
        background_enqueue = Mock()
        common = self._common_patches()
        with (
            common[0], common[1], common[2], common[3], common[4],
            patch(
                "app.api.v1.documents._get_accessible_document",
                new=AsyncMock(return_value=existing),
            ),
            patch(
                "app.api.v1.documents.enqueue_document_processing_job",
                new=AsyncMock(return_value=job),
                create=True,
            ),
            patch(
                "app.api.v1.documents.enqueue_ingestion_job",
                new=background_enqueue,
                create=True,
            ),
            patch(
                "app.api.v1.documents.refresh_and_commit_document_index",
                new=inline_index,
            ),
        ):
            try:
                response = await update_document(
                    existing.id,
                    DocumentUpdate(content="new canonical body"),
                    self.org_id,
                    self.user,
                    db,
                    self.membership,
                )
            except HTTPException as exc:
                self.fail(f"canonical update must not fail with index dependency: {exc.detail}")

        self.assertEqual("new canonical body", response.content)
        self.assertEqual(2, response.version)
        self.assertEqual("processing", response.processing.status)
        self.assertEqual(1, db.commit_count)
        self.assertEqual(0, db.rollback_count)
        inline_index.assert_not_awaited()
        background_enqueue.assert_called_once_with(job.id)

    async def test_create_does_not_wait_for_ai_classification(self):
        db = _WriteDB()
        job = _processing_job(uuid4())
        classifier = AsyncMock(side_effect=RuntimeError("provider unavailable"))
        common = self._common_patches()
        with (
            common[0], common[1], common[2], common[3], common[4],
            patch(
                "app.api.v1.documents.enqueue_document_processing_job",
                new=AsyncMock(return_value=job),
            ),
            patch("app.api.v1.documents.enqueue_ingestion_job", new=Mock()),
            patch(
                "app.services.document_processing.classify_document",
                new=classifier,
            ),
        ):
            response = await create_document(
                DocumentCreate(title="canonical.md", content="body", file_type="md"),
                self.org_id,
                self.user,
                db,
                self.membership,
            )

        self.assertEqual(response.content, "body")
        self.assertEqual(db.commit_count, 1)
        classifier.assert_not_awaited()

    async def test_update_does_not_wait_for_ai_classification(self):
        existing = Document(
            id=uuid4(),
            organization_id=self.org_id,
            uploaded_by=self.user_id,
            title="existing.md",
            file_type="md",
            file_size=3,
            content="old",
            content_hash="old-hash",
            visibility="organization",
            allowed_user_ids=[],
            ai_content_policy="inherit",
            tags={"confirmed": False},
            chunk_count=0,
            is_processed=True,
            version=1,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db = _WriteDB()
        job = _processing_job(existing.id)
        classifier = AsyncMock(side_effect=RuntimeError("provider unavailable"))
        common = self._common_patches()
        with (
            common[0], common[1], common[2], common[3], common[4],
            patch(
                "app.api.v1.documents._get_accessible_document",
                new=AsyncMock(return_value=existing),
            ),
            patch(
                "app.api.v1.documents.enqueue_document_processing_job",
                new=AsyncMock(return_value=job),
            ),
            patch("app.api.v1.documents.enqueue_ingestion_job", new=Mock()),
            patch(
                "app.services.document_processing.classify_document",
                new=classifier,
            ),
        ):
            response = await update_document(
                existing.id,
                DocumentUpdate(content="new"),
                self.org_id,
                self.user,
                db,
                self.membership,
            )

        self.assertEqual(response.content, "new")
        self.assertEqual(db.commit_count, 1)
        classifier.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
