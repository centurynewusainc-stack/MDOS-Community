from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
from uuid import UUID, uuid4

from app.config import settings


class DesktopRootRegistryError(RuntimeError):
    pass


@dataclass(frozen=True)
class AuthorizedDesktopRoot:
    authorization_id: UUID
    canonical_path: Path = field(repr=False)
    created_at: datetime
    revoked_at: datetime | None


_REGISTRY_LOCK = threading.RLock()
_REGISTRY_FILE = "authorized-roots.json"
_REGISTRY_KEYS = frozenset({"version", "roots"})
_ROOT_KEYS = frozenset(
    {"authorization_id", "canonical_path", "created_at", "revoked_at"}
)
_MAX_REGISTRY_BYTES = 1024 * 1024


def _has_control_characters(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


def _parse_timestamp(value: object, *, optional: bool) -> datetime | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or _has_control_characters(value):
        raise DesktopRootRegistryError("desktop root registry timestamp is invalid")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise DesktopRootRegistryError(
            "desktop root registry timestamp is invalid"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DesktopRootRegistryError("desktop root registry timestamp must be aware")
    return parsed


class DesktopRootRegistry:
    def __init__(self, state_dir: Path | str | None = None):
        configured = state_dir if state_dir is not None else settings.DESKTOP_STATE_DIR
        self.state_dir = Path(configured)
        self.registry_path = self.state_dir / _REGISTRY_FILE

    def _validate_state_dir(self) -> None:
        if not self.state_dir.is_absolute() or ".." in self.state_dir.parts:
            raise DesktopRootRegistryError("desktop state directory is invalid")
        try:
            metadata = self.state_dir.lstat()
        except OSError as exc:
            raise DesktopRootRegistryError(
                "desktop state directory is unavailable"
            ) from exc
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
            raise DesktopRootRegistryError("desktop state directory is unsafe")
        if metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) != 0o700:
            raise DesktopRootRegistryError("desktop state directory permissions are unsafe")

    def _read_bytes(self) -> bytes | None:
        self._validate_state_dir()
        try:
            metadata = self.registry_path.lstat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise DesktopRootRegistryError("desktop root registry is unavailable") from exc
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise DesktopRootRegistryError("desktop root registry is unsafe")
        if metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) != 0o600:
            raise DesktopRootRegistryError("desktop root registry permissions are unsafe")
        if metadata.st_size > _MAX_REGISTRY_BYTES:
            raise DesktopRootRegistryError("desktop root registry is too large")

        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(self.registry_path, flags)
        except OSError as exc:
            raise DesktopRootRegistryError("desktop root registry is unsafe") from exc
        try:
            opened = os.fstat(descriptor)
            if (
                not stat.S_ISREG(opened.st_mode)
                or opened.st_uid != metadata.st_uid
                or opened.st_dev != metadata.st_dev
                or opened.st_ino != metadata.st_ino
                or stat.S_IMODE(opened.st_mode) != 0o600
                or opened.st_size > _MAX_REGISTRY_BYTES
            ):
                raise DesktopRootRegistryError("desktop root registry changed")
            chunks: list[bytes] = []
            remaining = _MAX_REGISTRY_BYTES + 1
            while remaining:
                chunk = os.read(descriptor, min(64 * 1024, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            raw = b"".join(chunks)
            if len(raw) > _MAX_REGISTRY_BYTES:
                raise DesktopRootRegistryError("desktop root registry is too large")
            return raw
        finally:
            os.close(descriptor)

    @staticmethod
    def _validate_canonical_path(value: object, *, active: bool) -> Path:
        if not isinstance(value, str) or not value or _has_control_characters(value):
            raise DesktopRootRegistryError("desktop root path is invalid")
        path = Path(value)
        if not path.is_absolute() or ".." in path.parts:
            raise DesktopRootRegistryError("desktop root path is invalid")
        if active:
            try:
                metadata = path.lstat()
                resolved = path.resolve(strict=True)
            except OSError as exc:
                raise DesktopRootRegistryError("active desktop root is unavailable") from exc
            if (
                stat.S_ISLNK(metadata.st_mode)
                or not stat.S_ISDIR(metadata.st_mode)
                or resolved != path
            ):
                raise DesktopRootRegistryError("active desktop root is unsafe")
        return path

    @classmethod
    def _canonicalize_candidate(cls, candidate: Path) -> Path:
        if not candidate.is_absolute() or ".." in candidate.parts:
            raise DesktopRootRegistryError("desktop root path is invalid")
        try:
            metadata = candidate.lstat()
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            raise DesktopRootRegistryError("active desktop root is unavailable") from exc
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
            raise DesktopRootRegistryError("active desktop root is unsafe")
        return cls._validate_canonical_path(str(resolved), active=True)

    def _load(self) -> list[AuthorizedDesktopRoot]:
        raw = self._read_bytes()
        if raw is None:
            return []
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DesktopRootRegistryError("desktop root registry is corrupt") from exc
        if not isinstance(payload, dict) or set(payload) != _REGISTRY_KEYS:
            raise DesktopRootRegistryError("desktop root registry schema is invalid")
        if payload.get("version") != 1 or not isinstance(payload.get("roots"), list):
            raise DesktopRootRegistryError("desktop root registry version is unsupported")

        records: list[AuthorizedDesktopRoot] = []
        identifiers: set[UUID] = set()
        active_paths: set[Path] = set()
        for item in payload["roots"]:
            if not isinstance(item, dict) or set(item) != _ROOT_KEYS:
                raise DesktopRootRegistryError("desktop root entry schema is invalid")
            try:
                authorization_id = UUID(str(item["authorization_id"]))
            except (TypeError, ValueError) as exc:
                raise DesktopRootRegistryError(
                    "desktop root authorization id is invalid"
                ) from exc
            if authorization_id in identifiers:
                raise DesktopRootRegistryError("desktop root authorization id is duplicated")
            identifiers.add(authorization_id)
            created_at = _parse_timestamp(item["created_at"], optional=False)
            revoked_at = _parse_timestamp(item["revoked_at"], optional=True)
            if revoked_at is not None and revoked_at < created_at:
                raise DesktopRootRegistryError("desktop root timestamps are inconsistent")
            canonical_path = self._validate_canonical_path(
                item["canonical_path"],
                active=False,
            )
            if revoked_at is None:
                if canonical_path in active_paths:
                    raise DesktopRootRegistryError("active desktop root is duplicated")
                active_paths.add(canonical_path)
            records.append(
                AuthorizedDesktopRoot(
                    authorization_id=authorization_id,
                    canonical_path=canonical_path,
                    created_at=created_at,
                    revoked_at=revoked_at,
                )
            )
        return records

    def _write(self, records: list[AuthorizedDesktopRoot]) -> None:
        self._validate_state_dir()
        payload = {
            "version": 1,
            "roots": [
                {
                    "authorization_id": str(record.authorization_id),
                    "canonical_path": str(record.canonical_path),
                    "created_at": record.created_at.isoformat(),
                    "revoked_at": (
                        record.revoked_at.isoformat()
                        if record.revoked_at is not None
                        else None
                    ),
                }
                for record in records
            ],
        }
        raw = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        if len(raw) > _MAX_REGISTRY_BYTES:
            raise DesktopRootRegistryError("desktop root registry is too large")

        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".authorized-roots-",
            suffix=".tmp",
            dir=self.state_dir,
        )
        temporary_path = Path(temporary_name)
        try:
            os.fchmod(descriptor, 0o600)
            view = memoryview(raw)
            while view:
                written = os.write(descriptor, view)
                if written <= 0:
                    raise DesktopRootRegistryError("desktop root registry write failed")
                view = view[written:]
            os.fsync(descriptor)
            os.close(descriptor)
            descriptor = -1
            os.replace(temporary_path, self.registry_path)
            directory_fd = os.open(
                self.state_dir,
                os.O_RDONLY
                | getattr(os, "O_CLOEXEC", 0)
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
            )
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if descriptor >= 0:
                os.close(descriptor)
            try:
                temporary_path.unlink()
            except FileNotFoundError:
                pass

    def authorize(self, path: Path) -> AuthorizedDesktopRoot:
        with _REGISTRY_LOCK:
            candidate = Path(path)
            canonical_path = self._canonicalize_candidate(candidate)
            records = self._load()
            for record in records:
                if record.revoked_at is None and record.canonical_path == canonical_path:
                    return record
            authorized = AuthorizedDesktopRoot(
                authorization_id=uuid4(),
                canonical_path=canonical_path,
                created_at=datetime.now(timezone.utc),
                revoked_at=None,
            )
            records.append(authorized)
            self._write(records)
            return authorized

    def resolve(self, authorization_id: UUID) -> Path:
        with _REGISTRY_LOCK:
            for record in self._load():
                if record.authorization_id == authorization_id:
                    if record.revoked_at is not None:
                        break
                    return self._validate_canonical_path(
                        str(record.canonical_path),
                        active=True,
                    )
        raise DesktopRootRegistryError("desktop root authorization is unavailable")

    def revoke(self, authorization_id: UUID) -> AuthorizedDesktopRoot:
        with _REGISTRY_LOCK:
            records = self._load()
            for index, record in enumerate(records):
                if record.authorization_id != authorization_id:
                    continue
                if record.revoked_at is not None:
                    return record
                revoked = AuthorizedDesktopRoot(
                    authorization_id=record.authorization_id,
                    canonical_path=record.canonical_path,
                    created_at=record.created_at,
                    revoked_at=datetime.now(timezone.utc),
                )
                records[index] = revoked
                self._write(records)
                return revoked
        raise DesktopRootRegistryError("desktop root authorization is unavailable")

    def active_roots(self) -> tuple[Path, ...]:
        with _REGISTRY_LOCK:
            roots: list[Path] = []
            for record in self._load():
                if record.revoked_at is not None:
                    continue
                try:
                    root = self._validate_canonical_path(
                        str(record.canonical_path),
                        active=True,
                    )
                except DesktopRootRegistryError:
                    continue
                roots.append(root)
            return tuple(roots)
