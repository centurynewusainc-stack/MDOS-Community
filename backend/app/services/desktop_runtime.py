from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import stat
from typing import Mapping
from uuid import UUID

from app.services.system_health import HealthCheck, readiness_report


class DesktopEntryConfigurationError(RuntimeError):
    pass


@dataclass(frozen=True)
class DesktopEntryConfiguration:
    host: str
    port: int
    ownership_token: str = field(repr=False)
    installation_id: UUID
    state_dir: Path = field(repr=False)
    bridge_path: Path = field(repr=False)


def _required(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name)
    if (
        not isinstance(value, str)
        or not value
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise DesktopEntryConfigurationError(f"{name} is missing or invalid")
    return value


def _safe_state_directory(raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts:
        raise DesktopEntryConfigurationError("desktop state directory is invalid")
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise DesktopEntryConfigurationError(
            "desktop state directory is unavailable"
        ) from exc
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISDIR(metadata.st_mode)
        or metadata.st_uid != os.getuid()
        or stat.S_IMODE(metadata.st_mode) != 0o700
    ):
        raise DesktopEntryConfigurationError("desktop state directory is unsafe")
    return path


def _safe_bridge_path(raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts or path.suffix != ".app":
        raise DesktopEntryConfigurationError("desktop bridge path is invalid")
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise DesktopEntryConfigurationError("desktop bridge is unavailable") from exc
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise DesktopEntryConfigurationError("desktop bridge path is unsafe")
    return path


def desktop_entry_configuration(
    environment: Mapping[str, str] | None = None,
) -> DesktopEntryConfiguration:
    values = os.environ if environment is None else environment
    host = _required(values, "MDOS_DESKTOP_HOST")
    if host != "127.0.0.1":
        raise DesktopEntryConfigurationError("desktop backend must use IPv4 loopback")
    try:
        port = int(_required(values, "MDOS_DESKTOP_PORT"))
    except ValueError as exc:
        raise DesktopEntryConfigurationError("desktop backend port is invalid") from exc
    if not 1 <= port <= 65535:
        raise DesktopEntryConfigurationError("desktop backend port is invalid")
    ownership_token = _required(values, "MDOS_DESKTOP_OWNERSHIP_TOKEN")
    if not 32 <= len(ownership_token) <= 512:
        raise DesktopEntryConfigurationError("desktop ownership token is invalid")
    try:
        installation_id = UUID(
            _required(values, "MDOS_DESKTOP_INSTALLATION_ID")
        )
    except ValueError as exc:
        raise DesktopEntryConfigurationError(
            "desktop installation id is invalid"
        ) from exc
    return DesktopEntryConfiguration(
        host=host,
        port=port,
        ownership_token=ownership_token,
        installation_id=installation_id,
        state_dir=_safe_state_directory(
            _required(values, "MDOS_DESKTOP_STATE_DIR")
        ),
        bridge_path=_safe_bridge_path(
            _required(values, "MDOS_DESKTOP_BRIDGE_PATH")
        ),
    )


_COMPONENT_HINTS = {
    "app": "桌面后端进程已启动",
    "schema": "请先用仓库迁移工具将本地数据库升级到当前版本",
    "postgresql": "请确认本机 PostgreSQL 正在运行且 MDOS 数据库可连接",
    "redis": "请确认本机 Redis 正在运行",
    "qdrant": "请确认本机 Qdrant 正在运行",
    "root_registry": "请检查 MDOS 桌面状态目录权限与授权目录记录",
    "local_agent": "请先解决数据库版本或授权目录注册表问题",
    "swift_bridge": "请确认 MDOSNativeBridge.app 已随桌面应用打包",
}


def _component(status: str, name: str) -> dict[str, str]:
    return {"status": status, "hint": _COMPONENT_HINTS[name]}


async def desktop_runtime_report(
    *,
    schema_status: str,
    registry_status: str,
    local_agent_status: str,
    bridge_status: str,
    checks: Mapping[str, HealthCheck] | None = None,
    timeout_seconds: float = 1.5,
) -> dict[str, object]:
    dependency_report = await readiness_report(
        checks=checks,
        timeout_seconds=timeout_seconds,
    )
    components = {
        "app": _component("ready", "app"),
        "schema": _component(schema_status, "schema"),
        "root_registry": _component(registry_status, "root_registry"),
        "local_agent": _component(local_agent_status, "local_agent"),
        "swift_bridge": _component(bridge_status, "swift_bridge"),
    }
    for name in ("postgresql", "redis", "qdrant"):
        raw = dependency_report["dependencies"].get(name, {"status": "unavailable"})
        status = "ready" if raw.get("status") == "ready" else "unavailable"
        components[name] = _component(status, name)
    ready = all(component["status"] == "ready" for component in components.values())
    return {
        "status": "ready" if ready else "not_ready",
        "components": components,
    }
