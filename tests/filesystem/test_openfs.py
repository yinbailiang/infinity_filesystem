"""``openfs``：能力句柄到标准 IO 的适配与 OpenMode 语义。"""

from __future__ import annotations

import io
from collections.abc import Buffer

import pytest

from infinity_filesystem import InfFsAlreadyExistsError, InfFsUnsupportedOperationError, StandardPath
from infinity_filesystem.filesystem import (
    FileSystemMixin,
    OpenMode,
    capability,
    openfs,
    read_all,
    validate_open_mode,
)
from infinity_filesystem.filesystem.backend import MemoryFileSystem
from infinity_filesystem.filesystem.capabilities import (
    Cursor,
    ReadableFileCapability,
    StatCapability,
    WritableDirectoryCapability,
)

ROOT = StandardPath('/')
PATH = StandardPath('/a.infd')
NEW = StandardPath('/new.infd')


def make_fs() -> MemoryFileSystem:
    fs = MemoryFileSystem()
    fs.acquire_capability(ROOT, WritableDirectoryCapability).create('a.infd', b'hello')
    return fs


def test_openfs_reads_via_raw_io() -> None:
    handle = openfs(make_fs(), PATH)
    assert isinstance(handle, io.RawIOBase)
    assert handle.readable()
    assert not handle.writable()
    assert handle.seekable()
    assert handle.read(2) == b'he'
    assert handle.tell() == 2
    handle.seek(0)
    assert handle.read() == b'hello'


def test_openfs_seek_end_uses_stat_capability() -> None:
    handle = openfs(make_fs(), PATH)
    assert handle.seek(-2, io.SEEK_END) == 3
    assert handle.read() == b'lo'


def test_openfs_wraps_with_buffered_and_text_io() -> None:
    fs = make_fs()
    with openfs(fs, PATH) as raw:
        with io.TextIOWrapper(io.BufferedReader(raw), encoding='utf-8') as text:
            assert text.read() == 'hello'


def test_openfs_read_write_roundtrip() -> None:
    fs = make_fs()
    with openfs(fs, PATH, OpenMode.READ_WRITE) as handle:
        assert handle.writable()
        assert handle.seekable()
        assert handle.write(b'HE') == 2
        handle.seek(0)
        assert handle.read() == b'HEllo'


def test_openfs_write_truncate_creates_and_truncates() -> None:
    fs = MemoryFileSystem()
    with openfs(fs, NEW, OpenMode.WRITE_TRUNCATE) as handle:
        assert handle.write(b'abc') == 3
    assert fs.acquire_capability(NEW, StatCapability).stat().size == 3
    with openfs(fs, NEW, OpenMode.WRITE_TRUNCATE):
        pass
    assert fs.acquire_capability(NEW, StatCapability).stat().size == 0


def test_openfs_exclusive_create_rejects_existing() -> None:
    mode = OpenMode.WRITE | OpenMode.CREATE | OpenMode.EXCLUSIVE
    with pytest.raises(InfFsAlreadyExistsError):
        openfs(make_fs(), PATH, mode)


def test_openfs_append_writes_at_end() -> None:
    fs = make_fs()
    with openfs(fs, PATH, OpenMode.WRITE | OpenMode.APPEND) as handle:
        assert handle.write(b' world') == 6
    assert read_all(fs.acquire_capability(PATH, ReadableFileCapability), Cursor()) == b'hello world'


def test_openfs_rejects_directories() -> None:
    with pytest.raises(InfFsUnsupportedOperationError):
        openfs(MemoryFileSystem(), ROOT)


def test_openfs_flush_is_safe() -> None:
    with openfs(make_fs(), PATH) as handle:
        handle.flush()


class MinimalFileSystem(FileSystemMixin):
    """只提供读能力的后端。"""

    @capability
    def _readable_file(self, path: StandardPath) -> ReadableFileCapability:
        def readinto(cursor: Cursor, buffer: Buffer) -> int:
            data = b'hello'
            view = memoryview(buffer).cast('B')
            count = min(len(view), len(data) - cursor.position)
            if count <= 0:
                return 0
            view[:count] = data[cursor.position : cursor.position + count]
            cursor.position += count
            return count

        return ReadableFileCapability(owner=object(), readinto=readinto)


def test_openfs_reads_without_seek_capability() -> None:
    handle = openfs(MinimalFileSystem(), PATH)
    assert handle.readable()
    assert not handle.writable()
    assert not handle.seekable()
    assert handle.read(2) == b'he'
    assert handle.read() == b'llo'
    with pytest.raises(io.UnsupportedOperation):
        handle.seek(0)


def test_openfs_requires_writable_capability_when_requested() -> None:
    with pytest.raises(InfFsUnsupportedOperationError):
        openfs(MinimalFileSystem(), PATH, OpenMode.READ_WRITE)


def test_validate_open_mode_rejects_invalid_combinations() -> None:
    validate_open_mode(OpenMode.READ)
    validate_open_mode(OpenMode.READ_WRITE)
    validate_open_mode(OpenMode.WRITE_TRUNCATE)
    validate_open_mode(OpenMode.APPEND_CREATE)
    with pytest.raises(ValueError):
        validate_open_mode(OpenMode.READ | OpenMode.TRUNCATE)
    with pytest.raises(ValueError):
        validate_open_mode(OpenMode.WRITE | OpenMode.APPEND | OpenMode.TRUNCATE)
    with pytest.raises(ValueError):
        validate_open_mode(OpenMode.WRITE | OpenMode.EXCLUSIVE)
    with pytest.raises(TypeError):
        validate_open_mode('r')
