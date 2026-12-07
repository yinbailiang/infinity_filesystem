"""挂载表：把多个后端组合进同一个虚拟命名空间。"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TypeVar, cast

from ...errors import (
    InfFsError,
    InfFsInvalidPathError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
    InfFsNotFoundError,
    InfFsReadOnlyError,
    InfFsUnsupportedOperationError,
)
from ...path import StandardPath
from ..capabilities import (
    Capability,
    CapabilityAwareMixin,
    CaseSensitivity,
    CaseSensitivityCapability,
    Support,
    WritableCapability,
    is_write_capability,
    probe_capability,
)
from ..protocol import (
    FileHandle,
    FileInfo,
    FileKind,
    OpenMode,
    ReadableFileSystem,
    WritableFileSystem,
    is_case_sensitive,
    validate_open_mode,
)

__all__ = ['Mount', 'MountTable']

T = TypeVar('T')


@dataclass(frozen=True, slots=True)
class Mount:
    """一个挂载点及其后端。"""

    point: StandardPath
    filesystem: ReadableFileSystem
    readonly: bool = False


def _normalize(path: StandardPath) -> StandardPath:
    """挂载表入口规范化：折叠 ``.`` / ``..`` 并在根处截断。

    后端协议只接受已规范化的路径（不得包含 ``..``），故入口必须先归一化。
    """
    if not path.is_absolute():
        raise InfFsInvalidPathError('路径必须是绝对路径', path=path)
    if '\x00' in str(path):
        raise InfFsInvalidPathError('路径不得包含 NUL', path=path)
    stack: list[str] = []
    for part in path.parts[1:]:
        if part == '..':
            if stack:
                stack.pop()
            continue
        stack.append(part)
    return StandardPath('/' + '/'.join(stack)) if stack else StandardPath('/')


class MountTable(CapabilityAwareMixin):
    """虚拟命名空间挂载表；自身实现读写文件系统协议。"""

    def __init__(self) -> None:
        self._mounts: dict[tuple[str, ...], Mount] = {}

    # ---- 挂载管理 ----

    def mount(self, point: StandardPath, fs: ReadableFileSystem, *, readonly: bool = False) -> None:
        """在 ``point`` 挂载后端；挂载点必须为绝对路径。"""
        normalized = _normalize(point)
        key = normalized.parts
        if key in self._mounts:
            raise InfFsMountConflictError('挂载点已存在', path=normalized)
        if self._contains(fs):
            raise InfFsMountConflictError('挂载会形成环', path=normalized)
        self._mounts[key] = Mount(point=normalized, filesystem=fs, readonly=readonly)

    def unmount(self, point: StandardPath) -> None:
        """移除挂载点；不存在时抛 :class:`InfFsMountNotFoundError`。"""
        normalized = _normalize(point)
        if self._mounts.pop(normalized.parts, None) is None:
            raise InfFsMountNotFoundError('挂载点不存在', path=normalized)

    def mounts(self) -> tuple[Mount, ...]:
        """按挂载点排序返回当前挂载快照。"""
        return tuple(sorted(self._mounts.values(), key=lambda mount: str(mount.point)))

    @property
    def case_sensitive(self) -> bool:
        """命名空间大小写语义：任一已挂载后端不区分时为 ``False``（保守）。"""
        return all(is_case_sensitive(mount.filesystem) for mount in self._mounts.values())

    def _contains(self, fs: object) -> bool:
        if fs is self:
            return True
        if isinstance(fs, MountTable):
            return any(self._contains(mount.filesystem) for mount in fs._mounts.values())
        return False

    # ---- 路由与骨架 ----

    def _route(self, parts: tuple[str, ...]) -> tuple[Mount, StandardPath] | None:
        for index in range(len(parts), 0, -1):
            mount = self._mounts.get(parts[:index])
            if mount is None:
                continue
            remainder = parts[index:]
            local = StandardPath('/' + '/'.join(remainder)) if remainder else StandardPath('/')
            return mount, local
        return None

    def _skeleton(self) -> set[tuple[str, ...]]:
        directories: set[tuple[str, ...]] = {('/',)}
        for key in self._mounts:
            for index in range(1, len(key) + 1):
                directories.add(key[:index])
        return directories

    def _child_directories(self, parts: tuple[str, ...]) -> list[str]:
        depth = len(parts) + 1
        return sorted({key[-1] for key in self._skeleton() if len(key) == depth and key[: len(parts)] == parts})

    def _require_writable(self, path: StandardPath) -> tuple[WritableFileSystem, StandardPath]:
        routed = self._route(path.parts)
        if routed is None:
            raise InfFsMountNotFoundError('路径未挂载', path=path)
        mount, local = routed
        if mount.readonly:
            raise InfFsReadOnlyError('挂载点是只读的', path=path)
        fs = mount.filesystem
        if not isinstance(fs, WritableFileSystem):
            raise InfFsUnsupportedOperationError('后端不支持写操作', path=path)
        return fs, local

    def _reject_mount_point(self, path: StandardPath) -> None:
        if path.parts in self._mounts:
            raise InfFsMountConflictError('挂载点只能通过 unmount 移除', path=path)

    def _call(self, path: StandardPath, operation: Callable[[], T]) -> T:
        try:
            return operation()
        except InfFsError as exc:
            if exc.path == path:
                raise
            raise exc.with_path(path) from exc

    # ---- 协议实现 ----

    def stat(self, path: StandardPath) -> FileInfo:
        normalized = _normalize(path)
        routed = self._route(normalized.parts)
        if routed is not None:
            mount, local = routed
            info = self._call(normalized, lambda: mount.filesystem.stat(local))
            if local.parts == ('/',):
                return FileInfo(name=normalized.name, kind=info.kind, size=info.size, mtime_ns=info.mtime_ns)
            return info
        if normalized.parts in self._skeleton():
            name = normalized.parts[-1] if len(normalized.parts) > 1 else ''
            return FileInfo(name=name, kind=FileKind.DIRECTORY, size=None)
        raise InfFsNotFoundError('路径不存在', path=normalized)

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        normalized = _normalize(path)
        entries: dict[str, FileInfo] = {}
        routed = self._route(normalized.parts)
        if routed is not None:
            mount, local = routed
            try:
                for info in mount.filesystem.iterdir(local):
                    entries[info.name] = info
            except InfFsError as exc:
                if exc.path == normalized:
                    raise
                raise exc.with_path(normalized) from exc
        elif normalized.parts not in self._skeleton():
            raise InfFsNotFoundError('路径不存在', path=normalized)
        for name in self._child_directories(normalized.parts):
            entries[name] = FileInfo(name=name, kind=FileKind.DIRECTORY, size=None)
        for name in sorted(entries):
            yield entries[name]

    def probe[TCap: Capability](self, path: StandardPath, capability: type[TCap]) -> TCap:
        if capability is CaseSensitivityCapability:
            values = [
                probe_capability(mount.filesystem, mount.point, CaseSensitivityCapability).value
                for mount in self._mounts.values()
            ]
            if any(value is CaseSensitivity.INSENSITIVE for value in values):
                value = CaseSensitivity.INSENSITIVE
            elif values and all(value is CaseSensitivity.SENSITIVE for value in values):
                value = CaseSensitivity.SENSITIVE
            else:
                value = CaseSensitivity.UNKNOWN
            return cast(TCap, CaseSensitivityCapability(value))
        normalized = _normalize(path)
        routed = self._route(normalized.parts)
        if routed is None:
            return capability.unsupported()
        mount, local = routed
        if mount.readonly and is_write_capability(capability):
            return capability.unsupported()
        if capability is WritableCapability:
            if not isinstance(mount.filesystem, WritableFileSystem):
                return capability.unsupported()
            return cast(TCap, WritableCapability(Support.YES))
        return probe_capability(mount.filesystem, local, capability)

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle:
        validate_open_mode(mode)
        normalized = _normalize(path)
        routed = self._route(normalized.parts)
        if routed is None:
            raise InfFsMountNotFoundError('路径未挂载', path=normalized)
        mount, local = routed
        if mode & OpenMode.WRITE:
            if mount.readonly:
                raise InfFsReadOnlyError('挂载点是只读的', path=normalized)
            if not isinstance(mount.filesystem, WritableFileSystem):
                raise InfFsUnsupportedOperationError('后端不支持写操作', path=normalized)
        return self._call(normalized, lambda: mount.filesystem.open(local, mode=mode))

    def mkdir(self, path: StandardPath, *, parents: bool = False, exist_ok: bool = False) -> None:
        normalized = _normalize(path)
        fs, local = self._require_writable(normalized)
        self._call(normalized, lambda: fs.mkdir(local, parents=parents, exist_ok=exist_ok))

    def unlink(self, path: StandardPath, *, missing_ok: bool = False) -> None:
        normalized = _normalize(path)
        self._reject_mount_point(normalized)
        fs, local = self._require_writable(normalized)
        self._call(normalized, lambda: fs.unlink(local, missing_ok=missing_ok))

    def rmdir(self, path: StandardPath) -> None:
        normalized = _normalize(path)
        self._reject_mount_point(normalized)
        fs, local = self._require_writable(normalized)
        self._call(normalized, lambda: fs.rmdir(local))
