"""FUSE 适配层的稳定 inode 合成。"""

from __future__ import annotations

import hashlib

from ..path import StandardPath

__all__ = ['inode_for']

_ROOT_INODE = 1


def inode_for(path: StandardPath) -> int:
    """把虚拟路径映射成稳定的 63 位 inode；根固定为 1。"""
    if str(path) == '/':
        return _ROOT_INODE
    digest = hashlib.blake2b(str(path).encode('utf-8'), digest_size=8).digest()
    return int.from_bytes(digest, 'big') & ((1 << 63) - 1) or 2
