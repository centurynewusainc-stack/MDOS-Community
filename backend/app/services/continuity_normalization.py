"""Pure, deterministic normalization for read-only continuity source records."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from email.utils import parseaddr
from hashlib import sha256
import re
import unicodedata
from typing import Iterable
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from bs4 import BeautifulSoup, NavigableString, Tag

from app.connectors.continuity_base import (
    RemoteAttachment,
    RemoteCalendarEvent,
    RemoteEmail,
    RemoteParticipant,
    RemoteReminder,
)


_ACTIVE_HTML_TAGS = frozenset({"script", "style", "iframe", "object", "embed", "form"})
_SAFE_LINK_SCHEMES = frozenset({"http", "https", "mailto"})
_MARKDOWN_URL_COMPONENT_SAFE = "/:@!$&'*+,;=%-._~"
_QUOTE_LINE = re.compile(r"^(>+)(?: ?)(.*)$")


@dataclass(frozen=True)
class NormalizedParticipant:
    email: str | None
    name: str | None
    response_status: str | None


@dataclass(frozen=True)
class NormalizedAttachment:
    provider_attachment_id: str
    name: str | None
    content_type: str | None
    size_bytes: int | None
    is_inline: bool
    content_id: str | None
    content_hash: str | None = None


@dataclass(frozen=True)
class NormalizedEmail:
    provider_message_id: str
    conversation_id: str
    title: str
    markdown: str
    body_hash: str
    participants: tuple[NormalizedParticipant, ...]
    attachments: tuple[NormalizedAttachment, ...]
    metadata: dict[str, str | bool | None]


@dataclass(frozen=True)
class NormalizedCalendarEvent:
    provider_event_id: str
    title: str
    markdown: str
    body_hash: str
    organizer: NormalizedParticipant | None
    attendees: tuple[NormalizedParticipant, ...]
    metadata: dict[str, str | bool | None]


@dataclass(frozen=True)
class NormalizedReminder:
    provider_item_id: str
    title: str
    notes: str | None
    markdown: str
    body_hash: str
    metadata: dict[str, str | bool | None]


def stable_content_hash(markdown: str) -> str:
    """Return a canonical SHA-256 evidence hash without persistence metadata."""
    canonical = _canonical_markdown(markdown)
    return sha256(canonical.encode("utf-8")).hexdigest()


def participant_scope_allows(
    record: RemoteEmail | RemoteCalendarEvent,
    *,
    include_contacts: Iterable[str] = (),
    exclude_contacts: Iterable[str] = (),
    include_domains: Iterable[str] = (),
    exclude_domains: Iterable[str] = (),
) -> bool:
    """Evaluate source scope from remote headers only, before reading a body/blob."""
    participants = _remote_participants(record)
    emails = tuple(
        mailbox
        for participant in participants
        if (mailbox := _canonical_mailbox(participant.email))
    )
    included_contacts = _normalized_mailboxes(include_contacts)
    excluded_contacts = _normalized_mailboxes(exclude_contacts)
    included_domains = _normalized_domains(include_domains)
    excluded_domains = _normalized_domains(exclude_domains)

    if any(email in excluded_contacts or _matches_domain(email, excluded_domains) for email in emails):
        return False
    if not included_contacts and not included_domains:
        return True
    return any(email in included_contacts or _matches_domain(email, included_domains) for email in emails)


def normalize_email(remote: RemoteEmail) -> NormalizedEmail:
    """Normalize an email body and persistence-safe source metadata without I/O."""
    title = _source_text(remote.subject) or "（无主题）"
    participants = tuple(_normalize_participant(participant) for participant in _remote_participants(remote))
    attachments = tuple(_normalize_attachment(attachment) for attachment in remote.attachments)
    body = _normalize_body(remote.body_content, remote.body_content_type)
    markdown = _canonical_markdown(
        "\n\n".join(
            part
            for part in (
                f"# 邮件\n\n## 标题\n\n{_escape_markdown(title)}",
                _participant_markdown(
                    sender=remote.sender or remote.from_recipient,
                    recipients=remote.to_recipients,
                    copied=remote.cc_recipients,
                ),
                f"## 正文\n\n{body}" if body else "## 正文",
            )
            if part
        )
    )
    body_hash = stable_content_hash(markdown)
    mailbox_location = "/".join(remote.mailbox_path)
    source_id = remote.mail_account_identifier or "email"
    if mailbox_location:
        source_id = f"{source_id}:{mailbox_location}"
    return NormalizedEmail(
        provider_message_id=remote.id,
        conversation_id=remote.conversation_id or remote.id,
        title=title,
        markdown=markdown,
        body_hash=body_hash,
        participants=participants,
        attachments=attachments,
        metadata=_source_evidence_metadata(
            source_kind="email",
            source_id=source_id,
            source_item_id=remote.id,
            source_thread_id=remote.conversation_id or remote.id,
            occurred_at=remote.received_at or remote.sent_at,
            source_location=remote.web_url or mailbox_location or None,
            content_hash=body_hash,
        ),
    )


def normalize_calendar_event(remote: RemoteCalendarEvent) -> NormalizedCalendarEvent:
    """Produce stable, ordered Markdown for a provider calendar event."""
    title = _source_text(remote.subject) or "（无标题）"
    organizer = _normalize_participant(remote.organizer) if remote.organizer else None
    attendees = tuple(_normalize_participant(participant) for participant in remote.attendees)
    timezone = _event_timezones(remote)
    recurrence = _recurrence_identity(remote)
    description = _normalize_body(remote.body_content, remote.body_content_type)
    markdown = _canonical_markdown(
        "\n\n".join(
            (
                "# 日历事件",
                f"## 标题\n\n{_escape_markdown(title)}",
                f"## 开始\n\n{_display_datetime(remote.start.value, remote.start.time_zone)}",
                f"## 结束\n\n{_display_datetime(remote.end.value, remote.end.time_zone)}",
                f"## 时区\n\n{timezone}",
                f"## 全天\n\n{'是' if remote.is_all_day else '否'}",
                f"## 地点\n\n{_escape_markdown(_source_text(remote.location) or '未提供')}",
                f"## 组织者\n\n{_format_participant(remote.organizer) if remote.organizer else '未提供'}",
                "## 参与人\n\n" + _participant_list(remote.attendees),
                f"## 状态\n\n{'已取消' if remote.is_cancelled else '已安排'}",
                f"## 重复\n\n{recurrence}",
                f"## 描述\n\n{description}" if description else "## 描述",
            )
        )
    )
    body_hash = stable_content_hash(markdown)
    return NormalizedCalendarEvent(
        provider_event_id=remote.id,
        title=title,
        markdown=markdown,
        body_hash=body_hash,
        organizer=organizer,
        attendees=attendees,
        metadata=_source_evidence_metadata(
            source_kind="calendar",
            source_id="calendar",
            source_item_id=remote.id,
            source_thread_id=remote.series_master_id or remote.id,
            occurred_at=remote.start.value,
            source_location=remote.web_url or remote.location,
            content_hash=body_hash,
        ),
    )


def normalize_reminder(
    remote: RemoteReminder,
    *,
    source_name: str,
    locator: str,
) -> NormalizedReminder:
    """Produce deterministic plain-text Markdown for one read-only reminder."""

    title = _reminder_scalar(remote.title) or "（无标题）"
    notes = _reminder_text(remote.notes).strip() or None
    list_name = _reminder_scalar(source_name) or "（未命名列表）"
    evidence_locator = _reminder_scalar(locator)
    component_lines = _reminder_due_component_lines(remote)
    notes_markdown = _plain_text_to_markdown(notes) if notes else "未提供"
    markdown = _canonical_markdown(
        "\n\n".join(
            (
                "# 提醒事项",
                (
                    "> 来源只读提醒事项：此证据来自外部提醒列表；"
                    "MDOS 不会据此修改或完成任何外部提醒或内部行动。"
                ),
                f"## 列表\n\n{_escape_markdown(list_name)}",
                f"## 标题\n\n{_escape_markdown(title)}",
                f"## 备注\n\n{notes_markdown}",
                f"## 创建时间\n\n{_reminder_datetime(remote.created_at)}",
                f"## 截止时间\n\n{_reminder_datetime(remote.due_at)}",
                f"## 完成时间\n\n{_reminder_datetime(remote.completed_at)}",
                f"## 优先级\n\n{remote.priority if remote.priority is not None else '未提供'}",
                f"## 完成状态\n\n{'已完成' if remote.is_completed else '未完成'}",
                f"## 截止日期组件\n\n{component_lines}",
                f"## 来源定位符\n\n{_escape_markdown(evidence_locator)}",
            )
        )
    )
    body_hash = stable_content_hash(markdown)
    return NormalizedReminder(
        provider_item_id=_reminder_scalar(remote.id),
        title=title,
        notes=notes,
        markdown=markdown,
        body_hash=body_hash,
        metadata=_source_evidence_metadata(
            source_kind="reminder",
            source_id=remote.reminder_list_identifier or list_name,
            source_item_id=remote.id,
            source_thread_id=remote.reminder_list_identifier,
            occurred_at=remote.due_at or remote.created_at,
            source_location=remote.web_url or evidence_locator or None,
            content_hash=body_hash,
        ),
    )


def _source_evidence_metadata(
    *,
    source_kind: str,
    source_id: str,
    source_item_id: str,
    source_thread_id: str | None,
    occurred_at: str | None,
    source_location: str | None,
    content_hash: str,
) -> dict[str, str | bool | None]:
    """Return the provider-neutral, read-only identity used by Stage C."""

    return {
        "source_kind": source_kind,
        "source_id": source_id,
        "source_item_id": source_item_id,
        "source_thread_id": source_thread_id,
        "occurred_at": occurred_at,
        "source_location": source_location,
        "read_only": True,
        "content_hash": content_hash,
    }


def _reminder_due_component_lines(remote: RemoteReminder) -> str:
    if remote.due_date_components is None:
        return "未提供"
    values = asdict(remote.due_date_components)
    return "\n".join(
        f"- {name}: {_escape_markdown(_reminder_scalar(str(value))) if value is not None else '未提供'}"
        for name, value in values.items()
    )


def _reminder_datetime(value: str | None) -> str:
    return _escape_markdown(_reminder_scalar(value) or "未提供")


def _reminder_text(value: str | None) -> str:
    normalized = unicodedata.normalize("NFC", value or "")
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(
        character
        for character in normalized
        if character in {"\n", "\t"}
        or (ord(character) >= 32 and ord(character) != 127)
    )


def _reminder_scalar(value: str | None) -> str:
    return " ".join(_reminder_text(value).split())


def _normalize_body(content: str | None, content_type: str | None) -> str:
    if not content:
        return ""
    if (content_type or "").casefold() == "html":
        return _html_to_markdown(content)
    return _plain_text_to_markdown(content)


def _html_to_markdown(content: str) -> str:
    soup = BeautifulSoup(content, "html.parser")
    for tag in soup.find_all(_ACTIVE_HTML_TAGS):
        tag.decompose()
    for tag in soup.find_all("img"):
        tag.decompose()
    for tag in soup.find_all(True):
        for attribute in tuple(tag.attrs):
            if attribute.casefold().startswith("on"):
                del tag.attrs[attribute]
    return _canonical_markdown(_render_html_children(soup)).rstrip()


def _render_html_children(node: Tag | BeautifulSoup) -> str:
    return "".join(_render_html_node(child) for child in node.children)


def _render_html_node(node: object) -> str:
    if isinstance(node, NavigableString):
        return _escape_markdown(_source_text(str(node)))
    if not isinstance(node, Tag):
        return ""
    name = node.name.casefold()
    if name in _ACTIVE_HTML_TAGS or name == "img":
        return ""
    content = _render_html_children(node)
    if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        return f"\n\n{'#' * int(name[1])} {content.strip()}\n\n"
    if name == "p" or name == "div":
        return f"\n\n{content.strip()}\n\n" if content.strip() else ""
    if name == "br":
        return "\n"
    if name == "a":
        href = node.get("href")
        destination = _safe_link_destination(href) if isinstance(href, str) else None
        if destination:
            return f"[{content.strip()}]({destination})" if content.strip() else ""
        return content
    if name == "blockquote":
        lines = _canonical_markdown(content).splitlines()
        quoted = "\n".join(">" if not line else f"> {line}" for line in lines)
        return f"\n\n{quoted}\n\n" if quoted else ""
    if name == "pre":
        raw = _source_text(node.get_text()).replace("\r\n", "\n").replace("\r", "\n")
        return f"\n\n```\n{raw.rstrip()}\n```\n\n" if raw else ""
    if name == "ul":
        return _render_list(node, ordered=False)
    if name == "ol":
        return _render_list(node, ordered=True)
    if name == "li":
        return content.strip()
    return content


def _render_list(node: Tag, *, ordered: bool) -> str:
    items = [child for child in node.find_all("li", recursive=False)]
    lines = []
    for index, item in enumerate(items, start=1):
        prefix = f"{index}." if ordered else "-"
        text = _render_html_children(item).strip()
        if text:
            lines.append(f"{prefix} {text}")
    if not lines:
        return ""
    return "\n\n" + "\n".join(lines) + "\n\n"


def _plain_text_to_markdown(content: str) -> str:
    lines = _source_text(content).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    output: list[str] = []
    signature_marked = False
    for line in lines:
        if not signature_marked and line.rstrip() == "--":
            output.extend(("", "## 签名", "", "--"))
            signature_marked = True
            continue
        match = _QUOTE_LINE.match(line)
        if match:
            output.append(f"{match.group(1)} {_escape_markdown(match.group(2))}".rstrip())
        else:
            output.append(_escape_markdown(line))
    return _canonical_markdown("\n".join(output)).rstrip()


def _canonical_markdown(markdown: str) -> str:
    normalized = unicodedata.normalize("NFC", markdown).replace("\r\n", "\n").replace("\r", "\n")
    normalized = "\n".join(line.rstrip() for line in normalized.split("\n"))
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()
    return f"{normalized}\n" if normalized else ""


def _source_text(value: str | None) -> str:
    return unicodedata.normalize("NFC", value or "").replace("\x00", "")


def _escape_markdown(value: str) -> str:
    return re.sub(r"([\\`*_\[\]()<>#])", r"\\\1", value)


def _safe_link_destination(href: str) -> str | None:
    candidate = href.strip()
    if not candidate or _contains_control_or_whitespace(candidate) or _has_invalid_percent_encoding(candidate):
        return None
    decoded = candidate
    for _ in range(4):
        unescaped = unquote(decoded)
        if unescaped == decoded:
            break
        decoded = unescaped
    if _contains_control_character(decoded):
        return None
    try:
        parsed = urlsplit(candidate)
        _ = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.casefold()
    if scheme not in _SAFE_LINK_SCHEMES:
        return None
    if scheme in {"http", "https"}:
        if not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return None
    elif not parsed.path or parsed.netloc:
        return None
    return urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            quote(parsed.path, safe=_MARKDOWN_URL_COMPONENT_SAFE),
            quote(parsed.query, safe=_MARKDOWN_URL_COMPONENT_SAFE),
            quote(parsed.fragment, safe=_MARKDOWN_URL_COMPONENT_SAFE),
        )
    )


def _contains_control_or_whitespace(value: str) -> bool:
    return any(
        character.isspace()
        or ord(character) < 32
        or ord(character) == 127
        for character in value
    )


def _contains_control_character(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


def _has_invalid_percent_encoding(value: str) -> bool:
    return bool(re.search(r"%(?![0-9A-Fa-f]{2})", value))


def _normalize_participant(participant: RemoteParticipant) -> NormalizedParticipant:
    return NormalizedParticipant(
        email=_source_text(participant.email) or None,
        name=_source_text(participant.name) or None,
        response_status=_source_text(participant.response_status) or None,
    )


def _normalize_attachment(attachment: RemoteAttachment) -> NormalizedAttachment:
    return NormalizedAttachment(
        provider_attachment_id=attachment.id,
        name=_source_text(attachment.name) or None,
        content_type=_source_text(attachment.content_type) or None,
        size_bytes=attachment.size_bytes,
        is_inline=attachment.is_inline,
        content_id=_source_text(attachment.content_id) or None,
    )


def _remote_participants(record: RemoteEmail | RemoteCalendarEvent) -> tuple[RemoteParticipant, ...]:
    if isinstance(record, RemoteEmail):
        return tuple(
            participant
            for participant in (record.sender, record.from_recipient, *record.to_recipients, *record.cc_recipients)
            if participant is not None
        )
    return tuple(participant for participant in (record.organizer, *record.attendees) if participant is not None)


def _canonical_mailbox(value: str | None) -> str:
    candidate = _source_text(value).strip()
    if not candidate:
        return ""
    _display_name, address = parseaddr(candidate)
    return (address or candidate).strip().casefold()


def _normalized_mailboxes(values: Iterable[str]) -> frozenset[str]:
    return frozenset(mailbox for value in values if (mailbox := _canonical_mailbox(value)))


def _normalized_domains(values: Iterable[str]) -> frozenset[str]:
    return frozenset(_source_text(value).strip().casefold().lstrip("@") for value in values if _source_text(value).strip())


def _matches_domain(email: str, domains: frozenset[str]) -> bool:
    domain = email.rpartition("@")[2]
    return bool(domain) and any(domain == allowed or domain.endswith(f".{allowed}") for allowed in domains)


def _participant_markdown(
    *,
    sender: RemoteParticipant | None,
    recipients: tuple[RemoteParticipant, ...],
    copied: tuple[RemoteParticipant, ...],
) -> str:
    lines = ["## 参与人"]
    if sender:
        lines.append(f"\n- 发件人: {_format_participant(sender)}")
    if recipients:
        lines.append(f"\n- 收件人: {_participant_list(recipients, prefix='')}")
    if copied:
        lines.append(f"\n- 抄送: {_participant_list(copied, prefix='')}")
    return "".join(lines)


def _participant_list(participants: tuple[RemoteParticipant, ...], *, prefix: str = "- ") -> str:
    if not participants:
        return "未提供"
    return "\n".join(f"{prefix}{_format_participant(participant)}" for participant in participants)


def _format_participant(participant: RemoteParticipant) -> str:
    name = _escape_markdown(_source_text(participant.name))
    email = _escape_markdown(_source_text(participant.email))
    status = _escape_markdown(_source_text(participant.response_status))
    value = f"{name} <{email}>" if name and email else name or email or "未提供"
    return f"{value}（{status}）" if status else value


def _display_datetime(value: str | None, time_zone: str | None) -> str:
    return f"{_escape_markdown(_source_text(value) or '未提供')} ({_escape_markdown(_source_text(time_zone) or '未提供')})"


def _event_timezones(remote: RemoteCalendarEvent) -> str:
    return "\n".join(
        (
            f"开始: {_escape_markdown(_source_text(remote.start.time_zone) or '未提供')}",
            f"结束: {_escape_markdown(_source_text(remote.end.time_zone) or '未提供')}",
        )
    )


def _recurrence_identity(remote: RemoteCalendarEvent) -> str:
    if not remote.series_master_id and not remote.original_start:
        return "单次事件"
    values = []
    if remote.series_master_id:
        values.append(f"系列: {_escape_markdown(_source_text(remote.series_master_id))}")
    if remote.original_start:
        values.append(
            "原始开始: "
            f"{_display_datetime(remote.original_start.value, remote.original_start.time_zone)}"
        )
    return "\n".join(values)
