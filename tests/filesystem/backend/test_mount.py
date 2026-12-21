"""MountTable：挂载能力、路由、虚拟目录与只读挂载。"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any, cast

import pytest

from infinity_filesystem import (
    InfFsInvalidPathError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
    InfFsNotFoundError,
    InfFsReadOnlyError,
    StandardPath,
)
from infinity_filesystem.filesystem import (
    Absent,
    FileSystem,
    OpenMode,
    acquire,
    openfs,
    read_all,
    walk,
)
from infinity_filesystem.filesystem.backend import MemoryFileSystem, MountTable
from infinity_filesystem.filesystem.capabilities import (
    FileKind,
    MountEntry,
    ReadableDirectoryCapability,
    ReadableDirectoryHandler,
    ReadableFileCapability,
    ReadableFileHandler,
    ReadableMountCapability,
    ReadableMountHandler,
    StatCapability,
    StatHandler,
    WritableDirectoryCapability,
    WritableDirectoryHandler,
    WritableFileCapability,
    WritableMountCapability,
)

ROOT = StandardPath('/')


def make_table() -> MountTable:
    return MountTable()


def mount(table: MountTable, name: str, file_system: FileSystem, readonly: bool = False) -> None:
    (capability_object,) = acquire[WritableMountCapability](table, ROOT)
    with capability_object as mounter:
        mounter.mount(name, file_system, readonly)


@contextmanager
def stat_of(file_system: FileSystem, path: StandardPath) -> Generator[StatHandler, None, None]:
    (capability_object,) = acquire[StatCapability](file_system, path)
    with capability_object as handler:
        yield handler


@contextmanager
def readable_directory(file_system: FileSystem, path: StandardPath) -> Generator[ReadableDirectoryHandler, None, None]:
    (capability_object,) = acquire[ReadableDirectoryCapability](file_system, path)
    with capability_object as handler:
        yield handler


@contextmanager
def writable_directory(file_system: FileSystem, path: StandardPath) -> Generator[WritableDirectoryHandler, None, None]:
    (capability_object,) = acquire[WritableDirectoryCapability](file_system, path)
    with capability_object as handler:
        yield handler


@contextmanager
def readable_file(file_system: FileSystem, path: StandardPath) -> Generator[ReadableFileHandler, None, None]:
    (capability_object,) = acquire[ReadableFileCapability](file_system, path)
    with capability_object as handler:
        yield handler


@contextmanager
def readable_mount(file_system: FileSystem, path: StandardPath) -> Generator[ReadableMountHandler, None, None]:
    (capability_object,) = acquire[ReadableMountCapability](file_system, path)
    with capability_object as handler:
        yield handler


def test_root_is_synthesized_directory() -> None:
    table = make_table()
    with stat_of(table, ROOT) as stat:
        assert stat.stat().kind is FileKind.DIRECTORY
    with readable_directory(table, ROOT) as readable:
        assert list(readable.entries()) == []


def test_mount_routes_capabilities_to_backend() -> None:
    table = make_table()
    backend = MemoryFileSystem()
    mount(table, 'data', backend)
    with stat_of(table, StandardPath('/data')) as stat:
        assert stat.stat().kind is FileKind.DIRECTORY
    with writable_directory(table, StandardPath('/data')) as directory:
        directory.create('a.infd', b'hello')
    with readable_file(table, StandardPath('/data/a.infd')) as readable:
        assert read_all(readable) == b'hello'
    with stat_of(backend, StandardPath('/a.infd')) as stat:
        assert stat.stat().size == 5


def test_virtual_listing_and_unmount() -> None:
    table = make_table()
    mount(table, 'data', MemoryFileSystem())
    with readable_directory(table, ROOT) as readable:
        names = [entry.name for entry in readable.entries()]
    assert names == ['data']
    (capability_object,) = acquire[WritableMountCapability](table, ROOT)
    with capability_object as mounter:
        mounter.unmount('data')
    assert isinstance(table.resolve(StandardPath('/data')), Absent)
    with pytest.raises(InfFsMountNotFoundError):
        acquire[StatCapability](table, StandardPath('/data'))


def test_nested_mounts_and_merged_listing() -> None:
    table = make_table()
    mount(table, 'src', MemoryFileSystem())
    with writable_directory(table, StandardPath('/src')) as directory:
        directory.create('app.infd', b'a')
    (capability_object,) = acquire[WritableMountCapability](table, StandardPath('/src'))
    with capability_object as mounter:
        mounter.mount('vendor', MemoryFileSystem(), False)
    with readable_directory(table, StandardPath('/src')) as readable:
        names = [entry.name for entry in readable.entries()]
    assert names == ['app.infd', 'vendor']
    with writable_directory(table, StandardPath('/src/vendor')) as nested:
        nested.create('v.infd', b'v')
    with readable_file(table, StandardPath('/src/vendor/v.infd')) as readable:
        assert read_all(readable) == b'v'
    # 已被挂载覆盖但后端不存在 → NotFound；未被任何挂载覆盖 → MountNotFound
    with pytest.raises(InfFsNotFoundError):
        acquire[ReadableFileCapability](table, StandardPath('/src/vendor/missing.infd'))
    with pytest.raises(InfFsMountNotFoundError):
        acquire[ReadableFileCapability](table, StandardPath('/other/x.infd'))


def test_readonly_mount_rejects_write_capabilities() -> None:
    table = make_table()
    backend = MemoryFileSystem()
    with writable_directory(backend, ROOT) as root:
        root.create('a.infd', b'x')
    mount(table, 'ro', backend, readonly=True)
    with readable_file(table, StandardPath('/ro/a.infd')) as readable:
        assert read_all(readable) == b'x'
    resolved = table.resolve(StandardPath('/ro/a.infd'))
    assert not isinstance(resolved, Absent)
    with pytest.raises(InfFsReadOnlyError):
        resolved.probe(WritableFileCapability)
    for capability in (WritableFileCapability, WritableDirectoryCapability, WritableMountCapability):
        with pytest.raises(InfFsReadOnlyError):
            cast(Any, acquire)[capability](table, StandardPath('/ro'))


def test_mount_conflicts_and_name_validation() -> None:
    table = make_table()
    mount(table, 'data', MemoryFileSystem())
    with pytest.raises(InfFsMountConflictError):
        mount(table, 'data', MemoryFileSystem())
    with pytest.raises(InfFsMountConflictError):
        mount(table, 'self', table)
    (capability_object,) = acquire[WritableMountCapability](table, ROOT)
    with capability_object as mounter:
        with pytest.raises(InfFsMountNotFoundError):
            mounter.unmount('missing')
    with pytest.raises(InfFsInvalidPathError):
        mount(table, 'a/b', MemoryFileSystem())


def test_readable_mount_lists_entries() -> None:
    table = make_table()
    mount(table, 'a', MemoryFileSystem())
    mount(table, 'b', MemoryFileSystem(), readonly=True)
    with readable_mount(table, ROOT) as readable:
        entries = list(readable.mounts())
    assert entries == [
        MountEntry(path=StandardPath('/a'), readonly=False),
        MountEntry(path=StandardPath('/b'), readonly=True),
    ]


def test_walk_over_mount_table() -> None:
    table = make_table()
    mount(table, 'data', MemoryFileSystem())
    with writable_directory(table, StandardPath('/data')) as directory:
        directory.create('a.infd', b'')
    seen = {(str(path), entry.name) for path, entry in walk(table, ROOT)}
    assert seen == {('/', 'data'), ('/data', 'a.infd')}


def test_openfs_through_mount() -> None:
    table = make_table()
    mount(table, 'data', MemoryFileSystem())
    with openfs(table, StandardPath('/data/x.infd'), OpenMode.WRITE_TRUNCATE) as handle:
        handle.write(b'hi')
    with openfs(table, StandardPath('/data/x.infd')) as handle:
        assert handle.read() == b'hi'
