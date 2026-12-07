"""FUSE inode 合成测试。"""

from __future__ import annotations

from infinity_filesystem.fuse._inode import inode_for
from infinity_filesystem.path import StandardPath


def test_root_inode_is_one() -> None:
    assert inode_for(StandardPath('/')) == 1


def test_inode_is_stable_and_nonzero() -> None:
    path = StandardPath('/pkg/foo.bin')
    first = inode_for(path)
    assert first == inode_for(path)
    assert 0 < first < 1 << 63


def test_distinct_paths_usually_get_distinct_inodes() -> None:
    assert inode_for(StandardPath('/a')) != inode_for(StandardPath('/b'))
    assert inode_for(StandardPath('/a')) != inode_for(StandardPath('/a/b'))
