import asyncio
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr
from uuid import UUID

from sqlalchemy import select, func, case
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import async_session
from app.models.organization import Organization, OrganizationMember, MemberRole
from app.models.organization_settings import OrganizationSettings
from app.models.user import User
from app.models.project import Project, ProjectTask
from app.models.document import Document
from app.models.conversation import Conversation, Message
from app.models.agent import Agent
from app.services.notifications import create_notification


async def build_org_digest(db: AsyncSession, org_id: UUID) -> dict:
    """Collect CEO-level KPIs for one organization."""
    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_result.scalar_one_or_none()
    if not org:
        return {}

    # Task completion
    task_stats = await db.execute(
        select(
            func.count(ProjectTask.id),
            func.sum(case((ProjectTask.status == "done", 1), else_=0)),
        )
        .join(Project)
        .where(Project.organization_id == org_id)
    )
    total_tasks, done_tasks = task_stats.one()
    total_tasks = total_tasks or 0
    done_tasks = done_tasks or 0
    completion_rate = int(done_tasks / total_tasks * 100) if total_tasks else 0

    # Risky projects
    risky = await db.execute(
        select(Project).where(
            Project.organization_id == org_id,
            Project.health != "on_track",
        )
    )
    risky_projects = risky.scalars().all()

    # Open P0 tasks
    p0 = await db.execute(
        select(ProjectTask).join(Project).where(
            Project.organization_id == org_id,
            ProjectTask.priority == "P0",
            ProjectTask.status != "done",
        )
    )
    p0_tasks = p0.scalars().all()

    # Docs & conversations
    doc_count = (await db.execute(
        select(func.count(Document.id)).where(Document.organization_id == org_id)
    )).scalar() or 0
    conv_count = (await db.execute(
        select(func.count(Conversation.id)).where(Conversation.organization_id == org_id)
    )).scalar() or 0
    msg_count = (await db.execute(
        select(func.count(Message.id)).join(Conversation).where(Conversation.organization_id == org_id)
    )).scalar() or 0
    agent_count = (await db.execute(
        select(func.count(Agent.id)).where(Agent.organization_id == org_id)
    )).scalar() or 0

    # Project progress
    project_progress = await db.execute(
        select(Project.name, Project.progress).where(
            Project.organization_id == org_id
        ).order_by(Project.health)
    )

    return {
        "org_name": org.name,
        "org_id": str(org_id),
        "total_tasks": total_tasks,
        "done_tasks": done_tasks,
        "completion_rate": completion_rate,
        "risky_projects": [
            {"code": p.code, "name": p.name, "health": p.health} for p in risky_projects
        ],
        "open_p0": [t.title for t in p0_tasks],
        "doc_count": doc_count,
        "conv_count": conv_count,
        "msg_count": msg_count,
        "agent_count": agent_count,
        "projects": [{"name": n, "progress": p} for n, p in project_progress.all()],
    }


def render_digest_html(digest: dict) -> str:
    """Render a digest dict into a simple HTML email body."""
    risky = digest["risky_projects"]
    p0 = digest["open_p0"]
    projects_html = "".join(
        f"<li>{p['name']} — {p['progress']}%</li>" for p in digest["projects"]
    )
    risky_html = "".join(
        f"<li><b>{p['code']} {p['name']}</b> ({p['health']})</li>" for p in risky
    ) or "<li>无</li>"
    p0_html = "".join(f"<li>{t}</li>" for t in p0) or "<li>无</li>"

    return f"""<html><body style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#1a1a2e;background:#f6f5f1;padding:24px">
<div style="max-width:640px;margin:0 auto;background:#fff;border:1px solid #e5e4df;border-radius:12px;overflow:hidden">
  <div style="padding:24px 28px;background:linear-gradient(135deg,#7a1f0b,#b3371c)">
    <div style="color:#f6c453;font-size:12px;font-weight:700;letter-spacing:2px;text-transform:uppercase">MDOS 每日经营洞察</div>
    <div style="color:#fff;font-size:22px;font-weight:700;margin-top:6px">{digest['org_name']}</div>
  </div>
  <div style="padding:24px 28px">
    <h2 style="font-size:15px;margin:0 0 14px;color:#1a1a2e">核心指标</h2>
    <table style="width:100%;border-collapse:collapse;margin-bottom:20px">
      <tr>
        <td style="padding:12px;background:#faf9f6;border:1px solid #e5e4df;text-align:center">
          <div style="font-size:24px;font-weight:700;color:#b3371c">{digest['completion_rate']}%</div>
          <div style="font-size:11px;color:#777">任务完成率</div>
        </td>
        <td style="padding:12px;background:#faf9f6;border:1px solid #e5e4df;text-align:center">
          <div style="font-size:24px;font-weight:700;color:#b3371c">{digest['done_tasks']}/{digest['total_tasks']}</div>
          <div style="font-size:11px;color:#777">已完成任务</div>
        </td>
        <td style="padding:12px;background:#faf9f6;border:1px solid #e5e4df;text-align:center">
          <div style="font-size:24px;font-weight:700;color:#b3371c">{len(risky)}</div>
          <div style="font-size:11px;color:#777">风险项目</div>
        </td>
        <td style="padding:12px;background:#faf9f6;border:1px solid #e5e4df;text-align:center">
          <div style="font-size:24px;font-weight:700;color:#b3371c">{digest['doc_count']}</div>
          <div style="font-size:11px;color:#777">知识文档</div>
        </td>
      </tr>
    </table>

    <h2 style="font-size:15px;margin:0 0 10px;color:#1a1a2e">需要关注</h2>
    <div style="background:#fdf3ec;border:1px solid #f2d6c4;border-radius:8px;padding:14px 16px;margin-bottom:16px">
      <div style="font-size:13px;font-weight:600;color:#a0401f;margin-bottom:6px">风险项目 ({len(risky)})</div>
      <ul style="margin:0;padding-left:18px;color:#555;font-size:13px">{risky_html}</ul>
    </div>
    <div style="background:#fbf7ea;border:1px solid #ecdcae;border-radius:8px;padding:14px 16px;margin-bottom:16px">
      <div style="font-size:13px;font-weight:600;color:#8a6d1a;margin-bottom:6px">未完成 P0 任务 ({len(p0)})</div>
      <ul style="margin:0;padding-left:18px;color:#555;font-size:13px">{p0_html}</ul>
    </div>

    <h2 style="font-size:15px;margin:20px 0 10px;color:#1a1a2e">项目进度</h2>
    <ul style="margin:0;padding-left:18px;color:#555;font-size:13px">{projects_html or "<li>暂无项目</li>"}</ul>

    <div style="font-size:12px;color:#999;margin-top:20px;padding-top:14px;border-top:1px solid #eee">
      {digest['conv_count']} 个 AI 会话 · {digest['msg_count']} 条消息 · {digest['agent_count']} 个智能体
    </div>
  </div>
</div>
</body></html>"""


async def _smtp_config(db: AsyncSession, org_id: UUID) -> dict:
    """Resolve SMTP config: org settings override global defaults."""
    result = await db.execute(
        select(OrganizationSettings).where(OrganizationSettings.organization_id == org_id)
    )
    s = result.scalar_one_or_none()
    cfg = {
        "host": settings.SMTP_HOST,
        "port": settings.SMTP_PORT,
        "user": settings.SMTP_USER,
        "password": settings.SMTP_PASSWORD,
        "from": settings.SMTP_FROM,
        "tls": settings.SMTP_TLS,
    }
    if s:
        if s.smtp_host:
            cfg["host"] = s.smtp_host
        if s.smtp_port:
            cfg["port"] = s.smtp_port
        if s.smtp_user:
            cfg["user"] = s.smtp_user
        if s.smtp_password:
            cfg["password"] = s.smtp_password
        if s.smtp_from:
            cfg["from"] = s.smtp_from
        cfg["tls"] = s.smtp_tls
    return cfg


async def send_digest_email(db: AsyncSession, org_id: UUID, digest: dict, to_email: str, to_name: str) -> bool:
    """Send the digest via SMTP if configured; returns True if dispatched."""
    cfg = await _smtp_config(db, org_id)
    if not cfg["host"]:
        print(f"[digest] SMTP not configured for org {org_id} — digest for {to_email} not emailed.")
        return False

    msg = EmailMessage()
    msg["Subject"] = f"每日经营洞察 · {digest['org_name']}"
    msg["From"] = formataddr((settings.APP_NAME, cfg["from"]))
    msg["To"] = to_email
    msg.set_content(
        f"{to_name}，以下是 {digest['org_name']} 的每日经营洞察。\n"
        f"任务完成率：{digest['completion_rate']}%（{digest['done_tasks']}/{digest['total_tasks']}）\n"
        f"风险项目：{len(digest['risky_projects'])}\n"
        f"未完成 P0：{len(digest['open_p0'])}\n"
        f"知识文档：{digest['doc_count']}"
    )
    msg.add_alternative(render_digest_html(digest), subtype="html")

    try:
        with smtplib.SMTP(cfg["host"], cfg["port"], timeout=10) as server:
            if cfg["tls"]:
                server.starttls()
            if cfg["user"]:
                server.login(cfg["user"], cfg["password"])
            server.send_message(msg)
        print(f"[digest] emailed {to_email}")
        return True
    except Exception as e:
        print(f"[digest] email failed for {to_email}: {e}")
        return False


async def send_notification_email(db: AsyncSession, org_id: UUID, type: str, title: str, body: str) -> bool:
    """Dispatch a single in-app notification as an email to the org's configured SMTP.

    The recipient is resolved by finding the org admin/owner; falls back gracefully
    when SMTP is not configured. Used by the notification pipeline.
    """
    cfg = await _smtp_config(db, org_id)
    if not cfg["host"]:
        return False

    leaders = await db.execute(
        select(OrganizationMember, User)
        .join(User, User.id == OrganizationMember.user_id)
        .where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.role.in_([MemberRole.OWNER, MemberRole.ADMIN]),
        )
    )
    delivered = False
    for member, user in leaders.all():
        msg = EmailMessage()
        msg["Subject"] = f"MDOS · {title}"
        msg["From"] = formataddr((settings.APP_NAME, cfg["from"]))
        msg["To"] = user.email
        msg.set_content(f"{title}\n\n{body}")
        try:
            with smtplib.SMTP(cfg["host"], cfg["port"], timeout=10) as server:
                if cfg["tls"]:
                    server.starttls()
                if cfg["user"]:
                    server.login(cfg["user"], cfg["password"])
                server.send_message(msg)
            delivered = True
        except Exception as e:
            print(f"[notify] email to {user.email} failed: {e}")
    return delivered


async def run_digest_for_org(org_id: UUID) -> dict:
    """Build + deliver the daily digest for one org (email leaders + in-app notification)."""
    async with async_session() as db:
        digest = await build_org_digest(db, org_id)
        if not digest:
            return {}

        # Notify owner/admin members in-app (always) + email (if SMTP configured)
        leaders = await db.execute(
            select(OrganizationMember, User)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.role.in_([MemberRole.OWNER, MemberRole.ADMIN]),
            )
        )
        delivered: list[str] = []
        for member, user in leaders.all():
            await create_notification(
                db,
                org_id,
                user.id,
                type="insight",
                title=f"每日经营洞察 · {digest['org_name']}",
                body=f"任务完成率 {digest['completion_rate']}%，风险项目 {len(digest['risky_projects'])} 个，未完成 P0 {len(digest['open_p0'])} 项。",
                link="/analytics",
                actor_name="MDOS 系统",
            )
            await send_digest_email(db, org_id, digest, user.email, user.full_name)
            delivered.append(user.email)

        await db.commit()
        return {"org_id": str(org_id), "delivered_to": delivered, **digest}


async def run_daily_digests() -> None:
    """Iterate all orgs and deliver each one's daily digest (if enabled for that org)."""
    async with async_session() as db:
        rows = (
            await db.execute(
                select(Organization.id, OrganizationSettings.digest_enabled)
                .outerjoin(OrganizationSettings, OrganizationSettings.organization_id == Organization.id)
            )
        ).all()
    enabled_orgs = [org_id for org_id, enabled in rows if enabled]
    if not enabled_orgs:
        return
    for org_id in enabled_orgs:
        try:
            await run_digest_for_org(org_id)
        except Exception as e:
            print(f"[digest] error for org {org_id}: {e}")


async def digest_scheduler_loop() -> None:
    """Background loop: fire the daily digest for each enabled org once per day at its digest_hour."""
    last_fired: dict[str, str] = {}
    while True:
        now = datetime.now(timezone.utc)
        async with async_session() as db:
            rows = (
                await db.execute(
                    select(Organization.id, OrganizationSettings.digest_enabled, OrganizationSettings.digest_hour)
                    .outerjoin(OrganizationSettings, OrganizationSettings.organization_id == Organization.id)
                )
            ).all()

        for org_id, enabled, hour in rows:
            if not enabled:
                continue
            hour = hour if hour is not None else settings.DIGEST_HOUR
            today = now.strftime("%Y-%m-%d")
            key = f"{org_id}:{today}"
            # fire when current UTC hour matches configured hour, once per day
            if now.hour == hour and last_fired.get(key) != today:
                try:
                    await run_digest_for_org(org_id)
                    last_fired[key] = today
                except Exception as e:
                    print(f"[digest] error for org {org_id}: {e}")

        # re-check every 60s to catch the target hour promptly
        await asyncio.sleep(60)
