"""只读 FUSE Operations：把虚拟命名空间映射成宿主目录视图。"""

from __future__ import annotations

import errno
import os
import time
from typing import Any

from mfusepy import FUSE, FuseOSError, Operations

from ..errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsError,
    InfFsInvalidPathError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsPermissionError,
    InfFsReadOnlyError,
    InfFsUnsupportedOperationError,
)
from ..filesystem.protocol import FileHandle, FileKind, OpenMode, ReadableFileSystem
from ..path import StandardPath
from ._inode import inode_for
from ._metadata import readonly_attrs

__all__ = ['mount_readonly_impl']


def _errno_for(exc: InfFsError) -> int:
    if isinstance(exc, (InfFsNotFoundError, InfFsMountNotFoundError)):
        return errno.ENOENT
    if isinstance(exc, InfFsNotADirectoryError):
        return errno.ENOTDIR
    if isinstance(exc, InfFsIsADirectoryError):
        return errno.EISDIR
    if isinstance(exc, InfFsAlreadyExistsError):
        return errno.EEXIST
    if isinstance(exc, InfFsDirectoryNotEmptyError):
        return errno.ENOTEMPTY
    if isinstance(exc, InfFsPermissionError):
        return errno.EACCES
    if isinstance(exc, InfFsReadOnlyError):
        return errno.EROFS
    if isinstance(exc, InfFsUnsupportedOperationError):
        return errno.ENOTSUP
    if isinstance(exc, InfFsInvalidPathError):
        return errno.EINVAL
    if isinstance(exc, (InfFsIOError, InfFsMountConflictError)):
        return errno.EIO
    return errno.EIO


class ReadOnlyOperations(Operations):
    """单写者假设下的只读 FUSE 视图；内核与回调双重拒绝写操作。"""

    use_ns = True

    def __init__(self, fs: ReadableFileSystem) -> None:
        super().__init__()
        self._fs = fs
        self._handles: dict[int, FileHandle] = {}
        self._next_handle = 1
        self._fallback_mtime_ns = time.time_ns()

    @staticmethod
    def _path(path: str | None) -> StandardPath:
        if not path or not path.startswith('/') or '\x00' in path:
            raise FuseOSError(errno.EINVAL)
        return StandardPath(path)

    def _new_handle(self, handle: FileHandle) -> int:
        fh = self._next_handle
        self._next_handle += 1
        self._handles[fh] = handle
        return fh

    def getattr(self, path: str, fh: int | None = None) -> dict[str, Any]:
        vpath = self._path(path)
        try:
            if fh and fh in self._handles:
                info = self._handles[fh].stat()
            else:
                info = self._fs.stat(vpath)
            return readonly_attrs(info, inode_for(vpath), fallback_mtime_ns=self._fallback_mtime_ns)
        except InfFsError as exc:
            raise FuseOSError(_errno_for(exc)) from exc
        except ValueError as exc:
            raise FuseOSError(errno.EBADF) from exc

    def readdir(self, path: str, fh: int) -> list[str]:
        vpath = self._path(path)
        try:
            names = [info.name for info in self._fs.iterdir(vpath)]
        except InfFsError as exc:
            raise FuseOSError(_errno_for(exc)) from exc
        return ['.', '..', *names]

    def open(self, path: str, flags: int) -> int:
        if (flags & os.O_ACCMODE) != os.O_RDONLY or flags & (os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            raise FuseOSError(errno.EROFS)
        vpath = self._path(path)
        try:
            handle = self._fs.open(vpath, mode=OpenMode.READ)
        except InfFsError as exc:
            raise FuseOSError(_errno_for(exc)) from exc
        return self._new_handle(handle)

    def read(self, path: str, size: int, offset: int, fh: int) -> bytes:
        handle = self._handles.get(fh)
        if handle is None:
            raise FuseOSError(errno.EBADF)
        try:
            handle.seek(offset)
            return handle.read(size)
        except ValueError as exc:
            raise FuseOSError(errno.EBADF) from exc
        except InfFsError as exc:
            raise FuseOSError(_errno_for(exc)) from exc

    def release(self, path: str, fh: int) -> int:
        handle = self._handles.pop(fh, None)
        if handle is not None:
            handle.close()
        return 0

    def access(self, path: str, amode: int) -> int:
        if amode & os.W_OK:
            raise FuseOSError(errno.EROFS)
        vpath = self._path(path)
        try:
            info = self._fs.stat(vpath)
        except InfFsError as exc:
            raise FuseOSError(_errno_for(exc)) from exc
        if amode & os.X_OK and info.kind is not FileKind.DIRECTORY:
            raise FuseOSError(errno.EACCES)
        return 0

    def statfs(self, path: str) -> dict[str, int]:
        self._path(path)
        return {
            'f_bsize': 4096,
            'f_frsize': 4096,
            'f_blocks': 0,
            'f_bfree': 0,
            'f_bavail': 0,
            'f_files': 0,
            'f_ffree': 0,
            'f_favail': 0,
            'f_namemax': 255,
            'f_flag': os.ST_RDONLY if hasattr(os, 'ST_RDONLY') else 1,
        }

    def utimens(self, path: str, times: tuple[int, int] | None = None) -> int:
        raise FuseOSError(errno.EROFS)

    def destroy(self, path: str) -> None:
        for handle in self._handles.values():
            handle.close()
        self._handles.clear()


def mount_readonly_impl(
    fs: ReadableFileSystem,
    mountpoint: str,
    *,
    foreground: bool = True,
    allow_other: bool = False,
    debug: bool = False,
    single_threaded: bool = True,
) -> None:
    options: dict[str, Any] = {'ro': True, 'fsname': 'infinity-filesystem'}
    if allow_other:
        options['allow_other'] = True
    FUSE(
        ReadOnlyOperations(fs),
        mountpoint,
        foreground=foreground,
        debug=debug,
        nothreads=single_threaded,
        **options,
    )
