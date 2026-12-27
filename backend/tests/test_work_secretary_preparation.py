from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4


def _document(*, indexed: bool):
    return SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        uploaded_by=uuid4(),
        title="plan.md",
        content="# plan",
        content_hash="hash-1",
        version=1,
        updated_at=datetime.now(timezone.utc),
        active_index_generation=uuid4() if indexed else None,
        is_processed=indexed,
    )


def _job(document, *, kind: str, status: str, result: dict | None = None):
    return SimpleNamespace(
        id=uuid4(),
        document_id=document.id,
        job_kind=kind,
        status=status,
        result=result or {},
        attempt=1,
        max_attempts=3,
    )


class _DB:
    def __init__(self, events):
        self.events = events

    async def commit(self):
        self.events.append("commit")


class WorkSecretaryPreparationTests(unittest.IsolatedAsyncioTestCase):
    def test_plan_schedules_only_missing_current_work(self):
        from app.services.work_secretary_preparation import plan_preparation
        from app.services.document_processing import _document_processing_payload

        unindexed = _document(indexed=False)
        indexed = _document(indexed=True)
        queued_index = _job(
            unindexed,
            kind="document_process",
            status="queued",
            result=_document_processing_payload(
                document=unindexed,
                operation="index",
                preserve_folder=True,
                preserve_tags=True,
                preserve_summary=True,
            ),
        )

        plan = plan_preparation(
            [unindexed, indexed],
            {
                (unindexed.id, "document_process"): queued_index,
            },
            ai_enabled=True,
        )

        self.assertEqual(plan.index_document_ids, ())
        self.assertEqual(plan.index_active_count, 1)
        self.assertEqual(plan.analysis_document_ids, (indexed.id,))
        self.assertEqual(plan.analysis_active_count, 0)

    def test_failed_current_attempt_is_reported_not_silently_retried(self):
        from app.services.work_secretary_preparation import plan_preparation
        from app.services.memory_extraction_service import _memory_job_payload

        indexed = _document(indexed=True)
        failed = _job(
            indexed,
            kind="memory_extract",
            status="failed",
            result={**_memory_job_payload(indexed), "error_code": "ai_provider_unavailable"},
        )

        plan = plan_preparation(
            [indexed],
            {(indexed.id, "memory_extract"): failed},
            ai_enabled=True,
        )

        self.assertEqual(plan.analysis_document_ids, ())
        self.assertEqual(plan.analysis_failed_count, 1)

    async def test_service_commits_all_jobs_before_dispatch(self):
        from app.services import work_secretary_preparation as preparation

        organization_id = uuid4()
        user_id = uuid4()
        unindexed = _document(indexed=False)
        indexed = _document(indexed=True)
        for document in (unindexed, indexed):
            document.organization_id = organization_id
            document.uploaded_by = user_id
        events = []
        db = _DB(events)
        index_job = _job(unindexed, kind="document_process", status="queued")
        memory_job = _job(indexed, kind="memory_extract", status="queued")

        def dispatch(job_id):
            self.assertIn("commit", events)
            events.append(f"dispatch:{job_id}")

        with (
            patch.object(
                preparation,
                "_load_preparation_inputs",
                new=AsyncMock(return_value=([unindexed, indexed], {})),
            ),
            patch.object(
                preparation,
                "_ai_preparation_enabled",
                new=AsyncMock(return_value=True),
            ),
            patch.object(
                preparation,
                "ensure_document_processing_job",
                new=AsyncMock(return_value=(index_job, True)),
            ),
            patch.object(
                preparation,
                "ensure_memory_extraction_job",
                new=AsyncMock(return_value=(memory_job, True)),
            ),
            patch.object(
                preparation,
                "load_memory_pipeline_status",
                new=AsyncMock(
                    return_value=SimpleNamespace(candidate_count=0, confirmed_count=0)
                ),
            ),
            patch.object(preparation, "enqueue_ingestion_job", side_effect=dispatch),
        ):
            result = await preparation.prepare_work_secretary(
                db,
                organization_id=organization_id,
                user_id=user_id,
                role="owner",
            )

        self.assertEqual(result.stage, "indexing")
        self.assertEqual(result.index_scheduled_count, 1)
        self.assertEqual(result.analysis_scheduled_count, 1)
        self.assertEqual(
            events,
            ["commit", f"dispatch:{index_job.id}", f"dispatch:{memory_job.id}"],
        )

    async def test_inspection_reports_current_stage_without_scheduling(self):
        from app.services import work_secretary_preparation as preparation

        organization_id = uuid4()
        user_id = uuid4()
        indexed = _document(indexed=True)
        indexed.organization_id = organization_id
        indexed.uploaded_by = user_id
        db = _DB([])

        with (
            patch.object(
                preparation,
                "_load_preparation_inputs",
                new=AsyncMock(return_value=([indexed], {})),
            ),
            patch.object(
                preparation,
                "_ai_preparation_enabled",
                new=AsyncMock(return_value=True),
            ),
            patch.object(
                preparation,
                "load_memory_pipeline_status",
                new=AsyncMock(
                    return_value=SimpleNamespace(candidate_count=0, confirmed_count=0)
                ),
            ),
            patch.object(preparation, "enqueue_ingestion_job") as enqueue,
        ):
            result = await preparation.inspect_work_secretary_preparation(
                db,
                organization_id=organization_id,
                user_id=user_id,
                role="member",
            )

        self.assertEqual(result.stage, "analysis")
        self.assertEqual(db.events, [])
        enqueue.assert_not_called()

    def test_preparation_identifier_survives_index_completion(self):
        from app.services.work_secretary_preparation import _preparation_id

        organization_id = uuid4()
        user_id = uuid4()
        document = _document(indexed=False)
        before = _preparation_id(
            organization_id=organization_id,
            user_id=user_id,
            documents=[document],
        )
        document.active_index_generation = uuid4()
        document.is_processed = True
        after = _preparation_id(
            organization_id=organization_id,
            user_id=user_id,
            documents=[document],
        )

        self.assertEqual(before, after)

    def test_preparation_identifier_ignores_derived_updated_at_changes(self):
        from app.services.work_secretary_preparation import _preparation_id

        organization_id = uuid4()
        user_id = uuid4()
        document = _document(indexed=False)
        before = _preparation_id(
            organization_id=organization_id,
            user_id=user_id,
            documents=[document],
        )
        document.updated_at = datetime.now(timezone.utc).replace(year=2030)
        after = _preparation_id(
            organization_id=organization_id,
            user_id=user_id,
            documents=[document],
        )

        self.assertEqual(before, after)

    def test_failures_are_document_scoped_and_retryable(self):
        from app.services.work_secretary_preparation import _preparation_failures
        from app.services.memory_extraction_service import _memory_job_payload

        indexed = _document(indexed=True)
        failed = _job(
            indexed,
            kind="memory_extract",
            status="failed",
            result={
                **_memory_job_payload(indexed),
                "error_code": "ai_provider_unavailable",
            },
        )

        failures = _preparation_failures(
            [indexed], {(indexed.id, "memory_extract"): failed}
        )

        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].document_id, indexed.id)
        self.assertEqual(failures[0].stage, "analysis")
        self.assertEqual(failures[0].error_code, "ai_provider_unavailable")
        self.assertTrue(failures[0].retryable)

    def test_oversized_analysis_failure_metadata_is_non_retryable(self):
        from app.services.work_secretary_preparation import _preparation_failures
        from app.services.memory_extraction_service import _memory_job_payload

        indexed = _document(indexed=True)
        failed = _job(
            indexed,
            kind="memory_extract",
            status="failed",
            result={
                **_memory_job_payload(indexed),
                "error_code": "analysis_input_too_large",
            },
        )

        failures = _preparation_failures(
            [indexed], {(indexed.id, "memory_extract"): failed}
        )

        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].error_code, "analysis_input_too_large")
        self.assertFalse(failures[0].retryable)

    def test_prepare_route_is_registered(self):
        from app.api.v1.work_secretary import router

        methods = {
            route.path: route.methods
            for route in router.routes
            if hasattr(route, "methods")
        }
        self.assertIn("POST", methods["/work-secretary/prepare"])
        self.assertIn("GET", methods["/work-secretary/preparation/{preparation_id}"])


if __name__ == "__main__":
    unittest.main()
