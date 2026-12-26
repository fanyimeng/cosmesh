"""Private room files. Installed clients share CosMesh's native lock and ACL checks."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import stat
import tempfile

from .. import _fcntl as locks, _platform as client
from ..store import safe_path

WINDOWS = client.WINDOWS


def checked(path):
    return safe_path(path) if WINDOWS else path


def directory(path, create=False):
    path = checked(path)
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("请使用本机目录，不能使用符号链接。")
    if WINDOWS:
        if not client.private_path(path, info):
            raise ValueError("请使用当前 Windows 用户的私有 NTFS 目录。")
    elif info.st_uid != os.getuid():
        raise ValueError("请使用本人拥有的本机目录。")
    return path


def sync_directory(path):
    # The Windows CRT cannot open directories for fsync. Files are flushed
    # before each same-directory rename on both platforms.
    if not WINDOWS:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _open(path, lock=False):
    path = checked(path)
    if WINDOWS:
        return client.private_fd(path, "AUTH_DENIED", create_lock=lock)
    flags = os.O_RDWR | os.O_CREAT if lock else os.O_RDONLY
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("圆桌记录和锁需为普通文件。")
        return fd
    except BaseException:
        os.close(fd)
        raise


def reader(path):
    return os.fdopen(_open(path), "rb")


@contextmanager
def exclusive(path):
    fd = _open(path, lock=True)
    try:
        locks.flock(fd, locks.LOCK_EX)
        yield
    finally:
        os.close(fd)


@contextmanager
def temporary(folder):
    """Staging handle must close before a Windows rename or cleanup."""
    fd, name = tempfile.mkstemp(dir=directory(folder), prefix=".writing-")
    try:
        with os.fdopen(fd, "w+b") as output:
            if WINDOWS:
                from .._win_private import trusted_fd
                if not trusted_fd(fd):
                    raise ValueError("圆桌临时文件的 Windows 权限不符合私有目录要求。")
            yield Path(name), output
    finally:
        Path(name).unlink(missing_ok=True)


def publish(tmp, target, *, replace=False):
    target = checked(target)
    if replace:
        client.replace_managed_file(tmp, target)
    elif WINDOWS:
        os.rename(tmp, target)  # Windows rename refuses to overwrite.
    else:
        os.link(tmp, target)


def archive_file(archive, path, root):
    name = path.relative_to(root).as_posix()
    if WINDOWS:
        with reader(path) as source, archive.open(name, "w") as member:
            shutil.copyfileobj(source, member)
    else:
        if path.is_symlink() or not path.is_file():
            raise ValueError("归档时发现异常文件，请核对旧桌。")
        archive.write(path, name)
