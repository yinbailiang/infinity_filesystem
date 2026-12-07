"""纯内存文件系统后端。"""

from __future__ import annotations

import io
from collections.abc import Buffer, Callable, Iterator, Mapping
from dataclasses import dataclass, field

from ...errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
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
from ..protocol import FileHandle, FileInfo, FileKind, OpenMode, validate_open_mode
from ..protocol import split_backend_path as _split

__all__ = ['MemoryFileSystem']


class _Node:
    """节点基类；``mtime_ns`` 由内存时钟维护。"""

    __slots__ = ()

    mtime_ns: int


@dataclass(slots=True)
class _File(_Node):
    data: bytearray
    mtime_ns: int = 0


@dataclass(slots=True)
class _Directory(_Node):
    children: dict[str, _Node] = field(default_factory=dict[str, _Node])
    mtime_ns: int = 0


class _MemoryHandle(FileHandle):
    """内存文件句柄：位置独立，多个句柄共享同一可变节点。"""

    __slots__ = ('_append', '_name', '_node', '_pos', '_readable', '_touch', '_writable')

    def __init__(self, node: _File, name: str, *, mode: OpenMode, touch: Callable[[_File], None]) -> None:
        super().__init__()
        self._node = node
        self._name = name
        self._touch = touch
        self._readable = bool(mode & OpenMode.READ)
        self._writable = bool(mode & OpenMode.WRITE)
        self._append = bool(mode & OpenMode.APPEND)
        self._pos = len(node.data) if self._append else 0

    def _ensure_open(self) -> None:
        if self.closed:
            raise ValueError('I/O operation on closed file')

    def readable(self) -> bool:
        return self._readable

    def writable(self) -> bool:
        return self._writable

    def seekable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        self._ensure_open()
        if not self._readable:
            raise io.UnsupportedOperation('not readable')
        data = self._node.data
        end = len(data) if size < 0 else min(len(data), self._pos + size)
        chunk = bytes(data[self._pos : end])
        self._pos = end
        return chunk

    def readinto(self, buffer: Buffer) -> int:
        self._ensure_open()
        if not self._readable:
            raise io.UnsupportedOperation('not readable')
        view = memoryview(buffer).cast('B')
        data = self._node.data
        if self._pos >= len(data):
            return 0
        count = min(len(view), len(data) - self._pos)
        view[:count] = data[self._pos : self._pos + count]
        self._pos += count
        return count

    def write(self, data: Buffer) -> int:
        self._ensure_open()
        if not self._writable:
            raise io.UnsupportedOperation('not writable')
        chunk = memoryview(data).cast('B')
        if self._append:
            self._pos = len(self._node.data)
        end = self._pos + len(chunk)
        if end > len(self._node.data):
            self._node.data.extend(b'\x00' * (end - len(self._node.data)))
        self._node.data[self._pos : end] = chunk
        self._pos = end
        self._touch(self._node)
        return len(chunk)

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._ensure_open()
        if whence == io.SEEK_SET:
            position = offset
        elif whence == io.SEEK_CUR:
            position = self._pos + offset
        elif whence == io.SEEK_END:
            position = len(self._node.data) + offset
        else:
            raise ValueError(f'无效的 whence：{whence}')
        if position < 0:
            raise ValueError('seek 位置不能为负')
        self._pos = position
        return position

    def tell(self) -> int:
        self._ensure_open()
        return self._pos

    def truncate(self, size: int | None = None) -> int:
        self._ensure_open()
        if not self._writable:
            raise io.UnsupportedOperation('not writable')
        target = self._pos if size is None else size
        if target < 0:
            raise ValueError('truncate 大小不能为负')
        data = self._node.data
        if target < len(data):
            del data[target:]
        elif target > len(data):
            data.extend(b'\x00' * (target - len(data)))
        self._touch(self._node)
        return target

    def flush(self) -> None:
        self._ensure_open()

    def stat(self) -> FileInfo:
        self._ensure_open()
        return FileInfo(name=self._name, kind=FileKind.FILE, size=len(self._node.data), mtime_ns=self._node.mtime_ns)


class MemoryFileSystem(CapabilityAwareMixin):
    """纯内存、零宿主依赖的读写后端；不保证线程安全。

    ``mtime_ns`` 由实例内单调时钟生成：每次写入 / 创建 / 删除都会更新
    目标节点与父目录，可用于缓存失效与变更检测。
    """

    case_sensitive = True

    def __init__(self, files: Mapping[StandardPath, bytes] | None = None) -> None:
        self._clock = 0
        self._root = _Directory(mtime_ns=self._tick())
        for path, data in (files or {}).items():
            parts = _split(path)
            if not parts:
                raise InfFsIsADirectoryError('根目录不能作为文件预置', path=path)
            parent = self._ensure_directories(parts[:-1], path)
            name = parts[-1]
            if isinstance(parent.children.get(name), _Directory):
                raise InfFsIsADirectoryError('目标路径是目录', path=path)
            parent.children[name] = _File(bytearray(data), mtime_ns=self._tick())
            self._touch(parent)

    # ---- 内部结构 ----

    def _tick(self) -> int:
        self._clock += 1
        return self._clock

    def _touch(self, node: _Node) -> None:
        node.mtime_ns = self._tick()

    def _walk(self, parts: tuple[str, ...], path: StandardPath) -> _Node:
        node: _Node = self._root
        for part in parts:
            if not isinstance(node, _Directory):
                raise InfFsNotADirectoryError('路径分量不是目录', path=path)
            child = node.children.get(part)
            if child is None:
                raise InfFsNotFoundError('路径不存在', path=path)
            node = child
        return node

    def _walk_directory(self, parts: tuple[str, ...], path: StandardPath) -> _Directory:
        node = self._walk(parts, path)
        if not isinstance(node, _Directory):
            raise InfFsNotADirectoryError('路径不是目录', path=path)
        return node

    def _ensure_directories(self, parts: tuple[str, ...], path: StandardPath) -> _Directory:
        node = self._root
        for part in parts:
            child = node.children.get(part)
            if child is None:
                child = _Directory(mtime_ns=self._tick())
                node.children[part] = child
                self._touch(node)
            elif not isinstance(child, _Directory):
                raise InfFsNotADirectoryError('路径分量不是目录', path=path)
            node = child
        return node

    # ---- 协议实现 ----

    def stat(self, path: StandardPath) -> FileInfo:
        parts = _split(path)
        node = self._walk(parts, path)
        name = parts[-1] if parts else ''
        if isinstance(node, _Directory):
            return FileInfo(name=name, kind=FileKind.DIRECTORY, size=None, mtime_ns=node.mtime_ns)
        if not isinstance(node, _File):
            raise InfFsIOError('未知节点类型', path=path)
        return FileInfo(name=name, kind=FileKind.FILE, size=len(node.data), mtime_ns=node.mtime_ns)

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        parts = _split(path)
        node = self._walk(parts, path)
        if not isinstance(node, _Directory):
            raise InfFsNotADirectoryError('目标不是目录', path=path)
        for name in sorted(node.children):
            child = node.children[name]
            if isinstance(child, _Directory):
                yield FileInfo(name=name, kind=FileKind.DIRECTORY, size=None, mtime_ns=child.mtime_ns)
            elif isinstance(child, _File):
                yield FileInfo(name=name, kind=FileKind.FILE, size=len(child.data), mtime_ns=child.mtime_ns)
            else:
                raise InfFsIOError('未知节点类型', path=path / name)

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle:
        validate_open_mode(mode)
        parts = _split(path)
        if not parts:
            raise InfFsIsADirectoryError('根目录不可打开', path=path)
        parent = self._walk_directory(parts[:-1], path)
        name = parts[-1]
        existing = parent.children.get(name)
        if isinstance(existing, _Directory):
            raise InfFsIsADirectoryError('目标是目录', path=path)
        if existing is None:
            if not (mode & OpenMode.WRITE and mode & OpenMode.CREATE):
                raise InfFsNotFoundError('路径不存在', path=path)
            node = _File(bytearray(), mtime_ns=self._tick())
            parent.children[name] = node
            self._touch(parent)
        else:
            if not isinstance(existing, _File):
                raise InfFsIOError('未知节点类型', path=path)
            node = existing
            if mode & OpenMode.EXCLUSIVE:
                raise InfFsAlreadyExistsError('目标已存在', path=path)
            if mode & OpenMode.TRUNCATE:
                node.data.clear()
                self._touch(node)
                self._touch(parent)
        return _MemoryHandle(node, name, mode=mode, touch=self._touch)

    @capability
    def _case_sensitivity(self, path: StandardPath) -> CaseSensitivityCapability:
        value = CaseSensitivity.SENSITIVE if self.case_sensitive else CaseSensitivity.INSENSITIVE
        return CaseSensitivityCapability(value)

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
        return MtimeCapability(Support.YES, ClockKind.LOGICAL, settable=Support.NO)

    def mkdir(self, path: StandardPath, *, parents: bool = False, exist_ok: bool = False) -> None:
        parts = _split(path)
        if not parts:
            if exist_ok:
                return
            raise InfFsAlreadyExistsError('根目录已存在', path=path)
        if parents:
            parent = self._ensure_directories(parts[:-1], path)
        else:
            parent = self._walk_directory(parts[:-1], path)
        name = parts[-1]
        existing = parent.children.get(name)
        if existing is not None:
            if isinstance(existing, _Directory) and exist_ok:
                return
            raise InfFsAlreadyExistsError('目标已存在', path=path)
        parent.children[name] = _Directory(mtime_ns=self._tick())
        self._touch(parent)

    def unlink(self, path: StandardPath, *, missing_ok: bool = False) -> None:
        parts = _split(path)
        if not parts:
            raise InfFsIsADirectoryError('目标是目录', path=path)
        parent = self._walk_directory(parts[:-1], path)
        name = parts[-1]
        existing = parent.children.get(name)
        if existing is None:
            if missing_ok:
                return
            raise InfFsNotFoundError('路径不存在', path=path)
        if isinstance(existing, _Directory):
            raise InfFsIsADirectoryError('目标是目录', path=path)
        del parent.children[name]
        self._touch(parent)

    def rmdir(self, path: StandardPath) -> None:
        parts = _split(path)
        if not parts:
            raise InfFsUnsupportedOperationError('根目录不可删除', path=path)
        parent = self._walk_directory(parts[:-1], path)
        name = parts[-1]
        existing = parent.children.get(name)
        if existing is None:
            raise InfFsNotFoundError('路径不存在', path=path)
        if not isinstance(existing, _Directory):
            raise InfFsNotADirectoryError('目标不是目录', path=path)
        if existing.children:
            raise InfFsDirectoryNotEmptyError('目录非空', path=path)
        del parent.children[name]
        self._touch(parent)
