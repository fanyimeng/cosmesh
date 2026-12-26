"""Embed a small raster from this room. No network access or image decoding."""
from base64 import b64encode
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import sys
from typing import Optional
from urllib.parse import unquote, urlsplit


_LIMIT = 2 * 1024 * 1024
_MIME = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _target(base, target):
    if not target or _CONTROL.search(target) or "?" in target or "#" in target:
        raise ValueError
    url = target.lower().startswith("file://")
    if url:
        parts = urlsplit(target)
        if parts.netloc.lower() not in ("", "localhost") or not parts.path.startswith("/"):
            raise ValueError
        target = parts.path
    if re.search(r"%(?:2f|5c)", target, re.I):
        raise ValueError
    target = unquote(target, errors="strict")
    if os.name == "nt":
        if url and re.match(r"^/[A-Za-z]:/", target):
            target = target[1:]
        if not url:
            target = target.replace("\\", "/")
    if (_CONTROL.search(target) or "\\" in target or "//" in target
            or target.endswith("/") or any(c in (".", "..") for c in target.split("/"))):
        raise ValueError
    path = Path(target)
    if path.is_absolute():
        if os.name == "nt" and not re.fullmatch(r"[A-Za-z]:", path.drive):
            raise ValueError
        relative = path.relative_to(base)
    elif not url and target.startswith("artifacts/"):
        relative = path.relative_to("artifacts")
    else:
        raise ValueError
    if not relative.parts or any(":" in c or c.endswith((" ", ".")) or Path(c).is_reserved()
                                 for c in relative.parts):
        raise ValueError
    return base / relative


def _stat(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError
    return info


def _check_file(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= _LIMIT:
        raise ValueError


@contextmanager
def _posix_reader(path):
    # Traverse from the filesystem root using pinned directories. A swapped
    # parent must never redirect the final open through a symlink.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    directory = os.open(path.anchor, flags | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, flags, dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(fd, "rb") as stream:
        yield stream


def _windows_reader(path):
    # Reuse the NTFS owner, ACL, single-link and reparse checks on the handle.
    from .._platform import private_fd
    return os.fdopen(private_fd(path, "AUTH_DENIED"), "rb")


def _check_handle(stream, path):
    import ctypes
    from ctypes import wintypes
    import msvcrt

    final = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    final.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    final.restype = wintypes.DWORD
    buf = ctypes.create_unicode_buffer(32768)
    n = final(msvcrt.get_osfhandle(stream.fileno()), buf, len(buf), 0)
    if not 0 < n < len(buf) or Path(buf.value.removeprefix("\\\\?\\")) != path:
        raise ValueError


def _read(path):
    for directory in reversed(path.parents):
        if not stat.S_ISDIR(_stat(directory).st_mode):
            raise ValueError
    original = _stat(path)
    _check_file(original)
    if path.resolve(strict=True) != path:
        raise ValueError
    opener = _windows_reader if os.name == "nt" else _posix_reader
    with opener(path) as stream:
        before = os.fstat(stream.fileno())
        _check_file(before)
        if os.name == "nt":
            _check_handle(stream, path)
        elif not os.path.samestat(original, before):
            raise ValueError
        data = stream.read(_LIMIT + 1)
        after = os.fstat(stream.fileno())
        if (len(data) != before.st_size or len(data) != after.st_size or after.st_nlink != 1
                or after.st_mtime_ns != before.st_mtime_ns or after.st_ctime_ns != before.st_ctime_ns):
            raise ValueError
        if os.name == "nt":
            _check_handle(stream, path)
        return data


def image_uri(artifacts_dir: Optional[Path], target: str) -> Optional[str]:
    """Return a verified, offline image URI or let the caller display the source."""
    if artifacts_dir is None:
        return None
    try:
        base = Path(artifacts_dir).absolute()
        if base.name != "artifacts" or ".." in base.parts:
            return None
        if os.name == "nt" and not re.fullmatch(r"[A-Za-z]:", base.drive):
            return None
        path = _target(base, target)
        kind = _MIME.get(path.suffix.lower())
        if kind is None:
            return None
        # Apple exposes the local temp trees via /tmp and /var aliases.
        if sys.platform == "darwin" and path.parts[1] in ("tmp", "var"):
            path = Path("/private", *path.parts[1:])
        data = _read(path)
        if ((kind == "png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
                or (kind == "jpeg" and data.startswith(b"\xff\xd8\xff"))
                or (kind == "webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP")):
            return "data:image/" + kind + ";base64," + b64encode(data).decode("ascii")
    except Exception:
        # Bad markup, filesystem races and native ACL failures affect this image only.
        return None
    return None
