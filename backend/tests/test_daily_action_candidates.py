from datetime import datetime, timezone
from hashlib import sha256
import unittest
from unittest.mock import AsyncMock
from uuid import uuid4


class _ScalarResult:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self.rows)


class _RowResult:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return list(self.rows)


class DailyActionCandidateTests(unittest.IsolatedAsyncioTestCase):
    def _memory(self, *, title, memory_type="action"):
        from app.models.memory import Memory

        return Memory(
            id=uuid4(),
            organization_id=uuid4(),
            memory_type=memory_type,
            title=title,
            content=f"Evidence for {title}",
            status="confirmed",
            confidence=0.91,
            confirmed_at=datetime.now(timezone.utc),
        )

    def _evidence_pair(self, memory, *, current=True):
        from app.models.document import Document
        from app.models.memory import MemoryEvidence

        content = f"prefix {memory.content} suffix"
        content_hash = sha256(content.encode()).hexdigest()
        start = content.index(memory.content)
        document = Document(
            id=uuid4(),
            organization_id=memory.organization_id,
            uploaded_by=uuid4(),
            title=f"Source for {memory.title}",
            file_type="md",
            content=content,
            content_hash=content_hash,
            version=2,
            visibility="organization",
            allowed_user_ids=[],
            active_index_generation=uuid4(),
        )
        evidence = MemoryEvidence(
            id=uuid4(),
            memory_id=memory.id,
            document_id=document.id,
            document_version=2,
            document_content_hash=content_hash,
            index_generation=document.active_index_generation,
            source_quote=memory.content,
            quote_start=start,
            quote_end=start + len(memory.content),
            quote_hash=sha256(memory.content.encode()).hexdigest(),
        )
        if not current:
            evidence.document_version = 1
        return evidence, document

    async def test_stale_or_inaccessible_evidence_never_becomes_a_candidate(self):
        from app.services.daily_action_candidates import load_daily_action_candidates

        current = self._memory(title="Current")
        stale = self._memory(title="Stale")
        current.organization_id = stale.organization_id = uuid4()
        db = AsyncMock()
        db.execute.side_effect = [
            _ScalarResult([current, stale]),
            _RowResult(
                [
                    self._evidence_pair(current, current=True),
                    self._evidence_pair(stale, current=False),
                ]
            ),
            _ScalarResult([]),
        ]

        result = await load_daily_action_candidates(
            db,
            organization_id=current.organization_id,
            user_id=uuid4(),
            role="member",
        )

        self.assertEqual([candidate.title for candidate in result], ["Current"])
        self.assertNotIn("Stale", repr(result))
        self.assertEqual(db.execute.await_count, 3)

    async def test_conflict_pair_becomes_one_canonical_decision_candidate(self):
        from app.models.memory import MemoryRelation
        from app.services.daily_action_candidates import (
            canonical_action_source_key,
            load_daily_action_candidates,
        )

        first = self._memory(title="Launch Friday", memory_type="decision")
        second = self._memory(title="Delay launch", memory_type="risk")
        first.organization_id = second.organization_id = uuid4()
        relation = MemoryRelation(
            id=uuid4(),
            source_memory_id=second.id,
            target_memory_id=first.id,
            relation_type="contradicts",
        )
        db = AsyncMock()
        db.execute.side_effect = [
            _ScalarResult([first, second]),
            _RowResult([self._evidence_pair(first), self._evidence_pair(second)]),
            _ScalarResult([relation]),
        ]

        result = await load_daily_action_candidates(
            db,
            organization_id=first.organization_id,
            user_id=uuid4(),
            role="member",
        )

        self.assertEqual(len(result), 1)
        candidate = result[0]
        self.assertEqual(candidate.action_type, "decision")
        self.assertTrue(candidate.is_conflict)
        self.assertEqual(set(candidate.memory_ids), {first.id, second.id})
        self.assertEqual(
            candidate.source_key,
            canonical_action_source_key("conflict", (first.id, second.id)),
        )
        self.assertEqual(len(candidate.evidence), 2)
        self.assertIn("requires user judgment", candidate.uncertainty_reason)

    async def test_candidate_loading_stays_bounded_beyond_128_memories(self):
        from app.services.daily_action_candidates import load_daily_action_candidates

        organization_id = uuid4()
        memories = [self._memory(title=f"Action {index}") for index in range(129)]
        for memory in memories:
            memory.organization_id = organization_id
        db = AsyncMock()
        db.execute.side_effect = [
            _ScalarResult(memories),
            _RowResult([self._evidence_pair(memory) for memory in memories]),
            _ScalarResult([]),
        ]

        result = await load_daily_action_candidates(
            db,
            organization_id=organization_id,
            user_id=uuid4(),
            role="member",
            limit=200,
        )

        self.assertEqual(len(result), 129)
        self.assertEqual(db.execute.await_count, 3)


if __name__ == "__main__":
    unittest.main()
