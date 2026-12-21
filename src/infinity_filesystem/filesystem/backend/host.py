"""宿主目录后端：真实 POSIX 语义（fd 绑定、权限校验与 fsync）。"""

from __future__ import annotations

import errno
import io
import os
import stat as stat_module
import tempfile
from collections.abc import Buffer, Iterator
from inspect import Traceback
from pathlib import Path
from typing import TypeForm, cast

from ...environment import host_names, is_windows
from ...errors import (
    InfFsAccessError,
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsError,
    InfFsInvalidPathError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsPathError,
    InfFsPathEscapeError,
    InfFsPermissionError,
)
from ...path import StandardPath
from ..capabilities import (
    AclReadCapability,
    AclWriteCapability,
    ClockKind,
    DirectoryEntry,
    FileInfo,
    FileKind,
    MtimeInfo,
    NameSemantics,
    PosixModeReadCapability,
    PosixModeReadHandler,
    PosixModeWriteCapability,
    PosixModeWriteHandler,
    ReadableDirectoryCapability,
    ReadableDirectoryHandler,
    ReadableFileCapability,
    ReadableFileHandler,
    SeekableFileCapability,
    SeekableFileHandler,
    StatCapability,
    StatHandler,
    SyncCapability,
    SyncHandler,
    TruncateFileCapability,
    TruncateFileHandler,
    WritableDirectoryCapability,
    WritableDirectoryHandler,
    WritableFileCapability,
    WritableFileHandler,
)
from ..protocol import Absent, Capability, File, Resolved, Unknown, Unsupported

__all__ = ['HostDirectory']


def _map_os_error(exc: OSError, path: StandardPath) -> InfFsError:
    if isinstance(exc, FileNotFoundError):
        return InfFsNotFoundError(str(exc), path=path)
    if isinstance(exc, FileExistsError):
        return InfFsAlreadyExistsError(str(exc), path=path)
    if isinstance(exc, IsADirectoryError):
        return InfFsIsADirectoryError(str(exc), path=path)
    if isinstance(exc, NotADirectoryError):
        return InfFsNotADirectoryError(str(exc), path=path)
    if isinstance(exc, PermissionError):
        return InfFsPermissionError(str(exc), path=path)
    if exc.errno == errno.ENOTEMPTY:
        return InfFsDirectoryNotEmptyError(str(exc), path=path)
    return InfFsIOError(str(exc), path=path)


def _kind_from_mode(mode: int) -> FileKind:
    if stat_module.S_ISDIR(mode):
        return FileKind.DIRECTORY
    if stat_module.S_ISREG(mode):
        return FileKind.FILE
    return FileKind.OTHER


def _scandir_kind(item: os.DirEntry[str]) -> FileKind:
    try:
        if item.is_dir(follow_symlinks=True):
            return FileKind.DIRECTORY
        if item.is_file(follow_symlinks=True):
            return FileKind.FILE
    except OSError:
        return FileKind.OTHER
    return FileKind.OTHER


def _require_access(native: Path, mode: int, path: StandardPath) -> None:
    if not os.access(native, mode):
        raise InfFsPermissionError('权限不足', path=path)


class _HostFile:
    """一次解析得到的 file 对象：携带共享 ``f_pos`` 与打开能力所需的路径。"""

    __slots__ = ('_is_dir', '_names', '_native', '_path', 'f_pos')

    def __init__(
        self,
        names: NameSemantics,
        path: StandardPath,
        native: Path,
        is_dir: bool,
    ) -> None:
        self._names = names
        self._path = path
        self._native = native
        self._is_dir = is_dir
        self.f_pos = 0

    @property
    def native(self) -> Path:
        return self._native

    @property
    def path(self) -> StandardPath:
        return self._path

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        cap = cast(type[Capability], capability)
        if cap is AclReadCapability or cap is AclWriteCapability:
            return Unsupported
        if cap is PosixModeReadCapability:
            if is_windows():
                return Unsupported
            return cast(CapabilityType, _HostPosixModeReadCapability(self._path, self._native))
        if cap is PosixModeWriteCapability:
            if is_windows():
                return Unsupported
            return cast(CapabilityType, _HostPosixModeWriteCapability(self._path, self._native))
        if cap is StatCapability:
            return cast(CapabilityType, _HostStatCapability(self._path, self._native))
        if cap is SyncCapability:
            if is_windows() and self._is_dir:
                return Unsupported
            return cast(CapabilityType, _HostSyncCapability(self._path, self._native))
        if cap is ReadableFileCapability:
            if self._is_dir:
                raise InfFsIsADirectoryError('目标路径是目录', path=self._path)
            _require_access(self._native, os.R_OK, self._path)
            return cast(CapabilityType, _HostReadableFileCapability(self))
        if cap is WritableFileCapability:
            if self._is_dir:
                raise InfFsIsADirectoryError('目标路径是目录', path=self._path)
            _require_access(self._native, os.W_OK, self._path)
            return cast(CapabilityType, _HostWritableFileCapability(self))
        if cap is SeekableFileCapability:
            if self._is_dir:
                raise InfFsIsADirectoryError('目标路径是目录', path=self._path)
            return cast(CapabilityType, _HostSeekableFileCapability(self))
        if cap is TruncateFileCapability:
            if self._is_dir:
                raise InfFsIsADirectoryError('目标路径是目录', path=self._path)
            _require_access(self._native, os.W_OK, self._path)
            return cast(CapabilityType, _HostTruncateFileCapability(self))
        if cap is ReadableDirectoryCapability:
            if not self._is_dir:
                raise InfFsNotADirectoryError('目标路径不是目录', path=self._path)
            return cast(CapabilityType, _HostReadableDirectoryCapability(self._names, self._path, self._native))
        if cap is WritableDirectoryCapability:
            if not self._is_dir:
                raise InfFsNotADirectoryError('目标路径不是目录', path=self._path)
            _require_access(self._native, os.W_OK, self._path)
            return cast(CapabilityType, _HostWritableDirectoryCapability(self._names, self._path, self._native))
        return Unknown


class _HostReadableHandler:
    def __init__(self, root: _HostFile, handle: io.BufferedReader) -> None:
        self._root = root
        self._handle = handle

    def readinto(self, buffer: Buffer) -> int:
        view = memoryview(buffer).cast('B')
        self._handle.seek(self._root.f_pos)
        count = self._handle.readinto(view)
        self._root.f_pos += count
        return count

    def close(self) -> None:
        self._handle.close()


class _HostReadableFileCapability(ReadableFileCapability):
    def __init__(self, root: _HostFile) -> None:
        self._root = root
        self._handler: _HostReadableHandler | None = None

    @property
    def root(self) -> File:
        return self._root

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> ReadableFileHandler:
        try:
            handle = open(self._root.native, 'rb')
        except OSError as exc:
            raise _map_os_error(exc, self._root.path) from exc
        handler = _HostReadableHandler(self._root, handle)
        self._handler = handler
        return handler

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        if self._handler is not None:
            self._handler.close()


class _HostWritableHandler:
    def __init__(self, root: _HostFile, handle: io.FileIO) -> None:
        self._root = root
        self._handle = handle

    def write(self, data: Buffer) -> int:
        payload = bytes(data)
        self._handle.seek(self._root.f_pos)
        total = 0
        while total < len(payload):
            total += self._handle.write(payload[total:])
        self._root.f_pos += total
        return total

    def append(self, data: Buffer) -> int:
        payload = bytes(data)
        self._handle.seek(0, os.SEEK_END)
        total = 0
        while total < len(payload):
            total += self._handle.write(payload[total:])
        self._root.f_pos = self._handle.tell()
        return total

    def close(self) -> None:
        self._handle.close()


class _HostWritableFileCapability(WritableFileCapability):
    def __init__(self, root: _HostFile) -> None:
        self._root = root
        self._handler: _HostWritableHandler | None = None

    @property
    def root(self) -> File:
        return self._root

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> WritableFileHandler:
        try:
            descriptor = os.open(self._root.native, os.O_WRONLY)
            handle = io.FileIO(descriptor, mode='wb', closefd=True)
        except OSError as exc:
            raise _map_os_error(exc, self._root.path) from exc
        handler = _HostWritableHandler(self._root, handle)
        self._handler = handler
        return handler

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        if self._handler is not None:
            self._handler.close()


class _HostSeekableFileCapability(SeekableFileCapability):
    def __init__(self, root: _HostFile) -> None:
        self._root = root

    @property
    def root(self) -> File:
        return self._root

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> SeekableFileHandler:
        return self

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        return None

    def seek(self, offset: int, whence: int) -> int:
        if whence == os.SEEK_SET:
            position = offset
        elif whence == os.SEEK_CUR:
            position = self._root.f_pos + offset
        elif whence == os.SEEK_END:
            try:
                size = os.stat(self._root.native).st_size
            except OSError as exc:
                raise _map_os_error(exc, self._root.path) from exc
            position = size + offset
        else:
            raise ValueError(f'非法的 whence：{whence}')
        if position < 0:
            raise ValueError('负的定位偏移')
        self._root.f_pos = position
        return position

    def tell(self) -> int:
        return self._root.f_pos


class _HostTruncateHandler:
    def __init__(self, path: StandardPath, descriptor: int) -> None:
        self._path = path
        self._descriptor: int | None = descriptor

    def truncate(self, size: int) -> None:
        if size < 0:
            raise ValueError('截断大小不能为负')
        descriptor = self._descriptor
        if descriptor is None:
            raise ValueError('truncate 已关闭')
        try:
            os.ftruncate(descriptor, size)
        except OSError as exc:
            raise _map_os_error(exc, self._path) from exc

    def close(self) -> None:
        descriptor = self._descriptor
        if descriptor is not None:
            self._descriptor = None
            os.close(descriptor)


class _HostTruncateFileCapability(TruncateFileCapability):
    def __init__(self, root: _HostFile) -> None:
        self._root = root
        self._handler: _HostTruncateHandler | None = None

    @property
    def root(self) -> File:
        return self._root

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> TruncateFileHandler:
        try:
            descriptor = os.open(self._root.native, os.O_WRONLY)
        except OSError as exc:
            raise _map_os_error(exc, self._root.path) from exc
        handler = _HostTruncateHandler(self._root.path, descriptor)
        self._handler = handler
        return handler

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        if self._handler is not None:
            self._handler.close()


class _HostReadableDirectoryCapability(ReadableDirectoryCapability):
    def __init__(self, names: NameSemantics, path: StandardPath, native: Path) -> None:
        self._names = names
        self._path = path
        self._native = native

    @property
    def names(self) -> NameSemantics:
        return self._names

    def __enter__(self) -> ReadableDirectoryHandler:
        return self

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        return None

    def entries(self) -> Iterator[DirectoryEntry]:
        try:
            with os.scandir(self._native) as iterator:
                entries = [DirectoryEntry(name=item.name, kind=_scandir_kind(item)) for item in iterator]
        except OSError as exc:
            raise _map_os_error(exc, self._path) from exc
        entries.sort(key=lambda entry: entry.name)
        return iter(entries)


class _HostWritableDirectoryCapability(WritableDirectoryCapability):
    def __init__(self, names: NameSemantics, path: StandardPath, native: Path) -> None:
        self._names = names
        self._path = path
        self._native = native

    @property
    def names(self) -> NameSemantics:
        return self._names

    @property
    def create_exclusive(self) -> bool:
        return True

    def __enter__(self) -> WritableDirectoryHandler:
        return self

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        return None

    def _child(self, name: str) -> Path:
        try:
            self._names.validate(name)
        except InfFsInvalidPathError as exc:
            raise exc.with_path(self._path / name) from None
        return self._native / name

    def create(self, name: str, data: bytes) -> None:
        target = self._child(name)
        if target.exists():
            raise InfFsAlreadyExistsError('条目已存在', path=self._path / name)
        try:
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except OSError as exc:
            raise _map_os_error(exc, self._path / name) from exc
        try:
            payload = bytes(data)
            offset = 0
            while offset < len(payload):
                offset += os.write(descriptor, payload[offset:])
        except OSError as exc:
            raise _map_os_error(exc, self._path / name) from exc
        finally:
            os.close(descriptor)

    def replace(self, name: str, data: bytes) -> None:
        target = self._child(name)
        if target.is_dir():
            raise InfFsIsADirectoryError('目标路径是目录', path=self._path / name)
        temp_name: str | None = None
        try:
            descriptor, temp_name = tempfile.mkstemp(dir=self._native, prefix='.infinity-fs-replace-')
            try:
                payload = bytes(data)
                offset = 0
                while offset < len(payload):
                    offset += os.write(descriptor, payload[offset:])
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            os.replace(temp_name, target)
            temp_name = None
        except OSError as exc:
            raise _map_os_error(exc, self._path / name) from exc
        finally:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass

    def unlink(self, name: str) -> None:
        target = self._child(name)
        if target.is_dir() and not target.is_symlink():
            raise InfFsIsADirectoryError('目标路径是目录', path=self._path / name)
        try:
            os.unlink(target)
        except OSError as exc:
            raise _map_os_error(exc, self._path / name) from exc

    def mkdir(self, name: str) -> None:
        target = self._child(name)
        try:
            os.mkdir(target)
        except OSError as exc:
            raise _map_os_error(exc, self._path / name) from exc

    def rmdir(self, name: str) -> None:
        target = self._child(name)
        if target.exists() and not target.is_dir():
            raise InfFsNotADirectoryError('目标路径不是目录', path=self._path / name)
        try:
            os.rmdir(target)
        except OSError as exc:
            raise _map_os_error(exc, self._path / name) from exc

    def rename(self, old: str, new: str) -> None:
        source = self._child(old)
        target = self._child(new)
        try:
            os.replace(source, target)
        except OSError as exc:
            raise _map_os_error(exc, self._path / old) from exc


class _HostStatCapability(StatCapability):
    def __init__(self, path: StandardPath, native: Path) -> None:
        self._path = path
        self._native = native

    @property
    def mtime(self) -> MtimeInfo | None:
        return MtimeInfo(clock=ClockKind.WALL)

    def __enter__(self) -> StatHandler:
        return self

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        return None

    def stat(self) -> FileInfo:
        try:
            info = os.stat(self._native)
        except OSError as exc:
            raise _map_os_error(exc, self._path) from exc
        size = info.st_size if stat_module.S_ISREG(info.st_mode) else None
        return FileInfo(
            name=self._path.name,
            kind=_kind_from_mode(info.st_mode),
            size=size,
            mtime_ns=info.st_mtime_ns,
        )


class _HostSyncCapability(SyncCapability):
    def __init__(self, path: StandardPath, native: Path) -> None:
        self._path = path
        self._native = native
        self._descriptor: int | None = None

    def __enter__(self) -> SyncHandler:
        try:
            if is_windows():
                # Windows 的 FlushFileBuffers 需要写句柄，只读句柄 fsync 会报 EBADF
                try:
                    descriptor = os.open(self._native, os.O_RDWR)
                except PermissionError:
                    descriptor = os.open(self._native, os.O_WRONLY)
            else:
                try:
                    descriptor = os.open(self._native, os.O_RDONLY)
                except PermissionError:
                    descriptor = os.open(self._native, os.O_WRONLY)
        except OSError as exc:
            raise _map_os_error(exc, self._path) from exc
        self._descriptor = descriptor
        return self

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        self.close()

    def sync(self) -> None:
        descriptor = self._descriptor
        if descriptor is None:
            raise ValueError('sync 已关闭')
        try:
            os.fsync(descriptor)
        except OSError as exc:
            raise _map_os_error(exc, self._path) from exc

    def close(self) -> None:
        descriptor = self._descriptor
        if descriptor is not None:
            self._descriptor = None
            os.close(descriptor)


class _HostPosixModeReadCapability(PosixModeReadCapability):
    def __init__(self, path: StandardPath, native: Path) -> None:
        self._path = path
        self._native = native

    def __enter__(self) -> PosixModeReadHandler:
        return self

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        return None

    def read_mode(self) -> int:
        try:
            return os.stat(self._native).st_mode & 0o7777
        except OSError as exc:
            raise _map_os_error(exc, self._path) from exc


class _HostPosixModeWriteCapability(PosixModeWriteCapability):
    def __init__(self, path: StandardPath, native: Path) -> None:
        self._path = path
        self._native = native

    def __enter__(self) -> PosixModeWriteHandler:
        return self

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        return None

    def chmod(self, mode: int) -> None:
        try:
            os.chmod(self._native, mode)
        except OSError as exc:
            raise _map_os_error(exc, self._path) from exc


class HostDirectory:
    """把宿主目录暴露为文件系统后端；所有路径收容在 ``root`` 内。"""

    __slots__ = ('_names', '_root')

    def __init__(self, root: Path | str) -> None:
        resolved = Path(root).resolve()
        if not resolved.is_dir():
            raise InfFsNotFoundError('宿主根不是目录', path=StandardPath.from_native(resolved))
        self._root = resolved
        self._names = host_names(resolved)

    def _validate(self, path: StandardPath) -> None:
        if not path.is_absolute():
            raise InfFsInvalidPathError('宿主后端只接受绝对路径', path=path)
        if '..' in path.parts:
            raise InfFsInvalidPathError('后端不接受 .. 分量', path=path)

    def _native(self, path: StandardPath) -> Path:
        self._validate(path)
        candidate = self._root.joinpath(*path.parts[1:])
        try:
            resolved = candidate.resolve(strict=False)
        except OSError as exc:
            raise _map_os_error(exc, path) from exc
        if not resolved.is_relative_to(self._root):
            raise InfFsPathEscapeError('路径解析越出后端根', path=path)
        return candidate

    def _has_file_prefix(self, path: StandardPath) -> bool:
        current = self._root
        for part in path.parts[1:-1]:
            current = current / part
            if current.exists() and not current.is_dir():
                return True
        return False

    def resolve(self, path: StandardPath) -> Resolved:
        try:
            native = self._native(path)
            info = os.stat(native)
        except (InfFsPathError, InfFsAccessError) as exc:
            return Absent(exc)
        except OSError as exc:
            if isinstance(exc, FileNotFoundError) and self._has_file_prefix(path):
                return Absent(InfFsNotADirectoryError('路径分量不是目录', path=path))
            error = _map_os_error(exc, path)
            if isinstance(error, InfFsPathError | InfFsAccessError):
                return Absent(error)
            raise error from exc
        return _HostFile(self._names, path, native, stat_module.S_ISDIR(info.st_mode))
