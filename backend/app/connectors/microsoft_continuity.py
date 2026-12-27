import asyncio
from collections.abc import Mapping
from datetime import datetime, timezone
from urllib.parse import quote, urlencode, urlparse

import httpx

from app.config import settings
from app.connectors.base import OAuthTokens
from app.connectors.continuity_base import (
    Channel,
    ProviderError,
    ProviderRevokeResult,
    RemoteAccount,
    RemoteAttachment,
    RemoteBlob,
    RemoteCalendarEvent,
    RemoteChange,
    RemoteChangeSet,
    RemoteCollection,
    RemoteDateTime,
    RemoteEmail,
    RemoteParticipant,
    TimeWindow,
)


_BASE_SCOPES = ("openid", "profile", "offline_access", "User.Read")
_CONTINUITY_CALLBACK = "http://localhost:8000/api/v1/continuity/oauth/microsoft/callback"
_GRAPH_ROOT = "https://graph.microsoft.com/v1.0"
_MAX_ATTEMPTS = 3
_MAX_PAGES = 10_000
_MAX_RETRY_AFTER = 3600.0


def _graph_utc_datetime(value: datetime) -> str:
    """Serialize a persisted boundary deterministically for Graph OData."""

    aware = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return (
        aware.astimezone(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def microsoft_scopes(channels: tuple[Channel, ...]) -> tuple[str, ...]:
    selected = set(channels)
    if not selected or selected.difference({"email", "calendar"}):
        raise ValueError("invalid_channels")
    scopes = list(_BASE_SCOPES)
    if "email" in selected:
        scopes.append("Mail.Read")
    if "calendar" in selected:
        scopes.append("Calendars.Read")
    return tuple(scopes)


class MicrosoftContinuityProvider:
    """Microsoft Graph's delegated, read-only email/calendar boundary."""

    provider = "microsoft_graph"

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        tenant: str | None = None,
        redirect_uri: str | None = None,
        timeout_seconds: float = 30.0,
    ):
        self._transport = transport
        self._client_id = settings.MS_GRAPH_CLIENT_ID if client_id is None else client_id
        self._client_secret = settings.MS_GRAPH_CLIENT_SECRET if client_secret is None else client_secret
        self._tenant = (settings.MS_CONTINUITY_TENANT if tenant is None else tenant) or "common"
        self._redirect_uri = redirect_uri or getattr(settings, "MS_CONTINUITY_REDIRECT_URI", _CONTINUITY_CALLBACK)
        self._timeout_seconds = timeout_seconds

    @property
    def configured(self) -> bool:
        return bool(self._client_id and self._client_secret and self._redirect_uri)

    def _client(self, *, follow_redirects: bool = False) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self._timeout_seconds,
            follow_redirects=follow_redirects,
            transport=self._transport,
        )

    @staticmethod
    def _delay(response: httpx.Response) -> float:
        try:
            return min(60.0, max(0.0, float(response.headers.get("Retry-After", "1"))))
        except ValueError:
            return 1.0

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        try:
            value = float(response.headers["Retry-After"])
        except (KeyError, TypeError, ValueError):
            return None
        return value if 0.0 <= value <= _MAX_RETRY_AFTER else None

    @staticmethod
    def _error_for_status(response: httpx.Response) -> ProviderError:
        status_code = response.status_code
        if status_code == 401:
            return ProviderError("authentication_required")
        if status_code == 403:
            return ProviderError("permission_denied")
        if status_code == 404:
            return ProviderError("resource_not_found")
        if status_code == 410:
            return ProviderError("cursor_invalid")
        if status_code == 429:
            return ProviderError("rate_limited", retry_after=MicrosoftContinuityProvider._retry_after(response))
        if status_code >= 500:
            return ProviderError("provider_unavailable")
        return ProviderError("provider_request_failed")

    async def _request(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        **kwargs: object,
    ) -> httpx.Response:
        for attempt in range(_MAX_ATTEMPTS):
            try:
                response = await client.request(method, url, **kwargs)
            except httpx.TimeoutException as exc:
                if attempt == _MAX_ATTEMPTS - 1:
                    raise ProviderError("provider_timeout") from None
                await asyncio.sleep(1.0)
                continue
            except httpx.RequestError as exc:
                if attempt == _MAX_ATTEMPTS - 1:
                    raise ProviderError("provider_unavailable") from None
                await asyncio.sleep(1.0)
                continue
            if response.status_code != 429 and response.status_code < 500:
                if response.is_error:
                    raise self._error_for_status(response)
                return response
            if attempt == _MAX_ATTEMPTS - 1:
                raise self._error_for_status(response)
            await asyncio.sleep(self._delay(response))
        raise ProviderError("provider_unavailable")

    @staticmethod
    def _headers(access_token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {access_token}"}

    @staticmethod
    def _validated_graph_continuation_url(url: str) -> str:
        try:
            parsed = urlparse(url)
            port = parsed.port
        except ValueError:
            raise ProviderError("provider_invalid_response") from None
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.hostname != "graph.microsoft.com"
            or port not in {None, 443}
            or not parsed.path.startswith("/v1.0/")
        ):
            raise ProviderError("provider_invalid_response")
        return url

    @staticmethod
    def _field(payload: Mapping[str, object], name: str) -> str | None:
        value = payload.get(name)
        return value if isinstance(value, str) else None

    @staticmethod
    def _json_payload(response: httpx.Response) -> object:
        try:
            return response.json()
        except ValueError:
            raise ProviderError("provider_invalid_response") from None

    @classmethod
    def _participant(cls, payload: object) -> RemoteParticipant | None:
        if not isinstance(payload, Mapping):
            return None
        address = payload.get("emailAddress")
        if isinstance(address, Mapping):
            email = cls._field(address, "address")
            name = cls._field(address, "name")
        else:
            email = None
            name = None
        response = payload.get("status")
        response_status = cls._field(response, "response") if isinstance(response, Mapping) else None
        if email is None and name is None:
            return None
        return RemoteParticipant(email=email, name=name, response_status=response_status)

    @classmethod
    def _participants(cls, payload: object) -> tuple[RemoteParticipant, ...]:
        if not isinstance(payload, list):
            return ()
        return tuple(participant for row in payload if (participant := cls._participant(row)) is not None)

    @classmethod
    def _attachments(cls, payload: object) -> tuple[RemoteAttachment, ...]:
        if not isinstance(payload, list):
            return ()
        attachments: list[RemoteAttachment] = []
        for row in payload:
            if not isinstance(row, Mapping):
                continue
            attachment_id = cls._field(row, "id")
            if attachment_id is None:
                continue
            size = row.get("size")
            attachments.append(
                RemoteAttachment(
                    id=attachment_id,
                    name=cls._field(row, "name"),
                    content_type=cls._field(row, "contentType"),
                    size_bytes=size if isinstance(size, int) else None,
                    is_inline=bool(row.get("isInline")),
                    content_id=cls._field(row, "contentId"),
                )
            )
        return tuple(attachments)

    @classmethod
    def _date_time(cls, payload: object) -> RemoteDateTime:
        if not isinstance(payload, Mapping):
            return RemoteDateTime(value=None, time_zone=None)
        return RemoteDateTime(value=cls._field(payload, "dateTime"), time_zone=cls._field(payload, "timeZone"))

    @classmethod
    def _email(cls, payload: Mapping[str, object]) -> RemoteEmail:
        body = payload.get("body")
        body_fields = body if isinstance(body, Mapping) else {}
        message_id = cls._field(payload, "id")
        if message_id is None:
            raise ProviderError("provider_invalid_response")
        return RemoteEmail(
            id=message_id,
            conversation_id=cls._field(payload, "conversationId"),
            internet_message_id=cls._field(payload, "internetMessageId"),
            subject=cls._field(payload, "subject"),
            body_content=cls._field(body_fields, "content"),
            body_content_type=cls._field(body_fields, "contentType"),
            sender=cls._participant(payload.get("sender")),
            from_recipient=cls._participant(payload.get("from")),
            to_recipients=cls._participants(payload.get("toRecipients")),
            cc_recipients=cls._participants(payload.get("ccRecipients")),
            received_at=cls._field(payload, "receivedDateTime"),
            sent_at=cls._field(payload, "sentDateTime"),
            last_modified_at=cls._field(payload, "lastModifiedDateTime"),
            web_url=cls._field(payload, "webLink"),
            change_version=cls._field(payload, "@odata.etag"),
            attachments=cls._attachments(payload.get("attachments")),
        )

    @classmethod
    def _calendar_event(cls, payload: Mapping[str, object]) -> RemoteCalendarEvent:
        body = payload.get("body")
        body_fields = body if isinstance(body, Mapping) else {}
        event_id = cls._field(payload, "id")
        if event_id is None:
            raise ProviderError("provider_invalid_response")
        location = payload.get("location")
        location_name = cls._field(location, "displayName") if isinstance(location, Mapping) else None
        original_start = payload.get("originalStart")
        original_start_zone = cls._field(payload, "originalStartTimeZone")
        return RemoteCalendarEvent(
            id=event_id,
            subject=cls._field(payload, "subject"),
            body_content=cls._field(body_fields, "content"),
            body_content_type=cls._field(body_fields, "contentType"),
            start=cls._date_time(payload.get("start")),
            end=cls._date_time(payload.get("end")),
            location=location_name,
            organizer=cls._participant(payload.get("organizer")),
            attendees=cls._participants(payload.get("attendees")),
            is_all_day=bool(payload.get("isAllDay")),
            is_cancelled=bool(payload.get("isCancelled")),
            series_master_id=cls._field(payload, "seriesMasterId"),
            original_start=RemoteDateTime(original_start, original_start_zone)
            if isinstance(original_start, str) and original_start
            else None,
            last_modified_at=cls._field(payload, "lastModifiedDateTime"),
            web_url=cls._field(payload, "webLink"),
            change_version=cls._field(payload, "@odata.etag"),
        )

    @staticmethod
    def _change_type(payload: Mapping[str, object], *, initial_sync: bool) -> str:
        if "@removed" in payload or "deleted" in payload:
            return "deleted"
        return "created" if initial_sync else "updated"

    async def _delta_changes(
        self,
        *,
        access_token: str,
        url: str,
        params: dict[str, str] | None,
        record_from_payload,
    ) -> RemoteChangeSet:
        changes: list[RemoteChange] = []
        initial_sync = params is not None
        headers = self._headers(access_token)
        async with self._client() as client:
            for _page in range(_MAX_PAGES):
                if params is None:
                    url = self._validated_graph_continuation_url(url)
                response = await self._request(client, "GET", url, headers=headers, params=params)
                payload = self._json_payload(response)
                if not isinstance(payload, Mapping) or not isinstance(payload.get("value"), list):
                    raise ProviderError("provider_invalid_response")
                for row in payload["value"]:
                    if not isinstance(row, Mapping):
                        raise ProviderError("provider_invalid_response")
                    locator = self._field(row, "id")
                    if locator is None:
                        raise ProviderError("provider_invalid_response")
                    change_type = self._change_type(row, initial_sync=initial_sync)
                    record = None if change_type == "deleted" else record_from_payload(row)
                    changes.append(
                        RemoteChange(
                            record=record,
                            change_type=change_type,
                            locator=locator,
                            change_version=self._field(row, "@odata.etag"),
                        )
                    )
                next_link = self._field(payload, "@odata.nextLink")
                if next_link:
                    url = self._validated_graph_continuation_url(next_link)
                    params = None
                    continue
                cursor = self._field(payload, "@odata.deltaLink")
                if cursor is None:
                    raise ProviderError("provider_invalid_response")
                return RemoteChangeSet(changes=tuple(changes), cursor=cursor)
        raise ProviderError("provider_invalid_response")

    def authorization_url(
        self,
        *,
        state: str,
        code_challenge: str,
        channels: tuple[Channel, ...],
    ) -> str:
        if not self.configured:
            raise ProviderError("provider_not_configured")
        query = urlencode(
            {
                "client_id": self._client_id,
                "response_type": "code",
                "redirect_uri": self._redirect_uri,
                "response_mode": "query",
                "scope": " ".join(microsoft_scopes(channels)),
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"https://login.microsoftonline.com/{quote(self._tenant, safe='')}/oauth2/v2.0/authorize?{query}"

    async def exchange_code(
        self,
        code: str,
        code_verifier: str,
        channels: tuple[Channel, ...],
    ) -> OAuthTokens:
        if not self.configured:
            raise ProviderError("provider_not_configured")
        async with self._client() as client:
            response = await self._request(
                client,
                "POST",
                f"https://login.microsoftonline.com/{quote(self._tenant, safe='')}/oauth2/v2.0/token",
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "code": code,
                    "redirect_uri": self._redirect_uri,
                    "grant_type": "authorization_code",
                    "scope": " ".join(microsoft_scopes(channels)),
                    "code_verifier": code_verifier,
                },
            )
            return self._tokens(self._json_payload(response), fallback_refresh_token=None)

    async def refresh_tokens(self, refresh_token: str, channels: tuple[Channel, ...]) -> OAuthTokens:
        if not self.configured:
            raise ProviderError("provider_not_configured")
        async with self._client() as client:
            response = await self._request(
                client,
                "POST",
                f"https://login.microsoftonline.com/{quote(self._tenant, safe='')}/oauth2/v2.0/token",
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                    "scope": " ".join(microsoft_scopes(channels)),
                },
            )
            return self._tokens(self._json_payload(response), fallback_refresh_token=refresh_token)

    @staticmethod
    def _tokens(payload: object, *, fallback_refresh_token: str | None) -> OAuthTokens:
        if not isinstance(payload, Mapping):
            raise ProviderError("provider_invalid_response")
        access_token = payload.get("access_token")
        if not isinstance(access_token, str):
            raise ProviderError("provider_invalid_response")
        expires_in = payload.get("expires_in", 3600)
        return OAuthTokens(
            access_token=access_token,
            refresh_token=payload.get("refresh_token") if isinstance(payload.get("refresh_token"), str) else fallback_refresh_token,
            expires_in=expires_in if isinstance(expires_in, int) else 3600,
            scope=payload.get("scope") if isinstance(payload.get("scope"), str) else "",
            token_type=payload.get("token_type") if isinstance(payload.get("token_type"), str) else "Bearer",
        )

    async def account_identity(self, access_token: str) -> RemoteAccount:
        async with self._client() as client:
            response = await self._request(
                client,
                "GET",
                f"{_GRAPH_ROOT}/me",
                headers=self._headers(access_token),
                params={"$select": "id,mail,userPrincipalName,displayName"},
            )
        payload = self._json_payload(response)
        if not isinstance(payload, Mapping) or (account_id := self._field(payload, "id")) is None:
            raise ProviderError("provider_invalid_response")
        return RemoteAccount(
            provider_account_id=account_id,
            email=self._field(payload, "mail") or self._field(payload, "userPrincipalName"),
            display_name=self._field(payload, "displayName"),
        )

    async def _collections(
        self,
        *,
        access_token: str,
        url: str,
        select: str,
        name_field: str,
        web_url_field: str,
        channel: Channel,
    ) -> tuple[RemoteCollection, ...]:
        rows: list[Mapping[str, object]] = []
        headers = self._headers(access_token)
        params: dict[str, str] | None = {"$select": select}
        async with self._client() as client:
            for _page in range(_MAX_PAGES):
                if params is None:
                    url = self._validated_graph_continuation_url(url)
                response = await self._request(client, "GET", url, headers=headers, params=params)
                payload = self._json_payload(response)
                if not isinstance(payload, Mapping) or not isinstance(payload.get("value"), list):
                    raise ProviderError("provider_invalid_response")
                rows.extend(row for row in payload["value"] if isinstance(row, Mapping))
                next_link = self._field(payload, "@odata.nextLink")
                if next_link:
                    url = self._validated_graph_continuation_url(next_link)
                    params = None
                    continue
                collections = []
                for row in rows:
                    collection_id = self._field(row, "id")
                    if collection_id is None:
                        raise ProviderError("provider_invalid_response")
                    collections.append(
                        RemoteCollection(
                            id=collection_id,
                            name=self._field(row, name_field) or collection_id,
                            channel=channel,
                            web_url=self._field(row, web_url_field),
                        )
                    )
                return tuple(collections)
        raise ProviderError("provider_invalid_response")

    async def list_mail_folders(self, access_token: str) -> tuple[RemoteCollection, ...]:
        return await self._collections(
            access_token=access_token,
            url=f"{_GRAPH_ROOT}/me/mailFolders",
            select="id,displayName,webUrl",
            name_field="displayName",
            web_url_field="webUrl",
            channel="email",
        )

    async def list_calendars(self, access_token: str) -> tuple[RemoteCollection, ...]:
        return await self._collections(
            access_token=access_token,
            url=f"{_GRAPH_ROOT}/me/calendars",
            select="id,name,webLink",
            name_field="name",
            web_url_field="webLink",
            channel="calendar",
        )

    async def email_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
        *,
        initial_sync_since: datetime | None = None,
    ) -> RemoteChangeSet:
        params: dict[str, str] | None = None
        if cursor is None:
            params = {
                "$select": "id,conversationId,internetMessageId,subject,from,sender,toRecipients,ccRecipients,receivedDateTime,sentDateTime,lastModifiedDateTime,webLink"
            }
            if initial_sync_since is not None:
                params["$filter"] = (
                    f"receivedDateTime ge {_graph_utc_datetime(initial_sync_since)}"
                )
                params["$orderby"] = "receivedDateTime desc"
        return await self._delta_changes(
            access_token=access_token,
            url=cursor or f"{_GRAPH_ROOT}/me/mailFolders/{quote(collection_id, safe='')}/messages/delta",
            params=params,
            record_from_payload=self._email_metadata,
        )

    async def calendar_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
        window: TimeWindow,
    ) -> RemoteChangeSet:
        return await self._delta_changes(
            access_token=access_token,
            url=cursor or f"{_GRAPH_ROOT}/me/calendars/{quote(collection_id, safe='')}/calendarView/delta",
            params=None
            if cursor
            else {
                "startDateTime": window.start.isoformat(),
                "endDateTime": window.end.isoformat(),
                "$select": "id,subject,start,end,location,organizer,attendees,isAllDay,isCancelled,seriesMasterId,originalStart,originalStartTimeZone,lastModifiedDateTime,webLink",
            },
            record_from_payload=self._calendar_metadata,
        )

    @classmethod
    def _email_metadata(cls, payload: Mapping[str, object]) -> RemoteEmail:
        record = cls._email(payload)
        return RemoteEmail(**{**record.__dict__, "body_content": None, "body_content_type": None, "attachments": ()})

    @classmethod
    def _calendar_metadata(cls, payload: Mapping[str, object]) -> RemoteCalendarEvent:
        record = cls._calendar_event(payload)
        return RemoteCalendarEvent(**{**record.__dict__, "body_content": None, "body_content_type": None})

    async def email_record(self, access_token: str, collection_id: str, locator: str) -> RemoteEmail:
        async with self._client() as client:
            response = await self._request(
                client, "GET", f"{_GRAPH_ROOT}/me/messages/{quote(locator, safe='')}",
                headers=self._headers(access_token),
                params={"$select": "id,conversationId,internetMessageId,subject,body,from,sender,toRecipients,ccRecipients,receivedDateTime,sentDateTime,lastModifiedDateTime,webLink,hasAttachments"},
            )
        payload = self._json_payload(response)
        if not isinstance(payload, Mapping):
            raise ProviderError("provider_invalid_response")
        record = self._email(payload)
        try:
            received_at = datetime.fromisoformat(
                record.received_at[:-1] + "+00:00"
                if record.received_at and record.received_at.endswith("Z")
                else record.received_at or ""
            )
            received_time_valid = received_at.tzinfo is not None
        except (TypeError, ValueError, OverflowError):
            received_time_valid = False
        if not received_time_valid:
            # A full record without its authoritative receive time cannot be
            # admitted into a bounded email source. Return only safe metadata
            # so the sync layer can run the normal scope-exclusion lifecycle,
            # and stop before attachment metadata is enumerated.
            return RemoteEmail(
                **{
                    **record.__dict__,
                    "body_content": None,
                    "body_content_type": None,
                    "attachments": (),
                }
            )
        # Graph's hasAttachments flag excludes inline-only attachments, so the
        # already scope-approved full-record path must enumerate metadata.
        attachments = await self.email_attachments(access_token, locator)
        return RemoteEmail(**{**record.__dict__, "attachments": attachments})

    async def email_attachments(
        self, access_token: str, message_id: str
    ) -> tuple[RemoteAttachment, ...]:
        url = f"{_GRAPH_ROOT}/me/messages/{quote(message_id, safe='')}/attachments"
        params: dict[str, str] | None = {
            "$select": "id,name,contentType,size,isInline"
        }
        rows: list[RemoteAttachment] = []
        async with self._client() as client:
            for _page in range(_MAX_PAGES):
                if params is None:
                    url = self._validated_graph_continuation_url(url)
                response = await self._request(
                    client,
                    "GET",
                    url,
                    headers=self._headers(access_token),
                    params=params,
                )
                payload = self._json_payload(response)
                if not isinstance(payload, Mapping) or not isinstance(payload.get("value"), list):
                    raise ProviderError("provider_invalid_response")
                rows.extend(self._attachments(payload["value"]))
                next_link = self._field(payload, "@odata.nextLink")
                if not next_link:
                    return tuple(rows)
                url = self._validated_graph_continuation_url(next_link)
                params = None
        raise ProviderError("provider_pagination_limit")

    async def email_metadata(self, access_token: str, collection_id: str, locator: str) -> RemoteEmail:
        async with self._client() as client:
            response = await self._request(
                client, "GET", f"{_GRAPH_ROOT}/me/messages/{quote(locator, safe='')}",
                headers=self._headers(access_token),
                params={"$select": "id,conversationId,internetMessageId,subject,from,sender,toRecipients,ccRecipients,receivedDateTime,sentDateTime,lastModifiedDateTime,webLink"},
            )
        payload = self._json_payload(response)
        if not isinstance(payload, Mapping):
            raise ProviderError("provider_invalid_response")
        return self._email_metadata(payload)

    async def calendar_record(self, access_token: str, collection_id: str, locator: str) -> RemoteCalendarEvent:
        async with self._client() as client:
            response = await self._request(
                client, "GET", f"{_GRAPH_ROOT}/me/events/{quote(locator, safe='')}",
                headers=self._headers(access_token),
                params={"$select": "id,subject,body,start,end,location,organizer,attendees,isAllDay,isCancelled,seriesMasterId,originalStart,originalStartTimeZone,lastModifiedDateTime,webLink"},
            )
        payload = self._json_payload(response)
        if not isinstance(payload, Mapping):
            raise ProviderError("provider_invalid_response")
        return self._calendar_event(payload)

    async def calendar_metadata(self, access_token: str, collection_id: str, locator: str) -> RemoteCalendarEvent:
        async with self._client() as client:
            response = await self._request(
                client, "GET", f"{_GRAPH_ROOT}/me/events/{quote(locator, safe='')}",
                headers=self._headers(access_token),
                params={"$select": "id,subject,start,end,location,organizer,attendees,isAllDay,isCancelled,seriesMasterId,originalStart,originalStartTimeZone,lastModifiedDateTime,webLink"},
            )
        payload = self._json_payload(response)
        if not isinstance(payload, Mapping):
            raise ProviderError("provider_invalid_response")
        return self._calendar_metadata(payload)

    async def attachment_content(
        self,
        access_token: str,
        message_id: str,
        attachment_id: str,
    ) -> RemoteBlob:
        async with self._client(follow_redirects=True) as client:
            response = await self._request(
                client,
                "GET",
                f"{_GRAPH_ROOT}/me/messages/{quote(message_id, safe='')}/attachments/{quote(attachment_id, safe='')}/$value",
                headers=self._headers(access_token),
            )
        return RemoteBlob(content=response.content, content_type=response.headers.get("Content-Type"))

    async def revoke_if_supported(self, refresh_token: str | None) -> ProviderRevokeResult:
        return ProviderRevokeResult(supported=False, revoked=False)
