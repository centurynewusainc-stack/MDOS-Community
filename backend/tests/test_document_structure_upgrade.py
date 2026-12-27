import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from pydantic import ValidationError

from app.models.document import Document, DocumentChunk
from app.models.ingestion import ParseArtifact
from app.schemas.document import DocumentStructureUpgradeRequest
from app.api.v1.documents import (
    apply_structure_upgrade,
    get_structure_upgrade_plan,
)
from app.services.document_structure_upgrade import (
    build_structure_upgrade_plan,
    structure_status,
    upgrade_item,
)


class _ScalarRows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeDB:
    def __init__(self, *responses):
        self._responses = list(responses)

    async def scalars(self, _statement):
        return _ScalarRows(self._responses.pop(0))


def _document(title: str, content: str = "正文", tags: dict | None = None) -> Document:
    return Document(
        id=uuid4(),
        organization_id=uuid4(),
        uploaded_by=uuid4(),
        title=title,
        file_type="md",
        content=content,
        file_size=len(content),
        version=1,
        tags=tags or {},
    )


def _chunk(document_id, schema_version: str | None = None) -> DocumentChunk:
    metadata = {"chunk_schema_version": schema_version} if schema_version else {}
    return DocumentChunk(
        id=uuid4(),
        document_id=document_id,
        chunk_index=0,
        content="正文",
        token_count=2,
        metadata_=metadata,
    )


class DocumentStructureUpgradeTests(unittest.IsolatedAsyncioTestCase):
    def test_structure_status_distinguishes_empty_legacy_and_ready(self):
        document_id = uuid4()
        self.assertEqual(structure_status([]), "empty")
        self.assertEqual(structure_status([_chunk(document_id)]), "legacy")
        self.assertEqual(structure_status([_chunk(document_id, "2")]), "ready")

    def test_upgrade_item_reports_lock_and_truthful_provenance(self):
        document = _document("锁定文档", tags={"locked": True, "source_read_only": True})
        item = upgrade_item(document, [], has_matching_artifact=False)
        self.assertEqual(item["provenance_after_upgrade"], "legacy_content")
        self.assertTrue(item["locked"])
        self.assertTrue(item["source_read_only"])

    async def test_plan_only_counts_matching_parse_artifacts(self):
        organization_id = uuid4()
        legacy = _document("旧结构", content="旧结构正文")
        ready = _document("新结构", content="新结构正文")
        empty = _document("没有分块", content="没有分块正文")
        for document in (legacy, ready, empty):
            document.organization_id = organization_id

        matching_artifact = ParseArtifact(
            id=uuid4(),
            organization_id=organization_id,
            document_id=legacy.id,
            parser_name="markitdown",
            parser_version="1",
            source_extension="md",
            content_hash="a" * 64,
            content=legacy.content,
            quality_score=1.0,
        )
        stale_artifact = ParseArtifact(
            id=uuid4(),
            organization_id=organization_id,
            document_id=empty.id,
            parser_name="markitdown",
            parser_version="1",
            source_extension="md",
            content_hash="b" * 64,
            content="已经不是当前正文",
            quality_score=1.0,
        )
        db = _FakeDB(
            [legacy, ready, empty],
            [_chunk(legacy.id), _chunk(ready.id, "2")],
            [matching_artifact, stale_artifact],
        )

        plan = await build_structure_upgrade_plan(db, organization_id)

        self.assertEqual(plan["total_documents"], 3)
        self.assertEqual(plan["ready_count"], 1)
        self.assertEqual(plan["legacy_count"], 1)
        self.assertEqual(plan["empty_count"], 1)
        self.assertEqual(plan["upgradeable_count"], 2)
        items = {item["document_id"]: item for item in plan["items"]}
        self.assertTrue(items[legacy.id]["has_parse_artifact"])
        self.assertEqual(items[legacy.id]["provenance_after_upgrade"], "parse_artifact")
        self.assertFalse(items[empty.id]["has_parse_artifact"])
        self.assertEqual(items[empty.id]["provenance_after_upgrade"], "legacy_content")

    def test_request_requires_one_to_fifty_explicit_documents(self):
        with self.assertRaises(ValidationError):
            DocumentStructureUpgradeRequest(document_ids=[])
        with self.assertRaises(ValidationError):
            DocumentStructureUpgradeRequest(document_ids=[uuid4() for _ in range(51)])
        request = DocumentStructureUpgradeRequest(document_ids=[uuid4()])
        self.assertEqual(len(request.document_ids), 1)

    async def test_member_structure_upgrade_plan_omits_inaccessible_documents(self):
        statements = []

        class CapturingDB:
            async def scalars(self, statement):
                statements.append(statement)
                return _ScalarRows([])

        plan = await get_structure_upgrade_plan(
            org_id=uuid4(),
            current_user=SimpleNamespace(id=uuid4()),
            db=CapturingDB(),
            membership=SimpleNamespace(role="member"),
        )

        self.assertEqual(plan["items"], [])
        rendered = str(statements[0].whereclause)
        self.assertIn("visibility", rendered)
        self.assertIn("uploaded_by", rendered)
        self.assertIn("allowed_user_ids", rendered)

    async def test_member_structure_upgrade_apply_skips_inaccessible_requested_id(self):
        organization_id = uuid4()
        user_id = uuid4()
        private_document = _document("别人的私有文档")
        private_document.organization_id = organization_id
        private_document.visibility = "private"
        private_document.allowed_user_ids = []
        scalar_statements = []

        class ACLAwareDB:
            async def scalar(self, statement):
                scalar_statements.append(statement)
                if "visibility" in str(statement.whereclause):
                    return None
                return private_document

            async def rollback(self):
                return None

        empty_plan = {
            "total_documents": 0,
            "ready_count": 0,
            "legacy_count": 0,
            "empty_count": 0,
            "upgradeable_count": 0,
            "items": [],
        }
        with (
            patch(
                "app.api.v1.documents.build_structure_upgrade_plan",
                new=AsyncMock(side_effect=[empty_plan, empty_plan]),
            ),
            patch(
                "app.api.v1.documents._embedding_key",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.documents.refresh_document_index",
                new=AsyncMock(side_effect=AssertionError("ACL bypass reached indexing")),
            ),
        ):
            result = await apply_structure_upgrade(
                data=DocumentStructureUpgradeRequest(document_ids=[private_document.id]),
                org_id=organization_id,
                current_user=SimpleNamespace(id=user_id),
                db=ACLAwareDB(),
                membership=SimpleNamespace(role="member"),
            )

        self.assertEqual(result["upgraded"], [])
        self.assertEqual(result["failed"], [])
        self.assertEqual(
            result["skipped"],
            [{
                "document_id": str(private_document.id),
                "reason": "文档不存在、已删除或无权访问",
            }],
        )
        rendered = str(scalar_statements[0].whereclause)
        self.assertIn("visibility", rendered)
        self.assertIn("uploaded_by", rendered)
        self.assertIn("allowed_user_ids", rendered)


if __name__ == "__main__":
    unittest.main()
