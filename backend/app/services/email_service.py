"""邮件服务

提供 IMAP 同步、SMTP 发送、邮件→文档→记忆管道。

设计原则：
- 邮件正文进入 Document 摄取管道
- 邮件中的承诺/风险/决策自动提取为候选记忆
- 增量同步（UIDVALIDITY + last UID）
- 凭据加密存储
- local_only 邮件不进入云端 AI
"""

from __future__ import annotations

import asyncio
import email
import email.header
import email.utils
import logging
from datetime import datetime, timezone
from email.message import EmailMessage as EmailMsg
from email.utils import formataddr
from typing import Any
from urllib.parse import quote
from uuid import UUID

import aioimaplib
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.document import Document
from app.models.email_source import EmailMessage, EmailSource
from app.services.memory_extraction_service import schedule_memory_extraction

logger = logging.getLogger("mdos.email")

# ── IMAP 同步 ──────────────────────────────────────────────────────


def legacy_imap_provider_locator(folder_name: str, uid_validity: int, uid: str) -> str:
    """Build a collision-safe provider identity for a legacy IMAP message.

    IMAP UIDs are only unique within one folder and one UIDVALIDITY epoch.  A
    source does not currently persist per-folder UIDVALIDITY, so a response
    lacking that value is rejected by the caller rather than assigning an
    identity that could collide after a mailbox reset.
    """
    uid_token = str(uid).strip()
    if not folder_name or uid_validity <= 0 or not uid_token.isdigit() or int(uid_token) <= 0:
        raise ValueError("legacy IMAP provider identity requires folder, UIDVALIDITY, and UID")
    return f"legacy-imap:{quote(folder_name, safe='')}:{uid_validity}:{uid_token}"


async def connect_imap(source: EmailSource) -> aioimaplib.IMAP4_SSL:
    """建立 IMAP 连接并认证。"""
    host = source.imap_host
    port = source.imap_port or 993
    credential = _decrypt_credential(source.imap_credential)
    if not credential:
        raise ValueError("IMAP 凭据未配置或解密失败")

    username, password = credential.split(":", 1)
    imap = aioimaplib.IMAP4_SSL(host=host, port=port)
    await asyncio.wait_for(imap.wait_hello_from_server(), timeout=30)
    login_resp = await asyncio.wait_for(imap.login(username, password), timeout=30)
    if login_resp.result != "OK":
        raise ValueError(f"IMAP 登录失败: {login_resp}")
    return imap


async def sync_email_source(
    db: AsyncSession,
    source_id: UUID,
) -> dict:
    """增量同步邮件源。

    1. 连接 IMAP
    2. 遍历配置的文件夹
    3. 拉取新邮件（基于 sync_cursor）
    4. 解析邮件头 → 创建 EmailMessage
    5. 正文 → 创建 Document → 触发记忆提取
    6. 更新 sync_cursor 和 last_sync_at
    """
    source = await db.get(EmailSource, source_id)
    if not source:
        raise ValueError("邮件源不存在")
    if not source.sync_enabled:
        raise ValueError("同步已禁用")

    try:
        imap = await connect_imap(source)
    except Exception as exc:
        source.status = "error"
        source.last_error = str(exc)[:500]
        await db.commit()
        raise

    synced = 0
    errors = 0
    folders = source.sync_folders or ["INBOX"]

    try:
        for folder_name in folders:
            try:
                select_resp = await asyncio.wait_for(
                    imap.select(folder_name), timeout=30
                )
                if select_resp.result != "OK":
                    logger.warning("imap_select_failed folder=%s status=%s", folder_name, select_resp.result)
                    continue

                # 获取 UIDVALIDITY
                uid_validity = None
                for line in (select_resp.lines or []):
                    line_str = line.decode() if isinstance(line, bytes) else str(line)
                    if "UIDVALIDITY" in line_str:
                        try:
                            uid_validity = int(line_str.split("UIDVALIDITY ")[1].split("]")[0])
                        except (IndexError, ValueError):
                            pass
                if uid_validity is None or uid_validity <= 0:
                    logger.warning("imap_uidvalidity_missing folder=%s", folder_name)
                    errors += 1
                    continue

                # 搜索所有邮件 UID
                search_resp = await asyncio.wait_for(
                    imap.uid_search("ALL"), timeout=30
                )
                if search_resp.result != "OK" or not search_resp.lines:
                    continue

                # lines[0] 包含空格分隔的 UID 列表
                uid_line = search_resp.lines[0]
                if isinstance(uid_line, bytes):
                    uid_line = uid_line.decode()
                uid_line = uid_line.strip()
                if not uid_line:
                    continue

                all_uids = uid_line.split()
                if not all_uids:
                    continue

                # 解析 sync_cursor: "UIDVALIDITY:LAST_UID"
                cursor_parts = (source.sync_cursor or "").split(":")
                last_uid = int(cursor_parts[1]) if len(cursor_parts) == 2 and cursor_parts[1].isdigit() else 0

                # 只拉取新邮件
                new_uids = [u for u in all_uids if int(u) > last_uid]
                if not new_uids:
                    continue

                for uid in new_uids[-50:]:  # 限制单次最多 50 封
                    try:
                        provider_message_id = legacy_imap_provider_locator(
                            folder_name, uid_validity, uid
                        )
                        # aioimaplib: uid(command, *criteria) 包装 UID 命令
                        fetch_resp = await asyncio.wait_for(
                            imap.uid("FETCH", uid, "(RFC822)"), timeout=30
                        )
                        if fetch_resp.result != "OK" or not fetch_resp.lines:
                            continue

                        # 从 response lines 中提取 RFC822 原文
                        raw_email = None
                        for line in fetch_resp.lines:
                            if isinstance(line, (bytes, bytearray)) and len(line) > 100:
                                raw_email = bytes(line)
                                break
                            elif isinstance(line, str) and len(line) > 100:
                                raw_email = line.encode()
                                break
                        if not raw_email:
                            continue

                        parsed = _parse_email(raw_email)
                        if not parsed:
                            continue

                        # 检查是否已存在
                        exists = await db.execute(
                            select(EmailMessage).where(
                                EmailMessage.provider_message_id == provider_message_id,
                                EmailMessage.email_source_id == source_id,
                            )
                        )
                        if exists.scalar_one_or_none():
                            continue

                        # 创建 EmailMessage
                        msg = EmailMessage(
                            email_source_id=source_id,
                            message_id=parsed["message_id"],
                            provider_message_id=provider_message_id,
                            subject=parsed["subject"],
                            from_address=parsed["from"],
                            to_addresses=parsed["to"],
                            cc_addresses=parsed["cc"],
                            sent_at=parsed["date"],
                            received_at=datetime.now(timezone.utc),
                            in_reply_to=parsed.get("in_reply_to"),
                            thread_id=parsed.get("thread_id"),
                            has_attachments=parsed.get("has_attachments", False),
                            attachment_count=parsed.get("attachment_count", 0),
                            folder=folder_name,
                            status="synced",
                        )
                        db.add(msg)
                        synced += 1

                    except Exception as exc:
                        logger.warning("imap_fetch_uid_failed uid=%s error=%s", uid, exc)
                        errors += 1

            except Exception as exc:
                logger.warning("imap_folder_sync_failed folder=%s error=%s", folder_name, exc)
                errors += 1

        # 更新光标
        if all_uids:
            source.sync_cursor = f"{uid_validity}:{all_uids[-1]}"
        source.last_sync_at = datetime.now(timezone.utc)
        source.status = "connected"
        source.last_error = None
        await db.commit()

        logger.info(
            "email_sync_completed source=%s synced=%d errors=%d",
            source_id, synced, errors,
        )

        # 自动分类新同步的邮件（AI 启用时）
        classified = 0
        if synced > 0:
            try:
                unclass_stmt = (
                    select(EmailMessage)
                    .where(
                        EmailMessage.email_source_id == source_id,
                        EmailMessage.ai_category.is_(None),
                    )
                    .order_by(EmailMessage.received_at.desc())
                    .limit(20)
                )
                unclass_result = await db.execute(unclass_stmt)
                unclass_msgs = unclass_result.scalars().all()
                for um in unclass_msgs:
                    try:
                        r = await classify_email(db, um.id)
                        if r:
                            classified += 1
                    except Exception:
                        pass
            except Exception as exc:
                logger.warning("email_auto_classify_failed source=%s error=%s", source_id, exc)

        return {
            "synced": synced,
            "errors": errors,
            "folders": folders,
            "classified": classified,
        }

    finally:
        try:
            await asyncio.wait_for(imap.logout(), timeout=10)
        except Exception:
            pass


# ── SMTP 发送 ──────────────────────────────────────────────────────


async def send_email(
    db: AsyncSession,
    *,
    source_id: UUID,
    to: list[str],
    subject: str,
    body: str,
    cc: list[str] | None = None,
    draft: bool = True,
) -> dict:
    """通过 SMTP 发送邮件。

    draft=True 时只生成草稿（不实际发送），用于审批流程。
    """
    source = await db.get(EmailSource, source_id)
    if not source:
        raise ValueError("邮件源不存在")
    if not source.smtp_host:
        raise ValueError("SMTP 未配置")

    credential = _decrypt_credential(source.smtp_credential)
    if not credential:
        raise ValueError("SMTP 凭据未配置")

    username, password = credential.split(":", 1)

    msg = EmailMsg()
    msg["Subject"] = subject
    msg["From"] = formataddr((source.name, source.email_address))
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg.set_content(body)

    if draft:
        return {"status": "draft", "message": "草稿已保存（未实际发送）"}

    try:
        import smtplib
        # Port 465 用隐式 TLS (SMTP_SSL), 端口 587 用 STARTTLS
        if source.smtp_port == 465 or source.smtp_ssl:
            server = smtplib.SMTP_SSL(source.smtp_host, source.smtp_port or 465, timeout=30)
        else:
            server = smtplib.SMTP(source.smtp_host, source.smtp_port or 587, timeout=30)
            server.starttls()
        try:
            server.login(username, password)
            server.send_message(msg)
        finally:
            server.quit()
        return {"status": "sent", "message": f"邮件已发送至 {', '.join(to)}"}
    except Exception as exc:
        raise ValueError(f"SMTP 发送失败: {exc}") from exc


# ── 邮件正文 → Document → 记忆管道 ────────────────────────────────


async def process_email_to_memory(
    db: AsyncSession,
    *,
    email_message_id: UUID,
) -> dict:
    """将邮件正文创建为 Document，触发自动记忆提取。

    1. 获取 EmailMessage
    2. 正文 → 创建 Document
    3. 调用 schedule_memory_extraction
    4. 更新 EmailMessage.document_id 和 status
    """
    msg = await db.get(EmailMessage, email_message_id)
    if not msg:
        raise ValueError("邮件消息不存在")
    if msg.document_id:
        return {"status": "already_processed", "document_id": str(msg.document_id)}

    # 获取邮件源的组织 ID
    source = await db.get(EmailSource, msg.email_source_id)
    if not source:
        raise ValueError("邮件源不存在")

    # 创建 Document
    content = f"发件人: {msg.from_address}\n收件人: {', '.join(msg.to_addresses or [])}\n主题: {msg.subject}\n日期: {msg.sent_at}\n\n{msg.ai_summary or msg.subject or ''}"
    doc = Document(
        organization_id=source.organization_id,
        uploaded_by=source.created_by,
        title=f"[邮件] {msg.subject or '(无主题)'}",
        content=content[:50000],
        file_type="email",
        tags={"source_type": "email", "email_message_id": str(msg.id)},
    )
    db.add(doc)
    await db.flush()

    msg.document_id = doc.id
    msg.status = "processed"
    await db.commit()

    # 触发记忆提取
    await schedule_memory_extraction(
        db, doc.id, source.organization_id, source.created_by
    )

    return {"status": "processed", "document_id": str(doc.id)}


# ── 内部工具函数 ──────────────────────────────────────────────────


def _parse_email(raw: bytes | str) -> dict | None:
    """解析 RFC 822 邮件。"""
    try:
        if isinstance(raw, bytes):
            msg = email.message_from_bytes(raw)
        else:
            msg = email.message_from_string(raw)

        subject = msg.get("Subject", "")
        # 解码编码的主题
        if subject:
            decoded_parts = email.header.decode_header(subject)
            subject = "".join(
                part.decode(charset or "utf-8") if isinstance(part, bytes) else part
                for part, charset in decoded_parts
            )

        from_addr = _clean_address(msg.get("From", ""))
        to_addrs = [_clean_address(a) for a in msg.get_all("To", [])]
        cc_addrs = [_clean_address(a) for a in msg.get_all("Cc", [])]

        date_str = msg.get("Date")
        sent_at = None
        if date_str:
            try:
                from email.utils import parsedate_to_datetime
                sent_at = parsedate_to_datetime(date_str)
            except Exception:
                pass

        message_id = msg.get("Message-ID", "").strip("<>")
        in_reply_to = (msg.get("In-Reply-To") or "").strip("<>")
        thread_id = in_reply_to or message_id

        # 检查附件
        has_attachments = False
        attachment_count = 0
        for part in msg.walk():
            content_disposition = str(part.get("Content-Disposition", ""))
            if "attachment" in content_disposition:
                has_attachments = True
                attachment_count += 1

        return {
            "message_id": message_id,
            "subject": subject,
            "from": from_addr,
            "to": to_addrs,
            "cc": cc_addrs,
            "date": sent_at,
            "in_reply_to": in_reply_to,
            "thread_id": thread_id,
            "has_attachments": has_attachments,
            "attachment_count": attachment_count,
        }
    except Exception as exc:
        logger.warning("email_parse_failed: %s", exc)
        return None


def _clean_address(raw: str) -> str:
    """清理邮件地址，去除显示名。"""
    if not raw:
        return ""
    name, addr = email.utils.parseaddr(raw)
    return addr or raw


def _decrypt_credential(credential: str | None) -> str | None:
    """解密凭据。EncryptedString 在 SQLAlchemy 层自动解密，
    但后台任务使用独立 session 时可能需要手动解密。"""
    if not credential:
        return None
    # EncryptedString 的 process_result_value 已自动解密
    # 如果值没有 enc:v1: 前缀，说明是明文（兼容旧数据）
    from app.core.secret_store import decrypt_secret
    return decrypt_secret(credential)


def _encrypt_credential(plaintext: str) -> str:
    """加密凭据。"""
    from app.core.secret_store import encrypt_secret
    return encrypt_secret(plaintext)


# ── AI 邮件分类 ───────────────────────────────────────────────────

CLASSIFICATION_CATEGORIES = {
    "urgent": "紧急邮件，需要立即处理（客户投诉、系统故障、截止日期提醒、领导直接指令）",
    "normal": "普通工作邮件，需要关注但不紧急（会议邀请、进度更新、一般沟通）",
    "newsletter": "订阅类邮件，信息性内容（新闻简报、产品更新、营销推广、自动通知）",
    "spam": "垃圾邮件，无需关注（钓鱼、广告、无关内容）",
}

CLASSIFICATION_SYSTEM_PROMPT = """你是邮件分类助手。根据邮件主题和发件人，将邮件分为以下类别之一：

- urgent: 紧急邮件，需要立即处理（客户投诉、系统故障、截止日期提醒、领导直接指令）
- normal: 普通工作邮件，需要关注但不紧急（会议邀请、进度更新、一般沟通）
- newsletter: 订阅类邮件，信息性内容（新闻简报、产品更新、营销推广、自动通知）
- spam: 垃圾邮件，无需关注（钓鱼、广告、无关内容）

你必须只返回一个 JSON 对象，格式如下：
{"category": "urgent|normal|newsletter|spam", "summary": "一句话中文摘要"}
不要返回任何其他内容。"""


def _classify_prompt(subject: str, from_addr: str, folder: str = "INBOX") -> str:
    """构建分类提示词。"""
    return f"""邮件主题: {subject or '(无主题)'}
发件人: {from_addr or '(未知)'}
文件夹: {folder}"""


async def classify_email(
    db: AsyncSession,
    message_id: UUID,
) -> dict:
    """使用 LLM 对单封邮件进行分类。

    返回 {"category": str, "summary": str}。
    AI 禁用时返回 None，不报错。
    """
    msg = await db.get(EmailMessage, message_id)
    if not msg:
        raise ValueError("邮件消息不存在")

    # 获取组织设置以获取 AI 策略
    from app.models.email_source import EmailSource
    from app.models.organization_settings import OrganizationSettings
    from app.services.ai_policy import resolve_ai_execution_policy

    source = await db.get(EmailSource, msg.email_source_id)
    if not source:
        raise ValueError("邮件源不存在")

    settings_result = await db.execute(
        select(OrganizationSettings).where(
            OrganizationSettings.organization_id == source.organization_id
        )
    )
    settings = settings_result.scalar_one_or_none()
    policy = resolve_ai_execution_policy(settings)

    if policy.mode == "disabled":
        return None

    try:
        from app.services.ai_service import AIService

        prompt = _classify_prompt(msg.subject, msg.from_address, msg.folder)
        response = await AIService().chat(
            messages=[{"role": "user", "content": prompt}],
            system_prompt=CLASSIFICATION_SYSTEM_PROMPT,
            temperature=0.1,
            execution_policy=policy,
        )

        raw = response["content"].strip()
        # 解析 JSON 响应
        import json
        import re
        match = re.search(r"\{.*\}", raw, re.S)
        if match:
            result = json.loads(match.group(0))
        else:
            result = json.loads(raw)

        category = result.get("category", "normal")
        summary = result.get("summary", "")

        # 验证 category
        if category not in CLASSIFICATION_CATEGORIES:
            category = "normal"

        # 更新邮件
        msg.ai_category = category
        msg.ai_summary = summary[:500] if summary else None
        await db.commit()

        return {"category": category, "summary": summary}

    except Exception as exc:
        logger.warning("email_classify_failed msg=%s error=%s", message_id, exc)
        return None


async def classify_unclassified_emails(
    db: AsyncSession,
    org_id: UUID,
    limit: int = 50,
) -> dict:
    """批量分类未分类的邮件。

    返回 {"classified": int, "skipped": int, "errors": int}。
    """
    # 查找未分类的邮件
    stmt = (
        select(EmailMessage)
        .join(EmailSource, EmailMessage.email_source_id == EmailSource.id)
        .where(
            EmailSource.organization_id == org_id,
            EmailMessage.ai_category.is_(None),
        )
        .order_by(EmailMessage.received_at.desc())
        .limit(limit)
    )
    result = await db.execute(stmt)
    messages = result.scalars().all()

    classified = 0
    errors = 0

    for msg in messages:
        try:
            r = await classify_email(db, msg.id)
            if r:
                classified += 1
        except Exception as exc:
            logger.warning("bulk_classify_failed msg=%s error=%s", msg.id, exc)
            errors += 1

    return {
        "classified": classified,
        "skipped": len(messages) - classified - errors,
        "errors": errors,
        "total_unclassified": len(messages),
    }
