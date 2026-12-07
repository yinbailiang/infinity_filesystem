"""MountTable 路由、骨架与只读语义测试。"""

from __future__ import annotations

from collections.abc import Iterator, Mapping

import pytest

from infinity_filesystem.errors import (
    InfFsInvalidPathError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
    InfFsNotFoundError,
    InfFsReadOnlyError,
    InfFsUnsupportedOperationError,
)
from infinity_filesystem.filesystem import (
    FileHandle,
    FileInfo,
    FileKind,
    MemoryFileSystem,
    MountTable,
    OpenMode,
    read_bytes,
    write_bytes,
)
from infinity_filesystem.path import StandardPath


class _ReadOnlyBackend:
    def __init__(self, files: Mapping[StandardPath, bytes]) -> None:
        self._inner = MemoryFileSystem(files)

    def stat(self, path: StandardPath) -> FileInfo:
        return self._inner.stat(path)

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        return self._inner.iterdir(path)

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle:
        return self._inner.open(path, mode=mode)


def test_mount_routes_and_strips_prefix() -> None:
    backend = MemoryFileSystem()
    vfs = MountTable()
    vfs.mount(StandardPath('/build'), backend)
    write_bytes(vfs, StandardPath('/build/out.bin'), b'data')
    assert read_bytes(backend, StandardPath('/out.bin')) == b'data'
    assert read_bytes(vfs, StandardPath('/build/out.bin')) == b'data'


def test_longest_prefix_wins() -> None:
    outer = MemoryFileSystem()
    inner = MemoryFileSystem()
    vfs = MountTable()
    vfs.mount(StandardPath('/a'), outer)
    vfs.mount(StandardPath('/a/b'), inner)
    write_bytes(vfs, StandardPath('/a/x'), b'outer')
    write_bytes(vfs, StandardPath('/a/b/y'), b'inner')
    assert read_bytes(outer, StandardPath('/x')) == b'outer'
    assert read_bytes(inner, StandardPath('/y')) == b'inner'


def test_paths_are_normalized_before_routing() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/a'), MemoryFileSystem())
    write_bytes(vfs, StandardPath('/a/../a/x'), b'1')
    assert read_bytes(vfs, StandardPath('/a/x')) == b'1'


def test_relative_paths_are_rejected() -> None:
    with pytest.raises(InfFsInvalidPathError):
        MountTable().stat(StandardPath('a'))


def test_duplicate_mount_point_conflicts() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/a'), MemoryFileSystem())
    with pytest.raises(InfFsMountConflictError):
        vfs.mount(StandardPath('/a'), MemoryFileSystem())


def test_self_mount_is_rejected() -> None:
    vfs = MountTable()
    with pytest.raises(InfFsMountConflictError):
        vfs.mount(StandardPath('/a'), vfs)


def test_indirect_cycle_is_rejected() -> None:
    first = MountTable()
    second = MountTable()
    second.mount(StandardPath('/inner'), first)
    with pytest.raises(InfFsMountConflictError):
        first.mount(StandardPath('/inner'), second)


def test_unmount_missing_mount_point() -> None:
    with pytest.raises(InfFsMountNotFoundError):
        MountTable().unmount(StandardPath('/a'))


def test_unmounted_path_does_not_fall_back_to_host() -> None:
    with pytest.raises(InfFsMountNotFoundError):
        read_bytes(MountTable(), StandardPath('/etc/passwd'))


def test_unknown_path_stat() -> None:
    with pytest.raises(InfFsNotFoundError):
        MountTable().stat(StandardPath('/missing'))


def test_unknown_path_iterdir() -> None:
    with pytest.raises(InfFsNotFoundError):
        list(MountTable().iterdir(StandardPath('/missing')))


def test_skeleton_directories_are_visible() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/src/vendor'), MemoryFileSystem())
    assert vfs.stat(StandardPath('/')).kind is FileKind.DIRECTORY
    src = vfs.stat(StandardPath('/src'))
    assert src.name == 'src'
    assert src.kind is FileKind.DIRECTORY
    assert [info.name for info in vfs.iterdir(StandardPath('/'))] == ['src']
    assert [info.name for info in vfs.iterdir(StandardPath('/src'))] == ['vendor']


def test_mount_point_stat_uses_global_name() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/src/vendor'), MemoryFileSystem())
    assert vfs.stat(StandardPath('/src/vendor')).name == 'vendor'


def test_io_on_skeleton_requires_mount() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/src/vendor'), MemoryFileSystem())
    with pytest.raises(InfFsMountNotFoundError):
        read_bytes(vfs, StandardPath('/src'))
    with pytest.raises(InfFsMountNotFoundError):
        write_bytes(vfs, StandardPath('/src/x'), b'x')


def test_readonly_mount_rejects_writes() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/ro'), MemoryFileSystem({StandardPath('/x'): b'1'}), readonly=True)
    assert read_bytes(vfs, StandardPath('/ro/x')) == b'1'
    with pytest.raises(InfFsReadOnlyError):
        write_bytes(vfs, StandardPath('/ro/y'), b'2')
    with pytest.raises(InfFsReadOnlyError):
        vfs.mkdir(StandardPath('/ro/d'))
    with pytest.raises(InfFsReadOnlyError):
        vfs.unlink(StandardPath('/ro/x'))
    with pytest.raises(InfFsReadOnlyError):
        vfs.rmdir(StandardPath('/ro/d'))


def test_readonly_backend_rejects_writes() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/ro'), _ReadOnlyBackend({StandardPath('/x'): b'1'}))
    assert read_bytes(vfs, StandardPath('/ro/x')) == b'1'
    with pytest.raises(InfFsUnsupportedOperationError):
        write_bytes(vfs, StandardPath('/ro/y'), b'2')


def test_mount_point_cannot_be_removed() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/mnt'), MemoryFileSystem())
    with pytest.raises(InfFsMountConflictError):
        vfs.unlink(StandardPath('/mnt'))
    with pytest.raises(InfFsMountConflictError):
        vfs.rmdir(StandardPath('/mnt'))


def test_backend_error_path_is_rebased() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/data'), MemoryFileSystem())
    with pytest.raises(InfFsNotFoundError) as excinfo:
        read_bytes(vfs, StandardPath('/data/missing'))
    assert excinfo.value.path == StandardPath('/data/missing')


def test_mount_point_shadows_backend_entry() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/'), MemoryFileSystem({StandardPath('/build'): b'file'}))
    vfs.mount(StandardPath('/build'), MemoryFileSystem())
    assert [info.name for info in vfs.iterdir(StandardPath('/'))] == ['build']
    assert vfs.stat(StandardPath('/build')).kind is FileKind.DIRECTORY


def test_iterdir_merges_skeleton_and_backend() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/'), MemoryFileSystem({StandardPath('/other'): b''}))
    vfs.mount(StandardPath('/src/vendor'), MemoryFileSystem())
    assert [info.name for info in vfs.iterdir(StandardPath('/'))] == ['other', 'src']


def test_mounts_returns_sorted_snapshot() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/b'), MemoryFileSystem())
    vfs.mount(StandardPath('/a'), MemoryFileSystem())
    assert [str(mount.point) for mount in vfs.mounts()] == ['/a', '/b']


def test_mount_table_can_be_mounted() -> None:
    inner = MountTable()
    inner.mount(StandardPath('/data'), MemoryFileSystem({StandardPath('/x'): b'1'}))
    outer = MountTable()
    outer.mount(StandardPath('/mnt'), inner)
    assert read_bytes(outer, StandardPath('/mnt/data/x')) == b'1'


def test_unmount_restores_unmounted_state() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/mnt'), MemoryFileSystem())
    vfs.unmount(StandardPath('/mnt'))
    with pytest.raises(InfFsMountNotFoundError):
        read_bytes(vfs, StandardPath('/mnt/x'))


def test_case_sensitivity_follows_mounted_backends() -> None:
    class _Insensitive(MemoryFileSystem):
        case_sensitive = False

    vfs = MountTable()
    assert vfs.case_sensitive
    vfs.mount(StandardPath('/a'), _Insensitive())
    assert not vfs.case_sensitive


def test_open_routes_to_mounted_backend() -> None:
    backend = MemoryFileSystem()
    vfs = MountTable()
    vfs.mount(StandardPath('/build'), backend)
    with vfs.open(StandardPath('/build/out.bin'), mode=OpenMode.WRITE | OpenMode.CREATE) as handle:
        handle.write(b'data')
    assert read_bytes(backend, StandardPath('/out.bin')) == b'data'
    with vfs.open(StandardPath('/build/out.bin')) as handle:
        assert handle.read() == b'data'


def test_open_rebases_backend_error_path() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/data'), MemoryFileSystem())
    with pytest.raises(InfFsNotFoundError) as excinfo:
        vfs.open(StandardPath('/data/missing'))
    assert excinfo.value.path == StandardPath('/data/missing')


def test_readonly_mount_rejects_write_mode() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/ro'), MemoryFileSystem({StandardPath('/x'): b'1'}), readonly=True)
    with vfs.open(StandardPath('/ro/x')) as handle:
        assert handle.read() == b'1'
    with pytest.raises(InfFsReadOnlyError):
        vfs.open(StandardPath('/ro/x'), mode=OpenMode.WRITE)


def test_readonly_backend_rejects_write_mode() -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/ro'), _ReadOnlyBackend({StandardPath('/x'): b'1'}))
    with pytest.raises(InfFsUnsupportedOperationError):
        vfs.open(StandardPath('/ro/x'), mode=OpenMode.WRITE)
