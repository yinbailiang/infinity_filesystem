"""MemoryFileSystem 行为测试。"""

from __future__ import annotations

import io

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
from infinity_filesystem.filesystem import FileKind, MemoryFileSystem, OpenMode, read_bytes, write_bytes
from infinity_filesystem.path import StandardPath


def test_preload_and_read() -> None:
    fs = MemoryFileSystem({StandardPath('/app.infd'): b'main = 1\n'})
    assert read_bytes(fs, StandardPath('/app.infd')) == b'main = 1\n'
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
    write_bytes(fs, StandardPath('/x.bin'), b'1')
    write_bytes(fs, StandardPath('/x.bin'), b'2')
    assert read_bytes(fs, StandardPath('/x.bin')) == b'2'


def test_write_requires_parent() -> None:
    with pytest.raises(InfFsNotFoundError):
        write_bytes(MemoryFileSystem(), StandardPath('/a/b.bin'), b'x')


def test_write_rejects_directory_target() -> None:
    fs = MemoryFileSystem()
    fs.mkdir(StandardPath('/a'))
    with pytest.raises(InfFsIsADirectoryError):
        write_bytes(fs, StandardPath('/a'), b'x')


def test_write_rejects_non_directory_parent() -> None:
    fs = MemoryFileSystem({StandardPath('/a'): b'x'})
    with pytest.raises(InfFsNotADirectoryError):
        write_bytes(fs, StandardPath('/a/b'), b'x')


def test_read_directory() -> None:
    fs = MemoryFileSystem()
    fs.mkdir(StandardPath('/a'))
    with pytest.raises(InfFsIsADirectoryError):
        read_bytes(fs, StandardPath('/a'))


def test_iterdir_is_sorted() -> None:
    fs = MemoryFileSystem()
    for name in ['c', 'a', 'b']:
        write_bytes(fs, StandardPath('/' + name), b'')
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
        read_bytes(fs, StandardPath('a'))
    with pytest.raises(InfFsInvalidPathError):
        read_bytes(fs, StandardPath('/a/../b'))


def test_iterdir_missing() -> None:
    with pytest.raises(InfFsNotFoundError):
        list(MemoryFileSystem().iterdir(StandardPath('/missing')))


def test_mtime_is_monotonic_and_tracks_writes() -> None:
    fs = MemoryFileSystem({StandardPath('/a.bin'): b'1'})
    first = fs.stat(StandardPath('/a.bin')).mtime_ns
    root_first = fs.stat(StandardPath('/')).mtime_ns
    assert first is not None and root_first is not None

    write_bytes(fs, StandardPath('/a.bin'), b'2')
    second = fs.stat(StandardPath('/a.bin')).mtime_ns
    root_second = fs.stat(StandardPath('/')).mtime_ns
    assert second is not None and second > first
    assert root_second is not None and root_second > root_first


def test_open_reads_and_seeks() -> None:
    fs = MemoryFileSystem({StandardPath('/a.bin'): b'hello'})
    with fs.open(StandardPath('/a.bin')) as handle:
        assert handle.read(2) == b'he'
        assert handle.tell() == 2
        assert handle.seek(-1, 2) == 4
        assert handle.read() == b'o'
        assert handle.read() == b''


def test_open_write_truncate_and_append() -> None:
    fs = MemoryFileSystem({StandardPath('/a.bin'): b'old'})
    with fs.open(StandardPath('/a.bin'), mode=OpenMode.WRITE_TRUNCATE) as handle:
        assert handle.write(b'012345') == 6
        handle.seek(2)
        handle.truncate(4)
        assert handle.stat().size == 4
    with fs.open(StandardPath('/a.bin'), mode=OpenMode.WRITE | OpenMode.APPEND) as handle:
        handle.write(b'!!')
    assert read_bytes(fs, StandardPath('/a.bin')) == b'0123!!'


def test_open_read_write_keeps_content() -> None:
    fs = MemoryFileSystem({StandardPath('/a.bin'): b'abc'})
    with fs.open(StandardPath('/a.bin'), mode=OpenMode.READ_WRITE) as handle:
        assert handle.read(1) == b'a'
        handle.seek(1)
        handle.write(b'X')
        handle.seek(0)
        assert handle.read() == b'aXc'


def test_open_create_and_exclusive() -> None:
    fs = MemoryFileSystem()
    with fs.open(StandardPath('/new.bin'), mode=OpenMode.WRITE | OpenMode.CREATE) as handle:
        handle.write(b'x')
    assert read_bytes(fs, StandardPath('/new.bin')) == b'x'
    with pytest.raises(InfFsAlreadyExistsError):
        fs.open(StandardPath('/new.bin'), mode=OpenMode.WRITE | OpenMode.CREATE | OpenMode.EXCLUSIVE)


def test_open_write_only_handle_rejects_read() -> None:
    fs = MemoryFileSystem({StandardPath('/a.bin'): b'x'})
    with fs.open(StandardPath('/a.bin'), mode=OpenMode.WRITE) as handle:
        assert handle.writable()
        assert not handle.readable()
        with pytest.raises(io.UnsupportedOperation):
            handle.read(1)


def test_open_missing_without_create() -> None:
    with pytest.raises(InfFsNotFoundError):
        MemoryFileSystem().open(StandardPath('/missing.bin'))


def test_open_handle_survives_unlink() -> None:
    fs = MemoryFileSystem({StandardPath('/a.bin'): b'data'})
    handle = fs.open(StandardPath('/a.bin'))
    fs.unlink(StandardPath('/a.bin'))
    assert handle.read() == b'data'
    assert handle.stat().size == 4
    handle.close()


def test_two_handles_share_content() -> None:
    fs = MemoryFileSystem({StandardPath('/a.bin'): b''})
    reader = fs.open(StandardPath('/a.bin'))
    with fs.open(StandardPath('/a.bin'), mode=OpenMode.WRITE | OpenMode.APPEND) as writer:
        writer.write(b'xy')
    assert reader.read() == b'xy'
    reader.close()
