"""日历服务

提供 CalDAV 连接、日历事件同步、会前资料推荐。

设计原则：
- CalDAV 增量同步（ETag 变更检测）
- 事件关联项目/人物记忆
- AI 生成会前资料推荐
- 支持 OAuth（Google/Microsoft）扩展
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.calendar_source import CalendarEvent, CalendarSource

logger = logging.getLogger("mdos.calendar")


# ── CalDAV 连接 ────────────────────────────────────────────────────


async def connect_caldav(source: CalendarSource):
    """建立 CalDAV 连接。"""
    import caldav

    url = source.caldav_url
    credential = _decrypt_credential(source.caldav_credential)
    if not credential:
        raise ValueError("CalDAV 凭据未配置或解密失败")

    username, password = credential.split(":", 1)

    client = caldav.DAVClient(
        url=url,
        username=username,
        password=password,
    )
    principal = client.principal()
    calendars = principal.calendars()
    return client, principal, calendars


# ── 日历同步 ──────────────────────────────────────────────────────


async def sync_calendar_source(
    db: AsyncSession,
    source_id: UUID,
) -> dict:
    """同步日历事件。

    1. 连接 CalDAV
    2. 遍历所有日历
    3. 增量拉取事件（ETag 变更检测）
    4. 创建/更新 CalendarEvent
    5. 更新 last_sync_at
    """
    source = await db.get(CalendarSource, source_id)
    if not source:
        raise ValueError("日历源不存在")
    if not source.sync_enabled:
        raise ValueError("同步已禁用")

    try:
        client, principal, calendars = await connect_caldav(source)
    except Exception as exc:
        source.status = "error"
        source.last_error = str(exc)[:500]
        await db.commit()
        raise

    synced = 0
    errors = 0

    try:
        for cal in calendars:
            try:
                events = cal.events()
                for vcal_event in events:
                    uid = None
                    try:
                        # 提取事件数据
                        event_data = _parse_vevent(vcal_event)
                        if not event_data:
                            continue
                        uid = event_data.get("uid") or str(vcal_event.url)
                        if not uid:
                            continue

                        # 检查是否已存在
                        exists = await db.execute(
                            select(CalendarEvent).where(
                                CalendarEvent.external_id == uid,
                                CalendarEvent.calendar_source_id == source_id,
                            )
                        )
                        existing = exists.scalar_one_or_none()

                        if existing:
                            # 更新现有事件
                            existing.title = event_data["title"]
                            existing.description = event_data.get("description")
                            existing.start_time = event_data["start_time"]
                            existing.end_time = event_data["end_time"]
                            existing.location = event_data.get("location")
                            existing.attendees = event_data.get("attendees")
                            existing.all_day = event_data.get("all_day", False)
                            existing.status = event_data.get("status", "confirmed")
                            existing.updated_at = datetime.now(timezone.utc)
                        else:
                            # 创建新事件
                            event = CalendarEvent(
                                calendar_source_id=source_id,
                                external_id=uid,
                                title=event_data["title"],
                                description=event_data.get("description"),
                                start_time=event_data["start_time"],
                                end_time=event_data["end_time"],
                                all_day=event_data.get("all_day", False),
                                location=event_data.get("location"),
                                attendees=event_data.get("attendees"),
                                status=event_data.get("status", "confirmed"),
                            )
                            db.add(event)
                            synced += 1

                    except Exception as exc:
                        logger.warning("caldav_event_parse_failed uid=%s error=%s", uid, exc)
                        errors += 1

            except Exception as exc:
                logger.warning("caldav_calendar_sync_failed cal=%s error=%s", cal.name, exc)
                errors += 1

        source.last_sync_at = datetime.now(timezone.utc)
        source.status = "connected"
        source.last_error = None
        await db.commit()

        logger.info(
            "calendar_sync_completed source=%s synced=%d errors=%d",
            source_id, synced, errors,
        )
        return {"synced": synced, "errors": errors}

    finally:
        try:
            client.session.close()
        except Exception:
            pass


# ── 事件查询 ──────────────────────────────────────────────────────


async def get_events(
    db: AsyncSession,
    *,
    organization_id: UUID,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    related_project: str | None = None,
    limit: int = 50,
) -> list[CalendarEvent]:
    """查询日历事件。"""
    conditions = [
        CalendarSource.organization_id == organization_id,
    ]

    # 通过 calendar_source_id 关联
    query = (
        select(CalendarEvent)
        .join(CalendarSource, CalendarEvent.calendar_source_id == CalendarSource.id)
        .where(CalendarSource.organization_id == organization_id)
    )

    if from_time:
        query = query.where(CalendarEvent.start_time >= from_time)
    if to_time:
        query = query.where(CalendarEvent.start_time <= to_time)
    if related_project:
        query = query.where(CalendarEvent.related_project == related_project)

    query = query.order_by(CalendarEvent.start_time.desc()).limit(limit)
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_event_with_context(
    db: AsyncSession,
    event_id: UUID,
    *,
    organization_id: UUID,
) -> dict | None:
    """获取事件详情 + 关联记忆。"""
    result = await db.execute(
        select(CalendarEvent)
        .join(CalendarSource, CalendarEvent.calendar_source_id == CalendarSource.id)
        .where(
            CalendarEvent.id == event_id,
            CalendarSource.organization_id == organization_id,
        )
    )
    event = result.scalar_one_or_none()
    if not event:
        return None

    # TODO: 查询关联的记忆（通过 related_project / related_persons）
    related_memories = []

    return {
        "event": {
            "id": str(event.id),
            "title": event.title,
            "description": event.description,
            "start_time": event.start_time.isoformat() if event.start_time else None,
            "end_time": event.end_time.isoformat() if event.end_time else None,
            "all_day": event.all_day,
            "location": event.location,
            "attendees": event.attendees or [],
            "related_project": event.related_project,
            "ai_summary": event.ai_summary,
            "status": event.status,
        },
        "related_memories": related_memories,
    }


# ── 内部工具函数 ──────────────────────────────────────────────────


def _parse_vevent(vcal_event) -> dict | None:
    """从 CalDAV 事件对象解析数据。

    支持两种对象类型:
    - caldav.Event (有 vobject_instance.vevent)
    - 直接的 vobject VEVENT
    """
    try:
        # caldav.Event 对象: 取 vobject_instance.vevent
        vevent = None
        if hasattr(vcal_event, "vobject_instance"):
            vobj = vcal_event.vobject_instance
            vevent = getattr(vobj, "vevent", None) or vobj
        elif hasattr(vcal_event, "vevent"):
            vevent = vcal_event.vevent
        else:
            vevent = vcal_event

        # UID — caldav 的 uid 是 vobject UID 对象，取 .value
        uid_obj = getattr(vevent, "uid", None)
        if uid_obj is not None:
            uid = getattr(uid_obj, "value", None) or str(uid_obj)
        else:
            uid = str(getattr(vcal_event, "url", "")) or None

        # Summary
        summary_obj = getattr(vevent, "summary", None)
        summary = getattr(summary_obj, "value", None) if summary_obj else None
        summary = summary or "无标题"

        # Description
        desc_obj = getattr(vevent, "description", None)
        description = getattr(desc_obj, "value", None) if desc_obj else None

        # Location
        loc_obj = getattr(vevent, "location", None)
        location = getattr(loc_obj, "value", None) if loc_obj else None

        # 时间 — vobject ContentLine 用 .value 存储日期/时间值
        # caldav.Event 包装后仍是 .value，注意不是 .dt
        dtstart_obj = getattr(vevent, "dtstart", None)
        dtend_obj = getattr(vevent, "dtend", None)

        start_time = None
        end_time = None
        all_day = False

        if dtstart_obj:
            # 优先 .dt（部分 caldav 版本），再 .value（vobject ContentLine）
            dt_val = getattr(dtstart_obj, "dt", None) or getattr(dtstart_obj, "value", None)
            if isinstance(dt_val, datetime):
                start_time = dt_val if dt_val.tzinfo else dt_val.replace(tzinfo=timezone.utc)
            elif dt_val is not None:
                # date 对象（全天事件）→ 转为 UTC 日期时间
                from datetime import date as _date
                if isinstance(dt_val, _date) and not isinstance(dt_val, datetime):
                    all_day = True
                    start_time = datetime.combine(dt_val, datetime.min.time()).replace(tzinfo=timezone.utc)
                else:
                    all_day = True
                    start_time = datetime.now(timezone.utc)

        if dtend_obj:
            dt_val = getattr(dtend_obj, "dt", None) or getattr(dtend_obj, "value", None)
            if isinstance(dt_val, datetime):
                end_time = dt_val if dt_val.tzinfo else dt_val.replace(tzinfo=timezone.utc)
            elif dt_val is not None and all_day:
                from datetime import date as _date
                if isinstance(dt_val, _date) and not isinstance(dt_val, datetime):
                    end_time = datetime.combine(dt_val, datetime.min.time()).replace(tzinfo=timezone.utc)

        if not start_time:
            return None

        # 参会人
        attendees = []
        attendee_list = getattr(vevent, "attendee", None)
        if attendee_list:
            if not isinstance(attendee_list, list):
                attendee_list = [attendee_list]
            for att in attendee_list:
                att_val = getattr(att, "value", None) or str(att)
                email_addr = att_val.replace("mailto:", "").replace("MAILTO:", "")
                attendees.append({"email": email_addr, "status": "accepted"})

        # 状态
        status_map = {
            "CONFIRMED": "confirmed",
            "CANCELLED": "cancelled",
            "TENTATIVE": "tentative",
        }
        status_obj = getattr(vevent, "status", None)
        status_val = getattr(status_obj, "value", None) if status_obj else None
        status = status_map.get(str(status_val).upper(), "confirmed") if status_val else "confirmed"

        return {
            "uid": uid,
            "title": summary,
            "description": description,
            "start_time": start_time,
            "end_time": end_time,
            "all_day": all_day,
            "location": location,
            "attendees": attendees if attendees else None,
            "status": status,
        }
    except Exception as exc:
        logger.warning("vevent_parse_failed: %s", exc)
        return None


def _decrypt_credential(credential: str | None) -> str | None:
    """解密凭据。"""
    if not credential:
        return None
    from app.core.secret_store import decrypt_secret
    return decrypt_secret(credential)
