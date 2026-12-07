"""FUSE 只读元数据合成测试。"""

from __future__ import annotations

import stat

from infinity_filesystem.filesystem import FileInfo, FileKind
from infinity_filesystem.fuse._metadata import readonly_attrs


def test_file_attrs_are_read_only() -> None:
    attrs = readonly_attrs(FileInfo(name='a.bin', kind=FileKind.FILE, size=5, mtime_ns=123), 42)
    mode = int(attrs['st_mode'])
    assert stat.S_ISREG(mode)
    assert mode & 0o222 == 0
    assert attrs['st_nlink'] == 1
    assert attrs['st_size'] == 5
    assert attrs['st_ino'] == 42
    assert attrs['st_blocks'] == 1
    assert attrs['st_mtime_ns'] == 123
    assert attrs['st_mtime'] == 123


def test_directory_attrs_are_read_only() -> None:
    attrs = readonly_attrs(FileInfo(name='dir', kind=FileKind.DIRECTORY, size=None, mtime_ns=0), 43)
    mode = int(attrs['st_mode'])
    assert stat.S_ISDIR(mode)
    assert mode & 0o222 == 0
    assert attrs['st_nlink'] == 2
    assert attrs['st_size'] == 0
    assert attrs['st_blocks'] == 0
