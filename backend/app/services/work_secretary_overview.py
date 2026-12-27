"""Read-only operational facts. AI conclusions never replace source state."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select

from app.config import settings
from app.models.daily_action import DailyAction, DailyActionEvidence
from app.models.memory import MemoryEvidence
from app.models.project import Project, ProjectTask
from app.schemas.work_secretary import SecretaryOverview, SecretarySignal, SecretaryWeeklyReview
from app.services.ai_policy import InvalidAIExecutionPolicy, load_ai_execution_policy
from app.services.continuity_email_service import list_visible_email_messages
from app.services.continuity_calendar_service import list_visible_calendar_events, get_visible_calendar_event
from app.services.continuity_reminder_service import list_visible_reminders
from app.services.daily_action_evidence import load_action_evidence_states
from app.services.daily_action_identity import action_family_key, action_order_key, latest_action_condition


def aware(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


async def read_bounded(reader, db, scope, **filters):
    items, cursor = [], None
    for _ in range(3):
        page = await reader(db, **scope, **filters, cursor=cursor, page_size=100)
        items.extend(page.items)
        cursor = page.next_cursor
        if not cursor:
            break
    return items, bool(cursor)


def source_signals(*, emails, events, reminders, now):
    """Use thread identity/time overlaps, not title-similarity guesses."""
    result = []
    threads = {}
    for mail in sorted(emails, key=lambda m: aware(m.received_at or m.sent_at) or datetime.min.replace(tzinfo=timezone.utc), reverse=True):
        if mail.evidence_status == "available":
            threads.setdefault((mail.email_source_id, mail.conversation_id or str(mail.id)), mail)
    for mail in threads.values():
        when = aware(mail.received_at or mail.sent_at)
        if mail.awaiting_party == "self":
            kind, detail = "reply_needed", "当前邮件线程等待你回复；打开原文核对问题与承诺，再决定回复内容。"
        elif mail.awaiting_party == "other" and when and now - when >= timedelta(days=2):
            kind, detail = "waiting_other", f"该线程最后可见邮件距今 {(now - when).days} 天，仍标记等待对方。建议确认是否需要跟进。"
        elif mail.awaiting_party == "uncertain":
            kind, detail = "review_thread", "线程当前无法确定由谁继续处理，需要核对最新邮件；收到回复不等于工作已完成。"
        else:
            continue
        result.append(SecretarySignal(id=f"mail:{mail.id}", kind=kind,
            title=mail.subject or "无主题邮件", detail=detail, occurred_at=when,
            document_ids=[mail.document_id]))

    upcoming = sorted((event for event in events if event.evidence_status == "available"
        and event.cancellation_state == "scheduled" and event.start_time
        and (aware(event.end_time) or aware(event.start_time)) > now), key=lambda e: aware(e.start_time))
    for event in upcoming:
        result.append(SecretarySignal(id=f"event:{event.id}", kind="meeting",
            title=event.title or "未命名日程", occurred_at=event.start_time,
            detail=(f"关联项目：{event.related_project}。" if event.related_project else "")
                   + "会前核对原始安排、待决问题和需要准备的材料。",
            document_ids=[event.document_id] if event.document_id else []))
    timed = [event for event in upcoming if not event.all_day and event.end_time]
    for index, left in enumerate(timed):
        for right in timed[index + 1:]:
            if aware(right.start_time) >= aware(left.end_time):
                break
            if aware(left.start_time) < aware(right.end_time):
                result.append(SecretarySignal(id=f"overlap:{left.id}:{right.id}", kind="conflict",
                    title=f"日程重叠：{left.title or '日程'} / {right.title or '日程'}",
                    detail="两个有明确起止时间的日程发生重叠，请决定是否调整；系统不会自动改写日历。",
                    occurred_at=max(aware(left.start_time), aware(right.start_time)),
                    document_ids=[value for value in (left.document_id, right.document_id) if value]))
                if sum(item.kind == "conflict" for item in result) >= 20:
                    break
        if sum(item.kind == "conflict" for item in result) >= 20:
            break
    for reminder in reminders:
        if not reminder.is_completed and reminder.due_at and aware(reminder.due_at) <= now + timedelta(days=1):
            result.append(SecretarySignal(id=f"reminder:{reminder.id}", kind="reminder",
                title=reminder.title or "未命名提醒事项", occurred_at=reminder.due_at,
                detail="原始提醒事项已到期或将在 24 小时内到期。完成情况以原始提醒事项为准。",
                document_ids=[reminder.document_id]))
    return result


def review_actions(actions, *, now, zone):
    # Source identity prevents a regenerated daily row inflating weekly output.
    latest = {}
    for action in sorted(actions, key=action_order_key, reverse=True):
        latest.setdefault(action_family_key(action) or str(action.id), action)
    rows = list(latest.values())
    since = now.astimezone(zone).date() - timedelta(days=6)
    # Completion is a historical fact, independent of the latest todo snapshot.
    # Multiple generated/completed snapshots still count once per source family.
    completed = len({action_family_key(a) or str(a.id) for a in actions
        if a.status == "completed" and a.completed_at is not None
        and since <= aware(a.completed_at).astimezone(zone).date()
        and aware(a.completed_at) <= now})
    opened = [a for a in rows if a.status in {"pending", "accepted", "postponed"}]
    overdue = sum(bool(a.user_deadline or a.deadline) and aware(a.user_deadline or a.deadline) < now for a in opened)
    dismissed = sum(a.status == "dismissed" and a.action_date >= since for a in rows)
    return SecretaryWeeklyReview(since=since, through=now.astimezone(zone).date(), completed=completed,
        open=len(opened), overdue=overdue, dismissed=dismissed,
        # This is a factual rolling snapshot, not an invented productivity score.
        completion_rate=None,
        summary=f"近七天有 {completed} 项确认完成；当前仍有 {len(opened)} 项未完成，其中 {overdue} 项已过期。"
                "建议先处理逾期与阻塞事项，再核对下周承诺。此处是站内记录汇总，不代表全部实际工作。")


async def build_secretary_overview(db, *, organization_id, user_id, role, timezone_name="UTC", now=None):
    now = aware(now) or datetime.now(timezone.utc)
    zone = ZoneInfo(timezone_name)
    scope = dict(organization_id=organization_id, user_id=user_id, role=role)
    notes = ["仅读取已授权并同步进 MDOS 的资料；不会直接扫描未选择的目录或读取未连接的邮箱。"]
    signals, reminders = [], []
    if settings.ENABLE_STAGE_E_CONTINUOUS_INPUTS or settings.ENABLE_MACOS_CONTINUITY_SOURCES:
        emails, mail_more = await read_bounded(list_visible_email_messages, db, scope)
        events, event_more = await read_bounded(list_visible_calendar_events, db, scope,
            time_from=now, time_to=now + timedelta(days=7))
        reminders, reminder_more = await read_bounded(list_visible_reminders, db, scope)
        signals = source_signals(emails=emails, events=events, reminders=reminders, now=now)
        meeting_signals = {item.id: item for item in signals if item.kind == "meeting"}
        imminent = sorted((event for event in events if f"event:{event.id}" in meeting_signals
            and event.start_time and aware(event.start_time) <= now + timedelta(days=1)),
            key=lambda event: aware(event.start_time))[:5]
        for event in imminent:
            detail = await get_visible_calendar_event(db, **scope, event_id=event.id)
            if detail is None:
                continue
            materials = [item for item in detail.pre_meeting_candidates if item.evidence_status == "available"][:5]
            signal = meeting_signals[f"event:{event.id}"]
            signal.document_ids = list(dict.fromkeys([*signal.document_ids, *(item.document_id for item in materials)]))
            if materials:
                signal.detail += " 关联材料候选：" + "、".join(item.title or "未命名文档" for item in materials) + "。请核对相关性。"
        if mail_more or event_more or reminder_more:
            notes.append("来源数据超过本次读取上限（每类 300 条），此视图不是完整盘点；请到来源页面继续查看。")
    else:
        notes.append("邮件、日历与提醒事项入口尚未启用，当前仅汇总站内工作。")
    since = datetime.combine(now.astimezone(zone).date() - timedelta(days=6), time.min, zone)
    actions = list((await db.execute(select(DailyAction).where(
        DailyAction.organization_id == organization_id, DailyAction.user_id == user_id,
        or_(
            and_(latest_action_condition(),
                or_(DailyAction.status.in_(("pending", "accepted", "postponed")),
                    DailyAction.action_date >= since.date())),
            and_(DailyAction.status == "completed", DailyAction.completed_at >= since,
                 DailyAction.completed_at <= now),
        ),
    ).order_by(DailyAction.action_date.desc(), DailyAction.created_at.desc().nullslast(), DailyAction.id.desc()).limit(501))).scalars().all())
    if len(actions) > 500:
        notes.append("行动记录超过 500 条，本周汇总仅覆盖当前读取范围。")
        actions = actions[:500]
    states = await load_action_evidence_states(db, **scope, action_ids=[a.id for a in actions])
    current = [a for a in actions if states[a.id].current_complete]
    reviewable = [a for a in actions if states[a.id].current_complete or (
        a.status == "completed" and getattr(states[a.id], "history_complete", False))]
    invalid = len(actions) - len(reviewable)
    if invalid:
        notes.append(f"{invalid} 项行动的证据已变化或不可访问，未计入有效工作汇总；请在行动卡片中复核。")
    task_ids = [a.task_draft_id for a in current if a.task_draft_id]
    done_tasks = set()
    if task_ids:
        done_tasks = set((await db.execute(select(ProjectTask.id).join(Project, Project.id == ProjectTask.project_id).where(
            Project.organization_id == organization_id, ProjectTask.id.in_(task_ids), ProjectTask.status == "done",
        ))).scalars().all())
    completed_documents = {r.document_id for r in reminders if r.is_completed}
    stale_open = [a.id for a in actions if not states[a.id].current_complete and a.status in {"pending", "accepted", "postponed"}]
    if completed_documents and stale_open:
        # A provider completion changes the source revision. Keep the old action
        # non-executable, but still surface the authorized current source for review.
        links = (await db.execute(select(DailyActionEvidence.action_id, MemoryEvidence.document_id)
            .join(MemoryEvidence, MemoryEvidence.id == DailyActionEvidence.memory_evidence_id)
            .where(DailyActionEvidence.action_id.in_(stale_open), MemoryEvidence.document_id.in_(completed_documents)))).all()
        completed_by_document = {r.document_id: r for r in reminders if r.is_completed}
        for action_id, document_id in set(links):
            reminder = completed_by_document[document_id]
            signals.append(SecretarySignal(id=f"evidence-review:{action_id}:{document_id}", kind="evidence_review",
                title=reminder.title or "原始提醒事项已完成", occurred_at=reminder.completed_at,
                detail="原始提醒已标记完成，但旧行动证据随来源更新而失效。请到连续记忆核对新证据，不能直接替旧行动确认完成。",
                document_ids=[document_id], action_id=action_id, can_complete=False))
    for action in current:
        if action.status not in {"pending", "accepted"}:
            continue
        docs = [item.document_id for item in states[action.id].items]
        if action.task_draft_id in done_tasks or completed_documents.intersection(docs):
            signals.append(SecretarySignal(id=f"completion:{action.id}", kind="completion_review",
                title=action.user_title or action.title,
                detail="关联任务或原始提醒已标记完成。请核对交付结果，再确认此行动完成。",
                document_ids=docs, action_id=action.id, can_complete=True))
    priority = {"completion_review": 0, "conflict": 1, "reply_needed": 2, "reminder": 3, "meeting": 4, "waiting_other": 5, "review_thread": 6}
    signals.sort(key=lambda item: (priority.get(item.kind, 9), aware(item.occurred_at) or now, item.id))
    if len(signals) > 60:
        notes.append("本页展示优先级最高的 60 条跟进提示，其余请在来源页面查看。")
    from app.services import work_secretary_runtime
    mode = "disabled"
    try:
        mode = (await load_ai_execution_policy(db, organization_id)).mode
    except InvalidAIExecutionPolicy:
        pass
    automation = "disabled" if not settings.WORK_SECRETARY_AUTOMATION_ENABLED else (
        "local_model_required" if mode != "local" else "running" if work_secretary_runtime.runtime_active else "not_running")
    return SecretaryOverview(generated_at=now, timezone=timezone_name, automation_status=automation,
        refresh_seconds=settings.WORK_SECRETARY_SCAN_SECONDS, signals=signals[:60],
        weekly_review=review_actions(reviewable, now=now, zone=zone), scope_notes=notes)
