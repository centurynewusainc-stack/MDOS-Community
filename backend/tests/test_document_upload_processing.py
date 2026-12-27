from __future__ import annotations

import io
import unittest
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import UploadFile

from app.api.v1.documents import upload_document
from app.models.document import Document
from app.models.ingestion import IngestionJob
from app.services.document_processor import DocumentProcessingError, ParsedDocument
from app.services.document_processing import (
    document_processing_error_code,
    process_document_processing_job,
)
from app.services.ingestion_service import retry_job_fields


class _Rows:
    def scalars(self):
        return self

    def all(self):
        return []


class _UploadDB:
    def __init__(self):
        self.documents: list[Document] = []
        self.jobs: list[IngestionJob] = []
        self.commit_count = 0
        self.no_autoflush = nullcontext()

    async def execute(self, _statement):
        return _Rows()

    def add(self, value):
        if isinstance(value, Document):
            self.documents.append(value)
            value.id = value.id or uuid4()
            value.visibility = value.visibility or "organization"
            value.allowed_user_ids = value.allowed_user_ids or []
            value.ai_content_policy = value.ai_content_policy or "inherit"
            value.chunk_count = value.chunk_count or 0
            value.version = value.version or 1
            value.created_at = value.created_at or datetime.now(timezone.utc)
            value.updated_at = value.updated_at or datetime.now(timezone.utc)
        elif isinstance(value, IngestionJob):
            self.jobs.append(value)
            value.id = value.id or uuid4()
            value.created_at = value.created_at or datetime.now(timezone.utc)

    async def flush(self, *_args, **_kwargs):
        return None

    async def commit(self):
        self.commit_count += 1

    async def refresh(self, _value):
        return None


class UploadPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_upload_persists_artifact_shell_before_parser_runs(self):
        organization_id = uuid4()
        user_id = uuid4()
        db = _UploadDB()
        parser = AsyncMock(side_effect=AssertionError("parser must run in the worker"))
        scheduler = Mock()

        with (
            patch("app.api.v1.documents._check_document_limit", new=AsyncMock()),
            patch(
                "app.api.v1.documents.effective_folder_content_policy",
                new=AsyncMock(return_value="inherit"),
            ),
            patch(
                "app.api.v1.documents.store_upload",
                new=AsyncMock(return_value=("/tmp/uploaded-report.pdf", 128)),
            ),
            patch("app.api.v1.documents.process_document_artifact", new=parser),
            patch("app.api.v1.documents.enqueue_ingestion_job", new=scheduler),
        ):
            response = await upload_document(
                file=UploadFile(
                    filename="report.pdf",
                    file=io.BytesIO(b"%PDF-1.7 fixture"),
                ),
                org_id=organization_id,
                current_user=SimpleNamespace(id=user_id),
                db=db,
                _membership=SimpleNamespace(role="member"),
            )

        self.assertEqual(db.commit_count, 1)
        self.assertEqual(len(db.documents), 1)
        self.assertEqual(db.documents[0].file_path, "/tmp/uploaded-report.pdf")
        self.assertIsNone(db.documents[0].content)
        self.assertEqual(len(db.jobs), 1)
        self.assertEqual(db.jobs[0].job_kind, "document_process")
        self.assertEqual(db.jobs[0].result["operation"], "parse_and_index")
        self.assertEqual(response.processing.status, "processing")
        parser.assert_not_awaited()
        scheduler.assert_called_once_with(db.jobs[0].id)


class _ProcessingDB:
    def __init__(self, document: Document):
        self.document = document
        self.commit_count = 0

    async def get(self, model, _identity):
        if model is Document:
            return self.document
        raise AssertionError(f"unexpected model: {model}")

    async def scalar(self, _statement):
        return SimpleNamespace(role="member")

    async def scalars(self, _statement):
        return _Rows()

    async def execute(self, _statement):
        updated_at = self.document.updated_at or datetime.now(timezone.utc)
        self.document.updated_at = updated_at
        return SimpleNamespace(
            scalar_one_or_none=lambda: updated_at
        )

    async def commit(self):
        self.commit_count += 1

    async def rollback(self):
        return None

    async def refresh(self, _value):
        return None


class UploadWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_parse_and_index_reuses_the_stored_artifact(self):
        organization_id = uuid4()
        user_id = uuid4()
        document = Document(
            id=uuid4(),
            organization_id=organization_id,
            uploaded_by=user_id,
            title="brief.docx",
            file_type="docx",
            file_size=64,
            file_path="/safe/uploads/brief.docx",
            content=None,
            content_hash=None,
            version=1,
            is_processed=False,
        )
        job = IngestionJob(
            id=uuid4(),
            organization_id=organization_id,
            document_id=document.id,
            job_kind="document_process",
            requested_by=user_id,
            status="running",
            result={
                "operation": "parse_and_index",
                "source_extension": ".docx",
                "source_mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            },
        )
        parsed = ParsedDocument(
            markdown="# Brief\n\nCanonical body",
            parser_name="markitdown",
            parser_version="fixture",
            source_extension=".docx",
        )
        parser = AsyncMock(return_value=parsed)
        recorder = AsyncMock()
        indexer = AsyncMock()

        with (
            patch("app.services.document_processing.process_document_artifact", new=parser),
            patch("app.services.document_processing.record_parse_artifact", new=recorder),
            patch("app.services.document_processing.refresh_and_commit_document_index", new=indexer),
            patch("app.services.document_processing._embedding_key", new=AsyncMock(return_value=None)),
            patch(
                "app.services.document_processing.classify_pending_document",
                new=AsyncMock(return_value={"status": "classified"}),
            ) as classifier,
            patch("app.services.document_processing._schedule_document_memory"),
        ):
            completion = await process_document_processing_job(_ProcessingDB(document), job)

        parser.assert_awaited_once_with(
            "/safe/uploads/brief.docx",
            ".docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        recorder.assert_awaited_once()
        classifier.assert_awaited_once()
        self.assertEqual(classifier.await_args.args[1:5], (organization_id, user_id, "member", document.id))
        indexer.assert_awaited_once()
        self.assertEqual(document.content, parsed.markdown)
        self.assertEqual(completion["status"], "completed")

    def test_parse_failure_has_a_stable_retryable_error_code(self):
        self.assertEqual(
            document_processing_error_code(DocumentProcessingError("broken input")),
            "document_parse_failed",
        )

    def test_retry_preserves_document_processing_identity_and_payload(self):
        previous = IngestionJob(
            id=uuid4(),
            organization_id=uuid4(),
            document_id=uuid4(),
            job_kind="document_process",
            requested_by=uuid4(),
            status="failed",
            attempt=1,
            max_attempts=3,
            result={"operation": "parse_and_index", "source_extension": ".pdf"},
        )

        fields = retry_job_fields(previous=previous)

        self.assertEqual(fields["document_id"], previous.document_id)
        self.assertEqual(fields["job_kind"], "document_process")
        self.assertEqual(fields["result"], previous.result)


if __name__ == "__main__":
    unittest.main()
