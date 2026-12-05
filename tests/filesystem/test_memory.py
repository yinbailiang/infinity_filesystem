"""MemoryFileSystem 行为测试。"""

from __future__ import annotations

import pytest

from infinity_filesystem.errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsInvalidPathError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsUnsupportedOperationError,
)
from infinity_filesystem.filesystem import FileKind, MemoryFileSystem
from infinity_filesystem.path import StandardPath


def test_preload_and_read() -> None:
    fs = MemoryFileSystem({StandardPath('/app.infd'): b'main = 1\n'})
    assert fs.read_bytes(StandardPath('/app.infd')) == b'main = 1\n'
    info = fs.stat(StandardPath('/app.infd'))
    assert info.name == 'app.infd'
    assert info.kind is FileKind.FILE
    assert info.size == 9


def test_preload_creates_parent_directories() -> None:
    fs = MemoryFileSystem({StandardPath('/a/b/c.bin'): b'x'})
    assert [info.name for info in fs.iterdir(StandardPath('/a'))] == ['b']
    assert [info.name for info in fs.iterdir(StandardPath('/a/b'))] == ['c.bin']


def test_stat_root() -> None:
    info = MemoryFileSystem().stat(StandardPath('/'))
    assert info.name == ''
    assert info.kind is FileKind.DIRECTORY
    assert info.size is None


def test_write_overwrites() -> None:
    fs = MemoryFileSystem()
    fs.write_bytes(StandardPath('/x.bin'), b'1')
    fs.write_bytes(StandardPath('/x.bin'), b'2')
    assert fs.read_bytes(StandardPath('/x.bin')) == b'2'


def test_write_requires_parent() -> None:
    with pytest.raises(InfFsNotFoundError):
        MemoryFileSystem().write_bytes(StandardPath('/a/b.bin'), b'x')


def test_write_rejects_directory_target() -> None:
    fs = MemoryFileSystem()
    fs.mkdir(StandardPath('/a'))
    with pytest.raises(InfFsIsADirectoryError):
        fs.write_bytes(StandardPath('/a'), b'x')


def test_write_rejects_non_directory_parent() -> None:
    fs = MemoryFileSystem({StandardPath('/a'): b'x'})
    with pytest.raises(InfFsNotADirectoryError):
        fs.write_bytes(StandardPath('/a/b'), b'x')


def test_read_directory() -> None:
    fs = MemoryFileSystem()
    fs.mkdir(StandardPath('/a'))
    with pytest.raises(InfFsIsADirectoryError):
        fs.read_bytes(StandardPath('/a'))


def test_iterdir_is_sorted() -> None:
    fs = MemoryFileSystem()
    for name in ['c', 'a', 'b']:
        fs.write_bytes(StandardPath('/' + name), b'')
    assert [info.name for info in fs.iterdir(StandardPath('/'))] == ['a', 'b', 'c']


def test_mkdir_parents() -> None:
    fs = MemoryFileSystem()
    fs.mkdir(StandardPath('/a/b'), parents=True)
    assert fs.stat(StandardPath('/a/b')).kind is FileKind.DIRECTORY


def test_mkdir_requires_parent_by_default() -> None:
    with pytest.raises(InfFsNotFoundError):
        MemoryFileSystem().mkdir(StandardPath('/a/b'))


def test_mkdir_exist_ok() -> None:
    fs = MemoryFileSystem()
    fs.mkdir(StandardPath('/a'))
    fs.mkdir(StandardPath('/a'), exist_ok=True)
    with pytest.raises(InfFsAlreadyExistsError):
        fs.mkdir(StandardPath('/a'))


def test_unlink_and_missing_ok() -> None:
    fs = MemoryFileSystem({StandardPath('/a'): b'x'})
    fs.unlink(StandardPath('/a'))
    fs.unlink(StandardPath('/a'), missing_ok=True)
    with pytest.raises(InfFsNotFoundError):
        fs.unlink(StandardPath('/a'))


def test_rmdir_rules() -> None:
    fs = MemoryFileSystem({StandardPath('/a/b'): b'x'})
    with pytest.raises(InfFsDirectoryNotEmptyError):
        fs.rmdir(StandardPath('/a'))
    fs.unlink(StandardPath('/a/b'))
    fs.rmdir(StandardPath('/a'))
    with pytest.raises(InfFsNotFoundError):
        fs.rmdir(StandardPath('/a'))


def test_rmdir_file() -> None:
    fs = MemoryFileSystem({StandardPath('/a'): b'x'})
    with pytest.raises(InfFsNotADirectoryError):
        fs.rmdir(StandardPath('/a'))


def test_rmdir_root_unsupported() -> None:
    with pytest.raises(InfFsUnsupportedOperationError):
        MemoryFileSystem().rmdir(StandardPath('/'))


def test_invalid_backend_paths() -> None:
    fs = MemoryFileSystem()
    with pytest.raises(InfFsInvalidPathError):
        fs.read_bytes(StandardPath('a'))
    with pytest.raises(InfFsInvalidPathError):
        fs.read_bytes(StandardPath('/a/../b'))


def test_iterdir_missing() -> None:
    with pytest.raises(InfFsNotFoundError):
        list(MemoryFileSystem().iterdir(StandardPath('/missing')))


def test_mtime_is_monotonic_and_tracks_writes() -> None:
    fs = MemoryFileSystem({StandardPath('/a.bin'): b'1'})
    first = fs.stat(StandardPath('/a.bin')).mtime_ns
    root_first = fs.stat(StandardPath('/')).mtime_ns
    assert first is not None and root_first is not None

    fs.write_bytes(StandardPath('/a.bin'), b'2')
    second = fs.stat(StandardPath('/a.bin')).mtime_ns
    root_second = fs.stat(StandardPath('/')).mtime_ns
    assert second is not None and second > first
    assert root_second is not None and root_second > root_first
