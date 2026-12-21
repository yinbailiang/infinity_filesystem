"""流式助手：``read_all`` / ``read_chunks`` / ``write_all``。"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

import pytest

from infinity_filesystem import StandardPath
from infinity_filesystem.filesystem import acquire, read_all, read_chunks, write_all
from infinity_filesystem.filesystem.backend import MemoryFileSystem
from infinity_filesystem.filesystem.capabilities import (
    ReadableFileCapability,
    ReadableFileHandler,
    WritableDirectoryCapability,
    WritableFileCapability,
    WritableFileHandler,
)

ROOT = StandardPath('/')
FILE = StandardPath('/a.infd')


def make_fs() -> MemoryFileSystem:
    fs = MemoryFileSystem()
    (capability,) = acquire[WritableDirectoryCapability](fs, ROOT)
    with capability as root:
        root.create('a.infd', b'hello world')
    return fs


@contextmanager
def readable(fs: MemoryFileSystem, path: StandardPath = FILE) -> Generator[ReadableFileHandler, None, None]:
    (capability,) = acquire[ReadableFileCapability](fs, path)
    with capability as handler:
        yield handler


@contextmanager
def writable(fs: MemoryFileSystem, path: StandardPath = FILE) -> Generator[WritableFileHandler, None, None]:
    (capability,) = acquire[WritableFileCapability](fs, path)
    with capability as handler:
        yield handler


def test_read_all_reads_to_eof() -> None:
    fs = make_fs()
    with readable(fs) as handle:
        assert read_all(handle) == b'hello world'


def test_read_chunks_streams_in_small_blocks() -> None:
    fs = make_fs()
    with readable(fs) as handle:
        assert list(read_chunks(handle, size=4)) == [b'hell', b'o wo', b'rld']


def test_write_all_writes_every_chunk() -> None:
    fs = make_fs()
    with writable(fs) as handle:
        total = write_all(handle, [b'ab', b'cd'])
    assert total == 4
    with readable(fs) as handle:
        assert read_all(handle) == b'abcdo world'


def test_read_chunks_rejects_non_positive_size() -> None:
    fs = make_fs()
    with readable(fs) as handle:
        with pytest.raises(ValueError):
            next(read_chunks(handle, size=0))
