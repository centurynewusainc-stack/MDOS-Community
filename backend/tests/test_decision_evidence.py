from __future__ import annotations

import unittest
from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from pydantic import ValidationError


class DecisionEvidenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.organization_id = uuid4()
        self.user_id = uuid4()
        self.decision = SimpleNamespace(
            id=uuid4(),
            organization_id=self.organization_id,
            created_by=self.user_id,
            visibility="private",
            allowed_user_ids=[],
            status="open",
        )
        self.actor = SimpleNamespace(id=self.user_id)
        self.membership = SimpleNamespace(
            organization_id=self.organization_id,
            user_id=self.user_id,
            role="member",
        )
        self.memory_id = uuid4()
        self.memory_evidence_id = uuid4()
        self.document_id = uuid4()
        self.secret_quote = "仅授权成员可见的原始证据"
        content = f"前文。{self.secret_quote}。后文"
        quote_start = content.index(self.secret_quote)
        quote_end = quote_start + len(self.secret_quote)
        content_hash = sha256(content.encode("utf-8")).hexdigest()
        self.memory = SimpleNamespace(
            id=self.memory_id,
            organization_id=self.organization_id,
            title="服务端记忆标题",
            content="服务端记忆内容",
            confidence=0.91,
            status="confirmed",
        )
        self.source = SimpleNamespace(
            id=self.memory_evidence_id,
            memory_id=self.memory_id,
            document_id=self.document_id,
            document_version=3,
            document_content_hash=content_hash,
            index_generation=uuid4(),
            source_quote=self.secret_quote,
            quote_start=quote_start,
            quote_end=quote_end,
            quote_hash=sha256(self.secret_quote.encode("utf-8")).hexdigest(),
        )
        self.document = SimpleNamespace(
            id=self.document_id,
            title="服务端文档标题",
            content=content,
            content_hash=content_hash,
            version=3,
            active_index_generation=self.source.index_generation,
            deleted_at=None,
        )

    async def test_attach_uses_server_owned_quote_and_fields(self):
        from app.services.decision_evidence import attach_verified_evidence

        db = AsyncMock()
        db.add = MagicMock()
        result = MagicMock()
        result.one_or_none.return_value = (
            self.source,
            self.document,
        )
        db.execute.return_value = result
        with patch(
            "app.services.decision_evidence.load_accessible_memory",
            AsyncMock(return_value=self.memory),
        ):
            row = await attach_verified_evidence(
                db,
                decision=self.decision,
                memory_id=self.memory_id,
                memory_evidence_id=self.memory_evidence_id,
                stance="support",
                note="董事会已核对",
                actor=self.actor,
                membership=self.membership,
            )

        self.assertEqual(row.title, self.memory.title)
        self.assertEqual(row.content, self.memory.content)
        self.assertEqual(row.source_quote, self.secret_quote)
        self.assertEqual(row.document_id, self.document_id)
        self.assertEqual(row.provenance_status, "verified")
        self.assertEqual(row.created_by, self.user_id)
        db.add.assert_called_once_with(row)
        db.flush.assert_awaited_once()
        db.commit.assert_not_awaited()

    async def test_attach_rejects_foreign_or_inaccessible_memory_without_writing(self):
        from app.services.decision_evidence import (
            DecisionEvidenceUnavailable,
            attach_verified_evidence,
        )

        db = AsyncMock()
        db.add = MagicMock()
        with patch(
            "app.services.decision_evidence.load_accessible_memory",
            AsyncMock(return_value=None),
        ):
            with self.assertRaises(DecisionEvidenceUnavailable):
                await attach_verified_evidence(
                    db,
                    decision=self.decision,
                    memory_id=uuid4(),
                    memory_evidence_id=uuid4(),
                    stance="support",
                    note=None,
                    actor=self.actor,
                    membership=self.membership,
                )

        db.add.assert_not_called()
        db.flush.assert_not_awaited()
        db.commit.assert_not_awaited()

    async def test_revoked_evidence_is_redacted(self):
        from app.models.decision import DecisionEvidence
        from app.services.decision_evidence import (
            load_current_decision_evidence,
            serialize_decision_evidence,
        )

        row = DecisionEvidence(
            id=uuid4(),
            decision_id=self.decision.id,
            evidence_type="support",
            title=self.memory.title,
            content=self.memory.content,
            source_quote=self.secret_quote,
            memory_id=self.memory_id,
            memory_evidence_id=self.memory_evidence_id,
            source_memory_id_snapshot=self.memory_id,
            source_memory_evidence_id_snapshot=self.memory_evidence_id,
            document_id=self.document_id,
            provenance_status="verified",
            created_by=self.user_id,
        )
        db = AsyncMock()
        with patch(
            "app.services.decision_evidence.load_accessible_memory",
            AsyncMock(return_value=None),
        ):
            state = await load_current_decision_evidence(
                db,
                row=row,
                organization_id=self.organization_id,
                user_id=self.user_id,
                role="member",
            )

        payload = serialize_decision_evidence(state)
        self.assertFalse(payload["current"])
        self.assertEqual(payload["invalidation_reason"], "evidence_revoked")
        self.assertEqual(payload["title"], "来源已不可访问")
        self.assertNotIn(self.secret_quote, str(payload))
        db.execute.assert_not_awaited()

    async def test_document_version_change_marks_evidence_stale_and_redacts(self):
        from app.models.decision import DecisionEvidence
        from app.services.decision_evidence import (
            load_current_decision_evidence,
            serialize_decision_evidence,
        )

        row = DecisionEvidence(
            id=uuid4(),
            decision_id=self.decision.id,
            evidence_type="against",
            title=self.memory.title,
            content=self.memory.content,
            source_quote=self.secret_quote,
            memory_id=self.memory_id,
            memory_evidence_id=self.memory_evidence_id,
            source_memory_id_snapshot=self.memory_id,
            source_memory_evidence_id_snapshot=self.memory_evidence_id,
            document_id=self.document_id,
            provenance_status="verified",
            created_by=self.user_id,
        )
        stale_document = SimpleNamespace(**vars(self.document))
        stale_document.version = 4
        db = AsyncMock()
        result = MagicMock()
        result.one_or_none.return_value = (
            self.source,
            stale_document,
        )
        db.execute.return_value = result
        with patch(
            "app.services.decision_evidence.load_accessible_memory",
            AsyncMock(return_value=self.memory),
        ):
            state = await load_current_decision_evidence(
                db,
                row=row,
                organization_id=self.organization_id,
                user_id=self.user_id,
                role="member",
            )

        payload = serialize_decision_evidence(state)
        self.assertFalse(payload["current"])
        self.assertEqual(payload["invalidation_reason"], "evidence_stale")
        self.assertEqual(payload["title"], "来源已过期")
        self.assertNotIn(self.secret_quote, str(payload))

    async def test_current_verified_evidence_serializes_server_source(self):
        from app.models.decision import DecisionEvidence
        from app.services.decision_evidence import (
            load_current_decision_evidence,
            serialize_decision_evidence,
        )

        row = DecisionEvidence(
            id=uuid4(),
            decision_id=self.decision.id,
            evidence_type="neutral",
            title=self.memory.title,
            content=self.memory.content,
            source_quote=self.secret_quote,
            memory_id=self.memory_id,
            memory_evidence_id=self.memory_evidence_id,
            source_memory_id_snapshot=self.memory_id,
            source_memory_evidence_id_snapshot=self.memory_evidence_id,
            document_id=self.document_id,
            provenance_status="verified",
            created_by=self.user_id,
            created_at=datetime.now(timezone.utc),
        )
        db = AsyncMock()
        result = MagicMock()
        result.one_or_none.return_value = (
            self.source,
            self.document,
        )
        db.execute.return_value = result
        with patch(
            "app.services.decision_evidence.load_accessible_memory",
            AsyncMock(return_value=self.memory),
        ):
            state = await load_current_decision_evidence(
                db,
                row=row,
                organization_id=self.organization_id,
                user_id=self.user_id,
                role="member",
            )

        payload = serialize_decision_evidence(state)
        self.assertTrue(payload["current"])
        self.assertIsNone(payload["invalidation_reason"])
        self.assertEqual(payload["source_quote"], self.secret_quote)
        self.assertEqual(payload["document_title"], self.document.title)
        self.assertEqual(
            payload["open_target"], f"/knowledge?document={self.document_id}"
        )

    def test_attach_schema_forbids_client_owned_source_fields(self):
        from app.schemas.decision import DecisionEvidenceAttachRequest

        valid = {
            "memory_id": self.memory_id,
            "memory_evidence_id": self.memory_evidence_id,
            "stance": "support",
            "note": None,
            "expected_version": 1,
        }
        request = DecisionEvidenceAttachRequest(**valid)
        self.assertEqual(request.stance, "support")
        for forbidden in (
            "title",
            "content",
            "source_quote",
            "document_id",
            "document_version",
            "document_content_hash",
            "quote_start",
            "quote_end",
            "quote_hash",
            "index_generation",
        ):
            with self.subTest(field=forbidden):
                with self.assertRaises(ValidationError):
                    DecisionEvidenceAttachRequest(**valid, **{forbidden: "forged"})


if __name__ == "__main__":
    unittest.main()
