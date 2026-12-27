from __future__ import annotations

from dataclasses import dataclass
from ipaddress import ip_address, ip_network
import socket
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from app.config import settings as app_settings


AI_MODE = Literal["mdos_cloud", "local", "disabled"]
CONTENT_POLICY = Literal["inherit", "allow_cloud", "local_only"]
CONTENT_POLICY_BATCH_SIZE = 128


class AIExecutionDisabled(RuntimeError):
    pass


class InvalidAIExecutionPolicy(ValueError):
    pass


class InvalidLocalAIConfiguration(InvalidAIExecutionPolicy):
    pass


class CloudExportForbidden(PermissionError):
    pass


class CloudSubscriptionRequired(InvalidAIExecutionPolicy):
    pass


class InvalidFolderScope(ValueError):
    pass


class AIProviderError(RuntimeError):
    pass


class AIProviderUnavailable(AIProviderError):
    pass


class AIProviderRequestFailed(AIProviderError):
    pass


@dataclass(frozen=True)
class AIExecutionPolicy:
    mode: AI_MODE
    base_url: str | None
    model: str | None
    api_key: str | None
    allow_mdos_cloud: bool


@dataclass(frozen=True)
class EmbeddingIdentity:
    provider: str
    model: str


_PRIVATE_NETWORKS = (
    ip_network("10.0.0.0/8"),
    ip_network("172.16.0.0/12"),
    ip_network("192.168.0.0/16"),
    ip_network("fc00::/7"),
)


def _setting(source: Any, name: str, default: Any = None) -> Any:
    if source is None:
        return default
    if isinstance(source, dict):
        return source.get(name, default)
    return getattr(source, name, default)


def _validated_local_base_url(value: Any) -> str:
    raw = str(value or "").strip()
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError as exc:
        raise InvalidLocalAIConfiguration("本地 AI 地址无效") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise InvalidLocalAIConfiguration("本地 AI 仅允许私有网络 HTTP(S) 地址")

    hostname = parsed.hostname.rstrip(".").lower()
    if hostname == "localhost":
        try:
            resolved = {
                ip_address(item[4][0])
                for item in socket.getaddrinfo(
                    hostname,
                    port or (443 if parsed.scheme == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
            }
        except (OSError, ValueError) as exc:
            raise InvalidLocalAIConfiguration("本地 AI 地址解析失败") from exc
        if not resolved or any(not address.is_loopback for address in resolved):
            raise InvalidLocalAIConfiguration("localhost 必须仅解析到 loopback 地址")
        address = sorted(resolved, key=lambda item: (item.version, str(item)))[0]
        rendered_host = f"[{address}]" if address.version == 6 else str(address)
        netloc = f"{rendered_host}:{port}" if port is not None else rendered_host
        return urlunsplit((parsed.scheme, netloc, parsed.path, "", "")).rstrip("/")
    else:
        try:
            address = ip_address(hostname)
        except ValueError:
            address = None
        allowed = address is not None and (
            address.is_loopback or any(
                address in network for network in _PRIVATE_NETWORKS
                if address.version == network.version
            )
        )
    if not allowed:
        raise InvalidLocalAIConfiguration("本地 AI 地址必须是 loopback 或私有网络 IP")
    if port is not None and not (1 <= port <= 65535):
        raise InvalidLocalAIConfiguration("本地 AI 端口无效")
    return raw.rstrip("/")


def _mdos_gateway_policy() -> AIExecutionPolicy:
    model = str(app_settings.DEFAULT_LLM_MODEL or "").strip() or None
    base_url = str(app_settings.OPENAI_BASE_URL or "").strip().rstrip("/") or None
    api_key = str(app_settings.OPENAI_API_KEY or "").strip() or None
    return AIExecutionPolicy(
        mode="mdos_cloud",
        base_url=base_url,
        model=model,
        api_key=api_key or None,
        allow_mdos_cloud=True,
    )


def resolve_ai_execution_policy(settings: Any = None) -> AIExecutionPolicy:
    mode = str(_setting(settings, "ai_mode", "disabled") or "disabled").lower()
    if mode == "disabled":
        return AIExecutionPolicy(
            mode="disabled",
            base_url=None,
            model=None,
            api_key=None,
            allow_mdos_cloud=False,
        )
    if mode == "local":
        base_url = _validated_local_base_url(
            _setting(settings, "local_ai_base_url")
        )
        model = str(_setting(settings, "local_ai_model") or "").strip()
        if not model:
            raise InvalidLocalAIConfiguration("本地 AI 模型不能为空")
        return AIExecutionPolicy(
            mode="local",
            base_url=base_url,
            model=model,
            api_key=_setting(settings, "local_ai_api_key") or None,
            allow_mdos_cloud=False,
        )
    if mode == "mdos_cloud":
        return _mdos_gateway_policy()
    raise InvalidAIExecutionPolicy("未知 AI 执行模式")


def require_mdos_cloud_entitlement(organization: Any, requested_mode: Any) -> None:
    mode = str(requested_mode or "disabled").lower()
    if mode == "mdos_cloud" and getattr(organization, "plan", None) == "local":
        raise CloudSubscriptionRequired("本地工作区需要验证 MDOS AI 套餐后才能使用云端 AI")


def resolve_embedding_identity(
    policy: AIExecutionPolicy,
    model: str | None = None,
) -> EmbeddingIdentity:
    local_hash_model = f"local-hash-{app_settings.EMBEDDING_DIMENSION}-v1"
    if policy.mode == "disabled" or (
        policy.mode == "local" and (model is None or model == local_hash_model)
    ):
        return EmbeddingIdentity(
            provider="local_hash",
            model=local_hash_model,
        )
    if policy.mode == "local":
        resolved_model = model or policy.model
    else:
        resolved_model = app_settings.EMBEDDING_MODEL
    if not resolved_model:
        raise AIProviderUnavailable("AI embedding model is not configured")
    return EmbeddingIdentity(provider=policy.mode, model=resolved_model)


def effective_content_policy(*policies: Any) -> CONTENT_POLICY:
    normalized = [str(value or "inherit").lower() for value in policies]
    if any(value not in {"inherit", "allow_cloud", "local_only"} for value in normalized):
        return "local_only"
    if "local_only" in normalized:
        return "local_only"
    if "allow_cloud" in normalized:
        return "allow_cloud"
    return "inherit"


async def effective_folder_content_policy(
    db: Any,
    organization_id: UUID,
    folder_id: UUID | None,
) -> CONTENT_POLICY:
    from sqlalchemy import select

    from app.models.document import Folder

    if folder_id is None:
        return "inherit"
    policies: list[Any] = []
    seen: set[UUID] = set()
    current_id: UUID | None = folder_id
    while current_id is not None:
        if current_id in seen:
            raise InvalidFolderScope("文件夹层级存在循环")
        seen.add(current_id)
        folder = await db.scalar(
            select(Folder).where(
                Folder.id == current_id,
                Folder.organization_id == organization_id,
            )
        )
        if folder is None:
            raise InvalidFolderScope("文件夹不存在或不属于当前组织")
        policies.append(folder.ai_content_policy)
        current_id = folder.parent_id
    return effective_content_policy(*policies)


def require_cloud_export_allowed(
    content_policy: Any,
    *,
    mode: AI_MODE | AIExecutionPolicy,
) -> None:
    resolved_mode = mode.mode if isinstance(mode, AIExecutionPolicy) else mode
    if (
        resolved_mode == "mdos_cloud"
        and effective_content_policy(content_policy) == "local_only"
    ):
        raise CloudExportForbidden("本地专用内容不能发送到 MDOS 云端 AI")


async def load_ai_execution_policy(db: Any, organization_id: UUID) -> AIExecutionPolicy:
    from sqlalchemy import select

    from app.models.organization_settings import OrganizationSettings
    from app.models.organization import Organization

    scalar = getattr(db, "scalar", None)
    if scalar is None:
        return resolve_ai_execution_policy(None)
    organization = await scalar(
        select(Organization).where(Organization.id == organization_id)
    )
    org_settings = await scalar(
        select(OrganizationSettings).where(
            OrganizationSettings.organization_id == organization_id
        )
    )
    require_mdos_cloud_entitlement(
        organization,
        getattr(org_settings, "ai_mode", "disabled"),
    )
    return resolve_ai_execution_policy(org_settings)


async def effective_document_content_policy(db: Any, document: Any) -> CONTENT_POLICY:
    from sqlalchemy import select

    from app.models.ingestion import DataSource

    folder_policy: Any = "inherit"
    if getattr(document, "folder_id", None) is not None:
        try:
            folder_policy = await effective_folder_content_policy(
                db,
                document.organization_id,
                document.folder_id,
            )
        except InvalidFolderScope:
            folder_policy = "local_only"

    source_policy: Any = "inherit"
    source_id = (getattr(document, "tags", None) or {}).get("source_id")
    if source_id:
        try:
            parsed_source_id = UUID(str(source_id))
        except (TypeError, ValueError):
            source_policy = "local_only"
        else:
            source_row = (
                await db.execute(
                    select(DataSource.ai_content_policy, DataSource.sync_mode).where(
                        DataSource.id == parsed_source_id,
                        DataSource.organization_id == document.organization_id,
                    )
                )
            ).one_or_none()
            if source_row is None:
                source_policy = "local_only"
            else:
                configured_policy, sync_mode = source_row
                source_policy = (
                    "local_only" if sync_mode == "local_only" else configured_policy
                )

    return effective_content_policy(
        source_policy,
        folder_policy,
        getattr(document, "ai_content_policy", None),
    )


async def effective_document_content_policies(
    db: Any,
    documents: list[Any],
) -> dict[UUID, CONTENT_POLICY]:
    """Resolve document boundaries with bounded, policy-only dependency reads."""

    from sqlalchemy import select

    from app.models.document import Folder
    from app.models.ingestion import DataSource

    if not documents:
        return {}

    organization_ids = {document.organization_id for document in documents}
    folders: dict[tuple[UUID, UUID], Any] = {}
    pending_folder_ids = {
        document.folder_id
        for document in documents
        if getattr(document, "folder_id", None) is not None
    }
    loaded_folder_ids: set[UUID] = set()
    while pending_folder_ids:
        batch_ids = set(sorted(
            pending_folder_ids,
            key=str,
        )[:CONTENT_POLICY_BATCH_SIZE])
        pending_folder_ids.difference_update(batch_ids)
        folder_rows = (
            await db.execute(
                select(
                    Folder.id,
                    Folder.organization_id,
                    Folder.parent_id,
                    Folder.ai_content_policy,
                )
                .where(
                    Folder.id.in_(batch_ids),
                    Folder.organization_id.in_(organization_ids),
                )
                .limit(CONTENT_POLICY_BATCH_SIZE)
            )
        ).all()
        loaded_folder_ids.update(batch_ids)
        for folder in folder_rows:
            folders[(folder.organization_id, folder.id)] = folder
            if (
                folder.parent_id is not None
                and folder.parent_id not in loaded_folder_ids
            ):
                pending_folder_ids.add(folder.parent_id)

    parsed_sources: dict[UUID, UUID | None] = {}
    source_ids: set[UUID] = set()
    for document in documents:
        raw_source_id = (getattr(document, "tags", None) or {}).get("source_id")
        if raw_source_id is None:
            parsed_sources[document.id] = None
            continue
        try:
            source_id = UUID(str(raw_source_id))
        except (TypeError, ValueError):
            parsed_sources[document.id] = UUID(int=0)
        else:
            parsed_sources[document.id] = source_id
            source_ids.add(source_id)

    sources: dict[tuple[UUID, UUID], Any] = {}
    pending_source_ids = set(source_ids)
    while pending_source_ids:
        batch_ids = set(sorted(
            pending_source_ids,
            key=str,
        )[:CONTENT_POLICY_BATCH_SIZE])
        pending_source_ids.difference_update(batch_ids)
        source_rows = (
            await db.execute(
                select(
                    DataSource.id,
                    DataSource.organization_id,
                    DataSource.ai_content_policy,
                    DataSource.sync_mode,
                )
                .where(
                    DataSource.id.in_(batch_ids),
                    DataSource.organization_id.in_(organization_ids),
                )
                .limit(CONTENT_POLICY_BATCH_SIZE)
            )
        ).all()
        sources.update({
            (source.organization_id, source.id): source
            for source in source_rows
        })

    resolved: dict[UUID, CONTENT_POLICY] = {}
    for document in documents:
        folder_policy: Any = "inherit"
        current_id = getattr(document, "folder_id", None)
        seen: set[UUID] = set()
        folder_policies: list[Any] = []
        while current_id is not None:
            if current_id in seen:
                folder_policy = "local_only"
                break
            seen.add(current_id)
            folder = folders.get((document.organization_id, current_id))
            if folder is None:
                folder_policy = "local_only"
                break
            folder_policies.append(folder.ai_content_policy)
            current_id = folder.parent_id
        else:
            folder_policy = effective_content_policy(*folder_policies)

        source_policy: Any = "inherit"
        source_id = parsed_sources[document.id]
        if source_id is not None:
            source = sources.get((document.organization_id, source_id))
            if source is None:
                source_policy = "local_only"
            else:
                source_policy = (
                    "local_only"
                    if source.sync_mode == "local_only"
                    else source.ai_content_policy
                )

        resolved[document.id] = effective_content_policy(
            source_policy,
            folder_policy,
            getattr(document, "ai_content_policy", None),
        )
    return resolved
