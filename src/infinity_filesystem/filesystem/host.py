"""宿主目录后端：读写真实目录，所有操作收容在根内。"""

from __future__ import annotations

import errno
import os
import stat as stat_module
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TypeVar

from ..errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsPathEscapeError,
    InfFsPermissionError,
    InfFsUnsupportedOperationError,
)
from ..path import StandardPath, StrPath
from ._backend_paths import split_backend_path
from .protocol import FileInfo, FileKind

__all__ = ['HostDirectory']

T = TypeVar('T')


def _map_os_error(exc: OSError, path: StandardPath | None) -> InfFsError:
    message = exc.strerror or str(exc)
    if isinstance(exc, FileNotFoundError):
        return InfFsNotFoundError(message, path=path)
    if isinstance(exc, FileExistsError):
        return InfFsAlreadyExistsError(message, path=path)
    if isinstance(exc, NotADirectoryError):
        return InfFsNotADirectoryError(message, path=path)
    if isinstance(exc, IsADirectoryError):
        return InfFsIsADirectoryError(message, path=path)
    if isinstance(exc, PermissionError):
        return InfFsPermissionError(message, path=path)
    if exc.errno == errno.ENOTEMPTY:
        return InfFsDirectoryNotEmptyError(message, path=path)
    return InfFsIOError(message, path=path)


class HostDirectory:
    """宿主目录读写后端。

    符号链接由后端内部解析，对外只暴露普通文件/目录；解析结果必须仍在根目录内，
    悬空或越界的链接从视图中省略。**不是安全边界**，只防误操作与路径逃逸。

    ``case_sensitive`` 隨宿主：Windows 上不区分大小写，其余平台按区分处理
    （不探测文件系统挂载参数；macOS 默认卷为不区分时的策略与 whiteout 需自行核实）。
    """

    __slots__ = ('_root',)

    case_sensitive = os.name != 'nt'

    def __init__(self, root: StrPath) -> None:
        native = Path(root)
        try:
            if not native.exists():
                raise InfFsNotFoundError('宿主根目录不存在')
            if not native.is_dir():
                raise InfFsNotADirectoryError('宿主根不是目录')
            self._root = native.resolve(strict=True)
        except InfFsError:
            raise
        except OSError as exc:
            raise _map_os_error(exc, None) from exc

    # ---- 收容 ----

    def _contained(self, path: StandardPath, *, follow_final: bool, strict_final: bool) -> Path:
        parts = split_backend_path(path)
        parent = self._root.joinpath(*parts[:-1]) if parts else self._root
        try:
            resolved_parent = parent.resolve(strict=False)
        except OSError as exc:
            raise _map_os_error(exc, path) from exc
        if not resolved_parent.is_relative_to(self._root):
            raise InfFsPathEscapeError('路径越出宿主根', path=path)
        candidate = resolved_parent / parts[-1] if parts else self._root
        if not follow_final:
            return candidate
        try:
            resolved = candidate.resolve(strict=strict_final)
        except OSError as exc:
            raise _map_os_error(exc, path) from exc
        if not resolved.is_relative_to(self._root):
            raise InfFsPathEscapeError('路径越出宿主根', path=path)
        return resolved

    def _resolve(self, path: StandardPath, *, must_exist: bool) -> Path:
        return self._contained(path, follow_final=True, strict_final=must_exist)

    def _call(self, path: StandardPath, operation: Callable[[], T]) -> T:
        try:
            return operation()
        except InfFsError:
            raise
        except OSError as exc:
            raise _map_os_error(exc, path) from exc

    # ---- 宿主出口 ----

    def native_path(self, path: StandardPath) -> Path:
        """返回收容校验后的宿主路径；不保证目标存在。"""
        return self._resolve(path, must_exist=False)

    # ---- 协议实现 ----

    def stat(self, path: StandardPath) -> FileInfo:
        resolved = self._resolve(path, must_exist=True)
        return self._call(path, lambda: self._info(path, resolved))

    def _info(self, path: StandardPath, resolved: Path) -> FileInfo:
        result = resolved.stat()
        if stat_module.S_ISDIR(result.st_mode):
            return FileInfo(name=path.name, kind=FileKind.DIRECTORY, size=None, mtime_ns=result.st_mtime_ns)
        if stat_module.S_ISREG(result.st_mode):
            return FileInfo(name=path.name, kind=FileKind.FILE, size=result.st_size, mtime_ns=result.st_mtime_ns)
        return FileInfo(name=path.name, kind=FileKind.OTHER, size=None, mtime_ns=result.st_mtime_ns)

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        resolved = self._resolve(path, must_exist=True)
        children = self._call(path, lambda: sorted(resolved.iterdir(), key=lambda child: child.name))
        for child in children:
            info = self._child_info(path / child.name)
            if info is not None:
                yield info

    def _child_info(self, path: StandardPath) -> FileInfo | None:
        try:
            resolved = self._resolve(path, must_exist=True)
            return self._info(path, resolved)
        except (InfFsNotFoundError, InfFsPathEscapeError):
            return None
        except OSError as exc:
            raise _map_os_error(exc, path) from exc

    def read_bytes(self, path: StandardPath) -> bytes:
        resolved = self._resolve(path, must_exist=True)
        return self._call(path, resolved.read_bytes)

    def write_bytes(self, path: StandardPath, data: bytes) -> None:
        resolved = self._resolve(path, must_exist=False)
        self._call(path, lambda: resolved.write_bytes(data))

    def mkdir(self, path: StandardPath, *, parents: bool = False, exist_ok: bool = False) -> None:
        resolved = self._resolve(path, must_exist=False)
        self._call(path, lambda: resolved.mkdir(parents=parents, exist_ok=exist_ok))

    def unlink(self, path: StandardPath, *, missing_ok: bool = False) -> None:
        candidate = self._contained(path, follow_final=False, strict_final=False)
        self._call(path, lambda: candidate.unlink(missing_ok=missing_ok))

    def rmdir(self, path: StandardPath) -> None:
        parts = split_backend_path(path)
        if not parts:
            raise InfFsUnsupportedOperationError('宿主根不可删除', path=path)
        candidate = self._contained(path, follow_final=False, strict_final=False)
        self._call(path, candidate.rmdir)
