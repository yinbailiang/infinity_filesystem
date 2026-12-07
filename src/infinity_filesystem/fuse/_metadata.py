"""把 FileInfo 合成为 FUSE 需要的只读 stat 属性。"""

from __future__ import annotations

import os
import stat as stat_module

from ..filesystem.protocol import FileInfo, FileKind

__all__ = ['readonly_attrs']

_BLOCK_SIZE = 4096


def readonly_attrs(info: FileInfo, ino: int, *, fallback_mtime_ns: int = 0) -> dict[str, int | float]:
    """返回只读挂载使用的 stat 字段；时间尽量保留 ``mtime_ns``。"""
    if info.kind is FileKind.DIRECTORY:
        mode = stat_module.S_IFDIR | 0o555
        nlink = 2
        size = 0
    else:
        mode = stat_module.S_IFREG | 0o444
        nlink = 1
        size = info.size or 0
    mtime_ns = info.mtime_ns if info.mtime_ns is not None else fallback_mtime_ns
    return {
        'st_mode': mode,
        'st_nlink': nlink,
        'st_size': size,
        'st_uid': getattr(os, 'getuid', lambda: 0)(),
        'st_gid': getattr(os, 'getgid', lambda: 0)(),
        # mfusepy 在 use_ns=True 时把 st_*time 按纳秒解释。
        'st_atime': mtime_ns,
        'st_mtime': mtime_ns,
        'st_ctime': mtime_ns,
        'st_atime_ns': mtime_ns,
        'st_mtime_ns': mtime_ns,
        'st_ctime_ns': mtime_ns,
        'st_ino': ino,
        'st_blocks': (size + _BLOCK_SIZE - 1) // _BLOCK_SIZE,
        'st_blksize': _BLOCK_SIZE,
        'st_dev': 0,
        'st_rdev': 0,
    }
