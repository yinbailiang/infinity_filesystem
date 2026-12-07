"""流式助手：``read_all`` / ``read_chunks`` / ``write_all``。"""

from __future__ import annotations

import pytest

from infinity_filesystem import StandardPath
from infinity_filesystem.filesystem import read_all, read_chunks, write_all
from infinity_filesystem.filesystem.backend import MemoryFileSystem
from infinity_filesystem.filesystem.capabilities import (
    Cursor,
    ReadableFileCapability,
    WritableDirectoryCapability,
    WritableFileCapability,
)

ROOT = StandardPath('/')
FILE = StandardPath('/a.infd')


def make_fs() -> MemoryFileSystem:
    fs = MemoryFileSystem()
    fs.acquire_capability(ROOT, WritableDirectoryCapability).create('a.infd', b'hello world')
    return fs


def test_read_all_reads_to_eof() -> None:
    fs = make_fs()
    readable = fs.acquire_capability(FILE, ReadableFileCapability)
    assert read_all(readable, Cursor()) == b'hello world'


def test_read_chunks_streams_in_small_blocks() -> None:
    fs = make_fs()
    readable = fs.acquire_capability(FILE, ReadableFileCapability)
    assert list(read_chunks(readable, Cursor(), size=4)) == [b'hell', b'o wo', b'rld']


def test_write_all_writes_every_chunk() -> None:
    fs = make_fs()
    writable = fs.acquire_capability(FILE, WritableFileCapability)
    total = write_all(writable, Cursor(owner=writable.owner), [b'ab', b'cd'])
    assert total == 4
    readable = fs.acquire_capability(FILE, ReadableFileCapability)
    assert read_all(readable, Cursor()) == b'abcdo world'


def test_read_chunks_rejects_non_positive_size() -> None:
    fs = make_fs()
    readable = fs.acquire_capability(FILE, ReadableFileCapability)
    with pytest.raises(ValueError):
        next(read_chunks(readable, Cursor(), size=0))
