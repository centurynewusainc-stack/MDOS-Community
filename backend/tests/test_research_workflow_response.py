import unittest
from uuid import uuid4

from app.api.v1.workflows import _workflow_response
from app.models.workflow import WorkflowRun


class ResearchWorkflowResponseTests(unittest.TestCase):
    def test_private_checkpoint_and_unreviewed_tasks_never_leave_api(self):
        for status in ("research_planning", "research_retryable"):
            row = WorkflowRun(id=uuid4(), organization_id=uuid4(), workflow_type="research_to_tasks",
                status=status, input_payload={"project_name":"项目", "_research_task_checkpoint":{"plan":{"private":"draft"},"owner":"secret-lease"}},
                result_tasks=[{"id":"not-audited"}], result_summary="not-reviewed")
            response = _workflow_response(row)
            self.assertEqual(response.input_payload, {"project_name":"项目"})
            self.assertEqual(response.task_candidates, [])
            self.assertEqual(response.result_tasks, [])
            self.assertIsNone(response.result_summary)
            self.assertIn("_research_task_checkpoint", row.input_payload)

    def test_terminal_checkpoint_cannot_look_retryable_after_reload(self):
        row = WorkflowRun(id=uuid4(), organization_id=uuid4(), workflow_type="research_to_tasks",
            status="research_retryable", input_payload={"_research_task_checkpoint":{"terminal":True,"plan":{"rejected":"draft"}}}, result_tasks=[])
        response = _workflow_response(row)
        self.assertEqual(response.status, "stale")
        self.assertIn("审计", response.stale_message)
        self.assertNotIn("_research_task_checkpoint", response.input_payload)
