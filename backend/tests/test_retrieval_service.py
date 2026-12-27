import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.models.document import Document, DocumentChunk
from app.services.retrieval_service import (
    cited_evidence,
    retrieve_evidence,
    search_active_document_vectors,
)


def _policy_row(document):
    return (
        document.id,
        document.organization_id,
        document.folder_id,
        document.tags,
        document.ai_content_policy,
    )


class CitationTests(unittest.TestCase):
    def test_accepts_only_retrieved_evidence_ids_in_first_seen_order(self):
        evidence = [
            {"citation_id": "S1", "document_id": "one"},
            {"citation_id": "S2", "document_id": "two"},
        ]
        cited = cited_evidence("判断 [S2]，重复 [S2]，伪造 [S9]，补充 [S1]。", evidence)
        self.assertEqual([item["citation_id"] for item in cited], ["S2", "S1"])

    def test_does_not_claim_uncited_context_as_a_source(self):
        evidence = [{"citation_id": "S1", "document_id": "one"}]
        self.assertEqual(cited_evidence("这是没有引用的回答。", evidence), [])


class GenerationFilterTests(unittest.IsolatedAsyncioTestCase):
    async def test_large_organization_embeds_each_user_query_only_once(self):
        batch_limit = 128
        organization_id = uuid4()
        rows = [(uuid4(), uuid4()) for _ in range(batch_limit * 2 + 1)]
        documents = [
            Document(
                id=document_id,
                organization_id=organization_id,
                uploaded_by=uuid4(),
                title=f"document {index}",
                file_type="md",
                active_index_generation=generation,
            )
            for index, (document_id, generation) in enumerate(rows)
        ]

        class ScopeResult:
            def __init__(self, values):
                self.values = values

            def all(self):
                return self.values

            def scalars(self):
                return self

        class PagingDb:
            def __init__(self):
                self.policy_offset = 0
                self.generation_offset = 0

            async def execute(self, statement):
                rendered = str(statement)
                if "documents.tags" in rendered:
                    page = documents[
                        self.policy_offset:self.policy_offset + batch_limit
                    ]
                    self.policy_offset += len(page)
                    return ScopeResult([_policy_row(item) for item in page])
                page = rows[
                    self.generation_offset:self.generation_offset + batch_limit
                ]
                self.generation_offset += len(page)
                return ScopeResult(page)

        query_vector = [0.25, -0.25]
        client = SimpleNamespace(
            query_points=unittest.mock.Mock(
                return_value=SimpleNamespace(points=[])
            )
        )
        with (
            patch("app.services.rag_service.ensure_collection"),
            patch(
                "app.services.rag_service.get_embedding",
                return_value=query_vector,
            ) as embedding,
            patch("app.services.rag_service.qdrant_client", client),
        ):
            results = await search_active_document_vectors(
                PagingDb(),
                organization_id,
                "one user query",
                top_k=5,
                user_id=uuid4(),
                role="admin",
            )

        self.assertEqual(results, [])
        self.assertEqual(embedding.call_count, 1)
        self.assertEqual(client.query_points.call_count, 3)
        self.assertTrue(all(
            call.kwargs["query"] is query_vector
            for call in client.query_points.call_args_list
        ))

    async def test_retrieval_discards_stale_generation_before_accepting_vector_score(self):
        document_id = uuid4()
        chunk_id = uuid4()
        active_generation = uuid4()
        stale_generation = uuid4()
        document = Document(
            id=document_id,
            organization_id=uuid4(),
            uploaded_by=uuid4(),
            title="current",
            file_type="md",
        )
        document.active_index_generation = active_generation
        chunk = DocumentChunk(
            id=chunk_id,
            document_id=document_id,
            chunk_index=0,
            content="current content",
            token_count=2,
            metadata_={},
        )
        chunk.index_generation = active_generation

        class PairResult:
            def one_or_none(self):
                return (document, chunk)

        class ScopeResult:
            def __init__(self, rows):
                self.rows = rows

            def all(self):
                return self.rows

            def scalars(self):
                return self

        db = SimpleNamespace(
            execute=AsyncMock(side_effect=[
                ScopeResult([_policy_row(document)]),
                ScopeResult([(document_id, active_generation)]),
                PairResult(),
                PairResult(),
            ])
        )
        stale = {
            "doc_id": str(document_id),
            "chunk_id": str(chunk_id),
            "chunk_index": 0,
            "index_generation": str(stale_generation),
            "score": 0.99,
        }
        current = {
            "doc_id": str(document_id),
            "chunk_id": str(chunk_id),
            "chunk_index": 0,
            "index_generation": str(active_generation),
            "score": 0.41,
        }

        with (
            patch("app.services.rag_service.get_embedding", return_value=[0.1]),
            patch(
                "app.services.rag_service.search_documents",
                return_value=[stale, current],
            ) as search,
        ):
            evidence = await retrieve_evidence(
                db,
                uuid4(),
                "current",
                top_k=1,
                user_id=uuid4(),
                role="admin",
            )

        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["relevance_score"], 0.41)
        self.assertEqual(
            search.call_args.kwargs["active_generations"],
            {str(document_id): str(active_generation)},
        )

    async def test_large_organization_batches_generation_filters_without_losing_active_hit(self):
        batch_limit = 128
        organization_id = uuid4()
        rows = [(uuid4(), uuid4()) for _ in range(batch_limit * 2 + 1)]
        target_id, target_generation = rows[-1]
        chunk_id = uuid4()
        document = Document(
            id=target_id,
            organization_id=organization_id,
            uploaded_by=uuid4(),
            title="last active document",
            file_type="md",
            active_index_generation=target_generation,
        )
        chunk = DocumentChunk(
            id=chunk_id,
            document_id=target_id,
            chunk_index=0,
            content="needle",
            token_count=1,
            index_generation=target_generation,
            metadata_={},
        )
        documents = [
            Document(
                id=document_id,
                organization_id=organization_id,
                uploaded_by=uuid4(),
                title=f"document {index}",
                file_type="md",
                active_index_generation=generation,
            )
            for index, (document_id, generation) in enumerate(rows[:-1])
        ] + [document]

        class ScopeResult:
            def __init__(self, values):
                self.values = values

            def all(self):
                return self.values

            def scalars(self):
                return self

        class PairResult:
            def one_or_none(self):
                return (document, chunk)

        class PagingDb:
            def __init__(self):
                self.policy_offset = 0
                self.generation_offset = 0

            async def execute(self, statement):
                if "JOIN document_chunks" in str(statement):
                    return PairResult()
                rendered = str(statement)
                if "documents.tags" in rendered:
                    page = documents[
                        self.policy_offset:self.policy_offset + batch_limit
                    ]
                    self.policy_offset += len(page)
                    return ScopeResult([_policy_row(item) for item in page])
                page = rows[
                    self.generation_offset:self.generation_offset + batch_limit
                ]
                self.generation_offset += len(page)
                return ScopeResult(page)

        request_sizes: list[int] = []

        def fake_search(*_args, active_generations, **_kwargs):
            request_sizes.append(len(active_generations))
            if str(target_id) not in active_generations:
                return []
            return [{
                "doc_id": str(target_id),
                "chunk_id": str(chunk_id),
                "chunk_index": 0,
                "index_generation": str(target_generation),
                "content": "needle",
                "score": 0.9,
            }]

        with (
            patch("app.services.rag_service.get_embedding", return_value=[0.1]),
            patch("app.services.rag_service.search_documents", side_effect=fake_search),
        ):
            evidence = await retrieve_evidence(
                PagingDb(),
                organization_id,
                "!",
                top_k=1,
                user_id=uuid4(),
                role="admin",
            )

        self.assertTrue(request_sizes)
        self.assertLessEqual(max(request_sizes), batch_limit)
        self.assertEqual([item["document_id"] for item in evidence], [str(target_id)])


class DocumentScopedGenerationTests(unittest.IsolatedAsyncioTestCase):
    async def _retrieve(self, document, chunks):
        statements = []

        class Result:
            def __init__(self, *, scalar=None, rows=()):
                self.scalar = scalar
                self.rows = list(rows)

            def scalar_one_or_none(self):
                return self.scalar

            def scalars(self):
                return self

            def all(self):
                return self.rows

        class GenerationDB:
            async def execute(self, statement):
                rendered = str(statement)
                statements.append(rendered)
                if "FROM documents" in rendered and "document_chunks" not in rendered:
                    return Result(scalar=document)
                if "FROM document_chunks" in rendered:
                    if "IS NOT DISTINCT FROM" in rendered:
                        rows = [
                            chunk for chunk in chunks
                            if chunk.index_generation == document.active_index_generation
                        ]
                    else:
                        rows = chunks
                    return Result(rows=rows)
                raise AssertionError(f"unexpected statement: {rendered}")

        evidence = await retrieve_evidence(
            GenerationDB(),
            document.organization_id,
            "needle",
            document_id=document.id,
            top_k=5,
            user_id=document.uploaded_by,
            role="member",
        )
        chunk_statement = next(
            statement for statement in statements
            if "FROM document_chunks" in statement
        )
        return evidence, chunk_statement

    async def test_document_scope_returns_only_active_generation_from_mixed_chunks(self):
        active_generation = uuid4()
        document = Document(
            id=uuid4(),
            organization_id=uuid4(),
            uploaded_by=uuid4(),
            title="mixed generations",
            file_type="md",
            active_index_generation=active_generation,
        )
        active = DocumentChunk(
            id=uuid4(),
            document_id=document.id,
            chunk_index=0,
            content="needle active",
            token_count=2,
            index_generation=active_generation,
            metadata_={},
        )
        stale = DocumentChunk(
            id=uuid4(),
            document_id=document.id,
            chunk_index=1,
            content="needle needle stale",
            token_count=3,
            index_generation=uuid4(),
            metadata_={},
        )

        evidence, statement = await self._retrieve(document, [active, stale])

        self.assertEqual([item["chunk_id"] for item in evidence], [str(active.id)])
        self.assertIn("IS NOT DISTINCT FROM", statement)
        self.assertIn("document_chunks.index_generation", statement)
        self.assertIn("documents.active_index_generation", statement)

    async def test_document_scope_keeps_legacy_none_generation_only(self):
        document = Document(
            id=uuid4(),
            organization_id=uuid4(),
            uploaded_by=uuid4(),
            title="legacy generation",
            file_type="md",
            active_index_generation=None,
        )
        legacy = DocumentChunk(
            id=uuid4(),
            document_id=document.id,
            chunk_index=0,
            content="needle legacy",
            token_count=2,
            index_generation=None,
            metadata_={},
        )
        stale = DocumentChunk(
            id=uuid4(),
            document_id=document.id,
            chunk_index=1,
            content="needle stale",
            token_count=2,
            index_generation=uuid4(),
            metadata_={},
        )

        evidence, _statement = await self._retrieve(document, [legacy, stale])

        self.assertEqual([item["chunk_id"] for item in evidence], [str(legacy.id)])


if __name__ == "__main__":
    unittest.main()
