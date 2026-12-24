from __future__ import annotations

from collections.abc import Callable, Sequence
import errno
from nturl2path import url2pathname as windows_url2pathname
import os
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
import re
import stat
from urllib.parse import unquote, urlparse

from vibe.utils.platform import is_windows

# fullmatch + DOTALL: a "$" anchor would match before a trailing newline and drop it.
_MSYS_DRIVE = re.compile(r"/([A-Za-z])([/\\].*)?", re.DOTALL)


# What the system answers for a path that is not there: missing, under a file, on
# a drive that is not ready, with a name Windows refuses, or a symlink loop.
_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})
_WINERROR_CANT_RESOLVE_FILENAME = 1921
_ABSENT_WINERRORS = frozenset({21, 123, _WINERROR_CANT_RESOLVE_FILENAME})


def checked_exists(path: Path) -> bool:
    """``path.exists()``, raising ``OSError`` when the system cannot tell.

    From Python 3.14, ``Path.exists``, ``is_dir`` and ``is_file`` answer
    ``False`` for a path that cannot be read. Use the ``checked_*`` functions
    where that must not pass for a missing one, such as before a deletion.
    """
    return _checked_mode(path) is not None


def checked_is_dir(path: Path) -> bool:
    """``path.is_dir()``, raising as ``checked_exists`` does."""
    mode = _checked_mode(path)
    return mode is not None and stat.S_ISDIR(mode)


def checked_is_file(path: Path) -> bool:
    """``path.is_file()``, raising as ``checked_exists`` does."""
    mode = _checked_mode(path)
    return mode is not None and stat.S_ISREG(mode)


def _checked_mode(path: Path) -> int | None:
    try:
        return path.stat().st_mode
    except OSError as exc:
        if (
            exc.errno in _ABSENT_ERRNOS
            or getattr(exc, "winerror", None) in _ABSENT_WINERRORS
        ):
            return None
        raise
    except ValueError:
        # A NUL byte: no file has such a name.
        return None


def checked_resolve(path: Path) -> Path:
    """``path.resolve()``, raising ``OSError`` for a symlink loop.

    From Python 3.13, ``Path.resolve`` returns such a path unresolved; before,
    it raised ``RuntimeError``.
    """
    try:
        resolved = path.resolve()
    except RuntimeError as exc:
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(path)) from exc
    try:
        resolved.stat()
    except OSError as exc:
        if (
            exc.errno == errno.ELOOP
            or getattr(exc, "winerror", None) == _WINERROR_CANT_RESOLVE_FILENAME
        ):
            raise
    return resolved


class UnanchoredWindowsPathError(ValueError):
    """A Windows path that names a drive or a root, but not both."""

    def __init__(self, raw: str) -> None:
        self.raw = raw
        super().__init__(
            f"'{raw}' is not anchored: a Windows path must give both a drive and "
            "a root ('C:\\Users\\...') or neither ('src/main.py'). Windows would "
            f"resolve '{raw}' against the current directory of whichever drive is "
            "active and silently use the wrong location. Use a drive-qualified "
            "path such as 'C:\\Users\\...', a Git Bash path such as "
            "'/c/Users/...', or a path relative to the working directory."
        )


def file_uri_to_path(uri: str) -> str:
    """Convert a file URI into a path using the current platform's rules."""
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        raise ValueError(f"Expected a file URI: {uri!r}")

    encoded_path = parsed.path
    if parsed.netloc and parsed.netloc != "localhost":
        encoded_path = f"//{parsed.netloc}{encoded_path}"
    if is_windows():
        return windows_url2pathname(encoded_path)
    return unquote(encoded_path)


def normalize_windows_path(raw: str) -> str:
    """Fold a Git Bash / MSYS drive path (``/c/Users``) into ``C:/Users``."""
    raw = raw.strip()
    if not is_windows() or not (match := _MSYS_DRIVE.fullmatch(raw)):
        return raw

    suffix = (match[2] or "/").replace("\\", "/")
    return f"{match[1].upper()}:{suffix}"


def to_git_bash_path(raw: str) -> str:
    """Spell a drive-qualified Windows path (``C:\\Users``) as ``/c/Users``.

    Paths without both a drive letter and a root, such as UNC shares or
    drive-relative ``C:file``, are returned unchanged.
    """
    path = PureWindowsPath(raw)
    if not path.root or not re.fullmatch(r"[A-Za-z]:", path.drive):
        return raw

    suffix = "/".join(path.parts[1:])
    return f"/{path.drive[0].lower()}/{suffix}"


def target_pure_path(raw: str) -> PurePath:
    """Read a path by the target platform's rules; ``Path`` follows the host's."""
    return PureWindowsPath(raw) if is_windows() else PurePosixPath(raw)


def normalize_windows_input_path(raw: str) -> str:
    """Normalize a model-supplied path, rejecting one Windows cannot anchor."""
    normalized = normalize_windows_path(raw)
    if not is_windows():
        return normalized

    path = PureWindowsPath(normalized)
    if bool(path.root) != bool(path.drive):
        raise UnanchoredWindowsPathError(raw)

    return normalized


def resolves_within(path: Path, roots: Sequence[Path]) -> bool:
    """Is ``path`` inside one of ``roots`` once symlinks are resolved?

    A link inside a folder a write targets could otherwise redirect the write
    anywhere on the machine.
    """
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            if resolved.is_relative_to(root.resolve()):
                return True
        except OSError:
            continue
    return False


class GlobalPath:
    def __init__(self, resolver: Callable[[], Path]) -> None:
        self._resolver = resolver

    @property
    def path(self) -> Path:
        return self._resolver()


def is_dangerous_directory(path: Path | str = ".") -> tuple[bool, str]:
    """Check if the current directory is a dangerous folder that would cause
    issues if we were to run the tool there.

    Args:
        path: Path to check (defaults to current directory)

    Returns:
        tuple[bool, str]: (is_dangerous, reason) where reason explains why it's dangerous
    """
    path = Path(path).resolve()

    home_dir = Path.home()

    dangerous_paths = {
        home_dir: "home directory",
        home_dir / "Documents": "Documents folder",
        home_dir / "Desktop": "Desktop folder",
        home_dir / "Downloads": "Downloads folder",
        home_dir / "Pictures": "Pictures folder",
        home_dir / "Movies": "Movies folder",
        home_dir / "Music": "Music folder",
        home_dir / "Library": "Library folder",
        Path("/Applications"): "Applications folder",
        Path("/System"): "System folder",
        Path("/Library"): "System Library folder",
        Path("/usr"): "System usr folder",
        Path("/private"): "System private folder",
    }

    for dangerous_path, description in dangerous_paths.items():
        try:
            if path == dangerous_path:
                return True, f"You are in the {description}"
        except (OSError, ValueError):
            continue
    return False, ""
