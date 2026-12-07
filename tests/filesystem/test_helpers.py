"""自由读写函数测试。"""

from __future__ import annotations

import pytest

from infinity_filesystem.errors import InfFsNotFoundError
from infinity_filesystem.filesystem import MemoryFileSystem, read_bytes, write_bytes
from infinity_filesystem.path import StandardPath


def test_read_write_bytes_round_trip() -> None:
    fs = MemoryFileSystem()
    write_bytes(fs, StandardPath('/a.bin'), b'one')
    write_bytes(fs, StandardPath('/a.bin'), b'two')
    assert read_bytes(fs, StandardPath('/a.bin')) == b'two'


def test_write_bytes_requires_parent() -> None:
    with pytest.raises(InfFsNotFoundError):
        write_bytes(MemoryFileSystem(), StandardPath('/missing/a.bin'), b'x')


def test_read_bytes_missing() -> None:
    with pytest.raises(InfFsNotFoundError):
        read_bytes(MemoryFileSystem(), StandardPath('/missing.bin'))
