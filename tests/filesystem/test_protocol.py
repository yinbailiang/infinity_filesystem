"""后端协议契约测试。"""

from __future__ import annotations

import io
from collections.abc import Iterator

import pytest

from infinity_filesystem.filesystem import (
    FileHandle,
    FileInfo,
    FileKind,
    MemoryFileSystem,
    OpenMode,
    ReadableFileSystem,
    WritableFileSystem,
    validate_open_mode,
)
from infinity_filesystem.path import StandardPath


class _ReadOnly:
    def stat(self, path: StandardPath) -> FileInfo:
        raise NotImplementedError

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        raise NotImplementedError

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle:
        raise NotImplementedError


def test_memory_backend_satisfies_protocols() -> None:
    fs = MemoryFileSystem()
    assert isinstance(fs, ReadableFileSystem)
    assert isinstance(fs, WritableFileSystem)


def test_read_only_backend_is_not_writable() -> None:
    fs = _ReadOnly()
    assert isinstance(fs, ReadableFileSystem)
    assert not isinstance(fs, WritableFileSystem)


def test_file_info_fields() -> None:
    info = FileInfo(name='app.infd', kind=FileKind.FILE, size=3)
    assert info.name == 'app.infd'
    assert info.kind is FileKind.FILE
    assert info.size == 3
    assert info.mtime_ns is None


def test_file_kind_does_not_expose_symlink() -> None:
    assert not hasattr(FileKind, 'SYMLINK')


@pytest.mark.parametrize(
    'mode',
    [
        OpenMode(0),
        OpenMode.TRUNCATE,
        OpenMode.CREATE,
        OpenMode.APPEND,
        OpenMode.EXCLUSIVE,
        OpenMode.TRUNCATE | OpenMode.APPEND | OpenMode.WRITE,
        OpenMode.EXCLUSIVE | OpenMode.WRITE,
    ],
)
def test_invalid_open_modes_are_rejected(mode: OpenMode) -> None:
    with pytest.raises(ValueError):
        validate_open_mode(mode)


def test_valid_open_modes() -> None:
    for mode in (
        OpenMode.READ,
        OpenMode.READ_WRITE,
        OpenMode.WRITE,
        OpenMode.WRITE_TRUNCATE,
        OpenMode.APPEND_CREATE,
        OpenMode.READ | OpenMode.WRITE | OpenMode.CREATE | OpenMode.EXCLUSIVE,
    ):
        validate_open_mode(mode)


def test_memory_handle_is_standard_raw_io() -> None:
    fs = MemoryFileSystem({StandardPath('/a.bin'): b'hello'})
    with fs.open(StandardPath('/a.bin')) as handle:
        assert isinstance(handle, io.RawIOBase)
        assert handle.readable()
        assert not handle.writable()
        assert handle.seekable()
        assert io.BufferedReader(handle).read() == b'hello'
