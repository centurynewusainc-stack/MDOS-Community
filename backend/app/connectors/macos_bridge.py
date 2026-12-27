"""Bounded, local-only transport for the signed macOS native bridge."""

import asyncio
from collections.abc import Mapping
from datetime import datetime, timezone
import grp
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from typing import Literal
from uuid import uuid4

from app.connectors.continuity_base import ProviderError


BridgeMethod = Literal[
    "status", "request_permission", "list_collections", "changes", "record"
]
SourceKind = Literal["macos_calendar", "macos_reminder", "apple_mail"]

_ALLOWED_METHODS = {
    "status", "request_permission", "list_collections", "changes", "record"
}
_ALLOWED_SOURCES = {"macos_calendar", "macos_reminder", "apple_mail"}
_ALLOWED_PROFILES = {"development", "desktop"}
_MAX_REQUEST_BYTES = 64 * 1024
_DEFAULT_RESPONSE_BYTES = 16 * 1024 * 1024
_READ_CHUNK_BYTES = 64 * 1024
_STANDARD_APPLICATIONS_DIRECTORY = Path("/Applications")

_BRIDGE_ERROR_CODES = {
    "invalid_request": "bridge_invalid_request",
    "unsupported_method": "bridge_invalid_request",
    "request_too_large": "bridge_request_too_large",
    "response_too_large": "bridge_response_too_large",
    "source_unavailable": "bridge_unavailable",
    "permission_denied": "permission_denied",
    "mail_not_running": "mail_not_running",
    "automation_permission_denied": "permission_denied",
    "record_unavailable": "record_unavailable",
    "snapshot_changed": "snapshot_changed",
    "internal_error": "bridge_unavailable",
}


class _ResponseTooLarge(RuntimeError):
    pass


def _profile_value(value: object) -> str:
    raw = getattr(value, "value", value)
    return raw if isinstance(raw, str) else ""


def _iso8601(value: datetime) -> str:
    if value.tzinfo is None:
        raise ProviderError("bridge_invalid_request")
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


class MacOSBridgeClient:
    """Execute one validated JSON request per native bridge process."""

    def __init__(
        self,
        *,
        bridge_path: str,
        deployment_profile: object,
        timeout_seconds: float = 30,
        response_limit_bytes: int = _DEFAULT_RESPONSE_BYTES,
    ):
        if not 1 <= timeout_seconds <= 120:
            raise ValueError("invalid_bridge_timeout")
        if not 1 <= response_limit_bytes <= _DEFAULT_RESPONSE_BYTES:
            raise ValueError("invalid_bridge_response_limit")
        self._bridge_path = bridge_path
        self._deployment_profile = _profile_value(deployment_profile)
        self._timeout_seconds = float(timeout_seconds)
        self._response_limit_bytes = response_limit_bytes

    @staticmethod
    def _trusted_owner_and_mode(info: os.stat_result) -> bool:
        return (
            info.st_uid in {0, os.geteuid()}
            and not info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        )

    @classmethod
    def _trusted_directory(cls, path: Path, info: os.stat_result) -> bool:
        if not stat.S_ISDIR(info.st_mode):
            return False
        if cls._trusted_owner_and_mode(info):
            return True
        if (
            sys.platform != "darwin"
            or path != _STANDARD_APPLICATIONS_DIRECTORY
            or info.st_uid != 0
            or stat.S_IMODE(info.st_mode) != 0o775
        ):
            return False
        try:
            admin_gid = grp.getgrnam("admin").gr_gid
        except KeyError:
            return False
        return info.st_gid == admin_gid

    @staticmethod
    def _executable_by_current_user(info: os.stat_result) -> bool:
        if os.geteuid() == 0:
            return bool(info.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))
        if info.st_uid == os.geteuid():
            return bool(info.st_mode & stat.S_IXUSR)
        if info.st_gid in set(os.getgroups()) | {os.getegid()}:
            return bool(info.st_mode & stat.S_IXGRP)
        return bool(info.st_mode & stat.S_IXOTH)

    def _validated_executable(self) -> tuple[int, Path]:
        if self._deployment_profile not in _ALLOWED_PROFILES:
            raise ProviderError("bridge_not_allowed")
        path = Path(self._bridge_path)
        if not path.is_absolute():
            raise ProviderError("bridge_invalid_path")

        # Validate the lexical chain as well as its resolved target. Symlink
        # permissions are not meaningful on Darwin, but their ownership and
        # containing directories are. The final open uses the already-resolved
        # parent, never the unchecked lexical path.
        try:
            for parent in (path.parent, *path.parent.parents):
                parent_info = parent.lstat()
                if stat.S_ISLNK(parent_info.st_mode):
                    if parent_info.st_uid not in {0, os.geteuid()}:
                        raise ProviderError("bridge_invalid_path")
                    continue
                if not self._trusted_directory(parent, parent_info):
                    raise ProviderError("bridge_invalid_path")
            resolved_parent = Path(os.path.realpath(path.parent))
            for parent in (resolved_parent, *resolved_parent.parents):
                parent_info = parent.stat()
                if not self._trusted_directory(parent, parent_info):
                    raise ProviderError("bridge_invalid_path")
            flags = os.O_RDONLY | os.O_NOFOLLOW
            if hasattr(os, "O_CLOEXEC"):
                flags |= os.O_CLOEXEC
            resolved_path = resolved_parent / path.name
            executable_fd = os.open(resolved_path, flags)
        except OSError:
            raise ProviderError("bridge_invalid_path") from None
        try:
            info = os.fstat(executable_fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or not self._trusted_owner_and_mode(info)
                or not self._executable_by_current_user(info)
            ):
                raise ProviderError("bridge_invalid_path")
        except BaseException:
            os.close(executable_fd)
            raise
        return executable_fd, resolved_path

    def _linked_executable(
        self, executable_fd: int, resolved_path: Path
    ) -> tuple[str, tempfile.TemporaryDirectory[str]]:
        # Darwin rejects execve(/dev/fd/N) for shebang executables. A private
        # hard link is therefore used as the executable name. It references
        # the same inode already opened with O_NOFOLLOW; a post-link inode
        # comparison rejects a path replacement that won the link race.
        temporary = tempfile.TemporaryDirectory(prefix="mdos-bridge-")
        linked_path = Path(temporary.name) / "bridge"
        try:
            os.link(resolved_path, linked_path, follow_symlinks=False)
            opened = os.fstat(executable_fd)
            linked = linked_path.stat(follow_symlinks=False)
            if (opened.st_dev, opened.st_ino) != (linked.st_dev, linked.st_ino):
                raise ProviderError("bridge_invalid_path")
        except BaseException:
            temporary.cleanup()
            raise
        return str(linked_path), temporary

    @staticmethod
    def _request_payload(
        *,
        method: str,
        source_kind: str,
        request_id: str,
        collection_id: str | None,
        cursor: str | None,
        start_at: datetime | None,
        end_at: datetime | None,
        locator: str | None,
    ) -> bytes:
        if method not in _ALLOWED_METHODS or source_kind not in _ALLOWED_SOURCES:
            raise ProviderError("bridge_invalid_request")
        if method in {"status", "request_permission", "list_collections"}:
            valid_shape = all(
                value is None
                for value in (collection_id, cursor, start_at, end_at, locator)
            )
        elif method == "changes":
            valid_shape = (
                isinstance(collection_id, str)
                and bool(collection_id)
                and locator is None
                and start_at is not None
                and end_at is not None
                and start_at < end_at
            )
        else:
            valid_shape = (
                isinstance(collection_id, str)
                and bool(collection_id)
                and isinstance(locator, str)
                and bool(locator)
                and cursor is None
                and start_at is None
                and end_at is None
            )
        if not valid_shape:
            raise ProviderError("bridge_invalid_request")
        request = {
            "schema_version": 1,
            "request_id": request_id,
            "method": method,
            "source_kind": source_kind,
            "collection_id": collection_id,
            "cursor": cursor,
            "start_at": _iso8601(start_at) if start_at is not None else None,
            "end_at": _iso8601(end_at) if end_at is not None else None,
            "locator": locator,
        }
        encoded = json.dumps(
            request, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        if len(encoded) > _MAX_REQUEST_BYTES:
            raise ProviderError("bridge_request_too_large")
        return encoded

    @staticmethod
    async def _read_bounded(
        stream: asyncio.StreamReader, limit: int
    ) -> bytes:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await stream.read(_READ_CHUNK_BYTES)
            if not chunk:
                return b"".join(chunks)
            total += len(chunk)
            if total > limit:
                raise _ResponseTooLarge()
            chunks.append(chunk)

    @staticmethod
    async def _drain(stream: asyncio.StreamReader) -> None:
        # stderr is deliberately discarded: it may contain source content or
        # locators despite the native bridge's own redaction contract.
        while await stream.read(_READ_CHUNK_BYTES):
            pass

    @staticmethod
    async def _stop_process(process: asyncio.subprocess.Process) -> None:
        if process.returncode is not None:
            await process.wait()
            return
        try:
            process.terminate()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(process.wait(), timeout=1)
            return
        except asyncio.TimeoutError:
            pass
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.wait()

    async def _exchange(
        self, process: asyncio.subprocess.Process, request: bytes
    ) -> tuple[bytes, int]:
        if process.stdin is None or process.stdout is None or process.stderr is None:
            raise ProviderError("bridge_unavailable")
        try:
            process.stdin.write(request)
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            process.stdin.close()
        stdout_task = asyncio.create_task(
            self._read_bounded(process.stdout, self._response_limit_bytes)
        )
        stderr_task = asyncio.create_task(self._drain(process.stderr))
        wait_task = asyncio.create_task(process.wait())
        try:
            stdout, _discarded, return_code = await asyncio.gather(
                stdout_task, stderr_task, wait_task
            )
            return stdout, return_code
        finally:
            for task in (stdout_task, stderr_task, wait_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(
                stdout_task, stderr_task, wait_task, return_exceptions=True
            )

    @staticmethod
    def _response_payload(response: bytes, request_id: str) -> dict[str, object]:
        try:
            decoded = json.loads(response.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ProviderError("bridge_invalid_response") from None
        if not isinstance(decoded, Mapping):
            raise ProviderError("bridge_invalid_response")
        schema_version = decoded.get("schema_version")
        if (
            not isinstance(schema_version, int)
            or isinstance(schema_version, bool)
            or schema_version != 1
        ):
            raise ProviderError("bridge_invalid_response")
        response_request_id = decoded.get("request_id")
        if not isinstance(response_request_id, str):
            raise ProviderError("bridge_invalid_response")
        if response_request_id != request_id:
            raise ProviderError("bridge_request_id_mismatch")
        ok = decoded.get("ok")
        if ok is True:
            payload = decoded.get("payload")
            if not isinstance(payload, dict) or decoded.get("error") is not None:
                raise ProviderError("bridge_invalid_response")
            return payload
        if ok is False:
            error = decoded.get("error")
            if decoded.get("payload") is not None:
                raise ProviderError("bridge_invalid_response")
            code = error.get("code") if isinstance(error, Mapping) else None
            mapped = _BRIDGE_ERROR_CODES.get(code) if isinstance(code, str) else None
            raise ProviderError(mapped or "bridge_invalid_response")
        raise ProviderError("bridge_invalid_response")

    async def call(
        self,
        *,
        method: BridgeMethod,
        source_kind: SourceKind,
        collection_id: str | None = None,
        cursor: str | None = None,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        locator: str | None = None,
    ) -> dict[str, object]:
        request_id = str(uuid4())
        request = self._request_payload(
            method=method,
            source_kind=source_kind,
            request_id=request_id,
            collection_id=collection_id,
            cursor=cursor,
            start_at=start_at,
            end_at=end_at,
            locator=locator,
        )
        executable_fd, resolved_path = self._validated_executable()
        try:
            executable, temporary = self._linked_executable(
                executable_fd, resolved_path
            )
        except OSError:
            os.close(executable_fd)
            raise ProviderError("bridge_unavailable") from None
        except BaseException:
            os.close(executable_fd)
            raise
        try:
            spawn_task = asyncio.create_task(
                asyncio.create_subprocess_exec(
                    executable,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    close_fds=True,
                )
            )
            try:
                process = await asyncio.shield(spawn_task)
            except asyncio.CancelledError:
                result = await asyncio.shield(
                    asyncio.gather(spawn_task, return_exceptions=True)
                )
                spawned = result[0]
                if isinstance(spawned, asyncio.subprocess.Process):
                    await asyncio.shield(self._stop_process(spawned))
                raise
            except (OSError, ValueError):
                raise ProviderError("bridge_unavailable") from None
            try:
                exchange_task = asyncio.create_task(self._exchange(process, request))
                try:
                    done, _pending = await asyncio.wait(
                        {exchange_task},
                        timeout=self._timeout_seconds,
                    )
                    if not done:
                        await self._stop_process(process)
                        exchange_task.cancel()
                        await asyncio.gather(exchange_task, return_exceptions=True)
                        raise ProviderError("bridge_timeout")
                    response, return_code = exchange_task.result()
                except ProviderError as exc:
                    if exc.code == "bridge_timeout":
                        raise
                    await self._stop_process(process)
                    raise
                except _ResponseTooLarge:
                    await self._stop_process(process)
                    raise ProviderError("bridge_response_too_large") from None
                except asyncio.CancelledError:
                    await asyncio.shield(self._stop_process(process))
                    exchange_task.cancel()
                    await asyncio.shield(
                        asyncio.gather(exchange_task, return_exceptions=True)
                    )
                    raise
                except Exception:
                    await self._stop_process(process)
                    raise ProviderError("bridge_unavailable") from None
                if return_code != 0:
                    raise ProviderError("bridge_process_failed")
                return self._response_payload(response, request_id)
            finally:
                if process.returncode is None:
                    await asyncio.shield(self._stop_process(process))
        finally:
            os.close(executable_fd)
            temporary.cleanup()
