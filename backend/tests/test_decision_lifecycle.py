from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4


class DecisionLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.services.decision_lifecycle import (
            DecisionDecideCommand,
            FollowUpCommand,
        )

        self.now = datetime.now(timezone.utc)
        self.organization_id = uuid4()
        self.user = SimpleNamespace(id=uuid4(), full_name="已认证决策人")
        self.membership = SimpleNamespace(
            organization_id=self.organization_id,
            user_id=self.user.id,
            role="member",
        )
        self.decision = SimpleNamespace(
            id=uuid4(),
            organization_id=self.organization_id,
            created_by=self.user.id,
            visibility="private",
            allowed_user_ids=[],
            status="open",
            version=4,
            decision=None,
            decision_maker=None,
            selected_option_id=None,
            decision_rationale=None,
            decided_by=None,
            expected_outcome=None,
            next_review_at=None,
            decided_at=None,
        )
        self.options = [
            SimpleNamespace(
                id=uuid4(), decision_id=self.decision.id, is_selected=False,
                selection_reason=None,
            ),
            SimpleNamespace(
                id=uuid4(), decision_id=self.decision.id, is_selected=False,
                selection_reason=None,
            ),
        ]
        self.current_support = SimpleNamespace(
            current=True,
            row=SimpleNamespace(evidence_type="support"),
        )
        self.current_against = SimpleNamespace(
            current=True,
            row=SimpleNamespace(evidence_type="against"),
        )
        self.command = DecisionDecideCommand(
            organization_id=self.organization_id,
            decision_id=self.decision.id,
            expected_version=4,
            option_id=self.options[0].id,
            decision_text="选择方案 A",
            rationale="在成本可控的前提下最快验证核心假设",
            expected_outcome="四周内获得十位真实客户的使用反馈",
            next_review_at=self.now + timedelta(days=28),
            acknowledge_no_opposition=False,
            follow_ups=(
                FollowUpCommand(
                    title="启动四周试点",
                    owner_id=self.user.id,
                    due_at=self.now + timedelta(days=2),
                ),
            ),
            no_action_reason=None,
        )

    def _db(self):
        db = AsyncMock()
        db.add = MagicMock()
        return db

    def _patch_dependencies(self, *, evidence=None, assumptions=None):
        return (
            patch(
                "app.services.decision_lifecycle._lock_manageable_decision",
                AsyncMock(return_value=self.decision),
            ),
            patch(
                "app.services.decision_lifecycle._load_options_for_update",
                AsyncMock(return_value=self.options),
            ),
            patch(
                "app.services.decision_lifecycle._load_all_current_decision_evidence",
                AsyncMock(
                    return_value=(
                        evidence
                        if evidence is not None
                        else [self.current_support, self.current_against]
                    )
                ),
            ),
            patch(
                "app.services.decision_lifecycle._load_assumptions_for_update",
                AsyncMock(return_value=assumptions or []),
            ),
            patch(
                "app.services.decision_lifecycle._validate_follow_up_owners",
                AsyncMock(return_value=None),
            ),
        )

    async def test_decide_requires_two_options_current_evidence_and_follow_up(self):
        from app.services.decision_lifecycle import (
            DecisionDecideCommand,
            DecisionGateError,
            decide,
        )

        command = DecisionDecideCommand(
            **{
                **vars(self.command),
                "follow_ups": (),
                "no_action_reason": None,
                "acknowledge_no_opposition": True,
            }
        )
        db = self._db()
        dependencies = self._patch_dependencies(evidence=[])
        with dependencies[0], dependencies[1] as options_loader, dependencies[2], dependencies[3], dependencies[4]:
            options_loader.return_value = [self.options[0]]
            with self.assertRaises(DecisionGateError) as caught:
                await decide(
                    db,
                    command=command,
                    actor=self.user,
                    membership=self.membership,
                )

        self.assertEqual(
            caught.exception.reasons,
            [
                "two_options_required",
                "verified_evidence_required",
                "follow_up_required",
            ],
        )
        self.assertEqual(self.decision.status, "open")
        db.commit.assert_not_awaited()

    async def test_missing_opposition_requires_explicit_acknowledgement(self):
        from app.services.decision_lifecycle import DecisionGateError, decide

        db = self._db()
        dependencies = self._patch_dependencies(evidence=[self.current_support])
        with dependencies[0], dependencies[1], dependencies[2], dependencies[3], dependencies[4]:
            with self.assertRaises(DecisionGateError) as caught:
                await decide(
                    db,
                    command=self.command,
                    actor=self.user,
                    membership=self.membership,
                )

        self.assertEqual(caught.exception.reasons, ["opposition_ack_required"])
        db.commit.assert_not_awaited()

    async def test_authenticated_actor_decides_and_transaction_commits_once(self):
        from app.models.decision import DecisionEvent, DecisionFollowUp
        from app.services.decision_lifecycle import decide

        db = self._db()
        dependencies = self._patch_dependencies()
        with dependencies[0], dependencies[1], dependencies[2], dependencies[3], dependencies[4]:
            result = await decide(
                db,
                command=self.command,
                actor=self.user,
                membership=self.membership,
            )

        self.assertIs(result, self.decision)
        self.assertEqual(result.status, "decided")
        self.assertEqual(result.decided_by, self.user.id)
        self.assertEqual(result.decision_maker, self.user.full_name)
        self.assertEqual(result.selected_option_id, self.options[0].id)
        self.assertTrue(self.options[0].is_selected)
        self.assertFalse(self.options[1].is_selected)
        self.assertEqual(result.version, 5)
        added = [call.args[0] for call in db.add.call_args_list]
        self.assertEqual(sum(isinstance(item, DecisionFollowUp) for item in added), 1)
        events = [item for item in added if isinstance(item, DecisionEvent)]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_type, "decided")
        self.assertNotIn(self.command.rationale, str(events[0].payload))
        db.flush.assert_awaited_once()
        db.commit.assert_awaited_once()
        db.rollback.assert_not_awaited()

    async def test_no_action_reason_can_replace_follow_up(self):
        from app.services.decision_lifecycle import DecisionDecideCommand, decide

        command = DecisionDecideCommand(
            **{
                **vars(self.command),
                "follow_ups": (),
                "no_action_reason": "该决定只确认停止投入，不产生后续动作",
            }
        )
        db = self._db()
        dependencies = self._patch_dependencies()
        with dependencies[0], dependencies[1], dependencies[2], dependencies[3], dependencies[4]:
            await decide(
                db,
                command=command,
                actor=self.user,
                membership=self.membership,
            )

        self.assertEqual(db.add.call_count, 1)
        db.commit.assert_awaited_once()

    async def test_foreign_project_is_rejected_before_decision_insert(self):
        from app.services.decision_lifecycle import (
            DecisionCreateCommand,
            DecisionNotFound,
            create_decision,
        )

        db = self._db()
        project_result = MagicMock()
        project_result.scalar_one_or_none.return_value = None
        db.execute.return_value = project_result
        with self.assertRaises(DecisionNotFound):
            await create_decision(
                db,
                command=DecisionCreateCommand(
                    organization_id=self.organization_id,
                    title="租户边界",
                    question="是否允许跨组织项目？",
                    project_id=uuid4(),
                ),
                actor=self.user,
                membership=self.membership,
            )
        db.add.assert_not_called()
        db.commit.assert_not_awaited()

    async def test_option_added_event_contains_real_option_id(self):
        from app.models.decision import DecisionEvent
        from app.services.decision_lifecycle import (
            DecisionOptionCommand,
            add_option,
        )

        db = self._db()
        option = await add_option(
            db,
            decision=self.decision,
            command=DecisionOptionCommand(title="先做小规模试点"),
            actor=self.user,
        )
        events = [
            call.args[0]
            for call in db.add.call_args_list
            if isinstance(call.args[0], DecisionEvent)
        ]
        self.assertEqual(events[0].payload["option_id"], str(option.id))
        self.assertNotEqual(events[0].payload["option_id"], "None")

    async def test_create_flush_failure_rolls_back_transaction(self):
        from app.services.decision_lifecycle import DecisionCreateCommand, create_decision

        db = self._db()
        db.flush.side_effect = RuntimeError("synthetic create flush failure")
        with self.assertRaises(RuntimeError):
            await create_decision(
                db,
                command=DecisionCreateCommand(
                    organization_id=self.organization_id,
                    title="原子创建",
                    question="失败时是否回滚？",
                ),
                actor=self.user,
                membership=self.membership,
            )
        db.rollback.assert_awaited_once()
        db.commit.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
