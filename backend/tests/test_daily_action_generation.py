from datetime import date, datetime, timedelta, timezone
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


class _AsyncNested:
    def __init__(self, nested):
        self.nested = nested

    async def __aenter__(self):
        self.nested.__enter__()
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return self.nested.__exit__(exc_type, exc, traceback)


class _AsyncSessionFacade:
    def __init__(self, session):
        self.session = session

    async def execute(self, statement):
        return self.session.execute(statement)

    async def scalar(self, statement):
        return self.session.scalar(statement)

    async def flush(self):
        self.session.flush()

    async def commit(self):
        self.session.commit()

    async def rollback(self):
        self.session.rollback()

    async def refresh(self, value):
        self.session.refresh(value)

    def add(self, value):
        self.session.add(value)

    def begin_nested(self):
        return _AsyncNested(self.session.begin_nested())


class DailyActionGenerationTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_revision_supersedes_old_backlog_without_erasing_history(self):
        from app.models.daily_action import DailyAction
        from app.services.daily_action_service import generate_daily_actions, get_today_actions
        candidate = self._candidate()
        org, user = uuid4(), uuid4()
        day = date.today() - timedelta(days=2)
        with patch("app.services.daily_action_service.load_daily_action_candidates", return_value=[candidate]) as loader:
            with Session(self.engine, expire_on_commit=False) as session:
                db = _AsyncSessionFacade(session)
                first = (await generate_daily_actions(db, org, user, action_date=day))[0]
                changed = replace(candidate, evidence=(replace(candidate.evidence[0], evidence_id=uuid4(), document_version=4),))
                loader.return_value = [changed]
                second = await generate_daily_actions(db, org, user, action_date=day+timedelta(days=1))
                self.assertEqual(len(second), 1)
                self.assertNotEqual(first.id, second[0].id)
                self.assertEqual(session.scalar(select(func.count(DailyAction.id))), 2)
                second[0].status = "completed"
                second[0].completed_at = datetime.now(timezone.utc)
                await db.commit()
                self.assertEqual(await get_today_actions(db, org, user, date.today()), [])

    async def test_old_work_completed_today_remains_in_recent_history(self):
        from app.services.daily_action_service import generate_daily_actions, get_action_history
        org, user = uuid4(), uuid4()
        with patch("app.services.daily_action_service.load_daily_action_candidates", return_value=[self._candidate()]):
            with Session(self.engine, expire_on_commit=False) as session:
                db = _AsyncSessionFacade(session)
                row = (await generate_daily_actions(db, org, user, action_date=date.today()-timedelta(days=10)))[0]
                row.status = "completed"
                row.completed_at = datetime.now(timezone.utc)
                await db.commit()
                self.assertEqual([item.id for item in await get_action_history(db, org, user, days=7)], [row.id])

    async def test_expired_postponement_restores_accepted_work_without_duplicate(self):
        from app.services.daily_action_service import generate_daily_actions
        candidate = self._candidate()
        org_id, user_id = uuid4(), uuid4()
        start = datetime(2026, 9, 5, 8, tzinfo=timezone.utc)
        with patch("app.services.daily_action_service.load_daily_action_candidates", return_value=[candidate]):
            with Session(self.engine, expire_on_commit=False) as session:
                db = _AsyncSessionFacade(session)
                row = (await generate_daily_actions(db, org_id, user_id, action_date=start.date(), evaluation_time=start))[0]
                row.accepted_at = start
                row.status = "postponed"
                row.postponed_until = start + timedelta(hours=1)
                await db.commit()
                result = await generate_daily_actions(db, org_id, user_id, action_date=start.date(), evaluation_time=start+timedelta(hours=2))
                self.assertEqual([item.id for item in result], [row.id])
                self.assertEqual(result[0].status, "accepted")
                self.assertIsNone(result[0].postponed_until)

    async def test_open_work_keeps_identity_edits_task_link_and_original_day(self):
        from app.models.daily_action import DailyAction
        from app.services.daily_action_service import generate_daily_actions, get_today_actions

        candidate = self._candidate()
        org_id, user_id, task_id = uuid4(), uuid4(), uuid4()
        first_day = date(2026, 9, 5)
        with patch("app.services.daily_action_service.load_daily_action_candidates", return_value=[candidate]):
            with Session(self.engine, expire_on_commit=False) as session:
                db = _AsyncSessionFacade(session)
                first = (await generate_daily_actions(db, org_id, user_id, action_date=first_day))[0]
                first.status = "accepted"
                first.user_title = "我调整后的工作安排"
                first.task_draft_id = task_id
                await db.commit()
                second = await generate_daily_actions(db, org_id, user_id, action_date=first_day + timedelta(days=1))
                self.assertEqual([row.id for row in second], [first.id])
                self.assertEqual(second[0].action_date, first_day)
                self.assertEqual(second[0].user_title, "我调整后的工作安排")
                self.assertEqual(second[0].task_draft_id, task_id)
                self.assertEqual(second[0].status, "accepted")
                self.assertEqual(session.scalar(select(func.count(DailyAction.id))), 1)
                first.status = "completed"
                await db.commit()
                third = await generate_daily_actions(db, org_id, user_id, action_date=first_day + timedelta(days=2))
                self.assertEqual(third, [])
                self.assertEqual(await get_today_actions(db, org_id, user_id, first_day + timedelta(days=2)), [])

    async def asyncSetUp(self):
        from app.models.daily_action import DailyAction, DailyActionEvidence, DailyBriefing

        self.temp = TemporaryDirectory()
        path = Path(self.temp.name) / "stage-c.sqlite3"
        self.engine = create_engine(f"sqlite:///{path}")
        DailyAction.metadata.create_all(
            self.engine,
            tables=[
                DailyAction.__table__,
                DailyActionEvidence.__table__,
                DailyBriefing.__table__,
            ],
        )

    async def asyncTearDown(self):
        self.engine.dispose()
        self.temp.cleanup()

    def _candidate(self):
        from app.services.daily_action_candidates import (
            DailyActionCandidate,
            DailyActionEvidenceContext,
        )

        memory_id = uuid4()
        return DailyActionCandidate(
            source_key="b" * 64,
            action_type="risk",
            title="Review runway risk",
            description="Cash runway may cross the agreed threshold",
            memory_ids=(memory_id,),
            evidence=(
                DailyActionEvidenceContext(
                    evidence_id=uuid4(),
                    memory_id=memory_id,
                    document_id=uuid4(),
                    document_title="Board notes",
                    document_version=3,
                    index_generation=uuid4(),
                    source_quote="Cash runway may cross the agreed threshold",
                    quote_start=10,
                    quote_end=54,
                ),
            ),
            deadline=None,
            related_project="Finance",
            related_goal=None,
            provider_confidence=0.9,
            uncertainty_reason=None,
            is_conflict=False,
        )

    async def test_generation_is_explicit_idempotent_and_persists_evidence(self):
        from app.models.daily_action import DailyAction, DailyActionEvidence, DailyBriefing
        from app.services.daily_action_service import generate_daily_actions

        candidate = self._candidate()
        org_id = uuid4()
        user_id = uuid4()
        with patch(
            "app.services.daily_action_service.load_daily_action_candidates",
            return_value=[candidate],
        ) as loader:
            with Session(self.engine, expire_on_commit=False) as sync_db:
                db = _AsyncSessionFacade(sync_db)
                first = await generate_daily_actions(
                    db,
                    org_id,
                    user_id,
                    role="member",
                    action_date=date(2026, 8, 26),
                )
            with Session(self.engine, expire_on_commit=False) as sync_db:
                db = _AsyncSessionFacade(sync_db)
                second = await generate_daily_actions(
                    db,
                    org_id,
                    user_id,
                    role="member",
                    action_date=date(2026, 8, 26),
                )
                action_count = await db.scalar(select(func.count(DailyAction.id)))
                evidence_count = await db.scalar(
                    select(func.count(DailyActionEvidence.id))
                )
                briefing_count = await db.scalar(select(func.count(DailyBriefing.id)))

        self.assertEqual(loader.call_count, 2)
        self.assertEqual([item.id for item in first], [item.id for item in second])
        self.assertEqual(action_count, 1)
        self.assertEqual(evidence_count, 1)
        self.assertEqual(briefing_count, 1)
        self.assertEqual(first[0].score_explanation["provider_confidence"], 0.9)
        self.assertNotIn("provider_confidence", first[0].score_explanation["components"])

    async def test_reading_absent_briefing_has_no_write_side_effect(self):
        from app.models.daily_action import DailyAction, DailyActionEvidence, DailyBriefing
        from app.services.daily_action_service import get_daily_briefing

        with Session(self.engine, expire_on_commit=False) as sync_db:
            db = _AsyncSessionFacade(sync_db)
            briefing = await get_daily_briefing(
                db,
                org_id=uuid4(),
                user_id=uuid4(),
                briefing_date=date(2026, 8, 26),
            )
            self.assertIsNone(briefing)
            self.assertEqual(await db.scalar(select(func.count(DailyAction.id))), 0)
            self.assertEqual(
                await db.scalar(select(func.count(DailyActionEvidence.id))), 0
            )
            self.assertEqual(await db.scalar(select(func.count(DailyBriefing.id))), 0)

    async def test_due_postponed_action_reactivates_without_rewriting_suggestion(self):
        from app.models.daily_action import DailyAction
        from app.services.daily_action_service import generate_daily_actions

        candidate = self._candidate()
        org_id = uuid4()
        user_id = uuid4()
        action_date = date(2026, 8, 26)
        evaluation_time = datetime(2026, 8, 26, 10, tzinfo=timezone.utc)
        with patch(
            "app.services.daily_action_service.load_daily_action_candidates",
            return_value=[candidate],
        ):
            with Session(self.engine, expire_on_commit=False) as sync_db:
                db = _AsyncSessionFacade(sync_db)
                original = (
                    await generate_daily_actions(
                        db,
                        org_id,
                        user_id,
                        role="member",
                        action_date=action_date,
                        evaluation_time=evaluation_time - timedelta(hours=2),
                    )
                )[0]
                original.status = "postponed"
                original.postponed_until = evaluation_time
                original.user_title = "Keep my override"
                await db.commit()

            with Session(self.engine, expire_on_commit=False) as sync_db:
                db = _AsyncSessionFacade(sync_db)
                before_due = (
                    await generate_daily_actions(
                        db,
                        org_id,
                        user_id,
                        role="member",
                        action_date=action_date,
                        evaluation_time=evaluation_time - timedelta(microseconds=1),
                    )
                )[0]
                self.assertEqual(before_due.status, "postponed")

            with Session(self.engine, expire_on_commit=False) as sync_db:
                db = _AsyncSessionFacade(sync_db)
                due = (
                    await generate_daily_actions(
                        db,
                        org_id,
                        user_id,
                        role="member",
                        action_date=action_date,
                        evaluation_time=evaluation_time,
                    )
                )[0]
                count = await db.scalar(select(func.count(DailyAction.id)))

        self.assertEqual(due.id, original.id)
        self.assertEqual(due.status, "pending")
        self.assertIsNone(due.postponed_until)
        self.assertEqual(due.user_title, "Keep my override")
        self.assertEqual(count, 1)

    async def test_stats_count_accepted_history_in_terminal_state(self):
        from app.models.daily_action import DailyAction
        from app.services.daily_action_service import get_action_stats

        org_id = uuid4()
        user_id = uuid4()
        accepted_at = datetime(2026, 8, 25, tzinfo=timezone.utc)
        rows = [
            ("accepted", accepted_at),
            ("completed", accepted_at),
            ("completed", None),
            ("pending", None),
        ]
        with Session(self.engine, expire_on_commit=False) as sync_db:
            for index, (status, accepted) in enumerate(rows):
                sync_db.add(
                    DailyAction(
                        organization_id=org_id,
                        user_id=user_id,
                        action_type="risk",
                        title=f"Action {index}",
                        source_key=f"{index:064d}",
                        urgency_score=10,
                        importance_score=10,
                        risk_score=10,
                        final_score=30,
                        action_date=date.today(),
                        status=status,
                        accepted_at=accepted,
                        completed_at=(accepted_at if status == "completed" else None),
                    )
                )
            sync_db.commit()
            stats = await get_action_stats(
                _AsyncSessionFacade(sync_db), org_id, user_id, days=30
            )

        self.assertEqual(stats["total"], 4)
        self.assertEqual(stats["accepted"], 2)
        self.assertEqual(stats["completed"], 2)
        self.assertEqual(stats["acceptance_rate"], 50.0)
        self.assertEqual(stats["completion_rate"], 50.0)

    async def test_feedback_from_another_source_adjusts_same_action_type(self):
        from app.models.daily_action import DailyAction
        from app.services.daily_action_service import generate_daily_actions

        candidate = self._candidate()
        org_id = uuid4()
        user_id = uuid4()
        with Session(self.engine, expire_on_commit=False) as sync_db:
            sync_db.add(
                DailyAction(
                    organization_id=org_id,
                    user_id=user_id,
                    action_type="risk",
                    title="Earlier runway warning",
                    source_key="a" * 64,
                    urgency_score=10,
                    importance_score=10,
                    risk_score=10,
                    final_score=30,
                    action_date=date(2026, 8, 25),
                    status="dismissed",
                    feedback_category="wrong_priority",
                )
            )
            sync_db.commit()
            with patch(
                "app.services.daily_action_service.load_daily_action_candidates",
                return_value=[candidate],
            ):
                generated = await generate_daily_actions(
                    _AsyncSessionFacade(sync_db),
                    org_id,
                    user_id,
                    role="member",
                    action_date=date(2026, 8, 26),
                )

        self.assertEqual(generated[0].score_explanation["components"]["feedback"], -3)
        self.assertTrue(
            any(
                "same-type" in reason.lower()
                for reason in generated[0].score_explanation["reasons"]
            )
        )

    async def test_refresh_recomputes_existing_briefing_when_actions_change(self):
        from app.models.daily_action import DailyBriefing
        from app.services.daily_action_service import generate_daily_actions

        first_candidate = self._candidate()
        second_candidate = replace(
            first_candidate,
            source_key="c" * 64,
            title="Review a second current risk",
            memory_ids=(uuid4(),),
            evidence=(),
        )
        org_id = uuid4()
        user_id = uuid4()
        target_date = date(2026, 8, 26)
        with Session(self.engine, expire_on_commit=False) as sync_db:
            db = _AsyncSessionFacade(sync_db)
            with patch(
                "app.services.daily_action_service.load_daily_action_candidates",
                return_value=[first_candidate],
            ):
                await generate_daily_actions(
                    db, org_id, user_id, action_date=target_date, role="member"
                )
            original = (
                sync_db.execute(select(DailyBriefing)).scalars().one()
            )
            self.assertEqual(len(original.top_actions), 1)

            with patch(
                "app.services.daily_action_service.load_daily_action_candidates",
                return_value=[first_candidate, second_candidate],
            ):
                refreshed = await generate_daily_actions(
                    db, org_id, user_id, action_date=target_date, role="member"
                )
            current = sync_db.execute(select(DailyBriefing)).scalars().one()

        self.assertEqual(len(refreshed), 2)
        self.assertEqual(set(current.top_actions), {str(action.id) for action in refreshed})
        self.assertEqual(current.stats["total_actions"], 2)
        self.assertIn("Review a second current risk", current.summary)

    async def test_stats_expose_scoped_structured_dismissal_reasons(self):
        from app.models.daily_action import DailyAction
        from app.services.daily_action_service import get_action_stats

        org_id = uuid4()
        user_id = uuid4()
        with Session(self.engine, expire_on_commit=False) as sync_db:
            for index, category in enumerate(("not_relevant", "wrong_priority")):
                sync_db.add(
                    DailyAction(
                        organization_id=org_id,
                        user_id=user_id,
                        action_type="risk",
                        title=f"Dismissed {index}",
                        source_key=f"d{index}".ljust(64, "d"),
                        urgency_score=10,
                        importance_score=10,
                        risk_score=10,
                        final_score=30,
                        action_date=date.today(),
                        status="dismissed",
                        feedback_category=category,
                    )
                )
            sync_db.add(
                DailyAction(
                    organization_id=org_id,
                    user_id=uuid4(),
                    action_type="risk",
                    title="Other user dismissal",
                    source_key="x" * 64,
                    urgency_score=10,
                    importance_score=10,
                    risk_score=10,
                    final_score=30,
                    action_date=date.today(),
                    status="dismissed",
                    feedback_category="other",
                )
            )
            sync_db.commit()
            stats = await get_action_stats(
                _AsyncSessionFacade(sync_db), org_id, user_id, days=30
            )

        self.assertEqual(
            stats["dismissal_reasons"],
            {
                "not_relevant": 1,
                "wrong_priority": 1,
                "already_handled": 0,
                "other": 0,
            },
        )


if __name__ == "__main__":
    unittest.main()
