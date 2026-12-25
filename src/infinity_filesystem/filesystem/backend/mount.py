"""挂载表：把多个后端拼进同一命名空间；挂载本身是一种能力。

- 路由：按路径做最长前缀匹配，命中后剥离挂载点，后端只看到自己的根内路径；
- 虚拟目录：``/``、挂载点祖先由挂载表合成；已挂载目录会把子挂载点合并进枚举；
- 只读挂载：写类能力在 ``probe`` 返回 ``Unsupported``（``acquire`` 抛 ``InfFsUnsupportedCapabilityError``）；
- 挂载与卸载只能通过 ``WritableMountCapability`` 完成，挂载表不提供公开 ``mount()``。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from types import TracebackType
from typing import Any, TypeForm, cast

from ...errors import (
    InfFsError,
    InfFsInvalidPathError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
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
    is_known_capability,
    is_write_capability,
)
from ..protocol import Absent, Capability, CapabilityHandler, File, FileSystem, Resolved, Unknown, Unsupported

__all__ = ['MountTable']

ROOT = StandardPath('/')

type _MountEntryProvider = Callable[[StandardPath], tuple[MountEntry, ...]]
type _ChildNameProvider = Callable[[StandardPath], tuple[str, ...]]
type _MountOperation = Callable[[StandardPath, str, FileSystem, bool], None]
type _UnmountOperation = Callable[[StandardPath, str], None]

type _CapabilityProxyFactory = Callable[[Capability, StandardPath], Capability]

_capability_proxy_factories: dict[type[Capability], _CapabilityProxyFactory] = {}


def _relocate_error(exc: InfFsError, mount_path: StandardPath) -> InfFsError:
    path = exc.path
    if path is None or not path.is_absolute():
        return exc
    relocated = mount_path if path == ROOT else mount_path / path.relative_to(ROOT)
    return exc.with_path(relocated)


class _RemappingHandler:
    """处理器代理：把后端本地路径错误改写为命名空间路径。"""

    __slots__ = ('_handler', '_mount_path')

    def __init__(self, handler: CapabilityHandler, mount_path: StandardPath) -> None:
        self._handler = handler
        self._mount_path = mount_path

    def __getattr__(self, name: str) -> Any:
        attribute: Any = getattr(self._handler, name)
        if not callable(attribute):
            return attribute

        def invoke(*args: Any, **kwargs: Any) -> Any:
            try:
                return attribute(*args, **kwargs)
            except InfFsError as exc:
                raise _relocate_error(exc, self._mount_path) from exc

        return invoke


def _proxy_init(self: Any, capability: Capability, mount_path: StandardPath) -> None:
    self._capability_proxy_target = capability
    self._capability_proxy_path = mount_path


def _proxy_enter(self: Any) -> _RemappingHandler:
    target = cast(Capability, self._capability_proxy_target)
    mount_path = cast(StandardPath, self._capability_proxy_path)
    try:
        handler = target.__enter__()
    except InfFsError as exc:
        raise _relocate_error(exc, mount_path) from exc
    return _RemappingHandler(handler, mount_path)


def _proxy_exit(
    self: Any,
    exc_type: type[BaseException] | None,
    exc: BaseException | None,
    tb: TracebackType | None,
) -> None:
    self._capability_proxy_target.__exit__(exc_type, exc, tb)


def _delegated_property(name: str) -> property:
    def getter(self: Any) -> Any:
        return getattr(self._capability_proxy_target, name)

    return property(getter)


def _proxy_factory(base: type[Capability]) -> _CapabilityProxyFactory:
    factory = _capability_proxy_factories.get(base)
    if factory is not None:
        return factory
    namespace: dict[str, Any] = {
        '__init__': _proxy_init,
        '__enter__': _proxy_enter,
        '__exit__': _proxy_exit,
    }
    for klass in base.__mro__:
        for name, member in vars(klass).items():
            if isinstance(member, property) and name not in namespace:
                namespace[name] = _delegated_property(name)
    factory = cast(_CapabilityProxyFactory, type(f'_{base.__name__}Remapped', (base,), namespace))
    _capability_proxy_factories[base] = factory
    return factory


def _remap_capability[CapabilityType: Capability](
    capability: CapabilityType, mount_path: StandardPath
) -> CapabilityType:
    factory = _proxy_factory(type(capability))
    return cast(CapabilityType, factory(capability, mount_path))


def _remap_probe[CapabilityType: Capability](
    probed: CapabilityType | Unsupported | Unknown, mount_path: StandardPath
) -> CapabilityType | Unsupported | Unknown:
    if probed is Unsupported or probed is Unknown:
        return probed
    return _remap_capability(cast(CapabilityType, probed), mount_path)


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

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        inner = self._entered_inner
        self._entered_inner = None
        if inner is not None:
            inner.__exit__(exc_type, exc, tb)


class _TableReadableMountCapability(ReadableMountCapability):
    def __init__(self, entries_for: _MountEntryProvider, path: StandardPath) -> None:
        self._entries_for = entries_for
        self._path = path

    def __enter__(self) -> ReadableMountHandler:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def mounts(self) -> Iterator[MountEntry]:
        return iter(self._entries_for(self._path))


class _TableWritableMountCapability(WritableMountCapability):
    def __init__(
        self,
        mount_operation: _MountOperation,
        unmount_operation: _UnmountOperation,
        path: StandardPath,
    ) -> None:
        self._mount_operation = mount_operation
        self._unmount_operation = unmount_operation
        self._path = path

    def __enter__(self) -> WritableMountHandler:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def mount(self, name: str, filesystem: FileSystem, readonly: bool) -> None:
        self._mount_operation(self._path, name, filesystem, readonly)

    def unmount(self, name: str) -> None:
        self._unmount_operation(self._path, name)


class _VirtualStatCapability(StatCapability):
    def __init__(self, path: StandardPath) -> None:
        self._path = path

    @property
    def mtime(self) -> MtimeInfo | None:
        return None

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
        return FileInfo(name=self._path.name, kind=FileKind.DIRECTORY)


class _VirtualFile:
    """挂载表合成的虚拟目录节点。"""

    __slots__ = ('_child_names', '_entries_for', '_mount_operation', '_path', '_unmount_operation')

    def __init__(
        self,
        path: StandardPath,
        *,
        child_names: _ChildNameProvider,
        entries_for: _MountEntryProvider,
        mount_operation: _MountOperation,
        unmount_operation: _UnmountOperation,
    ) -> None:
        self._path = path
        self._child_names = child_names
        self._entries_for = entries_for
        self._mount_operation = mount_operation
        self._unmount_operation = unmount_operation

    @property
    def canonical_path(self) -> StandardPath:
        return self._path

    @property
    def name_semantics(self) -> NameSemantics:
        return POSIX_NAMES

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        cap = cast(type[Capability], capability)
        if cap is StatCapability:
            return cast(CapabilityType, _VirtualStatCapability(self._path))
        if cap is ReadableDirectoryCapability:
            return cast(CapabilityType, _MergedDirectoryCapability(None, self._child_names(self._path)))
        if cap is ReadableMountCapability:
            return cast(CapabilityType, _TableReadableMountCapability(self._entries_for, self._path))
        if cap is WritableMountCapability:
            return cast(
                CapabilityType,
                _TableWritableMountCapability(self._mount_operation, self._unmount_operation, self._path),
            )
        if is_known_capability(cap):
            return Unsupported
        return Unknown


class _MountedFile:
    """把挂载表路径映射到后端 file，并在探测处处理只读与子挂载合并。"""

    __slots__ = (
        '_child_names',
        '_entries_for',
        '_inner',
        '_mount',
        '_mount_operation',
        '_mount_path',
        '_path',
        '_unmount_operation',
    )

    def __init__(
        self,
        path: StandardPath,
        mount_path: StandardPath,
        mount: _Mount,
        inner: File,
        *,
        child_names: _ChildNameProvider,
        entries_for: _MountEntryProvider,
        mount_operation: _MountOperation,
        unmount_operation: _UnmountOperation,
    ) -> None:
        self._path = path
        self._mount_path = mount_path
        self._mount = mount
        self._inner = inner
        self._child_names = child_names
        self._entries_for = entries_for
        self._mount_operation = mount_operation
        self._unmount_operation = unmount_operation

    @property
    def canonical_path(self) -> StandardPath:
        inner = self._inner.canonical_path
        if inner == ROOT:
            return self._mount_path
        return self._mount_path / inner.relative_to(ROOT)

    @property
    def name_semantics(self) -> NameSemantics:
        return self._inner.name_semantics

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        cap = cast(type[Capability], capability)
        if is_write_capability(cap) and self._mount.readonly:
            return Unsupported
        if cap is ReadableMountCapability or cap is WritableMountCapability:
            if self._path == self._mount_path:
                if cap is ReadableMountCapability:
                    return cast(CapabilityType, _TableReadableMountCapability(self._entries_for, self._path))
                return cast(
                    CapabilityType,
                    _TableWritableMountCapability(self._mount_operation, self._unmount_operation, self._path),
                )
            return _remap_probe(self._inner.probe(capability), self._mount_path)
        if cap is ReadableDirectoryCapability:
            child_names = self._child_names(self._path)
            probed = self._inner.probe(capability)
            if not child_names:
                return _remap_probe(probed, self._mount_path)
            inner_capability = (
                None if probed is Unknown or probed is Unsupported else cast(ReadableDirectoryCapability, probed)
            )
            merged = _MergedDirectoryCapability(inner_capability, child_names)
            return cast(CapabilityType, _remap_capability(merged, self._mount_path))
        return _remap_probe(self._inner.probe(capability), self._mount_path)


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

    def _virtual_child_names(self, path: StandardPath) -> tuple[str, ...]:
        names: set[str] = set()
        for mounted in self._mounts:
            if mounted != path and mounted.is_relative_to(path):
                relative = mounted.relative_to(path)
                parts = relative.parts
                if parts:
                    names.add(parts[0])
        return tuple(sorted(names))

    def _direct_child_mount_names(self, path: StandardPath) -> tuple[str, ...]:
        names = {mounted.name for mounted in self._mounts if mounted.parent == path and mounted != path}
        return tuple(sorted(names))

    def _mount_entries(self, path: StandardPath) -> tuple[MountEntry, ...]:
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

    def _mount(self, directory: StandardPath, name: str, file_system: FileSystem, readonly: bool) -> None:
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

    def _unmount(self, directory: StandardPath, name: str) -> None:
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
                return Absent(inner.error.with_path(path))
            return _MountedFile(
                path,
                mount_path,
                mount,
                inner,
                child_names=self._direct_child_mount_names,
                entries_for=self._mount_entries,
                mount_operation=self._mount,
                unmount_operation=self._unmount,
            )
        if self._is_virtual(path):
            return _VirtualFile(
                path,
                child_names=self._virtual_child_names,
                entries_for=self._mount_entries,
                mount_operation=self._mount,
                unmount_operation=self._unmount,
            )
        return Absent(InfFsMountNotFoundError('没有挂载覆盖目标路径', path=path))
