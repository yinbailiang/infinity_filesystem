"""FUSE 包入口与挂载前校验测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

import infinity_filesystem.fuse as fuse_package
from infinity_filesystem import MemoryFileSystem, StandardPath


def test_importing_fuse_package_does_not_require_libfuse() -> None:
    assert callable(fuse_package.mount_readonly)


def test_mount_rejects_missing_mountpoint(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        fuse_package.mount_readonly(MemoryFileSystem(), StandardPath.from_native(tmp_path / 'missing'))


def test_mount_rejects_file_mountpoint(tmp_path: Path) -> None:
    target = tmp_path / 'file'
    target.write_bytes(b'x')
    with pytest.raises(NotADirectoryError):
        fuse_package.mount_readonly(MemoryFileSystem(), StandardPath.from_native(target))
