"""挂载表：把多个后端拼进同一命名空间；挂载本身是一种能力。

- 路由：按路径做最长前缀匹配，命中后剥离挂载点，后端只看到自己的根内路径；
- 虚拟目录：``/``、挂载点祖先由挂载表合成；已挂载目录会把子挂载点合并进枚举；
- 只读挂载：写类能力在获取时抛 ``InfFsReadOnlyError``；
- 挂载与卸载只能通过 ``WritableMountCapability`` 完成，挂载表不提供公开 ``mount()``。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from inspect import Traceback
from typing import TypeForm, cast

from ...errors import (
    InfFsInvalidPathError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
    InfFsReadOnlyError,
)
from ...path import StandardPath
from ..capabilities import (
    POSIX_NAMES,
    DirectoryEntry,
    FileInfo,
    FileKind,
    MountEntry,
    MtimeInfo,
    NameSemantics,
    ReadableDirectoryCapability,
    ReadableDirectoryHandler,
    ReadableMountCapability,
    ReadableMountHandler,
    StatCapability,
    StatHandler,
    WritableMountCapability,
    WritableMountHandler,
    is_write_capability,
)
from ..protocol import Absent, Capability, File, FileSystem, Resolved, Unknown, Unsupported

__all__ = ['MountTable']

ROOT = StandardPath('/')


@dataclass(frozen=True)
class _Mount:
    file_system: FileSystem
    readonly: bool


class _MergedDirectoryHandler:
    def __init__(self, inner: ReadableDirectoryHandler | None, child_names: tuple[str, ...]) -> None:
        self._inner = inner
        self._child_names = child_names

    def entries(self) -> Iterator[DirectoryEntry]:
        merged: dict[str, DirectoryEntry] = {}
        if self._inner is not None:
            for entry in self._inner.entries():
                merged[entry.name] = entry
        for name in self._child_names:
            merged[name] = DirectoryEntry(name=name, kind=FileKind.DIRECTORY)
        return iter(tuple(merged[name] for name in sorted(merged)))


class _MergedDirectoryCapability(ReadableDirectoryCapability):
    """把后端目录枚挙与挂载表子挂载点合并。"""

    def __init__(self, inner: ReadableDirectoryCapability | None, child_names: tuple[str, ...]) -> None:
        self._inner = inner
        self._child_names = child_names
        self._entered_inner: ReadableDirectoryCapability | None = None

    @property
    def names(self) -> NameSemantics:
        if self._inner is not None:
            return self._inner.names
        return POSIX_NAMES

    def __enter__(self) -> ReadableDirectoryHandler:
        inner_handler: ReadableDirectoryHandler | None = None
        if self._inner is not None:
            inner_handler = self._inner.__enter__()
            self._entered_inner = self._inner
        return _MergedDirectoryHandler(inner_handler, self._child_names)

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        inner = self._entered_inner
        self._entered_inner = None
        if inner is not None:
            inner.__exit__(exc_type, exc, tb)


class _TableReadableMountCapability(ReadableMountCapability):
    def __init__(self, table: MountTable, path: StandardPath) -> None:
        self._table = table
        self._path = path

    def __enter__(self) -> ReadableMountHandler:
        return self

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        return None

    def mounts(self) -> Iterator[MountEntry]:
        return iter(self._table.mount_entries(self._path))


class _TableWritableMountCapability(WritableMountCapability):
    def __init__(self, table: MountTable, path: StandardPath) -> None:
        self._table = table
        self._path = path

    def __enter__(self) -> WritableMountHandler:
        return self

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        return None

    def mount(self, name: str, filesystem: FileSystem, readonly: bool) -> None:
        self._table.mount_child(self._path, name, filesystem, readonly)

    def unmount(self, name: str) -> None:
        self._table.unmount_child(self._path, name)


class _VirtualStatCapability(StatCapability):
    def __init__(self, path: StandardPath) -> None:
        self._path = path

    @property
    def mtime(self) -> MtimeInfo | None:
        return None

    def __enter__(self) -> StatHandler:
        return self

    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None:
        return None

    def stat(self) -> FileInfo:
        return FileInfo(name=self._path.name, kind=FileKind.DIRECTORY)


class _VirtualFile:
    """挂载表合成的虚拟目录节点。"""

    __slots__ = ('_path', '_table', 'f_pos')

    def __init__(self, table: MountTable, path: StandardPath) -> None:
        self._table = table
        self._path = path
        self.f_pos = 0

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        cap = cast(type[Capability], capability)
        if cap is StatCapability:
            return cast(CapabilityType, _VirtualStatCapability(self._path))
        if cap is ReadableDirectoryCapability:
            child_names = self._table.virtual_child_names(self._path)
            return cast(CapabilityType, _MergedDirectoryCapability(None, child_names))
        if cap is ReadableMountCapability:
            return cast(CapabilityType, _TableReadableMountCapability(self._table, self._path))
        if cap is WritableMountCapability:
            return cast(CapabilityType, _TableWritableMountCapability(self._table, self._path))
        return Unsupported


class _MountedFile:
    """把挂载表路径映射到后端 file，并在探测处处理只读与子挂载合并。"""

    __slots__ = ('_inner', '_mount', '_mount_path', '_path', '_table', 'f_pos')

    def __init__(
        self,
        table: MountTable,
        path: StandardPath,
        mount_path: StandardPath,
        mount: _Mount,
        inner: File,
    ) -> None:
        self._table = table
        self._path = path
        self._mount_path = mount_path
        self._mount = mount
        self._inner = inner
        self.f_pos = inner.f_pos

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        cap = cast(type[Capability], capability)
        if is_write_capability(cap) and self._mount.readonly:
            raise InfFsReadOnlyError('只读挂载拒绝写能力', path=self._path)
        if cap is ReadableMountCapability or cap is WritableMountCapability:
            if self._path == self._mount_path:
                if cap is ReadableMountCapability:
                    return cast(CapabilityType, _TableReadableMountCapability(self._table, self._path))
                return cast(CapabilityType, _TableWritableMountCapability(self._table, self._path))
            return self._inner.probe(capability)
        if cap is ReadableDirectoryCapability:
            child_names = self._table.direct_child_mount_names(self._path)
            probed = self._inner.probe(capability)
            if not child_names:
                return probed
            inner_capability = (
                None if probed is Unknown or probed is Unsupported else cast(ReadableDirectoryCapability, probed)
            )
            return cast(CapabilityType, _MergedDirectoryCapability(inner_capability, child_names))
        return self._inner.probe(capability)


class MountTable:
    """命名空间挂载表；自身实现 ``FileSystem`` 协议，可被再次挂载。"""

    __slots__ = ('_mounts',)

    def __init__(self) -> None:
        self._mounts: dict[StandardPath, _Mount] = {}

    def _validate(self, path: StandardPath) -> None:
        if not path.is_absolute():
            raise InfFsInvalidPathError('挂载表只接受绝对路径', path=path)
        if '..' in path.parts:
            raise InfFsInvalidPathError('挂载表不接受 .. 分量', path=path)

    def _match_mount(self, path: StandardPath) -> tuple[StandardPath, _Mount] | None:
        best: StandardPath | None = None
        for mounted in self._mounts:
            if (path == mounted or path.is_relative_to(mounted)) and (
                best is None or len(mounted.parts) > len(best.parts)
            ):
                best = mounted
        if best is None:
            return None
        return best, self._mounts[best]

    def _is_virtual(self, path: StandardPath) -> bool:
        if path == ROOT:
            return True
        return any(mounted != path and mounted.is_relative_to(path) for mounted in self._mounts)

    def virtual_child_names(self, path: StandardPath) -> tuple[str, ...]:
        names: set[str] = set()
        for mounted in self._mounts:
            if mounted != path and mounted.is_relative_to(path):
                relative = mounted.relative_to(path)
                parts = relative.parts
                if parts:
                    names.add(parts[0])
        return tuple(sorted(names))

    def direct_child_mount_names(self, path: StandardPath) -> tuple[str, ...]:
        names = {mounted.name for mounted in self._mounts if mounted.parent == path and mounted != path}
        return tuple(sorted(names))

    def mount_entries(self, path: StandardPath) -> tuple[MountEntry, ...]:
        entries = [
            MountEntry(path=mounted, readonly=mount.readonly)
            for mounted, mount in self._mounts.items()
            if mounted != path and mounted.is_relative_to(path)
        ]
        entries.sort(key=lambda entry: str(entry.path))
        return tuple(entries)

    def _contains(self, target: FileSystem) -> bool:
        for mount in self._mounts.values():
            file_system = mount.file_system
            if file_system is target:
                return True
            if isinstance(file_system, MountTable) and file_system._contains(target):
                return True
        return False

    def mount_child(self, directory: StandardPath, name: str, file_system: FileSystem, readonly: bool) -> None:
        try:
            POSIX_NAMES.validate(name)
        except InfFsInvalidPathError as exc:
            raise exc.with_path(directory / name) from None
        full_path = directory / name
        if full_path in self._mounts:
            raise InfFsMountConflictError('挂载点已存在', path=full_path)
        if file_system is self or (isinstance(file_system, MountTable) and file_system._contains(self)):
            raise InfFsMountConflictError('挂载构成环', path=full_path)
        self._mounts[full_path] = _Mount(file_system=file_system, readonly=readonly)

    def unmount_child(self, directory: StandardPath, name: str) -> None:
        try:
            POSIX_NAMES.validate(name)
        except InfFsInvalidPathError as exc:
            raise exc.with_path(directory / name) from None
        full_path = directory / name
        if full_path not in self._mounts:
            raise InfFsMountNotFoundError('挂载点不存在', path=full_path)
        for mounted in [item for item in self._mounts if item == full_path or item.is_relative_to(full_path)]:
            del self._mounts[mounted]

    def resolve(self, path: StandardPath) -> Resolved:
        try:
            self._validate(path)
        except InfFsInvalidPathError as exc:
            return Absent(exc)
        matched = self._match_mount(path)
        if matched is not None:
            mount_path, mount = matched
            local = ROOT if path == mount_path else StandardPath('/', path.relative_to(mount_path))
            inner = mount.file_system.resolve(local)
            if isinstance(inner, Absent):
                return inner
            return _MountedFile(self, path, mount_path, mount, inner)
        if self._is_virtual(path):
            return _VirtualFile(self, path)
        return Absent(InfFsMountNotFoundError('没有挂载覆盖目标路径', path=path))
