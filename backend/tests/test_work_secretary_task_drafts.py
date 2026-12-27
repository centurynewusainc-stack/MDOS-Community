import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.models.daily_action import DailyAction
from app.models.project import Project, ProjectTask
from app.schemas.work_secretary import TaskDraftRequest


class _Scalar:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def scalar(self):
        return self.value


class _DB:
    def __init__(self, project):
        self.project = project
        self.tasks = {}
        self.added = []
        self.commits = 0
        self.flushes = []
        self.watched_action = None

    async def execute(self, statement):
        entities = {
            description.get("entity")
            for description in getattr(statement, "column_descriptions", ())
        }
        if ProjectTask in entities:
            return _Scalar(next(iter(self.tasks.values()), None))
        if Project in entities:
            return _Scalar(self.project)
        return _Scalar(0)

    def add(self, value):
        self.added.append(value)
        if isinstance(value, ProjectTask):
            if value.id is None:
                value.id = uuid4()
            self.tasks[value.id] = value

    async def flush(self, objects=None):
        self.flushes.append(
            {
                "objects": tuple(objects or ()),
                "task_draft_id": (
                    self.watched_action.task_draft_id
                    if self.watched_action is not None
                    else None
                ),
            }
        )
        return None

    async def commit(self):
        self.commits += 1

    async def refresh(self, _value):
        return None


class WorkSecretaryTaskDraftTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.org_id = uuid4()
        self.user_id = uuid4()
        self.project = Project(id=uuid4(), organization_id=self.org_id, code="MDOS", name="MDOS")
        self.action = DailyAction(
            id=uuid4(),
            organization_id=self.org_id,
            user_id=self.user_id,
            action_type="deadline",
            title="完成发布检查",
            description="核对证据后发布",
            source_key="source-key",
            urgency_score=80,
            importance_score=80,
            final_score=80,
            action_date=date(2026, 9, 2),
            status="pending",
        )
        self.evidence_id = uuid4()
        self.document_id = uuid4()
        self.state = SimpleNamespace(
            current_complete=True,
            items=(
                SimpleNamespace(
                    memory_evidence_id=self.evidence_id,
                    document_id=self.document_id,
                ),
            ),
        )

    def request(self):
        return TaskDraftRequest(
            project_id=self.project.id,
            title="完成发布检查",
            description="核对证据后发布",
            assignee_user_id=None,
            due_date=date(2026, 9, 4),
            selected_evidence_ids=[self.evidence_id],
        )

    def test_request_requires_a_project_title_and_evidence(self):
        with self.assertRaises(ValueError):
            TaskDraftRequest(project_id=self.project.id, title="", selected_evidence_ids=[])

    async def test_repeat_request_returns_the_same_internal_task(self):
        from app.services.work_secretary_task_drafts import create_task_draft_from_action

        db = _DB(self.project)
        db.watched_action = self.action
        with patch(
            "app.services.work_secretary_task_drafts.load_action_for_user",
            AsyncMock(return_value=(self.action, self.state)),
        ):
            first = await create_task_draft_from_action(
                db,
                action_id=self.action.id,
                organization_id=self.org_id,
                user_id=self.user_id,
                role="member",
                request=self.request(),
            )
            second = await create_task_draft_from_action(
                db,
                action_id=self.action.id,
                organization_id=self.org_id,
                user_id=self.user_id,
                role="member",
                request=self.request(),
            )

        self.assertEqual(first.id, second.id)
        self.assertEqual(self.action.task_draft_id, first.id)
        self.assertEqual(len(db.tasks), 1)
        self.assertEqual(first.provenance["daily_action_id"], str(self.action.id))
        self.assertEqual(first.linked_docs, [str(self.document_id)])
        self.assertEqual(2, len(db.flushes))
        self.assertEqual((first,), db.flushes[0]["objects"])
        self.assertIsNone(db.flushes[0]["task_draft_id"])
        self.assertEqual((), db.flushes[1]["objects"])
        self.assertEqual(first.id, db.flushes[1]["task_draft_id"])


if __name__ == "__main__":
    unittest.main()
