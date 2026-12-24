from __future__ import annotations

import os
from pathlib import Path

import pytest

from vibe.utils import paths
from vibe.utils.paths import (
    UnanchoredWindowsPathError,
    checked_exists,
    checked_is_dir,
    checked_is_file,
    checked_resolve,
    normalize_windows_input_path,
    normalize_windows_path,
)


@pytest.fixture
def on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paths, "is_windows", lambda: True)


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("file:///C:/Users/acmedev/image%20one.png", r"C:\Users\acmedev\image one.png"),
        ("file://server/share/image.png", r"\\server\share\image.png"),
    ],
)
@pytest.mark.usefixtures("on_windows")
def test_file_uri_to_path_uses_windows_paths(uri: str, expected: str) -> None:
    assert paths.file_uri_to_path(uri) == expected


def test_file_uri_to_path_decodes_posix_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paths, "is_windows", lambda: False)

    assert paths.file_uri_to_path("file:///tmp/image%20one.png") == "/tmp/image one.png"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/c/Users/acmedev/test", "C:/Users/acmedev/test"),
        ("/c/", "C:/"),
        ("/c", "C:/"),
        ("/D/repo", "D:/repo"),
        ("/c\\Users\\acmedev", "C:/Users/acmedev"),
        ("/c/notes\n", "C:/notes"),
        ("/c/two\nlines", "C:/two\nlines"),
        (" /c/Users/acmedev", "C:/Users/acmedev"),
        ("/c/space \n", "C:/space"),
        ("\t/c/Users/acmedev\t", "C:/Users/acmedev"),
    ],
)
@pytest.mark.usefixtures("on_windows")
def test_normalize_converts_msys_drive_paths(raw: str, expected: str) -> None:
    assert normalize_windows_path(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "/Users/acmedev",
        "/cc/repo",
        "/1/repo",
        "relative/path",
        "C:/already/windows",
        "",
        "/",
        "//server/share",
    ],
)
@pytest.mark.usefixtures("on_windows")
def test_normalize_leaves_everything_else_alone(raw: str) -> None:
    assert normalize_windows_path(raw) == raw


@pytest.mark.parametrize("raw", ["/c/Users/acmedev", "/Users/acmedev"])
def test_normalize_is_a_no_op_off_windows(
    raw: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths, "is_windows", lambda: False)

    assert normalize_windows_path(raw) == raw
    assert normalize_windows_input_path(raw) == raw


@pytest.mark.usefixtures("on_windows")
def test_input_path_converts_msys_drive_paths() -> None:
    assert normalize_windows_input_path("/c/Users/acmedev/test") == (
        "C:/Users/acmedev/test"
    )


@pytest.mark.parametrize(
    "raw",
    ["/Users/acmedev/test", "\\Users\\acmedev", "/etc", "C:notes.md", "D:sub/dir"],
)
@pytest.mark.usefixtures("on_windows")
def test_input_path_rejects_unanchored_paths(raw: str) -> None:
    with pytest.raises(UnanchoredWindowsPathError) as excinfo:
        normalize_windows_input_path(raw)

    assert raw in str(excinfo.value)


@pytest.mark.parametrize(
    "raw",
    ["C:\\Users\\acmedev", "src/main.py", "\\\\server\\share\\file.txt", "~/notes.md"],
)
@pytest.mark.usefixtures("on_windows")
def test_input_path_passes_through_resolvable_windows_inputs(raw: str) -> None:
    assert normalize_windows_input_path(raw) == raw


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("C:\\Users\\acmedev\\repo", "/c/Users/acmedev/repo"),
        ("D:/work/repo", "/d/work/repo"),
        ("C:\\", "/c/"),
        ("\\\\server\\share\\repo", "\\\\server\\share\\repo"),
        ("C:file", "C:file"),
        ("C:", "C:"),
        ("src/main.py", "src/main.py"),
    ],
)
def test_to_git_bash_path(raw: str, expected: str) -> None:
    assert paths.to_git_bash_path(raw) == expected


def test_checked_resolve_raises_only_for_a_symlink_loop(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    try:
        (tmp_path / "link").symlink_to(tmp_path / "real")
        (tmp_path / "a").symlink_to(tmp_path / "b")
        (tmp_path / "b").symlink_to(tmp_path / "a")
    except OSError:
        pytest.skip("symlinks are unavailable")

    for path in (tmp_path / "link" / "new", tmp_path / "missing" / "x"):
        assert checked_resolve(path) == path.resolve()
    for path in (tmp_path / "a", tmp_path / "a" / "x"):
        with pytest.raises(OSError):
            checked_resolve(path)


def test_checked_lookups_answer_like_pathlib(tmp_path: Path) -> None:
    file = tmp_path / "file"
    file.touch()
    loop = tmp_path / "loop"
    absent = [tmp_path / "missing", file / "below", tmp_path / "nul\0"]
    if os.name != "nt":
        loop.symlink_to(loop)
        absent.append(loop)

    for path in (tmp_path, file, *absent):
        assert checked_exists(path) is path.exists()
        assert checked_is_dir(path) is path.is_dir()
        assert checked_is_file(path) is path.is_file()


@pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0, reason="POSIX file modes, not as root"
)
def test_checked_lookups_raise_when_the_system_cannot_tell(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        for lookup in (checked_exists, checked_is_dir, checked_is_file):
            with pytest.raises(PermissionError):
                lookup(locked / "inner")
            with pytest.raises(OSError):
                lookup(tmp_path / ("x" * 300))
    finally:
        locked.chmod(0o700)
