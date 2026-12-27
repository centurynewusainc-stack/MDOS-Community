import unittest
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.api.v1.documents import (
    apply_structure_upgrade,
    create_document,
    delete_document,
    get_document,
    list_document_versions,
    rebuild_document_structure,
    restore_deleted_document,
    restore_document_version,
    set_document_lock,
    update_document,
)
from app.models.document import Document, DocumentVersion, Folder
from app.schemas.document import (
    DocumentCreate,
    DocumentLockUpdate,
    DocumentStructureUpgradeRequest,
    DocumentUpdate,
)


class _Rows:
    def __init__(self, rows=(), scalar=None):
        self._rows = list(rows)
        self._scalar = scalar

    def scalars(self):
        return self

    def all(self):
        return self._rows

    def scalar_one_or_none(self):
        return self._scalar


class _BoundaryDB:
    """Return a foreign row even when a caller's SQL predicate should exclude it.

    This exercises result-level tenant and ACL validation rather than merely
    asserting that a mocked SQL string contains particular column names.
    """

    def __init__(self, document=None, version=None, folder=None):
        self.document = document
        self.version = version
        self.folder = folder
        self.added = []
        self.rollback_count = 0
        self.commit_count = 0
        self.no_autoflush = nullcontext()

    async def execute(self, statement):
        rendered = str(statement)
        if "FROM document_versions" in rendered:
            rows = [self.version] if self.version is not None else []
            return _Rows(rows, self.version)
        if "FROM document_chunks" in rendered:
            return _Rows()
        if "FROM documents" in rendered:
            return _Rows([self.document], self.document)
        if "FROM folders" in rendered:
            return _Rows()
        if "FROM organization_settings" in rendered:
            return _Rows()
        raise AssertionError(f"unexpected statement: {rendered}")

    async def scalar(self, statement):
        if "FROM folders" in str(statement):
            if self.folder is None:
                return None
            bound_values = set(statement.compile().params.values())
            if (
                self.folder.id in bound_values
                and self.folder.organization_id in bound_values
            ):
                return self.folder
            return None
        return self.document

    def add(self, value):
        if isinstance(value, Document) and value.id is None:
            value.id = uuid4()
            value.visibility = value.visibility or "organization"
            value.allowed_user_ids = value.allowed_user_ids or []
            value.ai_content_policy = value.ai_content_policy or "inherit"
            value.chunk_count = value.chunk_count or 0
            value.version = value.version or 1
            value.created_at = value.created_at or datetime.now(timezone.utc)
            value.updated_at = value.updated_at or datetime.now(timezone.utc)
        self.added.append(value)

    async def flush(self):
        return None

    async def refresh(self, _value):
        return None

    async def rollback(self):
        self.rollback_count += 1
        self.added.clear()

    async def commit(self):
        self.commit_count += 1


class StageADocumentTenantBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.organization_a = uuid4()
        self.organization_b = uuid4()
        self.user_a = SimpleNamespace(id=uuid4())
        self.user_b_id = uuid4()
        self.membership_a = SimpleNamespace(role="member")

    def _foreign_document(self, *, deleted=False):
        now = datetime.now(timezone.utc)
        return Document(
            id=uuid4(),
            organization_id=self.organization_b,
            uploaded_by=self.user_b_id,
            visibility="private",
            allowed_user_ids=[],
            title="organization-b-private.md",
            file_type="md",
            file_size=7,
            content="private",
            content_hash="a" * 64,
            summary=None,
            tags={},
            chunk_count=0,
            is_processed=True,
            version=1,
            ai_content_policy="inherit",
            deleted_at=now if deleted else None,
            created_at=now,
            updated_at=now,
        )

    def _owned_document(self, *, deleted=False, tags=None):
        document = self._foreign_document(deleted=deleted)
        document.organization_id = self.organization_a
        document.uploaded_by = self.user_a.id
        document.visibility = "private"
        document.tags = dict(tags or {})
        return document

    async def _assert_hidden(self, awaitable):
        with self.assertRaises(HTTPException) as raised:
            await awaitable
        self.assertIn(raised.exception.status_code, (403, 404))

    async def test_member_cannot_read_foreign_private_document_by_known_id(self):
        document = self._foreign_document()
        await self._assert_hidden(get_document(
            document.id,
            self.organization_a,
            self.user_a,
            _BoundaryDB(document),
            self.membership_a,
        ))

    async def test_member_cannot_classify_or_mutate_foreign_private_document(self):
        document = self._foreign_document()
        original_title = document.title
        classifier = AsyncMock(return_value={
            "category": "团队知识",
            "labels": ["团队知识"],
            "summary": "summary",
        })
        with patch("app.services.document_processing.classify_document", new=classifier):
            await self._assert_hidden(update_document(
                document.id,
                DocumentUpdate(title="stolen.md"),
                self.organization_a,
                self.user_a,
                _BoundaryDB(document),
                self.membership_a,
            ))
        self.assertEqual(document.title, original_title)

    async def test_member_cannot_rebuild_foreign_private_document_index(self):
        document = self._foreign_document()
        staged = SimpleNamespace(
            document_id=document.id,
            generation=uuid4(),
            prior_generation=None,
            chunk_count=0,
        )
        with (
            patch(
                "app.api.v1.documents._embedding_key",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.documents.refresh_document_index",
                new=AsyncMock(return_value=staged),
            ),
            patch(
                "app.api.v1.documents.promote_document_index",
                new=AsyncMock(),
            ),
            patch(
                "app.api.v1.documents.commit_promoted_index",
                new=AsyncMock(),
            ),
        ):
            await self._assert_hidden(rebuild_document_structure(
                document.id,
                self.organization_a,
                self.user_a,
                _BoundaryDB(document),
                self.membership_a,
            ))

    async def test_member_cannot_batch_upgrade_foreign_private_document_index(self):
        document = self._foreign_document()
        plan = {
            "total_documents": 1,
            "ready_count": 0,
            "legacy_count": 1,
            "empty_count": 0,
            "upgradeable_count": 1,
            "items": [{
                "document_id": document.id,
                "title": document.title,
                "status": "legacy",
                "provenance_after_upgrade": "legacy_content",
            }],
        }
        staged = SimpleNamespace(
            document_id=document.id,
            generation=uuid4(),
            prior_generation=None,
            chunk_count=0,
        )
        with (
            patch(
                "app.api.v1.documents.build_structure_upgrade_plan",
                new=AsyncMock(side_effect=[plan, plan]),
            ),
            patch(
                "app.api.v1.documents._embedding_key",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.documents.refresh_document_index",
                new=AsyncMock(return_value=staged),
            ),
            patch(
                "app.api.v1.documents.promote_document_index",
                new=AsyncMock(),
            ),
            patch(
                "app.api.v1.documents.commit_promoted_index",
                new=AsyncMock(),
            ),
        ):
            result = await apply_structure_upgrade(
                DocumentStructureUpgradeRequest(document_ids=[document.id]),
                self.organization_a,
                self.user_a,
                _BoundaryDB(document),
                self.membership_a,
            )

        self.assertEqual(result["upgraded"], [])
        self.assertEqual(
            result["skipped"],
            [{
                "document_id": str(document.id),
                "reason": "文档不存在、已删除或无权访问",
            }],
        )

    async def test_member_cannot_lock_foreign_private_document(self):
        document = self._foreign_document()
        await self._assert_hidden(set_document_lock(
            document.id,
            DocumentLockUpdate(locked=True),
            self.organization_a,
            self.user_a,
            _BoundaryDB(document),
            self.membership_a,
        ))
        self.assertNotIn("locked", document.tags)

    async def test_member_cannot_list_or_restore_foreign_document_versions(self):
        document = self._foreign_document()
        version = DocumentVersion(
            id=uuid4(),
            document_id=document.id,
            version=1,
            title="old.md",
            content="old",
            file_size=3,
            created_by=self.user_b_id,
            created_at=datetime.now(timezone.utc),
        )
        await self._assert_hidden(list_document_versions(
            document.id,
            self.organization_a,
            self.user_a,
            _BoundaryDB(document, version),
            self.membership_a,
        ))
        with (
            patch(
                "app.api.v1.documents._embedding_key",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.documents.refresh_and_commit_document_index",
                new=AsyncMock(),
            ),
        ):
            await self._assert_hidden(restore_document_version(
                document.id,
                version.id,
                self.organization_a,
                self.user_a,
                _BoundaryDB(document, version),
                self.membership_a,
            ))
        self.assertEqual(document.title, "organization-b-private.md")
        self.assertEqual(document.version, 1)

    async def test_member_cannot_delete_foreign_private_document(self):
        document = self._foreign_document()
        with patch("app.services.rag_service.delete_document"):
            await self._assert_hidden(delete_document(
                document.id,
                self.organization_a,
                self.user_a,
                _BoundaryDB(document),
                self.membership_a,
            ))
        self.assertIsNone(document.deleted_at)

    async def test_member_cannot_restore_foreign_private_deleted_document(self):
        document = self._foreign_document(deleted=True)
        deleted_at = document.deleted_at
        with (
            patch(
                "app.api.v1.documents._embedding_key",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.documents.refresh_and_commit_document_index",
                new=AsyncMock(),
            ),
        ):
            await self._assert_hidden(restore_deleted_document(
                document.id,
                self.organization_a,
                self.user_a,
                _BoundaryDB(document),
                self.membership_a,
            ))
        self.assertEqual(document.deleted_at, deleted_at)


class StageADocumentMutationFailureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.organization_a = uuid4()
        self.organization_b = uuid4()
        self.user_a = SimpleNamespace(id=uuid4())
        self.user_b_id = uuid4()
        self.membership_a = SimpleNamespace(role="member")

    def _owned_document(self, *, deleted=False, tags=None):
        now = datetime.now(timezone.utc)
        return Document(
            id=uuid4(),
            organization_id=self.organization_a,
            uploaded_by=self.user_a.id,
            visibility="private",
            allowed_user_ids=[],
            title="owned.md",
            file_type="md",
            file_size=7,
            content="private",
            content_hash="a" * 64,
            summary=None,
            tags=dict(tags or {}),
            chunk_count=0,
            is_processed=True,
            version=1,
            ai_content_policy="inherit",
            deleted_at=now if deleted else None,
            created_at=now,
            updated_at=now,
        )

    async def _assert_server_error(self, awaitable):
        with self.assertRaises(HTTPException) as raised:
            await awaitable
        self.assertEqual(raised.exception.status_code, 500)

    async def test_create_saves_before_background_indexing(self):
        db = _BoundaryDB()
        job = SimpleNamespace(id=uuid4())
        with (
            patch(
                "app.api.v1.documents._check_document_limit",
                new=AsyncMock(),
            ),
            patch(
                "app.api.v1.documents.load_ai_execution_policy",
                new=AsyncMock(return_value=SimpleNamespace(mode="disabled")),
            ),
            patch(
                "app.services.document_processing.classify_document",
                new=AsyncMock(return_value={
                    "category": "团队知识",
                    "labels": ["团队知识"],
                    "summary": "summary",
                }),
            ),
            patch(
                "app.api.v1.documents.enqueue_document_processing_job",
                new=AsyncMock(return_value=job),
            ),
            patch("app.api.v1.documents.enqueue_ingestion_job") as enqueue,
            patch(
                "app.api.v1.documents._document_response",
                new=AsyncMock(return_value="saved"),
            ),
        ):
            result = await create_document(
                DocumentCreate(title="new.md", content="new"),
                self.organization_a,
                self.user_a,
                db,
                self.membership_a,
            )

        self.assertEqual(result, "saved")
        self.assertEqual(db.commit_count, 1)
        self.assertEqual(db.rollback_count, 0)
        enqueue.assert_called_once_with(job.id)

    async def test_update_saves_new_version_before_background_indexing(self):
        document = self._owned_document()
        db = _BoundaryDB(document)
        job = SimpleNamespace(id=uuid4())
        with (
            patch(
                "app.api.v1.documents.load_ai_execution_policy",
                new=AsyncMock(return_value=SimpleNamespace(mode="disabled")),
            ),
            patch(
                "app.services.document_processing.classify_document",
                new=AsyncMock(return_value={
                    "category": "团队知识",
                    "labels": ["团队知识"],
                    "summary": "updated",
                }),
            ),
            patch(
                "app.api.v1.documents.enqueue_document_processing_job",
                new=AsyncMock(return_value=job),
            ),
            patch("app.api.v1.documents.enqueue_ingestion_job") as enqueue,
            patch(
                "app.api.v1.documents._document_response",
                new=AsyncMock(return_value="updated"),
            ),
        ):
            result = await update_document(
                document.id,
                DocumentUpdate(title="changed.md", content="changed"),
                self.organization_a,
                self.user_a,
                db,
                self.membership_a,
            )

        self.assertEqual(result, "updated")
        self.assertEqual(document.title, "changed.md")
        self.assertEqual(document.content, "changed")
        self.assertEqual(document.version, 2)
        self.assertFalse(document.is_processed)
        self.assertEqual(db.commit_count, 1)
        self.assertEqual(db.rollback_count, 0)
        enqueue.assert_called_once_with(job.id)

    async def test_version_restore_generic_index_failure_restores_document_and_discards_side_effects(self):
        document = self._owned_document()
        version = DocumentVersion(
            id=uuid4(),
            document_id=document.id,
            version=0,
            title="old.md",
            content="old",
            file_size=3,
            created_by=self.user_a.id,
            created_at=datetime.now(timezone.utc),
        )
        original = (
            document.title,
            document.content,
            document.content_hash,
            document.file_size,
            document.version,
            document.active_index_generation,
            document.chunk_count,
            document.is_processed,
        )
        async def fail_after_index_mutation(_db, indexed_document, **_kwargs):
            indexed_document.active_index_generation = uuid4()
            indexed_document.chunk_count = 99
            indexed_document.is_processed = False
            raise RuntimeError("qdrant offline")

        db = _BoundaryDB(document, version)
        with (
            patch(
                "app.api.v1.documents._embedding_key",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.documents.refresh_and_commit_document_index",
                new=AsyncMock(side_effect=fail_after_index_mutation),
            ),
        ):
            await self._assert_server_error(restore_document_version(
                document.id,
                version.id,
                self.organization_a,
                self.user_a,
                db,
                self.membership_a,
            ))

        self.assertEqual(
            (
                document.title,
                document.content,
                document.content_hash,
                document.file_size,
                document.version,
                document.active_index_generation,
                document.chunk_count,
                document.is_processed,
            ),
            original,
        )
        self.assertEqual(db.rollback_count, 1)
        self.assertEqual(db.added, [])

    async def test_recycle_restore_generic_index_failure_restores_deletion_and_discards_side_effects(self):
        document = self._owned_document(deleted=True)
        document.deleted_by = self.user_a.id
        document.deletion_reason = "user delete"
        document.merged_into_id = uuid4()
        original = (
            document.deleted_at,
            document.deleted_by,
            document.deletion_reason,
            document.merged_into_id,
            document.active_index_generation,
            document.chunk_count,
            document.is_processed,
        )
        async def fail_after_index_mutation(_db, indexed_document, **_kwargs):
            indexed_document.active_index_generation = uuid4()
            indexed_document.chunk_count = 99
            indexed_document.is_processed = False
            raise RuntimeError("commit failed")

        db = _BoundaryDB(document)
        with (
            patch(
                "app.api.v1.documents._embedding_key",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.documents.refresh_and_commit_document_index",
                new=AsyncMock(side_effect=fail_after_index_mutation),
            ),
        ):
            await self._assert_server_error(restore_deleted_document(
                document.id,
                self.organization_a,
                self.user_a,
                db,
                self.membership_a,
            ))

        self.assertEqual(
            (
                document.deleted_at,
                document.deleted_by,
                document.deletion_reason,
                document.merged_into_id,
                document.active_index_generation,
                document.chunk_count,
                document.is_processed,
            ),
            original,
        )
        self.assertEqual(db.rollback_count, 1)
        self.assertEqual(db.added, [])

    async def test_update_rejects_foreign_folder_before_mutating_document(self):
        document = self._owned_document()
        original_folder_id = document.folder_id
        foreign_folder = Folder(
            id=uuid4(),
            organization_id=self.organization_b,
            name="foreign",
            ai_content_policy="inherit",
        )
        db = _BoundaryDB(document, folder=foreign_folder)

        with self.assertRaises(HTTPException) as raised:
            await update_document(
                document.id,
                DocumentUpdate(folder_id=foreign_folder.id),
                self.organization_a,
                self.user_a,
                db,
                self.membership_a,
            )

        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(document.folder_id, original_folder_id)
        self.assertEqual(db.added, [])

    async def test_rebuild_rejects_locked_and_source_read_only_before_indexing(self):
        cases = (
            ({"locked": True}, 423),
            ({"source_read_only": True}, 409),
        )
        for tags, expected_status in cases:
            with self.subTest(tags=tags):
                document = self._owned_document(tags=tags)
                embedding_key = AsyncMock(return_value=None)
                refresh_index = AsyncMock()
                promote_index = AsyncMock()
                commit_index = AsyncMock()
                with (
                    patch("app.api.v1.documents._embedding_key", new=embedding_key),
                    patch("app.api.v1.documents.refresh_document_index", new=refresh_index),
                    patch("app.api.v1.documents.promote_document_index", new=promote_index),
                    patch("app.api.v1.documents.commit_promoted_index", new=commit_index),
                ):
                    with self.assertRaises(HTTPException) as raised:
                        await rebuild_document_structure(
                            document.id,
                            self.organization_a,
                            self.user_a,
                            _BoundaryDB(document),
                            self.membership_a,
                        )

                self.assertEqual(raised.exception.status_code, expected_status)
                embedding_key.assert_not_awaited()
                refresh_index.assert_not_awaited()
                promote_index.assert_not_awaited()
                commit_index.assert_not_awaited()

    async def test_batch_upgrade_skips_locked_and_source_read_only_before_indexing(self):
        cases = (
            ({"locked": True}, "该文档已锁定，解锁后才能修改"),
            ({"source_read_only": True}, "该文档由本地只读数据源同步；请修改源文件后重新同步"),
        )
        for tags, expected_reason in cases:
            with self.subTest(tags=tags):
                document = self._owned_document(tags=tags)
                plan = {
                    "total_documents": 1,
                    "ready_count": 0,
                    "legacy_count": 1,
                    "empty_count": 0,
                    "upgradeable_count": 1,
                    "items": [{
                        "document_id": document.id,
                        "title": document.title,
                        "status": "legacy",
                        "provenance_after_upgrade": "legacy_content",
                        "locked": bool(tags.get("locked")),
                        "source_read_only": bool(tags.get("source_read_only")),
                    }],
                }
                embedding_key = AsyncMock(return_value=None)
                refresh_index = AsyncMock(return_value=SimpleNamespace(
                    document_id=document.id,
                    generation=uuid4(),
                    prior_generation=None,
                    chunk_count=0,
                ))
                promote_index = AsyncMock()
                commit_index = AsyncMock()
                db = _BoundaryDB(document)
                with (
                    patch(
                        "app.api.v1.documents.build_structure_upgrade_plan",
                        new=AsyncMock(side_effect=[plan, plan]),
                    ),
                    patch("app.api.v1.documents._embedding_key", new=embedding_key),
                    patch("app.api.v1.documents.refresh_document_index", new=refresh_index),
                    patch("app.api.v1.documents.promote_document_index", new=promote_index),
                    patch("app.api.v1.documents.commit_promoted_index", new=commit_index),
                ):
                    result = await apply_structure_upgrade(
                        DocumentStructureUpgradeRequest(document_ids=[document.id]),
                        self.organization_a,
                        self.user_a,
                        db,
                        self.membership_a,
                    )

                self.assertEqual(result["upgraded"], [])
                self.assertEqual(result["failed"], [])
                self.assertEqual(result["skipped"], [{
                    "document_id": str(document.id),
                    "title": document.title,
                    "reason": expected_reason,
                }])
                self.assertEqual(db.added, [])
                embedding_key.assert_not_awaited()
                refresh_index.assert_not_awaited()
                promote_index.assert_not_awaited()
                commit_index.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
