import asyncio
from urllib.parse import urlencode

import httpx

from app.config import settings
from app.connectors.base import ChangeSet, OAuthTokens, RemoteDrive, RemoteItem, RemoteSite


class MicrosoftGraphConnector:
    provider = "microsoft_graph"
    display_name = "OneDrive / SharePoint"
    scopes = ("offline_access", "User.Read", "Files.Read.All", "Sites.Read.All")

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._transport = transport

    def _client(self, *, follow_redirects: bool = False) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=30.0,
            follow_redirects=follow_redirects,
            transport=self._transport,
        )

    async def _request(self, client: httpx.AsyncClient, method: str, url: str, **kwargs) -> httpx.Response:
        for attempt in range(3):
            response = await client.request(method, url, **kwargs)
            if response.status_code != 429 and response.status_code < 500:
                response.raise_for_status()
                return response
            if attempt == 2:
                response.raise_for_status()
            retry_after = response.headers.get("Retry-After", "1")
            try:
                delay = min(5.0, max(0.0, float(retry_after)))
            except ValueError:
                delay = 1.0
            await asyncio.sleep(delay)
        raise RuntimeError("Microsoft Graph 请求重试失败")

    @property
    def configured(self) -> bool:
        return bool(
            settings.MS_GRAPH_CLIENT_ID
            and settings.MS_GRAPH_CLIENT_SECRET
            and settings.MS_GRAPH_REDIRECT_URI
        )

    @property
    def tenant(self) -> str:
        return settings.MS_GRAPH_TENANT or "organizations"

    def authorization_url(self, state: str, code_challenge: str) -> str:
        if not self.configured:
            raise RuntimeError("Microsoft Graph 连接器尚未配置")
        query = urlencode(
            {
                "client_id": settings.MS_GRAPH_CLIENT_ID,
                "response_type": "code",
                "redirect_uri": settings.MS_GRAPH_REDIRECT_URI,
                "response_mode": "query",
                "scope": " ".join(self.scopes),
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"https://login.microsoftonline.com/{self.tenant}/oauth2/v2.0/authorize?{query}"

    async def exchange_code(self, code: str, code_verifier: str) -> OAuthTokens:
        if not self.configured:
            raise RuntimeError("Microsoft Graph 连接器尚未配置")
        async with self._client() as client:
            response = await self._request(
                client,
                "POST",
                f"https://login.microsoftonline.com/{self.tenant}/oauth2/v2.0/token",
                data={
                    "client_id": settings.MS_GRAPH_CLIENT_ID,
                    "client_secret": settings.MS_GRAPH_CLIENT_SECRET,
                    "code": code,
                    "redirect_uri": settings.MS_GRAPH_REDIRECT_URI,
                    "grant_type": "authorization_code",
                    "scope": " ".join(self.scopes),
                    "code_verifier": code_verifier,
                },
            )
            payload = response.json()
        return OAuthTokens(
            access_token=payload["access_token"],
            refresh_token=payload.get("refresh_token"),
            expires_in=int(payload.get("expires_in", 3600)),
            scope=payload.get("scope", ""),
            token_type=payload.get("token_type", "Bearer"),
        )

    async def refresh_tokens(self, refresh_token: str) -> OAuthTokens:
        if not self.configured:
            raise RuntimeError("Microsoft Graph 连接器尚未配置")
        async with self._client() as client:
            response = await self._request(
                client,
                "POST",
                f"https://login.microsoftonline.com/{self.tenant}/oauth2/v2.0/token",
                data={
                    "client_id": settings.MS_GRAPH_CLIENT_ID,
                    "client_secret": settings.MS_GRAPH_CLIENT_SECRET,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                    "scope": " ".join(self.scopes),
                },
            )
            payload = response.json()
        return OAuthTokens(
            access_token=payload["access_token"],
            refresh_token=payload.get("refresh_token") or refresh_token,
            expires_in=int(payload.get("expires_in", 3600)),
            scope=payload.get("scope", ""),
            token_type=payload.get("token_type", "Bearer"),
        )

    async def get_default_drive(self, access_token: str) -> RemoteDrive:
        async with self._client() as client:
            response = await self._request(
                client,
                "GET",
                "https://graph.microsoft.com/v1.0/me/drive",
                params={"$select": "id,name,driveType,webUrl,owner"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            payload = response.json()
        return self._drive_from_payload(payload)

    @staticmethod
    def _drive_from_payload(payload: dict) -> RemoteDrive:
        owner = payload.get("owner") or {}
        owner_identity = owner.get("user") or owner.get("group") or {}
        return RemoteDrive(
            id=payload["id"],
            name=payload.get("name") or "Microsoft 365 文档库",
            drive_type=payload.get("driveType") or "business",
            web_url=payload.get("webUrl"),
            owner_name=owner_identity.get("displayName"),
        )

    async def get_drive(self, access_token: str, drive_id: str) -> RemoteDrive:
        async with self._client() as client:
            response = await self._request(
                client,
                "GET",
                f"https://graph.microsoft.com/v1.0/drives/{drive_id}",
                params={"$select": "id,name,driveType,webUrl,owner"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            payload = response.json()
        return self._drive_from_payload(payload)

    async def _list_collection(
        self,
        client: httpx.AsyncClient,
        url: str,
        headers: dict[str, str],
        params: dict[str, str] | None = None,
    ) -> list[dict]:
        rows: list[dict] = []
        for _page in range(100):
            response = await self._request(client, "GET", url, headers=headers, params=params)
            payload = response.json()
            rows.extend(payload.get("value", []))
            next_link = payload.get("@odata.nextLink")
            if not next_link:
                return rows
            url = next_link
            params = None
        raise RuntimeError("Microsoft Graph 列表分页超过安全上限")

    async def list_drives(
        self,
        access_token: str,
        site_id: str | None = None,
    ) -> tuple[RemoteDrive, ...]:
        url = (
            f"https://graph.microsoft.com/v1.0/sites/{site_id}/drives"
            if site_id
            else "https://graph.microsoft.com/v1.0/me/drives"
        )
        async with self._client() as client:
            rows = await self._list_collection(
                client,
                url,
                {"Authorization": f"Bearer {access_token}"},
                {"$select": "id,name,driveType,webUrl,owner"},
            )
        return tuple(self._drive_from_payload(row) for row in rows)

    async def search_sites(self, access_token: str, query: str) -> tuple[RemoteSite, ...]:
        normalized_query = query.strip()
        if not normalized_query:
            return ()
        async with self._client() as client:
            rows = await self._list_collection(
                client,
                "https://graph.microsoft.com/v1.0/sites",
                {"Authorization": f"Bearer {access_token}"},
                {"search": normalized_query, "$select": "id,name,displayName,webUrl"},
            )
        return tuple(
            RemoteSite(
                id=row["id"],
                name=row.get("name") or row["id"],
                display_name=row.get("displayName") or row.get("name") or row["id"],
                web_url=row.get("webUrl"),
            )
            for row in rows
        )

    @staticmethod
    def _relative_path(item: dict) -> str:
        parent_path = (item.get("parentReference") or {}).get("path") or ""
        parent = parent_path.split("root:", 1)[-1].strip("/") if "root:" in parent_path else ""
        name = item.get("name") or item.get("id") or "unknown"
        return f"{parent}/{name}" if parent else name

    async def list_changes(self, access_token: str, drive_id: str, cursor: str | None) -> ChangeSet:
        url = cursor or f"https://graph.microsoft.com/v1.0/drives/{drive_id}/root/delta"
        headers = {"Authorization": f"Bearer {access_token}"}
        items_by_id: dict[str, RemoteItem] = {}
        delta_link: str | None = None
        async with self._client() as client:
            for _page in range(10_000):
                response = await self._request(client, "GET", url, headers=headers)
                payload = response.json()
                for row in payload.get("value", []):
                    file_facet = row.get("file") or {}
                    hashes = file_facet.get("hashes") or {}
                    items_by_id[row["id"]] = RemoteItem(
                            id=row["id"],
                            name=row.get("name") or row["id"],
                            relative_path=self._relative_path(row),
                            size_bytes=int(row.get("size") or 0),
                            etag=row.get("eTag"),
                            mime_type=file_facet.get("mimeType"),
                            remote_hash=hashes.get("sha256Hash") or hashes.get("sha1Hash") or row.get("eTag"),
                            deleted="deleted" in row,
                            folder="folder" in row,
                    )
                next_link = payload.get("@odata.nextLink")
                if next_link:
                    url = next_link
                    continue
                delta_link = payload.get("@odata.deltaLink")
                break
            else:
                raise RuntimeError("Microsoft Graph delta 分页超过安全上限")
        if not delta_link:
            raise RuntimeError("Microsoft Graph delta 响应缺少 deltaLink")
        return ChangeSet(items=tuple(items_by_id.values()), cursor=delta_link)

    async def download_file(self, access_token: str, drive_id: str, item_id: str) -> bytes:
        async with self._client(follow_redirects=True) as client:
            response = await self._request(
                client,
                "GET",
                f"https://graph.microsoft.com/v1.0/drives/{drive_id}/items/{item_id}/content",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            return response.content
