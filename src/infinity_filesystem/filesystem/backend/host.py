"""宿主目录后端：读写真实目录，所有操作收容在根内。"""

from __future__ import annotations

import errno
import io
import os
import stat as stat_module
import sys
from collections.abc import Buffer, Callable, Iterator
from pathlib import Path
from typing import TypeVar

from ...errors import (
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
from ...path import StandardPath
from ..capabilities import (
    AppendCapability,
    AtomicityCapability,
    CapabilityAwareMixin,
    CaseSensitivity,
    CaseSensitivityCapability,
    ClockKind,
    MtimeCapability,
    RandomWriteCapability,
    Support,
    SymlinkCapability,
    WritableCapability,
    XattrCapability,
    capability,
)
from ..protocol import FileHandle, FileInfo, FileKind, OpenMode, split_backend_path, validate_open_mode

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


def _host_open_flags(mode: OpenMode) -> int:
    if mode & OpenMode.READ and mode & OpenMode.WRITE:
        flags = os.O_RDWR
    elif mode & OpenMode.WRITE:
        flags = os.O_WRONLY
    else:
        flags = os.O_RDONLY
    if mode & OpenMode.CREATE:
        flags |= os.O_CREAT
    if mode & OpenMode.EXCLUSIVE:
        flags |= os.O_EXCL
    if mode & OpenMode.TRUNCATE:
        flags |= os.O_TRUNC
    if mode & OpenMode.APPEND:
        flags |= os.O_APPEND
    return flags | getattr(os, 'O_BINARY', 0)


class _HostHandle(FileHandle):
    """宿主文件句柄；能力由打开模式决定，底层仍是标准二进制文件对象。"""

    __slots__ = ('_file', '_mode', '_name')

    def __init__(self, file: io.FileIO, name: str, mode: OpenMode) -> None:
        super().__init__()
        self._file = file
        self._name = name
        self._mode = mode

    def _ensure_readable(self) -> None:
        if self.closed:
            raise ValueError('I/O operation on closed file')
        if not self.readable():
            raise io.UnsupportedOperation('not readable')

    def _ensure_writable(self) -> None:
        if self.closed:
            raise ValueError('I/O operation on closed file')
        if not self.writable():
            raise io.UnsupportedOperation('not writable')

    def readable(self) -> bool:
        return bool(self._mode & OpenMode.READ)

    def writable(self) -> bool:
        return bool(self._mode & OpenMode.WRITE)

    def seekable(self) -> bool:
        return self._file.seekable()

    def fileno(self) -> int:
        return self._file.fileno()

    def read(self, size: int = -1) -> bytes:
        self._ensure_readable()
        return self._file.read(size)

    def readinto(self, buffer: Buffer) -> int:
        self._ensure_readable()
        return self._file.readinto(buffer) or 0

    def write(self, data: Buffer) -> int:
        self._ensure_writable()
        return self._file.write(data)

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        return self._file.seek(offset, whence)

    def tell(self) -> int:
        return self._file.tell()

    def truncate(self, size: int | None = None) -> int:
        self._ensure_writable()
        return self._file.truncate(size)

    def flush(self) -> None:
        if not self.closed:
            self._file.flush()

    def stat(self) -> FileInfo:
        if self.closed:
            raise ValueError('I/O operation on closed file')
        result = os.fstat(self._file.fileno())
        if stat_module.S_ISDIR(result.st_mode):
            return FileInfo(name=self._name, kind=FileKind.DIRECTORY, size=None, mtime_ns=result.st_mtime_ns)
        if stat_module.S_ISREG(result.st_mode):
            return FileInfo(name=self._name, kind=FileKind.FILE, size=result.st_size, mtime_ns=result.st_mtime_ns)
        return FileInfo(name=self._name, kind=FileKind.OTHER, size=None, mtime_ns=result.st_mtime_ns)

    def close(self) -> None:
        if self.closed:
            return
        try:
            super().close()
        finally:
            self._file.close()


class HostDirectory(CapabilityAwareMixin):
    """宿主目录读写后端。

    符号链接由后端内部解析，对外只暴露普通文件/目录；解析结果必须仍在根目录内，
    悬空或越界的链接从视图中省略。**不是安全边界**，只防误操作与路径逃逸。

    ``root`` 只接受 :class:`StandardPath`，原生路径需先
    :meth:`StandardPath.from_native`。
    ``case_sensitive`` 隨宿主：Windows 上不区分大小写，其余平台按区分处理
    （不探测文件系统挂载参数；macOS 默认卷为不区分时的策略与 whiteout 需自行核实）。
    """

    __slots__ = ('_root',)

    case_sensitive = os.name != 'nt'

    def __init__(self, root: StandardPath) -> None:
        native = root.to_native()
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

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle:
        validate_open_mode(mode)
        resolved = self._resolve(path, must_exist=False)
        flags = _host_open_flags(mode)

        def _open() -> io.FileIO:
            fd = os.open(resolved, flags, 0o666)
            return os.fdopen(fd, 'rb+', buffering=0)

        file = self._call(path, _open)
        return _HostHandle(file, path.name, mode)

    @capability
    def _case_sensitivity(self, path: StandardPath) -> CaseSensitivityCapability:
        if os.name == 'nt':
            return CaseSensitivityCapability(CaseSensitivity.INSENSITIVE)
        # APFS/HFS+ 的默认卷区分大小写与否随卷而定；不探测挂载参数时只能报告未知。
        if sys.platform == 'darwin':
            return CaseSensitivityCapability(CaseSensitivity.UNKNOWN)
        return CaseSensitivityCapability(CaseSensitivity.SENSITIVE)

    @capability
    def _writable(self, path: StandardPath) -> WritableCapability:
        return WritableCapability(Support.YES)

    @capability
    def _random_write(self, path: StandardPath) -> RandomWriteCapability:
        return RandomWriteCapability(Support.YES)

    @capability
    def _append(self, path: StandardPath) -> AppendCapability:
        return AppendCapability(Support.YES)

    @capability
    def _atomicity(self, path: StandardPath) -> AtomicityCapability:
        return AtomicityCapability(Support.NO, Support.NO, Support.YES)

    @capability
    def _symlink(self, path: StandardPath) -> SymlinkCapability:
        return SymlinkCapability(Support.NO)

    @capability
    def _xattr(self, path: StandardPath) -> XattrCapability:
        return XattrCapability(Support.NO)

    @capability
    def _mtime(self, path: StandardPath) -> MtimeCapability:
        return MtimeCapability(Support.YES, ClockKind.WALL, settable=Support.NO)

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
