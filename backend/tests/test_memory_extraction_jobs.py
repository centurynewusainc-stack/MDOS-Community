from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.api.v1 import documents as documents_api
from app.models.document import Document
from app.services import memory_extraction_service


class AutomaticLocalPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_automatic_reminder_uses_dedicated_safe_projection_not_generic_text(self):
        document, reminder_id = _document(), uuid4()
        job = SimpleNamespace(document_id=document.id, organization_id=document.organization_id,
            requested_by=document.uploaded_by, result={**memory_extraction_service._memory_job_payload(document),
                                                     "automatic_local_only": True, "automatic_reminder": True})
        with (
            patch.object(memory_extraction_service, "_load_document_for_extraction", AsyncMock(return_value=document)),
            patch.object(memory_extraction_service, "automatic_job_execution_options", AsyncMock(return_value={"reminder_id": reminder_id})),
            patch.object(memory_extraction_service, "extract_memories_from_document", AsyncMock()) as generic,
            patch("app.services.continuity_analysis_service.analyze_reminder_item", AsyncMock(return_value=SimpleNamespace(status="completed", memories=[]))) as safe,
        ):
            result = await memory_extraction_service.process_memory_extraction_job(object(), job)
        generic.assert_not_awaited()
        self.assertTrue(safe.await_args.kwargs["automatic"])
        self.assertEqual(safe.await_args.kwargs["reminder_id"], reminder_id)
        self.assertEqual(result["processed_count"], 1)

    async def test_queued_local_job_cannot_switch_to_cloud_before_execution(self):
        document = _document()
        job = SimpleNamespace(document_id=document.id, organization_id=document.organization_id,
            requested_by=document.uploaded_by, result={**memory_extraction_service._memory_job_payload(document), "automatic_local_only": True})
        with (
            patch.object(memory_extraction_service, "_load_document_for_extraction", AsyncMock(return_value=document)),
            patch.object(memory_extraction_service, "_load_org_policy", AsyncMock(return_value=SimpleNamespace(mode="mdos_cloud"))),
            patch.object(memory_extraction_service, "extract_memories_from_document", AsyncMock()) as extract,
        ):
            with self.assertRaises(memory_extraction_service.AIProviderRequestFailed):
                await memory_extraction_service.process_memory_extraction_job(object(), job)
        extract.assert_not_awaited()


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self.rows)


class _JobDB:
    def __init__(self, document=None):
        self.document = document
        self.active_jobs = []
        self.added = []
        self.commit_count = 0
        self.refresh_count = 0

    async def execute(self, _statement):
        return _Rows(self.active_jobs)

    def add(self, job):
        self.added.append(job)
        self.active_jobs.append(job)

    async def flush(self):
        for job in self.added:
            if job.id is None:
                job.id = uuid4()

    async def get(self, model, identity):
        if model is Document and self.document is not None and identity == self.document.id:
            return self.document
        return None

    async def refresh(self, document):
        self.refresh_count += 1
        mark_refreshed = getattr(document, "mark_refreshed", None)
        if mark_refreshed is not None:
            mark_refreshed()

    async def commit(self):
        self.commit_count += 1


def _document(*, version=1, content_hash="hash-1"):
    return Document(
        id=uuid4(),
        organization_id=uuid4(),
        uploaded_by=uuid4(),
        title="strategy.md",
        file_type="md",
        file_size=8,
        content="# plan",
        content_hash=content_hash,
        visibility="organization",
        allowed_user_ids=[],
        ai_content_policy="inherit",
        tags={},
        chunk_count=1,
        is_processed=True,
        active_index_generation=uuid4(),
        version=version,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )


class _RefreshRequiredDocument:
    def __init__(self, document):
        self.id = document.id
        self.organization_id = document.organization_id
        self.uploaded_by = document.uploaded_by
        self.deleted_at = document.deleted_at
        self._document = document
        self._refreshed = False

    def mark_refreshed(self):
        self._refreshed = True

    def __getattr__(self, name):
        if not self._refreshed:
            raise RuntimeError("document attributes require an async refresh")
        return getattr(self._document, name)


class MemoryExtractionJobTests(unittest.IsolatedAsyncioTestCase):
    async def test_retry_rejects_same_oversized_analysis_snapshot(self):
        document = _document()
        previous = SimpleNamespace(
            id=uuid4(),
            organization_id=document.organization_id,
            source_id=None,
            document_id=document.id,
            requested_by=document.uploaded_by,
            job_kind="memory_extract",
            status="failed",
            attempt=0,
            max_attempts=3,
            root_job_id=None,
            result={
                **memory_extraction_service._memory_job_payload(document),
                "error_code": "analysis_input_too_large",
            },
        )
        db = AsyncMock()
        retry = SimpleNamespace(
            id=uuid4(),
            status="queued",
            attempt=0,
            max_attempts=3,
            result=memory_extraction_service._memory_job_payload(document),
        )
        ensure = AsyncMock(return_value=(retry, False))

        with (
            patch.object(
                documents_api,
                "_get_accessible_document",
                new=AsyncMock(return_value=document),
            ),
            patch.object(
                documents_api,
                "_latest_memory_extraction_job",
                new=AsyncMock(return_value=previous),
            ),
            patch.object(
                documents_api,
                "ensure_memory_extraction_job",
                new=ensure,
            ),
            patch.object(documents_api, "enqueue_ingestion_job") as enqueue,
        ):
            with self.assertRaises(HTTPException) as raised:
                await documents_api.retry_document_analysis(
                    document.id,
                    document.organization_id,
                    SimpleNamespace(id=document.uploaded_by),
                    db,
                    SimpleNamespace(role="member"),
                )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("拆分", raised.exception.detail)
        ensure.assert_not_awaited()
        db.commit.assert_not_awaited()
        enqueue.assert_not_called()

    async def test_retry_allows_a_revised_document_after_oversized_failure(self):
        document = _document()
        previous = SimpleNamespace(
            id=uuid4(),
            organization_id=document.organization_id,
            source_id=None,
            document_id=document.id,
            requested_by=document.uploaded_by,
            job_kind="memory_extract",
            status="failed",
            attempt=3,
            max_attempts=3,
            root_job_id=uuid4(),
            result={
                **memory_extraction_service._memory_job_payload(document),
                "error_code": "analysis_input_too_large",
            },
        )
        document.version += 1
        document.content_hash = "revised-hash"
        document.content = "已拆分后的短文档"
        retry = SimpleNamespace(
            id=uuid4(),
            status="queued",
            attempt=1,
            max_attempts=3,
            result=memory_extraction_service._memory_job_payload(document),
            retry_of_id=None,
            root_job_id=None,
        )
        db = AsyncMock()
        ensure = AsyncMock(return_value=(retry, True))

        with (
            patch.object(
                documents_api,
                "_get_accessible_document",
                new=AsyncMock(return_value=document),
            ),
            patch.object(
                documents_api,
                "_latest_memory_extraction_job",
                new=AsyncMock(return_value=previous),
            ),
            patch.object(
                documents_api,
                "automatic_memory_extraction_enabled",
                return_value=True,
            ),
            patch.object(
                documents_api,
                "ensure_memory_extraction_job",
                new=ensure,
            ),
            patch.object(documents_api, "enqueue_ingestion_job") as enqueue,
        ):
            state = await documents_api.retry_document_analysis(
                document.id,
                document.organization_id,
                SimpleNamespace(id=document.uploaded_by),
                db,
                SimpleNamespace(role="member"),
            )

        self.assertEqual(state.status, "processing")
        self.assertEqual(retry.attempt, 1)
        self.assertIsNone(retry.retry_of_id)
        self.assertIsNone(retry.root_job_id)
        ensure.assert_awaited_once()
        db.commit.assert_awaited_once()
        enqueue.assert_called_once_with(retry.id)
        retry.status = "failed"
        retry.result = {**retry.result, "error_code": "ai_provider_unavailable"}
        self.assertTrue(memory_extraction_service.memory_extraction_failure_retryable(retry))

    async def test_scheduler_refreshes_an_identity_mapped_document_before_snapshot(self):
        document = _RefreshRequiredDocument(_document())
        db = _JobDB(document)
        scheduled = []

        with (
            patch.object(
                memory_extraction_service,
                "automatic_memory_extraction_enabled",
                return_value=True,
            ),
            patch.object(
                memory_extraction_service,
                "_load_org_policy",
                new=AsyncMock(return_value=SimpleNamespace(mode="local")),
            ),
            patch(
                "app.services.ingestion_service.enqueue_ingestion_job",
                side_effect=scheduled.append,
            ),
        ):
            job = await memory_extraction_service.schedule_memory_extraction(
                db,
                document.id,
                document.organization_id,
                document.uploaded_by,
            )

        self.assertIsNotNone(job)
        self.assertEqual(db.refresh_count, 1)
        self.assertEqual(scheduled, [job.id])

    async def test_scheduler_commits_the_durable_job_before_dispatch(self):
        document = _document()
        db = _JobDB(document)
        scheduled = []

        with (
            patch.object(
                memory_extraction_service,
                "automatic_memory_extraction_enabled",
                return_value=True,
            ),
            patch.object(
                memory_extraction_service,
                "_load_org_policy",
                new=AsyncMock(return_value=SimpleNamespace(mode="local")),
            ),
            patch(
                "app.services.ingestion_service.enqueue_ingestion_job",
                side_effect=scheduled.append,
            ),
        ):
            job = await memory_extraction_service.schedule_memory_extraction(
                db,
                document.id,
                document.organization_id,
                document.uploaded_by,
            )

        self.assertIsNotNone(job)
        self.assertEqual(db.commit_count, 1)
        self.assertEqual(scheduled, [job.id])

    async def test_scheduler_does_not_create_a_failed_job_when_ai_is_disabled(self):
        document = _document()
        db = _JobDB(document)
        ensure = AsyncMock()

        with (
            patch.object(
                memory_extraction_service,
                "automatic_memory_extraction_enabled",
                return_value=True,
            ),
            patch.object(
                memory_extraction_service,
                "_load_org_policy",
                new=AsyncMock(return_value=SimpleNamespace(mode="disabled")),
            ),
            patch.object(
                memory_extraction_service,
                "ensure_memory_extraction_job",
                new=ensure,
            ),
        ):
            job = await memory_extraction_service.schedule_memory_extraction(
                db,
                document.id,
                document.organization_id,
                document.uploaded_by,
            )

        self.assertIsNone(job)
        ensure.assert_not_awaited()
        self.assertEqual(db.commit_count, 0)

    async def test_ensure_reuses_only_the_same_active_document_snapshot(self):
        self.assertTrue(
            hasattr(memory_extraction_service, "ensure_memory_extraction_job"),
            "memory extraction needs a durable idempotent job helper",
        )
        ensure = memory_extraction_service.ensure_memory_extraction_job
        document = _document()
        db = _JobDB()

        first, first_created = await ensure(
            db,
            document=document,
            organization_id=document.organization_id,
            requested_by=document.uploaded_by,
        )
        same, same_created = await ensure(
            db,
            document=document,
            organization_id=document.organization_id,
            requested_by=document.uploaded_by,
        )

        self.assertTrue(first_created)
        self.assertFalse(same_created)
        self.assertIs(first, same)
        self.assertEqual(len(db.added), 1)

        document.version += 1
        document.content_hash = "hash-2"
        changed, changed_created = await ensure(
            db,
            document=document,
            organization_id=document.organization_id,
            requested_by=document.uploaded_by,
        )

        self.assertTrue(changed_created)
        self.assertIsNot(changed, first)
        self.assertEqual(len(db.added), 2)

    async def test_stale_snapshot_finishes_without_calling_ai(self):
        self.assertTrue(
            hasattr(memory_extraction_service, "process_memory_extraction_job"),
            "memory extraction jobs need a snapshot-aware processor",
        )
        document = _document(version=2, content_hash="hash-2")
        job = SimpleNamespace(
            id=uuid4(),
            organization_id=document.organization_id,
            document_id=document.id,
            requested_by=document.uploaded_by,
            result={
                "expected_content_hash": "hash-1",
                "expected_version": 1,
                "expected_title": document.title,
                "expected_updated_at": document.updated_at.isoformat(),
                "expected_active_generation": str(document.active_index_generation),
            },
        )
        extract = AsyncMock()

        with (
            patch.object(
                memory_extraction_service,
                "_load_document_for_extraction",
                new=AsyncMock(return_value=document),
            ),
            patch.object(
                memory_extraction_service,
                "extract_memories_from_document",
                new=extract,
            ),
        ):
            completion = await memory_extraction_service.process_memory_extraction_job(
                SimpleNamespace(), job
            )

        self.assertEqual(completion["status"], "completed")
        self.assertEqual(completion["skipped_count"], 1)
        self.assertEqual(completion["result"]["outcome"], "stale")
        extract.assert_not_awaited()

    async def test_matching_snapshot_reports_candidate_count(self):
        document = _document()
        job = SimpleNamespace(
            id=uuid4(),
            organization_id=document.organization_id,
            document_id=document.id,
            requested_by=document.uploaded_by,
            result={
                "expected_content_hash": document.content_hash,
                "expected_version": document.version,
                "expected_title": document.title,
                "expected_updated_at": document.updated_at.isoformat(),
                "expected_active_generation": str(document.active_index_generation),
            },
        )
        extract = AsyncMock(return_value=[SimpleNamespace(), SimpleNamespace()])

        with (
            patch.object(
                memory_extraction_service,
                "_load_document_for_extraction",
                new=AsyncMock(return_value=document),
            ),
            patch.object(
                memory_extraction_service,
                "extract_memories_from_document",
                new=extract,
            ),
        ):
            completion = await memory_extraction_service.process_memory_extraction_job(
                SimpleNamespace(), job
            )

        self.assertEqual(completion["processed_count"], 1)
        self.assertEqual(completion["result"]["outcome"], "candidates_created")
        self.assertEqual(completion["result"]["candidate_count"], 2)
        extract.assert_awaited_once()

    def test_provider_and_policy_failures_have_stable_codes(self):
        self.assertTrue(
            hasattr(memory_extraction_service, "memory_extraction_error_code"),
            "memory extraction failures need stable error codes",
        )
        self.assertEqual(
            memory_extraction_service.memory_extraction_error_code(
                memory_extraction_service.AIProviderRequestFailed("offline")
            ),
            "ai_provider_unavailable",
        )
        self.assertEqual(
            memory_extraction_service.memory_extraction_error_code(
                memory_extraction_service.CloudExportForbidden("local only")
            ),
            "cloud_export_forbidden",
        )

    def test_oversized_analysis_failure_is_non_retryable(self):
        document = _document()
        job = SimpleNamespace(
            id=uuid4(),
            status="failed",
            attempt=0,
            max_attempts=3,
            result={"error_code": "analysis_input_too_large"},
        )

        state = memory_extraction_service.document_analysis_state(document, job)

        self.assertEqual(state.error_code, "analysis_input_too_large")
        self.assertFalse(state.retryable)


if __name__ == "__main__":
    unittest.main()
