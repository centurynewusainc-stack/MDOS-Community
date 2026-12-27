import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.api.v1.search import global_search


class _Rows:
    def __init__(self, rows=(), scalar=None, pair=None):
        self._rows = list(rows)
        self._scalar = scalar
        self._pair = pair

    def scalars(self):
        return self

    def all(self):
        return self._rows

    def scalar_one_or_none(self):
        return self._scalar

    def one_or_none(self):
        return self._pair


class GlobalSearchGenerationTests(unittest.IsolatedAsyncioTestCase):
    async def test_global_search_discards_qdrant_rows_from_inactive_generation(self):
        org_id = uuid4()
        document_id = uuid4()
        chunk_id = uuid4()
        active_generation = uuid4()
        stale_generation = uuid4()
        document = SimpleNamespace(
            id=document_id,
            organization_id=org_id,
            title="current",
            active_index_generation=active_generation,
            folder_id=None,
            tags=None,
        )
        chunk = SimpleNamespace(
            id=chunk_id,
            document_id=document_id,
            chunk_index=0,
            index_generation=active_generation,
        )
        initial = [
            _Rows(scalar=SimpleNamespace(role="admin")),
            _Rows(),
            _Rows(),
            _Rows(),
            _Rows(),
            _Rows(),
        ]
        db = SimpleNamespace(
            execute=AsyncMock(
                side_effect=initial
                + [
                    _Rows(rows=[(
                        document.id,
                        document.organization_id,
                        document.folder_id,
                        document.tags,
                        "inherit",
                    )]),
                    _Rows(rows=[(document_id, active_generation)]),
                    _Rows(pair=(document, chunk)),
                    _Rows(pair=(document, chunk)),
                ]
            )
        )
        stale = {
            "doc_id": str(document_id),
            "chunk_id": str(chunk_id),
            "chunk_index": 0,
            "index_generation": str(stale_generation),
            "title": "stale",
            "content": "stale content",
            "score": 0.99,
        }
        current = {
            "doc_id": str(document_id),
            "chunk_id": str(chunk_id),
            "chunk_index": 0,
            "index_generation": str(active_generation),
            "title": "current",
            "content": "current content",
            "score": 0.42,
        }

        with (
            patch("app.services.rag_service.get_embedding", return_value=[0.1]),
            patch(
                "app.services.rag_service.search_documents",
                return_value=[stale, current],
            ) as search,
        ):
            result = await global_search(
                q="current",
                org_id=org_id,
                current_user=SimpleNamespace(id=uuid4()),
                db=db,
            )

        self.assertEqual(len(result["documents"]), 1)
        self.assertEqual(result["documents"][0]["title"], "current")
        self.assertEqual(result["documents"][0]["score"], 0.42)
        self.assertEqual(
            search.call_args.kwargs["active_generations"],
            {str(document_id): str(active_generation)},
        )


if __name__ == "__main__":
    unittest.main()
