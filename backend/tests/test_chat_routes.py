import unittest

from fastapi import FastAPI


class ChatRouteTests(unittest.TestCase):
    @staticmethod
    def build_app(*, enable_unaccepted_stages: bool) -> FastAPI:
        from app.api.v1.router import build_api_router

        app = FastAPI()
        app.include_router(
            build_api_router(
                enable_unaccepted_stages=enable_unaccepted_stages,
            )
        )
        return app

    def test_ai_chat_handlers_are_importable(self):
        from app.api.v1.chat import (
            delete_conversation,
            get_messages,
            list_conversations,
            search_knowledge,
            send_message,
        )

        for handler in (
            list_conversations,
            get_messages,
            send_message,
            delete_conversation,
            search_knowledge,
        ):
            with self.subTest(handler=handler.__name__):
                self.assertTrue(callable(handler))

    def test_default_runtime_exposes_ai_chat_but_not_external_chat_sources(self):
        paths = self.build_app(enable_unaccepted_stages=False).openapi()["paths"]

        for path in (
            "/api/v1/chat/conversations",
            "/api/v1/chat/conversations/{conv_id}/messages",
            "/api/v1/chat/send",
            "/api/v1/chat/conversations/{conv_id}",
            "/api/v1/chat/search",
        ):
            with self.subTest(path=path):
                self.assertIn(path, paths)

        self.assertNotIn("/api/v1/sources/chat", paths)
        self.assertNotIn("/api/v1/chat-messages", paths)

    def test_ai_chat_and_external_chat_sources_have_distinct_routes(self):
        app = self.build_app(enable_unaccepted_stages=True)
        paths = app.openapi()["paths"]

        self.assertIn("/api/v1/chat/send", paths)
        self.assertIn("/api/v1/chat/conversations", paths)
        self.assertIn("/api/v1/sources/chat", paths)
        self.assertIn("/api/v1/chat-messages", paths)

        operation_counts: dict[tuple[str, str], int] = {}
        for route in app.routes:
            for method in getattr(route, "methods", set()):
                key = (method, route.path)
                operation_counts[key] = operation_counts.get(key, 0) + 1

        for operation in (
            ("POST", "/api/v1/chat/send"),
            ("GET", "/api/v1/chat/conversations"),
            ("POST", "/api/v1/sources/chat"),
            ("GET", "/api/v1/sources/chat"),
            ("GET", "/api/v1/chat-messages"),
        ):
            with self.subTest(operation=operation):
                self.assertEqual(operation_counts.get(operation), 1)

    def test_search_top_k_has_bounded_openapi_contract(self):
        operation = self.build_app(enable_unaccepted_stages=False).openapi()["paths"][
            "/api/v1/chat/search"
        ]["get"]
        parameter = next(
            item for item in operation["parameters"] if item["name"] == "top_k"
        )

        self.assertEqual(
            {
                "default": parameter["schema"].get("default"),
                "minimum": parameter["schema"].get("minimum"),
                "maximum": parameter["schema"].get("maximum"),
            },
            {"default": 5, "minimum": 1, "maximum": 100},
        )


if __name__ == "__main__":
    unittest.main()
