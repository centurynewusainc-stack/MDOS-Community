from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class OAuthTokens:
    access_token: str
    refresh_token: str | None
    expires_in: int
    scope: str
    token_type: str = "Bearer"


@dataclass(frozen=True)
class RemoteDrive:
    id: str
    name: str
    drive_type: str
    web_url: str | None
    owner_name: str | None


@dataclass(frozen=True)
class RemoteSite:
    id: str
    name: str
    display_name: str
    web_url: str | None


@dataclass(frozen=True)
class RemoteItem:
    id: str
    name: str
    relative_path: str
    size_bytes: int
    etag: str | None
    mime_type: str | None
    remote_hash: str | None
    deleted: bool = False
    folder: bool = False


@dataclass(frozen=True)
class ChangeSet:
    items: tuple[RemoteItem, ...]
    cursor: str


class CloudDriveConnector(Protocol):
    provider: str

    @property
    def configured(self) -> bool: ...

    def authorization_url(self, state: str, code_challenge: str) -> str: ...

    async def exchange_code(self, code: str, code_verifier: str) -> OAuthTokens: ...

    async def refresh_tokens(self, refresh_token: str) -> OAuthTokens: ...

    async def get_default_drive(self, access_token: str) -> RemoteDrive: ...

    async def get_drive(self, access_token: str, drive_id: str) -> RemoteDrive: ...

    async def list_drives(self, access_token: str, site_id: str | None = None) -> tuple[RemoteDrive, ...]: ...

    async def search_sites(self, access_token: str, query: str) -> tuple[RemoteSite, ...]: ...

    async def list_changes(self, access_token: str, drive_id: str, cursor: str | None) -> ChangeSet: ...

    async def download_file(self, access_token: str, drive_id: str, item_id: str) -> bytes: ...
