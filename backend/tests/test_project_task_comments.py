from __future__ import annotations

from types import SimpleNamespace
import unittest
from uuid import uuid4

from app.api.v1.projects import mark_task_comments_read
from app.models.task_comment import TaskCommentRead


class _Result:
    def __init__(self, value=None):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _ReadMarkerDB:
    def __init__(self):
        self.calls = 0
        self.statements: list[str] = []
        self.added: list[object] = []

    async def execute(self, statement):
        self.calls += 1
        self.statements.append(str(statement))
        if self.calls <= 2:
            return _Result(SimpleNamespace(id=uuid4()))
        return _Result(None)

    def add(self, value):
        self.added.append(value)

    async def flush(self):
        return None


class ProjectTaskCommentReadTests(unittest.IsolatedAsyncioTestCase):
    async def test_mark_read_uses_one_atomic_postgres_upsert(self):
        db = _ReadMarkerDB()

        response = await mark_task_comments_read(
            project_id=uuid4(),
            task_id=uuid4(),
            org_id=uuid4(),
            current_user=SimpleNamespace(id=uuid4()),
            db=db,
            _membership=SimpleNamespace(role="member"),
        )

        self.assertEqual(response, {"ok": True})
        self.assertEqual(
            [item for item in db.added if isinstance(item, TaskCommentRead)],
            [],
        )
        self.assertTrue(
            any("ON CONFLICT" in statement for statement in db.statements),
            db.statements,
        )


if __name__ == "__main__":
    unittest.main()
