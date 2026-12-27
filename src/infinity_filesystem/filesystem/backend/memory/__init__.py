"""纯内存后端：公共入口为 ``MemoryFileSystem``。"""

from __future__ import annotations

from ._filesystem import MemoryFileSystem

__all__ = ['MemoryFileSystem']
