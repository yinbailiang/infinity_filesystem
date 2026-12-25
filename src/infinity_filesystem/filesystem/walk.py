"""遍历助手：``walk`` 与 ``acquire_at``。"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import TypeForm, cast

from ..errors import (
    InfFsAccessError,
    InfFsPathError,
    InfFsUnknownCapabilityError,
    InfFsUnsupportedCapabilityError,
)
from ..path import StandardPath
from .capabilities import DirectoryEntry, FileKind, ReadableDirectoryCapability
from .protocol import Absent, Capability, FileSystem, Unknown, Unsupported

__all__ = ['acquire_at', 'walk']

type SkipCallback = Callable[[StandardPath, str], None]


def _report(on_skip: SkipCallback | None, path: StandardPath, reason: str) -> None:
    if on_skip is not None:
        on_skip(path, reason)


def _read_directory(
    file_system: FileSystem,
    path: StandardPath,
    on_skip: SkipCallback | None,
) -> tuple[DirectoryEntry, ...] | None:
    resolved = file_system.resolve(path)
    if isinstance(resolved, Absent):
        _report(on_skip, path, 'denied' if isinstance(resolved.error, InfFsAccessError) else 'absent')
        return None
    probed = resolved.probe(ReadableDirectoryCapability)
    if probed is Unknown:
        _report(on_skip, path, 'unknown')
        return None
    if probed is Unsupported:
        _report(on_skip, path, 'unsupported')
        return None
    try:
        with probed as handler:
            return tuple(handler.entries())
    except InfFsAccessError:
        _report(on_skip, path, 'denied')
        return None
    except InfFsPathError:
        _report(on_skip, path, 'absent')
        return None


def walk(
    file_system: FileSystem,
    root: StandardPath,
    *,
    on_skip: SkipCallback | None = None,
) -> Iterator[tuple[StandardPath, DirectoryEntry]]:
    """前序 DFS 遍历；同层保持 ``entries()`` 顺序，不可读目录通过 ``on_skip`` 报告。"""
    pending: list[StandardPath] = [root]
    while pending:
        current = pending.pop()
        entries = _read_directory(file_system, current, on_skip)
        if entries is None:
            continue
        child_directories: list[StandardPath] = []
        for entry in entries:
            yield current, entry
            if entry.kind is FileKind.DIRECTORY:
                child_directories.append(current / entry.name)
        pending.extend(reversed(child_directories))


def acquire_at[CapabilityType: Capability](
    file_system: FileSystem,
    directory: StandardPath,
    name: str,
    capability: TypeForm[CapabilityType],
) -> CapabilityType:
    """在目录下按单段条目名获取单个能力。"""
    if not name or '/' in name or name in {'.', '..'}:
        raise ValueError('name 必须是单段条目名')
    path = directory / name
    resolved = file_system.resolve(path)
    if isinstance(resolved, Absent):
        raise resolved.error
    probed = resolved.probe(capability)
    capability_class = cast(type[Capability], capability)
    capability_name = capability_class.kind if hasattr(capability_class, 'kind') else capability_class.__qualname__
    if probed is Unknown:
        raise InfFsUnknownCapabilityError(f'后端不知道能力：{capability_name!r}', path=path)
    if probed is Unsupported:
        raise InfFsUnsupportedCapabilityError(f'后端不支持能力：{capability_name!r}', path=path)
    return cast(CapabilityType, probed)
