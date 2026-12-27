from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.api.v1.agents import start_agent_conversation
from app.models.agent import Agent
from app.models.conversation import Conversation, Message


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _DB:
    def __init__(self, agent):
        self.agent = agent
        self.added = []

    async def execute(self, _statement):
        return _Result(self.agent)

    def add(self, value):
        self.added.append(value)
        if isinstance(value, Conversation):
            value.id = value.id or uuid4()
            value.created_at = datetime.now(timezone.utc)
            value.updated_at = value.created_at

    async def flush(self):
        return None

    async def refresh(self, _value):
        return None


class AgentConversationEntryTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_agent_conversation_creates_no_message(self):
        organization_id = uuid4()
        user_id = uuid4()
        agent = Agent(
            id=uuid4(),
            organization_id=organization_id,
            name="战略助手",
            slug="strategy",
            system_prompt="help",
            category="strategy",
            is_active=True,
        )
        db = _DB(agent)

        response = await start_agent_conversation(
            agent_id=agent.id,
            org_id=organization_id,
            current_user=SimpleNamespace(id=user_id),
            db=db,
            _membership=SimpleNamespace(role="member"),
        )

        self.assertEqual(response.agent_id, agent.id)
        self.assertEqual(response.title, agent.name)
        self.assertEqual(len([item for item in db.added if isinstance(item, Message)]), 0)
        self.assertEqual(len([item for item in db.added if isinstance(item, Conversation)]), 1)


if __name__ == "__main__":
    unittest.main()
