from __future__ import annotations

from dataclasses import dataclass, field
import errno
import os
from pathlib import Path, PureWindowsPath
import stat as stat_module
from typing import Callable, Iterable, Iterator

from app.config import DeploymentProfile


LOCAL_PROFILES = frozenset(
    {
        DeploymentProfile.DEVELOPMENT,
        DeploymentProfile.DESKTOP,
        DeploymentProfile.PRIVATE,
    }
)

_ALWAYS_EXCLUDED_COMPONENTS = frozenset(
    {
        ".git", ".hg", ".svn", ".idea", ".vscode", "node_modules", "vendor",
        "venv", ".venv", "virtualenv", "__pycache__", ".cache", "cache", "caches",
        ".pytest_cache", "build", "dist", "out", ".next", "keychain", "keychains",
        "mail", "messages", "slack", "discord",
    }
)
_SYSTEM_ROOT_COMPONENTS = frozenset(
    {
        "applications", "appdata", "bin", "boot", "dev", "etc", "library", "opt",
        "proc", "program files", "program files (x86)", "programdata", "run", "sbin",
        "sys", "system", "usr", "var", "windows",
    }
)
_PROTECTED_SEQUENCES = (
    ("library", "application support", "google", "chrome"),
    ("library", "application support", "chromium"),
    ("library", "application support", "firefox"),
    ("library", "safari"),
    (".config", "google-chrome"),
    (".config", "chromium"),
    (".mozilla", "firefox"),
    ("appdata", "local", "google", "chrome"),
    ("appdata", "roaming", "microsoft", "teams"),
    ("appdata", "local", "microsoft", "outlook"),
    # Real private chat-store roots. App names alone are deliberately not banned.
    ("library", "application support", "telegram desktop", "tdata"),
    ("library", "group containers", "group.net.whatsapp.whatsapp.shared"),
    ("library", "containers", "com.tencent.xinwechat"),
    (".config", "telegram-desktop", "tdata"),
    (".local", "share", "telegramdesktop", "tdata"),
    (".config", "whatsapp", "session"),
    ("appdata", "roaming", "telegram desktop", "tdata"),
    ("appdata", "local", "packages", "5319275a.whatsappdesktop_cv1g1gvanyjgm"),
    ("appdata", "roaming", "tencent", "wechat"),
    ("documents", "wechat files"),
)


class LocalSourcePolicyError(ValueError):
    pass


class LocalSourceLimitError(LocalSourcePolicyError):
    pass


class LocalSourceTraversalBudgetError(LocalSourcePolicyError):
    pass


@dataclass(frozen=True)
class PolicyDiagnostic:
    # Keep the source-relative locator usable by ingestion but never expose it
    # through repr/API; public display is deliberately separately redacted.
    locator: str = field(repr=False)
    reason: str
    display_path: str = "[redacted]"

    @property
    def relative_path(self) -> str:
        return self.locator


@dataclass(frozen=True)
class DiscoveryResult:
    files: tuple[Path, ...]
    diagnostics: tuple[PolicyDiagnostic, ...]
    suppressed_diagnostics: int = 0


@dataclass(frozen=True)
class AuthorizedRoot:
    path: Path
    device: int
    inode: int
    configured_path: Path
    configured_device: int
    configured_inode: int


@dataclass(frozen=True)
class _RootIdentity:
    path: Path
    device: int
    inode: int


@dataclass
class DiagnosticCollector:
    limit: int = 1000

    def __post_init__(self) -> None:
        if self.limit < 1:
            raise LocalSourcePolicyError("diagnostic limit must be positive")
        self.items: list[PolicyDiagnostic] = []
        self.suppressed = 0

    def add(
        self,
        relative_path: str,
        reason: str,
        *,
        display_path: str = "[redacted]",
    ) -> None:
        if len(self.items) < self.limit:
            self.items.append(PolicyDiagnostic(relative_path, reason, display_path))
            return
        self.suppressed += 1

    def finish(self) -> tuple[PolicyDiagnostic, ...]:
        if not self.suppressed:
            return tuple(self.items)
        summary = PolicyDiagnostic(".", "diagnostics_suppressed", "[redacted]")
        if self.limit == 1:
            return (summary,)
        return tuple(self.items[: self.limit - 1] + [summary])

    @property
    def suppressed_count(self) -> int:
        return self.suppressed + (1 if self.suppressed and self.items else 0)


def _has_sequence(parts: tuple[str, ...], sequence: tuple[str, ...]) -> bool:
    width = len(sequence)
    return any(parts[index : index + width] == sequence for index in range(len(parts) - width + 1))


def _is_protected_relative_path(relative_path: Path) -> bool:
    parts = tuple(part.casefold() for part in relative_path.parts if part not in {"", "."})
    if not parts:
        return False
    if any(part in _ALWAYS_EXCLUDED_COMPONENTS for part in parts):
        return True
    if parts[0] in _SYSTEM_ROOT_COMPONENTS:
        return True
    return any(_has_sequence(parts, sequence) for sequence in _PROTECTED_SEQUENCES)


def _is_filesystem_root(raw_path: os.PathLike[str] | str) -> bool:
    raw = os.fspath(raw_path)
    native = Path(raw)
    if native.anchor and native == Path(native.anchor):
        return True
    windows = PureWindowsPath(raw)
    return bool(windows.drive and windows.root and len(windows.parts) == 1)


def _safe_diagnostic_path(root: Path, relative_path: Path) -> str:
    parts = list(relative_path.parts)
    if _is_filesystem_root(root) and len(parts) >= 2 and parts[0].casefold() in {"home", "users"}:
        parts[1] = "<account>"
    elif root.name.casefold() in {"home", "users"} and parts:
        parts[0] = "<account>"
    return Path(*parts).as_posix() if parts else "."


def _identity(stat_result: os.stat_result) -> tuple[int, int]:
    return stat_result.st_dev, stat_result.st_ino


def _directory_flags() -> int:
    return (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )


class LocalSourcePolicy:
    """Default-deny authorization with POSIX descriptor-bound discovery."""

    def __init__(
        self,
        *,
        profile: str | DeploymentProfile,
        authorized_roots: Iterable[Path],
        legacy_enabled: bool | None = None,
    ):
        try:
            self.profile = DeploymentProfile(profile)
        except ValueError as exc:
            raise LocalSourcePolicyError("unsupported deployment profile") from exc
        self.legacy_enabled = legacy_enabled

        roots: list[_RootIdentity] = []
        for raw_root in authorized_roots:
            candidate = Path(raw_root)
            if not candidate.is_absolute() or ".." in candidate.parts:
                raise LocalSourcePolicyError("authorized root must be an absolute path")
            try:
                root_stat = candidate.lstat()
            except (FileNotFoundError, NotADirectoryError, PermissionError, OSError) as exc:
                raise LocalSourcePolicyError("authorized root does not exist or is unreadable") from exc
            if stat_module.S_ISLNK(root_stat.st_mode):
                raise LocalSourcePolicyError("authorized root may not be a symlink")
            if not stat_module.S_ISDIR(root_stat.st_mode):
                raise LocalSourcePolicyError("authorized root must be a directory")
            roots.append(_RootIdentity(candidate.resolve(strict=True), root_stat.st_dev, root_stat.st_ino))
        self._roots = tuple(roots)
        self.authorized_roots = tuple(item.path for item in roots)

    def _verify_configured_root(self, root: _RootIdentity) -> None:
        try:
            current = root.path.lstat()
        except (FileNotFoundError, NotADirectoryError, PermissionError, OSError) as exc:
            raise LocalSourcePolicyError("configured authorized root changed or is unreadable") from exc
        if (
            stat_module.S_ISLNK(current.st_mode)
            or not stat_module.S_ISDIR(current.st_mode)
            or _identity(current) != (root.device, root.inode)
        ):
            raise LocalSourcePolicyError("configured authorized root changed")

    def authorize_identity(
        self,
        raw_path: os.PathLike[str] | str,
        *,
        whole_computer_confirmed: bool = False,
    ) -> AuthorizedRoot:
        if self.legacy_enabled is False:
            raise LocalSourcePolicyError("local sources are explicitly disabled")
        if self.profile not in LOCAL_PROFILES:
            raise LocalSourcePolicyError("local roots are unavailable for the saas profile")
        if _is_filesystem_root(raw_path) and not whole_computer_confirmed:
            raise LocalSourcePolicyError("whole-computer root requires second confirmation")
        candidate = Path(raw_path)
        if not candidate.is_absolute() or ".." in candidate.parts:
            raise LocalSourcePolicyError("source root must be an absolute path without parent traversal")
        if not self._roots:
            raise LocalSourcePolicyError("no explicit authorized root is configured")

        for root in self._roots:
            self._verify_configured_root(root)
        try:
            candidate_stat = candidate.lstat()
            if stat_module.S_ISLNK(candidate_stat.st_mode):
                raise LocalSourcePolicyError("source root may not be a symlink")
            if not stat_module.S_ISDIR(candidate_stat.st_mode):
                raise LocalSourcePolicyError("source root is not a readable directory")
            resolved = candidate.resolve(strict=True)
        except LocalSourcePolicyError:
            raise
        except (FileNotFoundError, NotADirectoryError, PermissionError, OSError) as exc:
            raise LocalSourcePolicyError("source root does not exist or is not readable") from exc

        matched: _RootIdentity | None = None
        for root in self._roots:
            if resolved == root.path or resolved.is_relative_to(root.path):
                matched = root
                break
        if matched is None:
            raise LocalSourcePolicyError("source root is outside the explicit authorized roots")
        relative = resolved.relative_to(matched.path)
        if relative.parts and _is_protected_relative_path(relative):
            raise LocalSourcePolicyError("source root is a protected system or application path")
        if resolved != Path(resolved.anchor) and _is_protected_relative_path(Path(*resolved.parts[1:])):
            raise LocalSourcePolicyError("source root is a protected system or application path")
        return AuthorizedRoot(
            path=resolved,
            device=candidate_stat.st_dev,
            inode=candidate_stat.st_ino,
            configured_path=matched.path,
            configured_device=matched.device,
            configured_inode=matched.inode,
        )

    def authorize(
        self,
        raw_path: os.PathLike[str] | str,
        *,
        whole_computer_confirmed: bool = False,
    ) -> Path:
        return self.authorize_identity(
            raw_path,
            whole_computer_confirmed=whole_computer_confirmed,
        ).path

    def _open_root_fd(self, authorization: AuthorizedRoot) -> int:
        if os.name != "posix" or not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
            raise LocalSourcePolicyError("safe descriptor-bound local traversal is unavailable on this platform")
        try:
            descriptor = os.open(authorization.path, _directory_flags())
        except OSError as exc:
            raise LocalSourcePolicyError("source root could not be opened safely") from exc
        try:
            opened = os.fstat(descriptor)
            current = authorization.path.lstat()
            configured = authorization.configured_path.lstat()
            if (
                not stat_module.S_ISDIR(opened.st_mode)
                or stat_module.S_ISLNK(current.st_mode)
                or _identity(opened) != (authorization.device, authorization.inode)
                or _identity(current) != (authorization.device, authorization.inode)
                or stat_module.S_ISLNK(configured.st_mode)
                or not stat_module.S_ISDIR(configured.st_mode)
                or _identity(configured)
                != (authorization.configured_device, authorization.configured_inode)
            ):
                raise LocalSourcePolicyError("source root changed while opening")
        except OSError as exc:
            os.close(descriptor)
            raise LocalSourcePolicyError("source root changed or could not be verified") from exc
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    def iter_files(
        self,
        raw_root: os.PathLike[str] | str | None = None,
        *,
        authorization: AuthorizedRoot | None = None,
        supported_extensions: set[str] | None = None,
        whole_computer_confirmed: bool = False,
        accept_file: Callable[[str], bool] | None = None,
        traversal_entry_budget: int = 100_000,
        diagnostics: DiagnosticCollector | None = None,
    ) -> Iterator[Path]:
        """Yield accepted candidates in filesystem order, not sorted order."""

        if os.name != "posix" or not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
            raise LocalSourcePolicyError("safe descriptor-bound local traversal is unavailable on this platform")
        if traversal_entry_budget < 1:
            raise LocalSourcePolicyError("traversal entry budget must be positive")
        if authorization is None:
            if raw_root is None:
                raise LocalSourcePolicyError("source root authorization is required")
            authorization = self.authorize_identity(
                raw_root,
                whole_computer_confirmed=whole_computer_confirmed,
            )
        root = authorization.path
        normalized_extensions = (
            {extension.casefold() for extension in supported_extensions}
            if supported_extensions is not None
            else None
        )
        collector = diagnostics or DiagnosticCollector()
        root_fd = self._open_root_fd(authorization)
        visited: set[tuple[int, int]] = set()
        entries_seen = 0

        def add_diagnostic(relative: Path, reason: str) -> None:
            locator = relative.as_posix() if relative.parts else "."
            collector.add(
                locator,
                reason,
                display_path=_safe_diagnostic_path(root, relative),
            )

        def walk(current_fd: int, current_relative: Path) -> Iterator[Path]:
            nonlocal entries_seen
            current_identity = _identity(os.fstat(current_fd))
            if current_identity in visited:
                add_diagnostic(current_relative, "directory_cycle")
                return
            visited.add(current_identity)
            try:
                entries_context = os.scandir(current_fd)
            except PermissionError:
                add_diagnostic(current_relative, "permission_denied")
                return
            except OSError:
                add_diagnostic(current_relative, "read_error")
                return
            try:
                for entry in entries_context:
                    entries_seen += 1
                    if entries_seen > traversal_entry_budget:
                        raise LocalSourceTraversalBudgetError(
                            f"traversal entry budget exceeded ({traversal_entry_budget})"
                        )
                    relative = current_relative / entry.name
                    if _is_protected_relative_path(relative):
                        add_diagnostic(relative, "protected_path")
                        continue
                    try:
                        entry_stat = entry.stat(follow_symlinks=False)
                        if stat_module.S_ISLNK(entry_stat.st_mode):
                            reason = (
                                "symlink_file"
                                if Path(entry.name).suffix.casefold()
                                in (normalized_extensions or {".md", ".markdown", ".txt"})
                                else "symlink_directory"
                            )
                            add_diagnostic(relative, reason)
                            continue
                        if stat_module.S_ISDIR(entry_stat.st_mode):
                            child_fd: int | None = None
                            try:
                                child_fd = os.open(entry.name, _directory_flags(), dir_fd=current_fd)
                                opened_child = os.fstat(child_fd)
                                if _identity(opened_child) != _identity(entry_stat):
                                    raise OSError(errno.ESTALE, "directory changed")
                                yield from walk(child_fd, relative)
                            except OSError:
                                add_diagnostic(relative, "unsafe_directory")
                            finally:
                                if child_fd is not None:
                                    os.close(child_fd)
                            continue
                        if not stat_module.S_ISREG(entry_stat.st_mode):
                            continue
                        if normalized_extensions is not None and Path(entry.name).suffix.casefold() not in normalized_extensions:
                            continue
                        relative_text = relative.as_posix()
                        if accept_file is not None and not accept_file(relative_text):
                            continue
                        yield root / relative
                    except (LocalSourceLimitError, LocalSourceTraversalBudgetError):
                        raise
                    except PermissionError:
                        add_diagnostic(relative, "permission_denied")
                    except OSError:
                        add_diagnostic(relative, "read_error")
            finally:
                close_entries = getattr(entries_context, "close", None)
                if close_entries is not None:
                    close_entries()

        try:
            yield from walk(root_fd, Path())
        finally:
            os.close(root_fd)

    def discover(
        self,
        raw_root: os.PathLike[str] | str,
        *,
        supported_extensions: set[str] | None = None,
        whole_computer_confirmed: bool = False,
    ) -> list[Path]:
        return list(
            self.iter_files(
                raw_root,
                supported_extensions=supported_extensions,
                whole_computer_confirmed=whole_computer_confirmed,
            )
        )

    def discover_with_diagnostics(
        self,
        raw_root: os.PathLike[str] | str,
        *,
        supported_extensions: set[str] | None = None,
        whole_computer_confirmed: bool = False,
        diagnostic_limit: int = 1000,
    ) -> DiscoveryResult:
        collector = DiagnosticCollector(diagnostic_limit)
        files = tuple(
            self.iter_files(
                raw_root,
                supported_extensions=supported_extensions,
                whole_computer_confirmed=whole_computer_confirmed,
                diagnostics=collector,
            )
        )
        return DiscoveryResult(files, collector.finish(), collector.suppressed_count)


def validate_authorized_root(
    raw_path: os.PathLike[str] | str,
    *,
    profile: str | DeploymentProfile,
    authorized_roots: Iterable[Path],
    whole_computer_confirmed: bool = False,
    legacy_enabled: bool | None = None,
) -> Path:
    return LocalSourcePolicy(
        profile=profile,
        authorized_roots=authorized_roots,
        legacy_enabled=legacy_enabled,
    ).authorize(raw_path, whole_computer_confirmed=whole_computer_confirmed)
