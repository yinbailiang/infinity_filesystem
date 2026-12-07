"""纯内存后端：``dict`` 目录树，mtime 使用逻辑时钟。"""

from __future__ import annotations

import io
from collections.abc import Buffer, Callable, Iterator
from dataclasses import dataclass

from ...errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsInvalidPathError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsUnsupportedOperationError,
)
from ...path import StandardPath
from ..capabilities import (
    POSIX_NAMES,
    ClockKind,
    Cursor,
    DirectoryEntry,
    FileInfo,
    FileKind,
    MtimeInfo,
    ReadableDirectoryCapability,
    ReadableFileCapability,
    SeekableFileCapability,
    StatCapability,
    SyncCapability,
    TruncateFileCapability,
    WritableDirectoryCapability,
    WritableFileCapability,
)
from ..protocol import FileSystemMixin, capability

__all__ = ['MemoryFileSystem']


@dataclass
class _File:
    data: bytearray
    mtime_ns: int


@dataclass
class _Directory:
    children: dict[str, _File | _Directory]
    mtime_ns: int
    detached: bool = False


type _Node = _File | _Directory


def _kind_of(node: _Node) -> FileKind:
    return FileKind.DIRECTORY if isinstance(node, _Directory) else FileKind.FILE


def _check_owner(node: _File, cursor: Cursor) -> None:
    if cursor.owner is not None and cursor.owner is not node:
        raise ValueError('Cursor 不属于该能力对象')


def _ensure_live(node: _Directory, path: StandardPath) -> None:
    if node.detached:
        raise InfFsNotFoundError('目录已被删除', path=path)


def _reader(node: _File) -> Callable[[Cursor, Buffer], int]:
    def readinto(cursor: Cursor, buffer: Buffer) -> int:
        _check_owner(node, cursor)
        view = memoryview(buffer).cast('B')
        count = min(len(view), len(node.data) - cursor.position)
        if count <= 0:
            return 0
        view[:count] = node.data[cursor.position : cursor.position + count]
        cursor.position += count
        return count

    return readinto


def _writer(node: _File, tick: Callable[[], int]) -> Callable[[Cursor, Buffer], int]:
    def write(cursor: Cursor, data: Buffer) -> int:
        _check_owner(node, cursor)
        view = memoryview(data).cast('B')
        end = cursor.position + len(view)
        if end > len(node.data):
            node.data.extend(b'\x00' * (end - len(node.data)))
        node.data[cursor.position : end] = view
        cursor.position = end
        node.mtime_ns = tick()
        return len(view)

    return write


def _appender(node: _File, tick: Callable[[], int]) -> Callable[[Cursor, Buffer], int]:
    def append(cursor: Cursor, data: Buffer) -> int:
        _check_owner(node, cursor)
        view = memoryview(data).cast('B')
        node.data.extend(view)
        cursor.position = len(node.data)
        node.mtime_ns = tick()
        return len(view)

    return append


def _seeker(node: _File) -> Callable[[Cursor, int, int], int]:
    def seek(cursor: Cursor, offset: int, whence: int) -> int:
        _check_owner(node, cursor)
        if whence == io.SEEK_SET:
            position = offset
        elif whence == io.SEEK_CUR:
            position = cursor.position + offset
        elif whence == io.SEEK_END:
            position = len(node.data) + offset
        else:
            raise ValueError(f'非法的 whence：{whence}')
        if position < 0:
            raise ValueError('负的定位偏移')
        cursor.position = position
        return position

    return seek


def _entries_of(node: _Directory, path: StandardPath) -> Callable[[], Iterator[DirectoryEntry]]:
    def entries() -> Iterator[DirectoryEntry]:
        _ensure_live(node, path)
        snapshot = tuple(
            DirectoryEntry(name=name, kind=_kind_of(child)) for name, child in sorted(node.children.items())
        )
        return iter(snapshot)

    return entries


class MemoryFileSystem(FileSystemMixin):
    """纯内存文件系统；不保证线程安全。

    提供的能力：stat / readable-file / writable-file / seekable-file /
    truncate-file / readable-directory / writable-directory 句柄。mtime 为逻辑时钟
    （per-path 语义见 ``StatCapability.mtime``，当前值见 ``FileInfo.mtime_ns``）；
    条目名按 POSIX 语义；排他创建原子。
    """

    __slots__ = ('_clock', '_root')

    _clock: int
    _root: _Directory

    def __init__(self) -> None:
        self._clock = 0
        self._root = _Directory(children={}, mtime_ns=0)

    def _tick(self) -> int:
        self._clock += 1
        return self._clock

    def _resolve(self, path: StandardPath) -> _Node:
        if not path.is_absolute():
            raise InfFsInvalidPathError('内存后端只接受绝对路径', path=path)
        if '..' in path.parts:
            raise InfFsInvalidPathError('后端不接受 .. 分量', path=path)
        node: _Node = self._root
        for part in path.parts[1:]:
            if not isinstance(node, _Directory):
                raise InfFsNotADirectoryError('路径分量不是目录', path=path)
            child = node.children.get(part)
            if child is None:
                raise InfFsNotFoundError('路径不存在', path=path)
            node = child
        return node

    def _require_directory(self, path: StandardPath) -> _Directory:
        node = self._resolve(path)
        if not isinstance(node, _Directory):
            raise InfFsUnsupportedOperationError('文件不提供目录能力', path=path)
        return node

    def _require_file(self, path: StandardPath) -> _File:
        node = self._resolve(path)
        if isinstance(node, _Directory):
            raise InfFsUnsupportedOperationError('目录不提供文件内容能力', path=path)
        return node

    def _child_path(self, directory: StandardPath, name: str) -> StandardPath:
        """按 POSIX 名称语义校验条目名，并组合子路径。"""
        try:
            POSIX_NAMES.validate(name)
        except InfFsInvalidPathError as exc:
            raise exc.with_path(directory / name) from None
        return directory / name

    @capability
    def _stat(self, path: StandardPath) -> StatCapability:
        node = self._resolve(path)
        name = path.name

        def stat() -> FileInfo:
            size = len(node.data) if isinstance(node, _File) else None
            return FileInfo(name=name, kind=_kind_of(node), size=size, mtime_ns=node.mtime_ns)

        return StatCapability(mtime=MtimeInfo(clock=ClockKind.LOGICAL), stat=stat)

    @capability
    def _readable_file(self, path: StandardPath) -> ReadableFileCapability:
        node = self._require_file(path)
        return ReadableFileCapability(owner=node, readinto=_reader(node))

    @capability
    def _writable_file(self, path: StandardPath) -> WritableFileCapability:
        node = self._require_file(path)
        return WritableFileCapability(owner=node, write=_writer(node, self._tick), append=_appender(node, self._tick))

    @capability
    def _seekable_file(self, path: StandardPath) -> SeekableFileCapability:
        node = self._require_file(path)

        def tell(cursor: Cursor) -> int:
            _check_owner(node, cursor)
            return cursor.position

        return SeekableFileCapability(owner=node, seek=_seeker(node), tell=tell)

    @capability
    def _truncate_file(self, path: StandardPath) -> TruncateFileCapability:
        node = self._require_file(path)

        def truncate(size: int) -> None:
            if size < 0:
                raise ValueError('截断大小不能为负')
            if size < len(node.data):
                del node.data[size:]
            else:
                node.data.extend(b'\x00' * (size - len(node.data)))
            node.mtime_ns = self._tick()

        return TruncateFileCapability(truncate=truncate)

    @capability
    def _readable_directory(self, path: StandardPath) -> ReadableDirectoryCapability:
        node = self._require_directory(path)
        return ReadableDirectoryCapability(names=POSIX_NAMES, entries=_entries_of(node, path))

    @capability
    def _writable_directory(self, path: StandardPath) -> WritableDirectoryCapability:
        node = self._require_directory(path)

        def create(name: str, data: bytes) -> None:
            _ensure_live(node, path)
            target = self._child_path(path, name)
            if name in node.children:
                raise InfFsAlreadyExistsError('目标路径已存在', path=target)
            node.children[name] = _File(data=bytearray(data), mtime_ns=self._tick())
            node.mtime_ns = self._tick()

        def replace(name: str, data: bytes) -> None:
            _ensure_live(node, path)
            target = self._child_path(path, name)
            if isinstance(node.children.get(name), _Directory):
                raise InfFsIsADirectoryError('目标路径是目录', path=target)
            node.children[name] = _File(data=bytearray(data), mtime_ns=self._tick())
            node.mtime_ns = self._tick()

        def unlink(name: str) -> None:
            _ensure_live(node, path)
            target = self._child_path(path, name)
            child = node.children.get(name)
            if child is None:
                raise InfFsNotFoundError('目标路径不存在', path=target)
            if isinstance(child, _Directory):
                raise InfFsIsADirectoryError('目标路径是目录', path=target)
            del node.children[name]
            node.mtime_ns = self._tick()

        def mkdir(name: str) -> None:
            _ensure_live(node, path)
            target = self._child_path(path, name)
            if name in node.children:
                raise InfFsAlreadyExistsError('目标路径已存在', path=target)
            node.children[name] = _Directory(children={}, mtime_ns=self._tick())
            node.mtime_ns = self._tick()

        def rmdir(name: str) -> None:
            _ensure_live(node, path)
            target = self._child_path(path, name)
            child = node.children.get(name)
            if child is None:
                raise InfFsNotFoundError('目标路径不存在', path=target)
            if not isinstance(child, _Directory):
                raise InfFsNotADirectoryError('目标不是目录', path=target)
            if child.children:
                raise InfFsDirectoryNotEmptyError('目录非空', path=target)
            child.detached = True
            del node.children[name]
            node.mtime_ns = self._tick()

        def rename(old: str, new: str) -> None:
            _ensure_live(node, path)
            old_target = self._child_path(path, old)
            self._child_path(path, new)
            if old not in node.children:
                raise InfFsNotFoundError('目标路径不存在', path=old_target)
            node.children[new] = node.children.pop(old)
            node.mtime_ns = self._tick()

        return WritableDirectoryCapability(
            names=POSIX_NAMES,
            create_exclusive=True,
            create=create,
            replace=replace,
            unlink=unlink,
            mkdir=mkdir,
            rmdir=rmdir,
            rename=rename,
        )

    @capability
    def _sync(self, path: StandardPath) -> SyncCapability:
        self._resolve(path)
        # 内存写入即时一致，无持久层可刷。
        return SyncCapability(sync=lambda: None)
