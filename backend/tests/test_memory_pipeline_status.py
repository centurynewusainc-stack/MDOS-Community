from __future__ import annotations

import unittest

from app.services.memory_pipeline_status import (
    _document_processing_operation,
    _memory_extraction_jobs,
    derive_pipeline_block,
)


class MemoryPipelineStatusTests(unittest.TestCase):
    def test_parse_operation_uses_job_kind_and_json_operation(self):
        rendered = str(_document_processing_operation("parse_and_index"))
        self.assertIn("ingestion_jobs.job_kind", rendered)
        self.assertIn("ingestion_jobs.result", rendered)
        self.assertIn("->>", rendered)

    def test_document_memory_jobs_are_counted_as_analysis_work(self):
        pending = str(
            _memory_extraction_jobs(("queued", "running")).compile(
                compile_kwargs={"literal_binds": True}
            )
        )
        failed = str(
            _memory_extraction_jobs(("failed",)).compile(
                compile_kwargs={"literal_binds": True}
            )
        )

        self.assertIn("ingestion_jobs.job_kind", pending)
        self.assertIn("memory_extract", pending)
        self.assertIn("ingestion_jobs.status", pending)
        self.assertIn("memory_extract", failed)
        self.assertIn("failed", failed)

    def test_failed_analysis_filter_uses_only_the_latest_document_attempt(self):
        from app.services.memory_pipeline_status import _latest_failed_memory_jobs

        rendered = str(
            _latest_failed_memory_jobs().compile(
                compile_kwargs={"literal_binds": True}
            )
        )

        self.assertIn("NOT (EXISTS", rendered)
        self.assertIn("memory_extract", rendered)

    def test_source_pipeline_includes_local_reminder_sources(self):
        from app.services.memory_pipeline_status import _source_count_statements

        statements = _source_count_statements("org-id", "user-id", True)
        compiled = [str(statement) for statement in statements]

        self.assertEqual(len(statements), 5)
        self.assertTrue(any("documents" in statement for statement in compiled))
        self.assertTrue(any("reminder_sources" in statement for statement in compiled))

    def test_disabled_empty_pipeline_explains_ai_block(self):
        reason, action = derive_pipeline_block(
            source_count=1,
            parse_pending_count=0,
            index_pending_count=0,
            analysis_pending_count=0,
            candidate_count=0,
            confirmed_count=0,
            failed_count=0,
            ai_reason="ai_disabled",
        )
        self.assertEqual(reason, "ai_disabled")
        self.assertEqual(action, "open_ai_settings")

    def test_pipeline_reports_the_next_real_stage(self):
        reason, action = derive_pipeline_block(
            source_count=1,
            parse_pending_count=0,
            index_pending_count=2,
            analysis_pending_count=0,
            candidate_count=0,
            confirmed_count=0,
            failed_count=0,
            ai_reason="ready",
        )
        self.assertEqual(reason, "index_pending")
        self.assertEqual(action, "wait_for_index")

    def test_failures_take_priority_over_a_generic_empty_state(self):
        reason, action = derive_pipeline_block(
            source_count=1,
            parse_pending_count=0,
            index_pending_count=0,
            analysis_pending_count=0,
            candidate_count=0,
            confirmed_count=0,
            failed_count=2,
            ai_reason="ready",
        )
        self.assertEqual(reason, "pipeline_failed")
        self.assertEqual(action, "review_failures")


if __name__ == "__main__":
    unittest.main()
