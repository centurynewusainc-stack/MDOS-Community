from __future__ import annotations

from dataclasses import dataclass, field
from contextlib import contextmanager
import errno
import fnmatch
import hashlib
import os
from pathlib import Path
import stat as stat_module
import tempfile
from typing import Iterator, Mapping

from app.config import DeploymentProfile, settings
from app.services.desktop_root_registry import (
    DesktopRootRegistry,
    DesktopRootRegistryError,
)
from app.services.document_processor import supported_extensions
from app.services.local_source_policy import (
    DiagnosticCollector,
    LocalSourcePolicy,
    LocalSourcePolicyError,
    LocalSourceLimitError,
    LocalSourceTraversalBudgetError,
    PolicyDiagnostic,
)


class LocalSourceError(ValueError):
    pass


class _UnsafePathError(OSError):
    pass


@dataclass(frozen=True)
class CachedFileHash:
    """Persistable fingerprint supplied by the caller on a later scan."""

    size_bytes: int
    modified_ns: int
    content_hash: str


@dataclass(frozen=True)
class LocalFile:
    # The absolute path remains available to the ingestion worker but is kept
    # out of diagnostics/repr to avoid disclosing a sensitive host path.
    absolute_path: Path = field(repr=False)
    relative_path: str
    size_bytes: int | None
    modified_ns: int | None
    content_hash: str | None
    read_error: str | None = None
    hash_reused: bool = False
    _device: int | None = field(default=None, repr=False, compare=False)
    _inode: int | None = field(default=None, repr=False, compare=False)
    _root_path: Path | None = field(default=None, repr=False, compare=False)
    _root_device: int | None = field(default=None, repr=False, compare=False)
    _root_inode: int | None = field(default=None, repr=False, compare=False)


def configured_roots() -> list[Path]:
    if settings.DEPLOYMENT_PROFILE == DeploymentProfile.SAAS:
        return []
    roots = list(settings.local_source_roots())
    if (
        settings.DEPLOYMENT_PROFILE == DeploymentProfile.DESKTOP
        and settings.ENABLE_DESKTOP_RUNTIME
    ):
        try:
            dynamic_roots = DesktopRootRegistry().active_roots()
        except DesktopRootRegistryError as exc:
            raise LocalSourceError("desktop authorized roots are unavailable") from exc
        for root in dynamic_roots:
            if root not in roots:
                roots.append(root)
    return roots


def _configured_policy() -> LocalSourcePolicy:
    return LocalSourcePolicy(
        profile=settings.DEPLOYMENT_PROFILE,
        authorized_roots=configured_roots(),
        legacy_enabled=settings.ENABLE_LOCAL_SOURCES,
    )


def validate_source_root(raw_path: str, *, whole_computer_confirmed: bool | None = None) -> Path:
    confirmation = (
        settings.LOCAL_SOURCE_WHOLE_COMPUTER
        if whole_computer_confirmed is None
        else whole_computer_confirmed
    )
    try:
        return _configured_policy().authorize(
            raw_path,
            whole_computer_confirmed=confirmation,
        )
    except LocalSourcePolicyError as exc:
        raise LocalSourceError(str(exc)) from exc


def _matches(path: str, patterns: list[str]) -> bool:
    return any(
        fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(f"./{path}", pattern)
        for pattern in patterns
    )


def _same_file(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev,
        left.st_ino,
        left.st_size,
        left.st_mtime_ns,
    ) == (
        right.st_dev,
        right.st_ino,
        right.st_size,
        right.st_mtime_ns,
    )


def _open_verified(path: Path, expected_stat: os.stat_result) -> int:
    flags = os.O_RDONLY
    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        opened_stat = os.fstat(descriptor)
        if not stat_module.S_ISREG(opened_stat.st_mode) or not _same_file(expected_stat, opened_stat):
            raise _UnsafePathError(errno.ESTALE, "file changed while opening")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _directory_flags() -> int:
    return (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )


def _open_relative_verified(
    root: Path,
    relative_path: str,
    expected_stat: os.stat_result,
    *,
    expected_root: tuple[int, int] | None = None,
) -> int:
    if os.name != "posix" or not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        raise _UnsafePathError(errno.ENOTSUP, "safe descriptor-bound file access unavailable")
    parts = Path(relative_path).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise _UnsafePathError(errno.EINVAL, "unsafe relative path")
    directory_fd = os.open(root, _directory_flags())
    try:
        root_stat = os.fstat(directory_fd)
        if expected_root is not None and (root_stat.st_dev, root_stat.st_ino) != expected_root:
            raise _UnsafePathError(errno.ESTALE, "authorized root changed")
        for component in parts[:-1]:
            child_fd = os.open(component, _directory_flags(), dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = child_fd
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(parts[-1], flags, dir_fd=directory_fd)
        try:
            opened = os.fstat(descriptor)
            if not stat_module.S_ISREG(opened.st_mode) or not _same_file(expected_stat, opened):
                raise _UnsafePathError(errno.ESTALE, "file changed while opening")
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor
    finally:
        os.close(directory_fd)


def _read_and_hash_file(
    path: Path,
    expected_stat: os.stat_result,
    *,
    root: Path | None = None,
    relative_path: str | None = None,
    expected_root: tuple[int, int] | None = None,
) -> str:
    descriptor = (
        _open_relative_verified(
            root,
            relative_path,
            expected_stat,
            expected_root=expected_root,
        )
        if root is not None and relative_path is not None
        else _open_verified(path, expected_stat)
    )
    digest = hashlib.sha256()
    try:
        while True:
            block = os.read(descriptor, 1024 * 1024)
            if not block:
                break
            digest.update(block)
        if not _same_file(expected_stat, os.fstat(descriptor)):
            raise _UnsafePathError(errno.ESTALE, "file changed while reading")
    finally:
        os.close(descriptor)
    return digest.hexdigest()


def _read_verified_bytes(file: LocalFile) -> bytes:
    if file.read_error or file.size_bytes is None or file.modified_ns is None:
        raise LocalSourceError(f"file is unavailable: {file.relative_path}")
    try:
        before = file.absolute_path.lstat()
        if (
            stat_module.S_ISLNK(before.st_mode)
            or not stat_module.S_ISREG(before.st_mode)
            or before.st_size != file.size_bytes
            or before.st_mtime_ns != file.modified_ns
            or (file._device is not None and before.st_dev != file._device)
            or (file._inode is not None and before.st_ino != file._inode)
        ):
            raise _UnsafePathError(errno.ESTALE, "file changed after scanning")
        descriptor = (
            _open_relative_verified(
                file._root_path,
                file.relative_path,
                before,
                expected_root=(file._root_device, file._root_inode)
                if file._root_device is not None and file._root_inode is not None
                else None,
            )
            if file._root_path is not None
            else _open_verified(file.absolute_path, before)
        )
        try:
            chunks: list[bytes] = []
            while True:
                chunk = os.read(descriptor, 1024 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
            if not _same_file(before, os.fstat(descriptor)):
                raise _UnsafePathError(errno.ESTALE, "file changed while reading")
        finally:
            os.close(descriptor)
    except (OSError, PermissionError) as exc:
        raise LocalSourceError(f"file is no longer safely readable: {file.relative_path}") from exc
    raw = b"".join(chunks)
    if file.content_hash and hashlib.sha256(raw).hexdigest() != file.content_hash:
        raise LocalSourceError(f"file changed after scanning: {file.relative_path}")
    return raw


def _valid_cached_hash(
    cached: CachedFileHash | object | None,
    *,
    size_bytes: int,
    modified_ns: int,
) -> str | None:
    if cached is None:
        return None
    cached_size = getattr(cached, "size_bytes", None)
    cached_mtime = getattr(cached, "modified_ns", None)
    cached_hash = getattr(cached, "content_hash", None)
    if (
        cached_size == size_bytes
        and cached_mtime == modified_ns
        and isinstance(cached_hash, str)
        and len(cached_hash) == 64
        and all(character in "0123456789abcdef" for character in cached_hash.casefold())
    ):
        return cached_hash.casefold()
    return None


def _safe_read_error(exc: BaseException) -> str:
    if isinstance(exc, PermissionError):
        return "permission_denied"
    if isinstance(exc, _UnsafePathError):
        return "unsafe_path"
    if isinstance(exc, OSError) and exc.errno in {
        errno.ELOOP,
        errno.ESTALE,
        errno.ENOTDIR,
        errno.ENOENT,
    }:
        return "unsafe_path"
    if isinstance(exc, FileNotFoundError):
        return "changed_during_scan"
    return "read_error"


def scan_local_source(
    raw_root: str,
    include_patterns: list[str] | None = None,
    exclude_patterns: list[str] | None = None,
    *,
    limit: int = 20_000,
    policy: LocalSourcePolicy | None = None,
    whole_computer_confirmed: bool | None = None,
    persisted_hashes: Mapping[str, CachedFileHash | object] | None = None,
    diagnostics: list[PolicyDiagnostic] | None = None,
    traversal_entry_budget: int = 100_000,
    truncate_on_limit: bool = False,
) -> list[LocalFile]:
    """Return up to ``limit`` safely readable files in filesystem order."""

    if limit <= 0:
        raise LocalSourceError("scan limit must be positive")
    policy = policy or _configured_policy()
    confirmation = (
        settings.LOCAL_SOURCE_WHOLE_COMPUTER
        if whole_computer_confirmed is None
        else whole_computer_confirmed
    )
    try:
        authorization = policy.authorize_identity(
            raw_root,
            whole_computer_confirmed=confirmation,
        )
        root = authorization.path
    except LocalSourcePolicyError as exc:
        raise LocalSourceError(str(exc)) from exc
    includes = include_patterns or ["*", "**/*"]
    excludes = exclude_patterns or []
    max_bytes = settings.LOCAL_SOURCE_MAX_FILE_MB * 1024 * 1024
    persisted_hashes = persisted_hashes or {}
    files: list[LocalFile] = []
    collector = DiagnosticCollector()
    root_identity = (authorization.device, authorization.inode)

    def accepted(relative_path: str) -> bool:
        return _matches(relative_path, includes) and not _matches(relative_path, excludes)

    try:
        iterator = policy.iter_files(
            authorization=authorization,
            supported_extensions=supported_extensions(),
            accept_file=accepted,
            traversal_entry_budget=traversal_entry_budget,
            diagnostics=collector,
        )
        for path in iterator:
            relative = path.relative_to(root).as_posix()
            before: os.stat_result | None = None
            try:
                before = path.lstat()
                if stat_module.S_ISLNK(before.st_mode) or not stat_module.S_ISREG(before.st_mode):
                    raise _UnsafePathError(errno.ELOOP, "unsafe path")
                if before.st_size > max_bytes:
                    continue
                cached_hash = _valid_cached_hash(
                    persisted_hashes.get(relative),
                    size_bytes=before.st_size,
                    modified_ns=before.st_mtime_ns,
                )
                if cached_hash is not None:
                    verification_fd = _open_relative_verified(
                        root,
                        relative,
                        before,
                        expected_root=root_identity,
                    )
                    os.close(verification_fd)
                    content_hash = cached_hash
                else:
                    content_hash = _read_and_hash_file(
                        path,
                        before,
                        root=root,
                        relative_path=relative,
                        expected_root=root_identity,
                    )
                if len(files) >= limit:
                    if truncate_on_limit:
                        collector.add(".", "file_limit_exceeded")
                        break
                    raise LocalSourceLimitError(f"scan limit exceeded ({limit})")
                files.append(
                    LocalFile(
                        absolute_path=path,
                        relative_path=relative,
                        size_bytes=before.st_size,
                        modified_ns=before.st_mtime_ns,
                        content_hash=content_hash,
                        hash_reused=cached_hash is not None,
                        _device=before.st_dev,
                        _inode=before.st_ino,
                        _root_path=root,
                        _root_device=root_identity[0],
                        _root_inode=root_identity[1],
                    )
                )
            except (OSError, PermissionError) as exc:
                collector.add(relative, _safe_read_error(exc))
    except LocalSourceTraversalBudgetError as exc:
        if truncate_on_limit:
            collector.add(".", "traversal_limit_exceeded")
        else:
            raise LocalSourceError(str(exc)) from exc
    except LocalSourceLimitError as exc:
        raise LocalSourceError(str(exc)) from exc
    finally:
        if diagnostics is not None:
            diagnostics.extend(collector.finish())
    return files


@contextmanager
def verified_local_snapshot(
    file: LocalFile,
    *,
    directory: Path | None = None,
) -> Iterator[Path]:
    """Materialize one verified source into a short-lived parser-only buffer."""

    raw = _read_verified_bytes(file)
    suffix = Path(file.relative_path).suffix
    with tempfile.TemporaryDirectory(
        prefix="mdos-local-parse-",
        dir=str(directory) if directory is not None else None,
    ) as temporary_directory:
        snapshot = Path(temporary_directory) / f"source{suffix}"
        descriptor = os.open(
            snapshot,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0),
            0o600,
        )
        try:
            view = memoryview(raw)
            while view:
                written = os.write(descriptor, view)
                if written <= 0:
                    raise LocalSourceError("failed to materialize verified local snapshot")
                view = view[written:]
        finally:
            os.close(descriptor)
        yield snapshot


def read_local_text(file: LocalFile) -> str:
    raw = _read_verified_bytes(file)
    if b"\x00" in raw[:8192]:
        raise LocalSourceError(f"file is not plain text: {file.relative_path}")
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise LocalSourceError(f"text encoding is unsupported: {file.relative_path}")


def title_from_text(relative_path: str, content: str) -> str:
    for line in content.splitlines():
        if line.startswith("# ") and line[2:].strip():
            return line[2:].strip()[:500]
    return Path(relative_path).stem[:500]
