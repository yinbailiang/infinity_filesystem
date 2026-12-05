"""纯内存文件系统后端。"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from ..errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsUnsupportedOperationError,
)
from ..path import StandardPath
from ._backend_paths import split_backend_path as _split
from .protocol import FileInfo, FileKind

__all__ = ['MemoryFileSystem']


class _Node:
    """节点基类；``mtime_ns`` 由内存时钟维护。"""

    __slots__ = ()

    mtime_ns: int


@dataclass(slots=True)
class _File(_Node):
    data: bytes
    mtime_ns: int = 0


@dataclass(slots=True)
class _Directory(_Node):
    children: dict[str, _Node] = field(default_factory=dict[str, _Node])
    mtime_ns: int = 0


def _file_data(node: _Node, path: StandardPath) -> bytes:
    if isinstance(node, _File):
        return node.data
    raise InfFsIOError('未知节点类型', path=path)


class MemoryFileSystem:
    """纯内存、零宿主依赖的读写后端；v1 不保证线程安全。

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
            parent.children[name] = _File(data, mtime_ns=self._tick())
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
        return FileInfo(name=name, kind=FileKind.FILE, size=len(_file_data(node, path)), mtime_ns=node.mtime_ns)

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        parts = _split(path)
        node = self._walk(parts, path)
        if not isinstance(node, _Directory):
            raise InfFsNotADirectoryError('目标不是目录', path=path)
        for name in sorted(node.children):
            child = node.children[name]
            if isinstance(child, _Directory):
                yield FileInfo(name=name, kind=FileKind.DIRECTORY, size=None, mtime_ns=child.mtime_ns)
            else:
                yield FileInfo(
                    name=name, kind=FileKind.FILE, size=len(_file_data(child, path)), mtime_ns=child.mtime_ns
                )

    def read_bytes(self, path: StandardPath) -> bytes:
        parts = _split(path)
        node = self._walk(parts, path)
        if isinstance(node, _Directory):
            raise InfFsIsADirectoryError('目标是目录', path=path)
        return _file_data(node, path)

    def write_bytes(self, path: StandardPath, data: bytes) -> None:
        parts = _split(path)
        if not parts:
            raise InfFsIsADirectoryError('根目录不可写入', path=path)
        parent = self._walk_directory(parts[:-1], path)
        name = parts[-1]
        if isinstance(parent.children.get(name), _Directory):
            raise InfFsIsADirectoryError('目标是目录', path=path)
        parent.children[name] = _File(data, mtime_ns=self._tick())
        self._touch(parent)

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
