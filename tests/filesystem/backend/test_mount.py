"""MountTable：挂载能力、路由、虚拟目录与只读挂载。"""

from __future__ import annotations

import pytest

from infinity_filesystem import (
    InfFsInvalidPathError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
    InfFsNotFoundError,
    InfFsReadOnlyError,
    StandardPath,
)
from infinity_filesystem.filesystem import Absent, FileSystem, OpenMode, Unsupported, openfs, read_all, walk
from infinity_filesystem.filesystem.backend import MemoryFileSystem, MountTable
from infinity_filesystem.filesystem.capabilities import (
    Cursor,
    FileKind,
    MountEntry,
    ReadableDirectoryCapability,
    ReadableFileCapability,
    ReadableMountCapability,
    StatCapability,
    WritableDirectoryCapability,
    WritableFileCapability,
    WritableMountCapability,
)

ROOT = StandardPath('/')


def make_table() -> MountTable:
    return MountTable()


def mount(table: MountTable, name: str, file_system: FileSystem, readonly: bool = False) -> None:
    table.acquire_capability(ROOT, WritableMountCapability).mount(name, file_system, readonly)


def test_root_is_synthesized_directory() -> None:
    table = make_table()
    assert table.acquire_capability(ROOT, StatCapability).stat().kind is FileKind.DIRECTORY
    assert list(table.acquire_capability(ROOT, ReadableDirectoryCapability).entries()) == []


def test_mount_routes_capabilities_to_backend() -> None:
    table = make_table()
    backend = MemoryFileSystem()
    mount(table, 'data', backend)
    assert table.acquire_capability(StandardPath('/data'), StatCapability).stat().kind is FileKind.DIRECTORY
    directory = table.acquire_capability(StandardPath('/data'), WritableDirectoryCapability)
    directory.create('a.infd', b'hello')
    readable = table.acquire_capability(StandardPath('/data/a.infd'), ReadableFileCapability)
    assert read_all(readable, Cursor()) == b'hello'
    assert backend.acquire_capability(StandardPath('/a.infd'), StatCapability).stat().size == 5


def test_virtual_listing_and_unmount() -> None:
    table = make_table()
    mount(table, 'data', MemoryFileSystem())
    names = [entry.name for entry in table.acquire_capability(ROOT, ReadableDirectoryCapability).entries()]
    assert names == ['data']
    table.acquire_capability(ROOT, WritableMountCapability).unmount('data')
    assert isinstance(table.probe_capability(StandardPath('/data'), StatCapability), Absent)
    with pytest.raises(InfFsMountNotFoundError):
        table.acquire_capability(StandardPath('/data'), StatCapability)


def test_nested_mounts_and_merged_listing() -> None:
    table = make_table()
    mount(table, 'src', MemoryFileSystem())
    table.acquire_capability(StandardPath('/src'), WritableDirectoryCapability).create('app.infd', b'a')
    table.acquire_capability(StandardPath('/src'), WritableMountCapability).mount('vendor', MemoryFileSystem(), False)
    names = [
        entry.name for entry in table.acquire_capability(StandardPath('/src'), ReadableDirectoryCapability).entries()
    ]
    assert names == ['app.infd', 'vendor']
    nested = table.acquire_capability(StandardPath('/src/vendor'), WritableDirectoryCapability)
    nested.create('v.infd', b'v')
    readable = table.acquire_capability(StandardPath('/src/vendor/v.infd'), ReadableFileCapability)
    assert read_all(readable, Cursor()) == b'v'
    # 已被挂载覆盖但后端不存在 → NotFound；未被任何挂载覆盖 → MountNotFound
    with pytest.raises(InfFsNotFoundError):
        table.acquire_capability(StandardPath('/src/vendor/missing.infd'), ReadableFileCapability)
    with pytest.raises(InfFsMountNotFoundError):
        table.acquire_capability(StandardPath('/other/x.infd'), ReadableFileCapability)


def test_readonly_mount_rejects_write_capabilities() -> None:
    table = make_table()
    backend = MemoryFileSystem()
    backend.acquire_capability(ROOT, WritableDirectoryCapability).create('a.infd', b'x')
    mount(table, 'ro', backend, readonly=True)
    readable = table.acquire_capability(StandardPath('/ro/a.infd'), ReadableFileCapability)
    assert read_all(readable, Cursor()) == b'x'
    assert isinstance(table.probe_capability(StandardPath('/ro/a.infd'), WritableFileCapability), Unsupported)
    for capability in (WritableFileCapability, WritableDirectoryCapability, WritableMountCapability):
        with pytest.raises(InfFsReadOnlyError):
            table.acquire_capability(StandardPath('/ro'), capability)


def test_mount_conflicts_and_name_validation() -> None:
    table = make_table()
    mount(table, 'data', MemoryFileSystem())
    with pytest.raises(InfFsMountConflictError):
        mount(table, 'data', MemoryFileSystem())
    with pytest.raises(InfFsMountConflictError):
        mount(table, 'self', table)
    with pytest.raises(InfFsMountNotFoundError):
        table.acquire_capability(ROOT, WritableMountCapability).unmount('missing')
    with pytest.raises(InfFsInvalidPathError):
        mount(table, 'a/b', MemoryFileSystem())


def test_readable_mount_lists_entries() -> None:
    table = make_table()
    mount(table, 'a', MemoryFileSystem())
    mount(table, 'b', MemoryFileSystem(), readonly=True)
    entries = list(table.acquire_capability(ROOT, ReadableMountCapability).mounts())
    assert entries == [
        MountEntry(path=StandardPath('/a'), readonly=False),
        MountEntry(path=StandardPath('/b'), readonly=True),
    ]


def test_walk_over_mount_table() -> None:
    table = make_table()
    mount(table, 'data', MemoryFileSystem())
    table.acquire_capability(StandardPath('/data'), WritableDirectoryCapability).create('a.infd', b'')
    seen = {(str(path), entry.name) for path, entry in walk(table, ROOT)}
    assert seen == {('/', 'data'), ('/data', 'a.infd')}


def test_openfs_through_mount() -> None:
    table = make_table()
    mount(table, 'data', MemoryFileSystem())
    with openfs(table, StandardPath('/data/x.infd'), OpenMode.WRITE_TRUNCATE) as handle:
        handle.write(b'hi')
    with openfs(table, StandardPath('/data/x.infd')) as handle:
        assert handle.read() == b'hi'
