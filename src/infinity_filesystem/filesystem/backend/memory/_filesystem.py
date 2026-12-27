"""纯内存后端：``dict`` 目录树，mtime 使用 datetime UTC 墙上时钟。"""

from __future__ import annotations

import io
from collections.abc import Buffer, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import TypeForm, cast

from ....errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsInvalidPathError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
)
from ....path import StandardPath
from ...capabilities import (
    POSIX_NAMES,
    ClockKind,
    DirectoryEntry,
    FileInfo,
    FileKind,
    MtimeInfo,
    NameSemantics,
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
from ...protocol import Absent, Capability, Resolved, Unknown, Unsupported

__all__ = ['MemoryFileSystem']

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_WALL_MTIME = MtimeInfo(clock=ClockKind.WALL, resolution_ns=1_000)


def _now_ns() -> int:
    """当前 UTC 墙上时间的 Unix 纪元纳秒（datetime 提供微秒精度）。"""
    delta = datetime.now(UTC) - _EPOCH
    return ((delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds) * 1_000


@dataclass
class _FileNode:
    data: bytearray
    mtime_ns: int = 0


class _DirectoryNode:
    __slots__ = ('children', 'detached', 'mtime_ns')

    def __init__(self, *, mtime_ns: int = 0) -> None:
        self.children: dict[str, _FileNode | _DirectoryNode] = {}
        self.mtime_ns = mtime_ns
        self.detached = False


type _Node = _FileNode | _DirectoryNode


def _kind_of(node: _Node) -> FileKind:
    return FileKind.DIRECTORY if isinstance(node, _DirectoryNode) else FileKind.FILE


def _ensure_live(node: _DirectoryNode, path: StandardPath) -> None:
    if node.detached:
        raise InfFsNotFoundError('目录已被删除', path=path)


def _validate_entry_name(directory_path: StandardPath, name: str) -> None:
    try:
        POSIX_NAMES.validate(name)
    except InfFsInvalidPathError as exc:
        raise exc.with_path(directory_path / name) from None


class _MemoryFile:
    """一次解析得到的 file 对象：携带共享的 ``f_pos``，节点引用指向真实数据。"""

    __slots__ = ('_node', '_path', 'f_pos')

    def __init__(self, node: _Node, path: StandardPath) -> None:
        self._node = node
        self._path = path
        self.f_pos = 0

    @property
    def name(self) -> str:
        return self._path.name

    @property
    def path(self) -> StandardPath:
        return self._path

    @property
    def canonical_path(self) -> StandardPath:
        return self._path

    @property
    def name_semantics(self) -> NameSemantics:
        return POSIX_NAMES

    def now_ns(self) -> int:
        return _now_ns()

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        cap = cast(type[Capability], capability)
        node = self._node
        if cap is StatCapability:
            return cast(CapabilityType, _MemoryStatCapability(self, node))
        if cap is SyncCapability:
            return cast(CapabilityType, _MemorySyncCapability())
        if cap is ReadableFileCapability:
            if not isinstance(node, _FileNode):
                return Unsupported
            return cast(CapabilityType, _MemoryReadableFileCapability(self, node))
        if cap is WritableFileCapability:
            if not isinstance(node, _FileNode):
                return Unsupported
            return cast(CapabilityType, _MemoryWritableFileCapability(self, node))
        if cap is SeekableFileCapability:
            if not isinstance(node, _FileNode):
                return Unsupported
            return cast(CapabilityType, _MemorySeekableFileCapability(self, node))
        if cap is TruncateFileCapability:
            if not isinstance(node, _FileNode):
                return Unsupported
            return cast(CapabilityType, _MemoryTruncateFileCapability(self, node))
        if cap is ReadableDirectoryCapability:
            if not isinstance(node, _DirectoryNode):
                return Unsupported
            return cast(CapabilityType, _MemoryReadableDirectoryCapability(self, node))
        if cap is WritableDirectoryCapability:
            if not isinstance(node, _DirectoryNode):
                return Unsupported
            return cast(CapabilityType, _MemoryWritableDirectoryCapability(self, node))
        return Unknown


class _MemoryStatCapability(StatCapability):
    def __init__(self, root: _MemoryFile, node: _Node) -> None:
        self._root = root
        self._node = node

    @property
    def mtime(self) -> MtimeInfo | None:
        return _WALL_MTIME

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
        node = self._node
        size = len(node.data) if isinstance(node, _FileNode) else None
        return FileInfo(
            name=self._root.name,
            kind=_kind_of(node),
            size=size,
            mtime_ns=node.mtime_ns,
        )


class _MemorySyncCapability(SyncCapability):
    def __init__(self) -> None:
        self._closed = True

    def __enter__(self) -> SyncHandler:
        self._closed = False
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._closed = True

    def sync(self) -> None:
        if self._closed:
            raise ValueError('sync 已关闭')


class _MemoryReadableFileCapability(ReadableFileCapability):
    def __init__(self, root: _MemoryFile, node: _FileNode) -> None:
        self._root = root
        self._node = node
        self._closed = True

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> ReadableFileHandler:
        self._closed = False
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._closed = True

    def readinto(self, buffer: Buffer) -> int:
        if self._closed:
            raise ValueError('I/O operation on closed file')
        view = memoryview(buffer).cast('B')
        start = self._root.f_pos
        data = self._node.data
        count = min(len(view), len(data) - start)
        if count <= 0:
            return 0
        view[:count] = data[start : start + count]
        self._root.f_pos = start + count
        return count


class _MemoryWritableFileCapability(WritableFileCapability):
    def __init__(self, root: _MemoryFile, node: _FileNode) -> None:
        self._root = root
        self._node = node
        self._closed = True

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> WritableFileHandler:
        self._closed = False
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._closed = True

    def write(self, data: Buffer) -> int:
        if self._closed:
            raise ValueError('I/O operation on closed file')
        payload = bytes(data)
        start = self._root.f_pos
        end = start + len(payload)
        if end > len(self._node.data):
            self._node.data.extend(b'\x00' * (end - len(self._node.data)))
        self._node.data[start:end] = payload
        self._root.f_pos = end
        self._node.mtime_ns = self._root.now_ns()
        return len(payload)

    def append(self, data: Buffer) -> int:
        if self._closed:
            raise ValueError('I/O operation on closed file')
        payload = bytes(data)
        self._node.data.extend(payload)
        self._root.f_pos = len(self._node.data)
        self._node.mtime_ns = self._root.now_ns()
        return len(payload)


class _MemorySeekableFileCapability(SeekableFileCapability):
    def __init__(self, root: _MemoryFile, node: _FileNode) -> None:
        self._root = root
        self._node = node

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
        if whence == io.SEEK_SET:
            position = offset
        elif whence == io.SEEK_CUR:
            position = self._root.f_pos + offset
        elif whence == io.SEEK_END:
            position = len(self._node.data) + offset
        else:
            raise ValueError(f'非法的 whence：{whence}')
        if position < 0:
            raise ValueError('负的定位偏移')
        self._root.f_pos = position
        return position

    def tell(self) -> int:
        return self._root.f_pos


class _MemoryTruncateFileCapability(TruncateFileCapability):
    def __init__(self, root: _MemoryFile, node: _FileNode) -> None:
        self._root = root
        self._node = node
        self._closed = True

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> TruncateFileHandler:
        self._closed = False
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._closed = True

    def truncate(self, size: int) -> None:
        if self._closed:
            raise ValueError('truncate 未激活或已关闭')
        if size < 0:
            raise ValueError('截断大小不能为负')
        data = self._node.data
        if size < len(data):
            del data[size:]
        elif size > len(data):
            data.extend(b'\x00' * (size - len(data)))
        self._node.mtime_ns = self._root.now_ns()


class _MemoryReadableDirectoryCapability(ReadableDirectoryCapability):
    def __init__(self, root: _MemoryFile, node: _DirectoryNode) -> None:
        self._node = node
        self._path = root.path

    @property
    def names(self) -> NameSemantics:
        return POSIX_NAMES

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
        if self._node.detached:
            return iter(())
        snapshot = tuple(
            DirectoryEntry(name=name, kind=_kind_of(child)) for name, child in sorted(self._node.children.items())
        )
        return iter(snapshot)


class _MemoryWritableDirectoryCapability(WritableDirectoryCapability):
    def __init__(self, root: _MemoryFile, node: _DirectoryNode) -> None:
        self._root = root
        self._node = node
        self._path = root.path

    @property
    def names(self) -> NameSemantics:
        return POSIX_NAMES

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

    def create(self, name: str, data: bytes) -> None:
        _validate_entry_name(self._path, name)
        target = self._path / name
        _ensure_live(self._node, target)
        if name in self._node.children:
            raise InfFsAlreadyExistsError('条目已存在', path=target)
        self._node.children[name] = _FileNode(data=bytearray(data), mtime_ns=self._root.now_ns())
        self._node.mtime_ns = self._root.now_ns()

    def replace(self, name: str, data: bytes) -> None:
        _validate_entry_name(self._path, name)
        target = self._path / name
        _ensure_live(self._node, target)
        existing = self._node.children.get(name)
        if isinstance(existing, _DirectoryNode):
            raise InfFsIsADirectoryError('目标路径是目录', path=target)
        self._node.children[name] = _FileNode(data=bytearray(data), mtime_ns=self._root.now_ns())
        self._node.mtime_ns = self._root.now_ns()

    def unlink(self, name: str) -> None:
        _validate_entry_name(self._path, name)
        target = self._path / name
        _ensure_live(self._node, target)
        child = self._node.children.get(name)
        if child is None:
            raise InfFsNotFoundError('条目不存在', path=target)
        if isinstance(child, _DirectoryNode):
            raise InfFsIsADirectoryError('不能 unlink 目录', path=target)
        del self._node.children[name]
        self._node.mtime_ns = self._root.now_ns()

    def mkdir(self, name: str) -> None:
        _validate_entry_name(self._path, name)
        target = self._path / name
        _ensure_live(self._node, target)
        if name in self._node.children:
            raise InfFsAlreadyExistsError('条目已存在', path=target)
        self._node.children[name] = _DirectoryNode(mtime_ns=self._root.now_ns())
        self._node.mtime_ns = self._root.now_ns()

    def rmdir(self, name: str) -> None:
        _validate_entry_name(self._path, name)
        target = self._path / name
        _ensure_live(self._node, target)
        child = self._node.children.get(name)
        if child is None:
            raise InfFsNotFoundError('条目不存在', path=target)
        if not isinstance(child, _DirectoryNode):
            raise InfFsNotADirectoryError('目标不是目录', path=target)
        if child.children:
            raise InfFsDirectoryNotEmptyError('目录非空', path=target)
        del self._node.children[name]
        child.detached = True
        child.mtime_ns = self._root.now_ns()
        self._node.mtime_ns = self._root.now_ns()

    def rename(self, old: str, new: str) -> None:
        _validate_entry_name(self._path, old)
        _validate_entry_name(self._path, new)
        _ensure_live(self._node, self._path / old)
        source = self._node.children.get(old)
        if source is None:
            raise InfFsNotFoundError('条目不存在', path=self._path / old)
        if old == new:
            return
        target = self._node.children.get(new)
        if target is not None:
            if isinstance(source, _DirectoryNode):
                if not isinstance(target, _DirectoryNode):
                    raise InfFsNotADirectoryError('目标不是目录', path=self._path / new)
                if target.children:
                    raise InfFsDirectoryNotEmptyError('目标目录非空', path=self._path / new)
                target.detached = True
            elif isinstance(target, _DirectoryNode):
                raise InfFsIsADirectoryError('目标路径是目录', path=self._path / new)
        del self._node.children[old]
        self._node.children[new] = source
        self._node.mtime_ns = self._root.now_ns()


class MemoryFileSystem:
    """纯内存文件系统；不保证线程安全。

    提供 stat / readable-file / writable-file / seekable-file / truncate-file /
    readable-directory / writable-directory / sync 能力；条目名按 POSIX 语义，
    mtime 使用 datetime UTC 墙上时钟，排他创建是原子的。
    """

    __slots__ = ('_root',)

    def __init__(self) -> None:
        self._root = _DirectoryNode(mtime_ns=_now_ns())

    def resolve(self, path: StandardPath) -> Resolved:
        if not path.is_absolute():
            return Absent(InfFsInvalidPathError('内存后端只接受绝对路径', path=path))
        if '..' in path.parts:
            return Absent(InfFsInvalidPathError('后端不接受 .. 分量', path=path))
        node: _Node = self._root
        for part in path.parts[1:]:
            if not isinstance(node, _DirectoryNode):
                return Absent(InfFsNotADirectoryError('路径分量不是目录', path=path))
            child = node.children.get(part)
            if child is None:
                return Absent(InfFsNotFoundError('路径不存在', path=path))
            node = child
        return _MemoryFile(node, path)
