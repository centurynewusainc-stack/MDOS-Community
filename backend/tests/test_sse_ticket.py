import unittest

from app.core.security import create_sse_ticket, decode_sse_ticket


class SseTicketTests(unittest.TestCase):
    def test_ticket_is_bound_to_scope_org_and_resource(self):
        ticket = create_sse_ticket("user", "org", "comments", "doc")
        self.assertIsNotNone(
            decode_sse_ticket(ticket, org_id="org", scope="comments", resource_id="doc")
        )
        self.assertIsNone(
            decode_sse_ticket(ticket, org_id="other", scope="comments", resource_id="doc")
        )
        self.assertIsNone(
            decode_sse_ticket(ticket, org_id="org", scope="notifications", resource_id="doc")
        )
        self.assertIsNone(
            decode_sse_ticket(ticket, org_id="org", scope="comments", resource_id="other")
        )

    def test_regular_access_token_is_not_a_ticket(self):
        from app.core.security import create_access_token

        self.assertIsNone(decode_sse_ticket(create_access_token({"sub": "user"}), org_id="org", scope="notifications"))


if __name__ == "__main__":
    unittest.main()
