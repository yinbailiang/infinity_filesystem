"""权限策略层：公共入口为 ``Access`` / ``PolicyRule`` / ``PolicyFileSystem``。"""

from __future__ import annotations

from ._filesystem import Access, PolicyFileSystem, PolicyRule

__all__ = ['Access', 'PolicyFileSystem', 'PolicyRule']
