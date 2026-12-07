"""基于文件句柄的整段读写便捷函数。"""

from __future__ import annotations

from ..path import StandardPath
from .protocol import OpenMode, ReadableFileSystem, WritableFileSystem

__all__ = ['read_bytes', 'write_bytes']


def read_bytes(fs: ReadableFileSystem, path: StandardPath) -> bytes:
    """读取整个文件。"""
    with fs.open(path, mode=OpenMode.READ) as handle:
        return handle.read()


def write_bytes(fs: WritableFileSystem, path: StandardPath, data: bytes) -> None:
    """创建或覆盖整个文件。"""
    with fs.open(path, mode=OpenMode.WRITE_TRUNCATE) as handle:
        handle.write(data)
