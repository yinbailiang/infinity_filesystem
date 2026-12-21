"""``openfs``：能力到标准 ``io.RawIOBase`` 的适配与 OpenMode 语义。"""

from __future__ import annotations

import enum
import io
from collections.abc import Buffer
from inspect import Traceback
from typing import Callable, TypeForm, cast

from ..errors import (
    InfFsAlreadyExistsError,
    InfFsUnknownCapabilityError,
    InfFsUnsupportedCapabilityError,
)
from ..path import StandardPath
from .capabilities import (
    ReadableFileCapability,
    ReadableFileHandler,
    SeekableFileCapability,
    SeekableFileHandler,
    SyncCapability,
    SyncHandler,
    TruncateFileCapability,
    TruncateFileHandler,
    WritableDirectoryCapability,
    WritableFileCapability,
    WritableFileHandler,
)
from .protocol import (
    Absent,
    Capability,
    CapabilityHandler,
    File,
    FileSystem,
    Unknown,
    Unsupported,
    acquire,
)

__all__ = ['FileHandle', 'OpenMode', 'openfs', 'validate_open_mode']


class OpenMode(enum.Flag):
    """打开模式位标志；组合语义与 POSIX open 标志一致。"""

    READ = enum.auto()
    WRITE = enum.auto()
    CREATE = enum.auto()
    TRUNCATE = enum.auto()
    APPEND = enum.auto()
    EXCLUSIVE = enum.auto()

    READ_WRITE = READ | WRITE
    WRITE_TRUNCATE = WRITE | CREATE | TRUNCATE
    APPEND_CREATE = WRITE | CREATE | APPEND


def validate_open_mode(mode: object) -> None:
    """校验模式组合；非法组合抛 :class:`ValueError`。"""
    if not isinstance(mode, OpenMode):
        raise TypeError('mode 必须是 OpenMode')
    if not mode & (OpenMode.READ | OpenMode.WRITE):
        raise ValueError('open mode 必须包含 READ 或 WRITE')
    if mode & (OpenMode.CREATE | OpenMode.TRUNCATE | OpenMode.EXCLUSIVE) and not mode & OpenMode.WRITE:
        raise ValueError('CREATE / TRUNCATE / EXCLUSIVE 需要 WRITE')
    if mode & OpenMode.APPEND and not mode & OpenMode.WRITE:
        raise ValueError('APPEND 需要 WRITE')
    if mode & OpenMode.TRUNCATE and mode & OpenMode.APPEND:
        raise ValueError('TRUNCATE 与 APPEND 不能同时使用')
    if mode & OpenMode.EXCLUSIVE and not mode & OpenMode.CREATE:
        raise ValueError('EXCLUSIVE 需要 CREATE')


def _capability_name[CapabilityType: Capability](capability_type: TypeForm[CapabilityType]) -> str:
    capability_class = cast(type[Capability], capability_type)
    return capability_class.kind if hasattr(capability_class, 'kind') else capability_class.__qualname__


def _require[CapabilityType: Capability](
    file: File,
    capability_type: TypeForm[CapabilityType],
    path: StandardPath,
) -> CapabilityType:
    probed = file.probe(capability_type)
    if probed is Unknown:
        raise InfFsUnknownCapabilityError(f'后端不知道能力：{_capability_name(capability_type)!r}', path=path)
    if probed is Unsupported:
        raise InfFsUnsupportedCapabilityError(f'后端不支持能力：{_capability_name(capability_type)!r}', path=path)
    return cast(CapabilityType, probed)


def _optional[CapabilityType: Capability](
    file: File,
    capability_type: TypeForm[CapabilityType],
) -> CapabilityType | None:
    probed = file.probe(capability_type)
    if probed is Unknown or probed is Unsupported:
        return None
    return cast(CapabilityType, probed)


def _enter(capability_object: Capability, entered: list[Capability]) -> CapabilityHandler:
    handler = capability_object.__enter__()
    entered.append(capability_object)
    return handler


def _exit_capability(
    capability_object: Capability,
    exc_type: type[BaseException] | None,
    exc: BaseException | None,
    tb: Traceback | None,
) -> None:
    exit_method = cast(
        Callable[[type[BaseException] | None, BaseException | None, Traceback | None], None],
        capability_object.__exit__,
    )
    exit_method(exc_type, exc, tb)


def _create_empty(file_system: FileSystem, path: StandardPath) -> None:
    (parent_capability,) = acquire[WritableDirectoryCapability](file_system, path.parent)
    with parent_capability as parent:
        parent.create(path.name, b'')


class FileHandle(io.RawIOBase):
    """把按 OpenMode 取得的能力组合成 ``io.RawIOBase``。"""

    def __init__(
        self,
        *,
        path: StandardPath,
        capabilities: list[Capability],
        read_handler: ReadableFileHandler | None,
        write_handler: WritableFileHandler | None,
        seek_handler: SeekableFileHandler | None,
        truncate_handler: TruncateFileHandler | None,
        sync_handler: SyncHandler | None,
        append: bool,
    ) -> None:
        super().__init__()
        self._path = path
        self._capabilities = capabilities
        self._read_handler = read_handler
        self._write_handler = write_handler
        self._seek_handler = seek_handler
        self._truncate_handler = truncate_handler
        self._sync_handler = sync_handler
        self._append = append
        self._released = False

    def readable(self) -> bool:
        return self._read_handler is not None

    def writable(self) -> bool:
        return self._write_handler is not None

    def seekable(self) -> bool:
        return self._seek_handler is not None

    def readinto(self, b: Buffer) -> int:
        if self.closed:
            raise ValueError('I/O operation on closed file')
        if self._read_handler is None:
            raise io.UnsupportedOperation('not readable')
        return self._read_handler.readinto(b)

    def write(self, b: Buffer) -> int:
        if self.closed:
            raise ValueError('I/O operation on closed file')
        if self._write_handler is None:
            raise io.UnsupportedOperation('not writable')
        if self._append:
            return self._write_handler.append(b)
        return self._write_handler.write(b)

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if self.closed:
            raise ValueError('I/O operation on closed file')
        if self._seek_handler is None:
            raise io.UnsupportedOperation('not seekable')
        return self._seek_handler.seek(offset, whence)

    def tell(self) -> int:
        if self.closed:
            raise ValueError('I/O operation on closed file')
        if self._seek_handler is None:
            raise io.UnsupportedOperation('not seekable')
        return self._seek_handler.tell()

    def truncate(self, size: int | None = None) -> int:
        if self.closed:
            raise ValueError('I/O operation on closed file')
        if self._truncate_handler is None:
            raise io.UnsupportedOperation('not truncatable')
        if size is None:
            if self._seek_handler is None:
                raise io.UnsupportedOperation('not seekable')
            size = self._seek_handler.tell()
        self._truncate_handler.truncate(size)
        return size

    def flush(self) -> None:
        if self.closed:
            raise ValueError('I/O operation on closed file')
        if self._sync_handler is not None:
            self._sync_handler.sync()

    def close(self) -> None:
        if self.closed:
            return
        try:
            super().close()
        finally:
            self._release()

    def _release(self) -> None:
        if self._released:
            return
        self._released = True
        pending: BaseException | None = None
        for capability_object in reversed(self._capabilities):
            try:
                _exit_capability(capability_object, None, None, None)
            except BaseException as exc:
                if pending is None:
                    pending = exc
        self._capabilities.clear()
        if pending is not None:
            raise pending


def openfs(file_system: FileSystem, path: StandardPath, mode: OpenMode = OpenMode.READ) -> FileHandle:
    """按 ``mode`` 获取能力并返回适配后的 ``FileHandle``。"""
    validate_open_mode(mode)
    resolved = file_system.resolve(path)
    if isinstance(resolved, Absent):
        if not mode & OpenMode.CREATE:
            raise resolved.error
        _create_empty(file_system, path)
        resolved = file_system.resolve(path)
        if isinstance(resolved, Absent):
            raise resolved.error
    elif mode & OpenMode.CREATE and mode & OpenMode.EXCLUSIVE:
        raise InfFsAlreadyExistsError('目标路径已存在', path=path)
    file = resolved
    entered: list[Capability] = []
    read_handler: ReadableFileHandler | None = None
    write_handler: WritableFileHandler | None = None
    seek_handler: SeekableFileHandler | None = None
    truncate_handler: TruncateFileHandler | None = None
    sync_handler: SyncHandler | None = None
    try:
        if mode & OpenMode.TRUNCATE:
            truncate_capability = _require(file, TruncateFileCapability, path)
            truncate_handler = cast(TruncateFileHandler, _enter(truncate_capability, entered))
            truncate_handler.truncate(0)
        if mode & OpenMode.READ:
            readable_capability = _require(file, ReadableFileCapability, path)
            read_handler = cast(ReadableFileHandler, _enter(readable_capability, entered))
        if mode & OpenMode.WRITE:
            writable_capability = _require(file, WritableFileCapability, path)
            write_handler = cast(WritableFileHandler, _enter(writable_capability, entered))
        seek_capability = _optional(file, SeekableFileCapability)
        if seek_capability is not None:
            seek_handler = cast(SeekableFileHandler, _enter(seek_capability, entered))
        if mode & OpenMode.WRITE:
            sync_capability = _optional(file, SyncCapability)
            if sync_capability is not None:
                sync_handler = cast(SyncHandler, _enter(sync_capability, entered))
    except BaseException:
        for capability_object in reversed(entered):
            _exit_capability(capability_object, None, None, None)
        raise
    return FileHandle(
        path=path,
        capabilities=entered,
        read_handler=read_handler,
        write_handler=write_handler,
        seek_handler=seek_handler,
        truncate_handler=truncate_handler,
        sync_handler=sync_handler,
        append=bool(mode & OpenMode.APPEND),
    )
