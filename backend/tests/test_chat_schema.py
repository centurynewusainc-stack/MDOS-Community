import unittest
from datetime import datetime, timezone
from uuid import uuid4

from app.schemas.chat import ChatResponse, MessageResponse


class MessageResponseTests(unittest.TestCase):
    def test_chat_response_round_trips_index_generation(self):
        generation = str(uuid4())
        response = ChatResponse.model_validate(
            {
                "conversation_id": uuid4(),
                "message_id": uuid4(),
                "content": "带代际引用 [S1]",
                "model": "test-model",
                "sources": [
                    {
                        "citation_id": "S1",
                        "document_id": str(uuid4()),
                        "document_title": "代际文档",
                        "chunk_index": 0,
                        "chunk_id": str(uuid4()),
                        "index_generation": generation,
                        "chunk_heading": "",
                        "chunk_content": "代际引用",
                        "relevance_score": 0.95,
                    }
                ],
            }
        )

        self.assertEqual(response.sources[0].index_generation, generation)
        self.assertEqual(
            response.model_dump()["sources"][0]["index_generation"],
            generation,
        )

    def test_legacy_sources_receive_stable_compatibility_fields(self):
        message = MessageResponse.model_validate(
            {
                "id": uuid4(),
                "conversation_id": uuid4(),
                "role": "assistant",
                "content": "历史回答",
                "sources": [
                    {
                        "document_id": str(uuid4()),
                        "document_title": "旧文档",
                        "chunk_heading": "",
                        "chunk_content": "旧引用",
                        "relevance_score": 0.95,
                    }
                ],
                "created_at": datetime.now(timezone.utc),
            }
        )

        self.assertEqual(message.sources[0].citation_id, "S1")
        self.assertEqual(message.sources[0].chunk_index, 0)
        self.assertIsNone(message.sources[0].index_generation)


if __name__ == "__main__":
    unittest.main()
