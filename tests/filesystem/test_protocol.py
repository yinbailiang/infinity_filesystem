"""后端协议契约测试。"""

from __future__ import annotations

from collections.abc import Iterator

from infinity_filesystem.filesystem import (
    FileInfo,
    FileKind,
    MemoryFileSystem,
    ReadableFileSystem,
    WritableFileSystem,
)
from infinity_filesystem.path import StandardPath


class _ReadOnly:
    def stat(self, path: StandardPath) -> FileInfo:
        raise NotImplementedError

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        raise NotImplementedError

    def read_bytes(self, path: StandardPath) -> bytes:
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
