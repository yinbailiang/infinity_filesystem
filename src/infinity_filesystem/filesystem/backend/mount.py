"""挂载表：把多个后端拼进同一命名空间；挂载本身是一种能力。

- 路由：按路径分量做最长前缀匹配，命中后剥离挂载点，后端只看到自己的根内路径；
- 虚拟目录：``/``、挂载点及其祖先由挂载表合成（``stat`` 为目录，``entries``
  列出子挂载点；已挂载目录会把子挂载点合并进枚举）；
- 只读挂载：写类能力（文件写/截断/目录写/挂载写）在获取时抛 ``InfFsReadOnlyError``；
- 挂载与卸载只能通过 ``WritableMountCapability`` 完成，挂载表不提供公开的
  ``mount()`` 方法——持有能力才持有权限。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import cast

from ...errors import (
    InfFsInvalidPathError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
    InfFsReadOnlyError,
    InfFsUnsupportedOperationError,
)
from ...path import StandardPath
from ..capabilities import (
    DirectoryEntry,
    FileInfo,
    FileKind,
    MountEntry,
    ReadableDirectoryCapability,
    ReadableMountCapability,
    StatCapability,
    WritableMountCapability,
    is_write_capability,
)
from ..protocol import (
    Absent,
    Capability,
    FileSystem,
    FileSystemMixin,
    Known,
    ProbeResult,
    Unsupported,
    capability,
)

__all__ = ['MountTable']

ROOT = StandardPath('/')

_MOUNT_CAPABILITIES: frozenset[type[Capability]] = frozenset({ReadableMountCapability, WritableMountCapability})


def _validate_name(name: str, path: StandardPath) -> None:
    if not name or '/' in name or name in {'.', '..'}:
        raise InfFsInvalidPathError('条目名必须是单个路径分量', path=path)


class MountTable(FileSystemMixin):
    """命名空间挂载表；自身实现 ``FileSystem`` 协议，可被再次挂载。"""

    __slots__ = ('_mounts',)

    _mounts: dict[StandardPath, tuple[FileSystem, bool]]

    def __init__(self) -> None:
        self._mounts = {}

    # ---- 路由与虚拟目录 ----

    def _route(self, path: StandardPath) -> tuple[FileSystem, StandardPath, bool] | None:
        best: StandardPath | None = None
        for mounted in self._mounts:
            if (path == mounted or path.is_relative_to(mounted)) and (
                best is None or len(mounted.parts) > len(best.parts)
            ):
                best = mounted
        if best is None:
            return None
        backend, readonly = self._mounts[best]
        relative = path.relative_to(best)
        local = ROOT if str(relative) == '.' else StandardPath(f'/{relative}')
        return backend, local, readonly

    def _is_virtual(self, path: StandardPath) -> bool:
        if path == ROOT:
            return True
        return any(mounted != path and mounted.is_relative_to(path) for mounted in self._mounts)

    def _virtual_children(self, path: StandardPath) -> set[str]:
        names: set[str] = set()
        for mounted in self._mounts:
            if mounted != path and mounted.is_relative_to(path):
                first = str(mounted.relative_to(path)).split('/', 1)[0]
                names.add(first)
        return names

    def _require_directoryish(self, path: StandardPath) -> None:
        if self._route(path) is None and not self._is_virtual(path):
            raise InfFsMountNotFoundError('没有挂载覆盖目标路径', path=path)

    # ---- 协议实现（路由 + 合成） ----

    def acquire_capability[TCapability: Capability](
        self, path: StandardPath, capability: type[TCapability]
    ) -> TCapability:
        if capability in _MOUNT_CAPABILITIES:
            if capability is WritableMountCapability:
                routed = self._route(path)
                if routed is not None and routed[2]:
                    raise InfFsReadOnlyError('只读挂载下不可变更挂载', path=path)
            return super().acquire_capability(path, capability)
        routed = self._route(path)
        if routed is None:
            if not self._is_virtual(path):
                raise InfFsMountNotFoundError('没有挂载覆盖目标路径', path=path)
            return cast(TCapability, self._acquire_virtual(path, capability))
        backend, local, readonly = routed
        if readonly and is_write_capability(capability):
            raise InfFsReadOnlyError('只读挂载拒绝写能力', path=path)
        if capability is ReadableDirectoryCapability:
            return cast(TCapability, self._acquire_merged_entries(backend, local, path))
        return backend.acquire_capability(local, capability)

    def probe_capability[TCapability: Capability](
        self, path: StandardPath, capability: type[TCapability]
    ) -> ProbeResult[TCapability]:
        if capability in _MOUNT_CAPABILITIES:
            if capability is WritableMountCapability:
                routed = self._route(path)
                if routed is not None and routed[2]:
                    return Unsupported()
            return super().probe_capability(path, capability)
        routed = self._route(path)
        if routed is None:
            if not self._is_virtual(path):
                return Absent()
            try:
                return Known(capability=cast(TCapability, self._acquire_virtual(path, capability)))
            except InfFsUnsupportedOperationError:
                return Unsupported()
        backend, local, readonly = routed
        if readonly and is_write_capability(capability):
            return Unsupported()
        if capability is ReadableDirectoryCapability:
            return Known(capability=cast(TCapability, self._acquire_merged_entries(backend, local, path)))
        return backend.probe_capability(local, capability)

    # ---- 虚拟节点 ----

    def _synthetic_stat(self, path: StandardPath) -> StatCapability:
        info = FileInfo(name=path.name, kind=FileKind.DIRECTORY)

        def stat() -> FileInfo:
            return info

        return StatCapability(stat=stat)

    def _synthetic_entries(self, path: StandardPath) -> ReadableDirectoryCapability:
        def entries() -> Iterator[DirectoryEntry]:
            return iter(
                [DirectoryEntry(name=name, kind=FileKind.DIRECTORY) for name in sorted(self._virtual_children(path))]
            )

        return ReadableDirectoryCapability(entries=entries)

    def _acquire_virtual(self, path: StandardPath, capability: type[Capability]) -> Capability:
        if capability is StatCapability:
            return self._synthetic_stat(path)
        if capability is ReadableDirectoryCapability:
            return self._synthetic_entries(path)
        raise InfFsUnsupportedOperationError('虚拟目录不支持该能力', path=path)

    def _acquire_merged_entries(
        self, backend: FileSystem, local: StandardPath, path: StandardPath
    ) -> ReadableDirectoryCapability:
        base = backend.acquire_capability(local, ReadableDirectoryCapability)
        virtual = self._virtual_children(path)

        def entries() -> Iterator[DirectoryEntry]:
            merged: dict[str, DirectoryEntry] = {}
            for entry in base.entries():
                merged[entry.name] = entry
            for name in virtual:
                merged.setdefault(name, DirectoryEntry(name=name, kind=FileKind.DIRECTORY))
            return iter([merged[name] for name in sorted(merged)])

        return ReadableDirectoryCapability(names=base.names, entries=entries)

    # ---- 挂载能力 ----

    @capability
    def _readable_mount(self, path: StandardPath) -> ReadableMountCapability:
        self._require_directoryish(path)

        def mounts() -> Iterator[MountEntry]:
            points = sorted(
                (mounted for mounted in self._mounts if mounted != path and mounted.is_relative_to(path)),
                key=str,
            )
            return iter([MountEntry(path=point, readonly=self._mounts[point][1]) for point in points])

        return ReadableMountCapability(mounts=mounts)

    @capability
    def _writable_mount(self, path: StandardPath) -> WritableMountCapability:
        self._require_directoryish(path)

        def mount(name: str, filesystem: FileSystem, readonly: bool) -> None:
            _validate_name(name, path)
            point = path / name
            if filesystem is self:
                raise InfFsMountConflictError('禁止把挂载表挂载到自身', path=point)
            if point in self._mounts:
                raise InfFsMountConflictError('挂载点已被占用', path=point)
            self._mounts[point] = (filesystem, readonly)

        def unmount(name: str) -> None:
            _validate_name(name, path)
            point = path / name
            if point not in self._mounts:
                raise InfFsMountNotFoundError('该路径不是挂载点', path=point)
            del self._mounts[point]

        return WritableMountCapability(mount=mount, unmount=unmount)
