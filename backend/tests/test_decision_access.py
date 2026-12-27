import unittest
from types import SimpleNamespace
from uuid import uuid4


class DecisionAccessTests(unittest.TestCase):
    def setUp(self):
        self.org_id = uuid4()
        self.creator_id = uuid4()
        self.allowed_id = uuid4()
        self.other_id = uuid4()
        self.private = SimpleNamespace(
            organization_id=self.org_id,
            created_by=self.creator_id,
            visibility="private",
            allowed_user_ids=[str(self.allowed_id)],
        )

    def test_private_decision_is_visible_to_creator_grant_or_admin(self):
        from app.services.decision_access import decision_is_accessible

        self.assertTrue(decision_is_accessible(self.private, self.creator_id, "member"))
        self.assertTrue(decision_is_accessible(self.private, self.allowed_id, "member"))
        self.assertFalse(decision_is_accessible(self.private, self.other_id, "member"))
        self.assertTrue(decision_is_accessible(self.private, self.other_id, "admin"))

    def test_organization_visible_decision_is_visible_to_member(self):
        from app.services.decision_access import decision_is_accessible

        decision = SimpleNamespace(
            organization_id=self.org_id,
            created_by=self.creator_id,
            visibility="organization",
            allowed_user_ids=[],
        )

        self.assertTrue(decision_is_accessible(decision, self.other_id, "member"))

    def test_only_creator_or_admin_can_manage(self):
        from app.services.decision_access import can_manage_decision

        self.assertTrue(can_manage_decision(self.private, self.creator_id, "member"))
        self.assertFalse(can_manage_decision(self.private, self.allowed_id, "member"))
        self.assertTrue(can_manage_decision(self.private, self.other_id, "owner"))

    def test_sql_condition_always_contains_organization_scope(self):
        from app.services.decision_access import decision_access_condition

        condition = decision_access_condition(self.org_id, self.other_id, "member")
        rendered = str(condition)

        self.assertIn("decisions.organization_id", rendered)
        self.assertIn("decisions.visibility", rendered)
        self.assertIn("decisions.created_by", rendered)

    def test_sql_condition_can_only_narrow_by_decision_id(self):
        from app.services.decision_access import decision_access_condition

        decision_id = uuid4()
        rendered = str(
            decision_access_condition(
                self.org_id,
                self.other_id,
                "member",
                decision_id=decision_id,
            )
        )

        self.assertIn("decisions.organization_id", rendered)
        self.assertIn("decisions.id", rendered)


if __name__ == "__main__":
    unittest.main()
