"""把能力适配为标准 IO：``openfs`` 返回 ``io.RawIOBase`` 句柄。

结果可直接交给 ``io.BufferedReader`` / ``io.TextIOWrapper`` / ``shutil`` 等
标准设施；``OpenMode`` 覆盖读、写、创建、截断、追加与排他创建。
位置是显式共享的 ``Cursor``（对齐 ``f_pos``），由句柄创建并传给全部能力操作；
流式后端不提供定位能力，但同样维护游标。
"""

from __future__ import annotations

import enum
import io
from collections.abc import Buffer

from ..errors import InfFsAlreadyExistsError, InfFsUnsupportedOperationError
from ..path import StandardPath
from .capabilities import (
    Cursor,
    ReadableFileCapability,
    SeekableFileCapability,
    SyncCapability,
    TruncateFileCapability,
    WritableDirectoryCapability,
    WritableFileCapability,
)
from .protocol import Capability, FileSystem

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


class FileHandle(io.RawIOBase):
    """基于正交文件能力的 ``io.RawIOBase``。

    - 位置是显式共享的 ``Cursor``：读、写、定位操作都经由它，语义对齐 ``f_pos``；
    - ``seek`` / ``SEEK_END`` 由 ``SeekableFileCapability`` 提供，流式后端缺失即不可定位；
    - 追加模式忽略位置：写入走写能力的 ``append``，游标移到新末尾；
    - 读/写能力按 ``OpenMode`` 正交获取，缺失即拒绝（含只读打开不可写）。
    """

    __slots__ = ('_append', '_cursor', '_readable', '_seekable', '_sync', '_writable')

    _append: bool
    _cursor: Cursor
    _readable: ReadableFileCapability | None
    _seekable: SeekableFileCapability | None
    _sync: SyncCapability | None
    _writable: WritableFileCapability | None

    def __init__(
        self,
        *,
        owner: object,
        readable: ReadableFileCapability | None = None,
        writable: WritableFileCapability | None = None,
        seekable: SeekableFileCapability | None = None,
        sync: SyncCapability | None = None,
        append: bool = False,
    ) -> None:
        super().__init__()
        self._append = append
        self._cursor = Cursor(owner=owner)
        self._readable = readable
        self._seekable = seekable
        self._sync = sync
        self._writable = writable

    def flush(self) -> None:
        self._checkClosed()
        if self._sync is not None:
            self._sync.sync()

    def close(self) -> None:
        if self.closed:
            return
        try:
            super().close()
        finally:
            for capability in (self._readable, self._writable, self._seekable, self._sync):
                if capability is not None:
                    capability.close()

    def readable(self) -> bool:
        return self._readable is not None

    def writable(self) -> bool:
        return self._writable is not None

    def seekable(self) -> bool:
        return self._seekable is not None

    def tell(self) -> int:
        self._checkClosed()
        return self._cursor.position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._checkClosed()
        if self._seekable is None:
            raise io.UnsupportedOperation('句柄不支持定位')
        return self._seekable.seek(self._cursor, offset, whence)

    def readinto(self, buffer: Buffer) -> int:
        self._checkClosed()
        if self._readable is None:
            raise io.UnsupportedOperation('句柄不可读')
        return self._readable.readinto(self._cursor, buffer)

    def write(self, buffer: Buffer) -> int:
        self._checkClosed()
        if self._writable is None:
            raise io.UnsupportedOperation('句柄不可写')
        data = bytes(buffer)
        if self._append:
            return self._writable.append(self._cursor, data)
        return self._writable.write(self._cursor, data)


def _ensure_file(file_system: FileSystem, path: StandardPath, *, exclusive: bool) -> None:
    directory = file_system.acquire_capability(path.parent, WritableDirectoryCapability)
    try:
        directory.create(path.name, b'')
    except InfFsAlreadyExistsError:
        if exclusive:
            raise
    finally:
        directory.close()


def _require[TCapability: Capability](
    file_system: FileSystem,
    path: StandardPath,
    capability: type[TCapability],
    action: str,
) -> TCapability:
    try:
        return file_system.acquire_capability(path, capability)
    except InfFsUnsupportedOperationError as exc:
        raise InfFsUnsupportedOperationError(f'后端不支持{action}能力', path=path) from exc


def _optional[TCapability: Capability](
    file_system: FileSystem,
    path: StandardPath,
    capability: type[TCapability],
) -> TCapability | None:
    try:
        return file_system.acquire_capability(path, capability)
    except InfFsUnsupportedOperationError:
        return None


def openfs(file_system: FileSystem, path: StandardPath, mode: OpenMode = OpenMode.READ) -> FileHandle:
    """打开 ``path``，返回标准 ``io.RawIOBase`` 句柄。

    - ``CREATE``：经父目录写能力创建；``EXCLUSIVE`` 要求目标不存在；
    - ``TRUNCATE``：打开后截断为 0，需要 ``TruncateFileCapability``；
    - ``APPEND``：由写能力的 ``append`` 提供，写入永远落在文件尾；
    - 读、写、截断按正交能力获取；定位能力（``SeekableFileCapability``）
      以可选方式获取，缺失即不可 ``seek``（流式后端）。
    """
    validate_open_mode(mode)
    if mode & OpenMode.CREATE:
        _ensure_file(file_system, path, exclusive=bool(mode & OpenMode.EXCLUSIVE))
    readable = _require(file_system, path, ReadableFileCapability, '读') if mode & OpenMode.READ else None
    writable = _require(file_system, path, WritableFileCapability, '写') if mode & OpenMode.WRITE else None
    if mode & OpenMode.TRUNCATE:
        truncate = _require(file_system, path, TruncateFileCapability, '截断')
        try:
            truncate.truncate(0)
        finally:
            truncate.close()
    seekable = _optional(file_system, path, SeekableFileCapability)
    sync = _optional(file_system, path, SyncCapability)
    anchor = readable if readable is not None else writable if writable is not None else seekable
    if anchor is None:
        raise InfFsUnsupportedOperationError('缺少基础能力', path=path)
    return FileHandle(
        owner=anchor.owner,
        readable=readable,
        writable=writable,
        seekable=seekable,
        sync=sync,
        append=bool(mode & OpenMode.APPEND),
    )
