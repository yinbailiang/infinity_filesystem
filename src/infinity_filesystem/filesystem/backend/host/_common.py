"""宿主后端的平台无关部分：错误映射、节点抽象与能力包装。"""

from __future__ import annotations

import errno
import os
import stat as stat_module
from abc import ABC, abstractmethod
from collections.abc import Buffer, Generator, Iterator
from contextlib import contextmanager
from types import TracebackType
from typing import Protocol, TypeForm, cast

from ....errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsError,
    InfFsInvalidPathError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsPermissionError,
)
from ....path import StandardPath
from ...capabilities import (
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
from ...protocol import Capability, Unknown, Unsupported


def map_os_error(exc: OSError, path: StandardPath) -> InfFsError:
    if isinstance(exc, FileNotFoundError):
        return InfFsNotFoundError(str(exc), path=path)
    if isinstance(exc, FileExistsError):
        return InfFsAlreadyExistsError(str(exc), path=path)
    if isinstance(exc, IsADirectoryError) or exc.errno == errno.EISDIR:
        return InfFsIsADirectoryError(str(exc), path=path)
    if isinstance(exc, NotADirectoryError) or exc.errno == errno.ENOTDIR:
        return InfFsNotADirectoryError(str(exc), path=path)
    if isinstance(exc, PermissionError):
        return InfFsPermissionError(str(exc), path=path)
    if exc.errno == errno.ENOTEMPTY:
        return InfFsDirectoryNotEmptyError(str(exc), path=path)
    return InfFsIOError(str(exc), path=path)


@contextmanager
def map_os_errors(path: StandardPath) -> Generator[None]:
    try:
        yield
    except OSError as exc:
        raise map_os_error(exc, path) from exc


def kind_from_mode(mode: int) -> FileKind:
    if stat_module.S_ISDIR(mode):
        return FileKind.DIRECTORY
    if stat_module.S_ISREG(mode):
        return FileKind.FILE
    return FileKind.OTHER


def scandir_kind(item: os.DirEntry[str]) -> FileKind:
    try:
        if item.is_dir(follow_symlinks=True):
            return FileKind.DIRECTORY
        if item.is_file(follow_symlinks=True):
            return FileKind.FILE
    except OSError:
        return FileKind.OTHER
    return FileKind.OTHER


class _HandlerState:
    __slots__ = ('closed',)

    def __init__(self) -> None:
        self.closed = False


class _ReadDriver(Protocol):
    def read_into(self, buffer: Buffer) -> int: ...

    def close(self) -> None: ...


class _WriteDriver(Protocol):
    def write(self, data: bytes, append: bool) -> int: ...

    def close(self) -> None: ...


class _TruncateDriver(Protocol):
    def truncate(self, size: int) -> None: ...

    def close(self) -> None: ...


class _SyncDriver(Protocol):
    def sync(self) -> None: ...

    def close(self) -> None: ...


class HostNode(ABC):
    """平台节点：路径元数据 + 平台无关的能力探测，平台子类实现底层操作。"""

    __slots__ = (
        'can_read',
        'can_write',
        'canonical_path',
        'f_pos',
        'is_dir',
        'mtime_resolution_ns',
        'names',
        'path',
        'supports_posix_mode',
        'supports_sync',
    )

    def __init__(
        self,
        path: StandardPath,
        canonical_path: StandardPath,
        names: NameSemantics,
        *,
        is_dir: bool,
        can_read: bool,
        can_write: bool,
        mtime_resolution_ns: int | None,
        supports_posix_mode: bool,
        supports_sync: bool,
    ) -> None:
        self.path = path
        self.canonical_path = canonical_path
        self.names = names
        self.f_pos = 0
        self.is_dir = is_dir
        self.can_read = can_read
        self.can_write = can_write
        self.mtime_resolution_ns = mtime_resolution_ns
        self.supports_posix_mode = supports_posix_mode
        self.supports_sync = supports_sync

    @property
    def name_semantics(self) -> NameSemantics:
        return self.names

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        cap = cast(type[Capability], capability)
        if cap is AclReadCapability or cap is AclWriteCapability:
            return Unsupported
        if cap is PosixModeReadCapability:
            if not self.supports_posix_mode:
                return Unsupported
            return cast(CapabilityType, _HostPosixModeReadCapability(self))
        if cap is PosixModeWriteCapability:
            if not self.supports_posix_mode:
                return Unsupported
            return cast(CapabilityType, _HostPosixModeWriteCapability(self))
        if cap is StatCapability:
            return cast(CapabilityType, _HostStatCapability(self))
        if cap is SyncCapability:
            if not self.supports_sync:
                return Unsupported
            return cast(CapabilityType, _HostSyncCapability(self))
        if cap is ReadableFileCapability:
            if self.is_dir or not self.can_read:
                return Unsupported
            return cast(CapabilityType, _HostReadableFileCapability(self))
        if cap is WritableFileCapability:
            if self.is_dir or not self.can_write:
                return Unsupported
            return cast(CapabilityType, _HostWritableFileCapability(self))
        if cap is SeekableFileCapability:
            if self.is_dir:
                return Unsupported
            return cast(CapabilityType, _HostSeekableFileCapability(self))
        if cap is TruncateFileCapability:
            if self.is_dir or not self.can_write:
                return Unsupported
            return cast(CapabilityType, _HostTruncateFileCapability(self))
        if cap is ReadableDirectoryCapability:
            if not self.is_dir or not self.can_read:
                return Unsupported
            return cast(CapabilityType, _HostReadableDirectoryCapability(self))
        if cap is WritableDirectoryCapability:
            if not self.is_dir or not self.can_write:
                return Unsupported
            return cast(CapabilityType, _HostWritableDirectoryCapability(self))
        return Unknown

    @abstractmethod
    def open_read(self) -> _ReadDriver: ...

    @abstractmethod
    def open_write(self) -> _WriteDriver: ...

    @abstractmethod
    def open_truncate(self) -> _TruncateDriver: ...

    @abstractmethod
    def open_sync(self) -> _SyncDriver: ...

    @abstractmethod
    def stat_result(self) -> os.stat_result: ...

    def file_size(self) -> int:
        return self.stat_result().st_size

    def stat(self) -> FileInfo:
        info = self.stat_result()
        size = info.st_size if stat_module.S_ISREG(info.st_mode) else None
        return FileInfo(
            name=self.path.name,
            kind=kind_from_mode(info.st_mode),
            size=size,
            mtime_ns=info.st_mtime_ns,
        )

    @abstractmethod
    def read_mode(self) -> int: ...

    @abstractmethod
    def chmod(self, mode: int) -> None: ...

    @abstractmethod
    def entries(self) -> tuple[DirectoryEntry, ...]: ...

    @abstractmethod
    def dir_create(self, name: str, target: StandardPath, data: bytes) -> None: ...

    @abstractmethod
    def dir_replace(self, name: str, target: StandardPath, data: bytes) -> None: ...

    @abstractmethod
    def dir_unlink(self, name: str, target: StandardPath) -> None: ...

    @abstractmethod
    def dir_mkdir(self, name: str, target: StandardPath) -> None: ...

    @abstractmethod
    def dir_rmdir(self, name: str, target: StandardPath) -> None: ...

    @abstractmethod
    def dir_rename(self, old: str, new: str, source_path: StandardPath, target_path: StandardPath) -> None: ...


class _HostReadableHandler:
    def __init__(self, state: _HandlerState, driver: _ReadDriver) -> None:
        self._state = state
        self._driver = driver

    def readinto(self, buffer: Buffer) -> int:
        if self._state.closed:
            raise ValueError('I/O operation on closed file')
        return self._driver.read_into(buffer)


class _HostReadableFileCapability(ReadableFileCapability):
    def __init__(self, root: HostNode) -> None:
        self._root = root
        self._state: _HandlerState | None = None
        self._driver: _ReadDriver | None = None

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> ReadableFileHandler:
        driver = self._root.open_read()
        state = _HandlerState()
        self._driver = driver
        self._state = state
        return _HostReadableHandler(state, driver)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        state = self._state
        self._state = None
        if state is not None:
            state.closed = True
        driver = self._driver
        self._driver = None
        if driver is not None:
            driver.close()


class _HostWritableHandler:
    def __init__(self, state: _HandlerState, driver: _WriteDriver) -> None:
        self._state = state
        self._driver = driver

    def write(self, data: Buffer) -> int:
        if self._state.closed:
            raise ValueError('I/O operation on closed file')
        return self._driver.write(bytes(data), False)

    def append(self, data: Buffer) -> int:
        if self._state.closed:
            raise ValueError('I/O operation on closed file')
        return self._driver.write(bytes(data), True)


class _HostWritableFileCapability(WritableFileCapability):
    def __init__(self, root: HostNode) -> None:
        self._root = root
        self._state: _HandlerState | None = None
        self._driver: _WriteDriver | None = None

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> WritableFileHandler:
        driver = self._root.open_write()
        state = _HandlerState()
        self._driver = driver
        self._state = state
        return _HostWritableHandler(state, driver)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        state = self._state
        self._state = None
        if state is not None:
            state.closed = True
        driver = self._driver
        self._driver = None
        if driver is not None:
            driver.close()


class _HostSeekableFileCapability(SeekableFileCapability):
    def __init__(self, root: HostNode) -> None:
        self._root = root

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> SeekableFileHandler:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def seek(self, offset: int, whence: int) -> int:
        if whence == os.SEEK_SET:
            position = offset
        elif whence == os.SEEK_CUR:
            position = self._root.f_pos + offset
        elif whence == os.SEEK_END:
            position = self._root.file_size() + offset
        else:
            raise ValueError(f'非法的 whence：{whence}')
        if position < 0:
            raise ValueError('负的定位偏移')
        self._root.f_pos = position
        return position

    def tell(self) -> int:
        return self._root.f_pos


class _HostTruncateFileCapability(TruncateFileCapability):
    def __init__(self, root: HostNode) -> None:
        self._root = root
        self._driver: _TruncateDriver | None = None

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> TruncateFileHandler:
        self._driver = self._root.open_truncate()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        driver = self._driver
        self._driver = None
        if driver is not None:
            driver.close()

    def truncate(self, size: int) -> None:
        if size < 0:
            raise ValueError('截断大小不能为负')
        driver = self._driver
        if driver is None:
            raise ValueError('truncate 未激活或已关闭')
        driver.truncate(size)


class _HostReadableDirectoryCapability(ReadableDirectoryCapability):
    def __init__(self, root: HostNode) -> None:
        self._root = root

    @property
    def names(self) -> NameSemantics:
        return self._root.names

    def __enter__(self) -> ReadableDirectoryHandler:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def entries(self) -> Iterator[DirectoryEntry]:
        return iter(tuple(sorted(self._root.entries(), key=lambda entry: entry.name)))


class _HostWritableDirectoryCapability(WritableDirectoryCapability):
    def __init__(self, root: HostNode) -> None:
        self._root = root

    @property
    def names(self) -> NameSemantics:
        return self._root.names

    @property
    def create_exclusive(self) -> bool:
        return True

    def __enter__(self) -> WritableDirectoryHandler:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def _child(self, name: str) -> StandardPath:
        try:
            self._root.names.validate(name)
        except InfFsInvalidPathError as exc:
            raise exc.with_path(self._root.path / name) from None
        return self._root.path / name

    def create(self, name: str, data: bytes) -> None:
        self._root.dir_create(name, self._child(name), data)

    def replace(self, name: str, data: bytes) -> None:
        self._root.dir_replace(name, self._child(name), data)

    def unlink(self, name: str) -> None:
        self._root.dir_unlink(name, self._child(name))

    def mkdir(self, name: str) -> None:
        self._root.dir_mkdir(name, self._child(name))

    def rmdir(self, name: str) -> None:
        self._root.dir_rmdir(name, self._child(name))

    def rename(self, old: str, new: str) -> None:
        source_path = self._child(old)
        target_path = self._child(new)
        self._root.dir_rename(old, new, source_path, target_path)


class _HostStatCapability(StatCapability):
    def __init__(self, root: HostNode) -> None:
        self._root = root

    @property
    def mtime(self) -> MtimeInfo | None:
        return MtimeInfo(clock=ClockKind.WALL, resolution_ns=self._root.mtime_resolution_ns)

    def __enter__(self) -> StatHandler:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def stat(self) -> FileInfo:
        return self._root.stat()


class _HostSyncCapability(SyncCapability):
    def __init__(self, root: HostNode) -> None:
        self._root = root
        self._driver: _SyncDriver | None = None

    def __enter__(self) -> SyncHandler:
        self._driver = self._root.open_sync()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        driver = self._driver
        self._driver = None
        if driver is not None:
            driver.close()

    def sync(self) -> None:
        driver = self._driver
        if driver is None:
            raise ValueError('sync 已关闭')
        driver.sync()


class _HostPosixModeReadCapability(PosixModeReadCapability):
    def __init__(self, root: HostNode) -> None:
        self._root = root

    def __enter__(self) -> PosixModeReadHandler:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def read_mode(self) -> int:
        return self._root.read_mode()


class _HostPosixModeWriteCapability(PosixModeWriteCapability):
    def __init__(self, root: HostNode) -> None:
        self._root = root

    def __enter__(self) -> PosixModeWriteHandler:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def chmod(self, mode: int) -> None:
        self._root.chmod(mode)
