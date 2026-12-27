from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.services.local_source import CachedFileHash, LocalFile, scan_local_source
from app.services.local_source_policy import PolicyDiagnostic


@dataclass(frozen=True)
class PersistedLocalFile:
    relative_path: str
    size_bytes: int
    modified_ns: int
    content_hash: str
    status: str


@dataclass(frozen=True)
class LocalSourceSnapshot:
    id: Any
    organization_id: Any
    created_by: Any
    root_path: str
    device_id: str | None
    include_patterns: list[str] | None
    exclude_patterns: list[str] | None


def local_snapshot_has_changes(
    discovered: Sequence[LocalFile],
    persisted: Sequence[Any],
    *,
    diagnostics: Sequence[PolicyDiagnostic],
) -> bool:
    """Return False only for one exact, safely readable active snapshot."""

    if diagnostics:
        return True
    discovered_by_path: dict[str, LocalFile] = {}
    for item in discovered:
        if (
            item.relative_path in discovered_by_path
            or item.read_error is not None
            or item.size_bytes is None
            or item.modified_ns is None
            or item.content_hash is None
        ):
            return True
        discovered_by_path[item.relative_path] = item

    persisted_by_path: dict[str, Any] = {}
    for item in persisted:
        if item.relative_path in persisted_by_path:
            return True
        persisted_by_path[item.relative_path] = item
        if item.status not in {"active", "missing", "retired"}:
            return True

    active = {path: item for path, item in persisted_by_path.items() if item.status == "active"}
    if set(discovered_by_path) != set(active):
        return True
    return any(
        (
            found.size_bytes,
            found.modified_ns,
            found.content_hash,
        )
        != (
            active[path].size_bytes,
            active[path].modified_ns,
            active[path].content_hash,
        )
        for path, found in discovered_by_path.items()
    )


async def local_source_has_changes(
    source: LocalSourceSnapshot,
    persisted: Sequence[PersistedLocalFile],
) -> bool:
    diagnostics: list[PolicyDiagnostic] = []
    persisted_hashes = {
        item.relative_path: CachedFileHash(
            size_bytes=item.size_bytes,
            modified_ns=item.modified_ns,
            content_hash=item.content_hash,
        )
        for item in persisted
        if item.status == "active"
    }
    try:
        discovered = await asyncio.to_thread(
            scan_local_source,
            source.root_path,
            source.include_patterns,
            source.exclude_patterns,
            persisted_hashes=persisted_hashes,
            diagnostics=diagnostics,
        )
    except Exception:
        return True
    return local_snapshot_has_changes(discovered, persisted, diagnostics=diagnostics)
