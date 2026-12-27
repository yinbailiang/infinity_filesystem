"""具体后端与组合层：每个后端一个子包，公共入口在本层扁平导出。

- ``host`` / ``memory`` / ``mount`` / ``policy``：各自后端的实现布局命名空间；
- 公共导入面保持在本层：``Access`` / ``HostDirectory`` / ``MemoryFileSystem`` /
  ``MountTable`` / ``PolicyFileSystem`` / ``PolicyRule``。
"""

from __future__ import annotations

from . import host, memory, mount, policy
from .host import HostDirectory
from .memory import MemoryFileSystem
from .mount import MountTable
from .policy import Access, PolicyFileSystem, PolicyRule

__all__ = [
    'Access',
    'HostDirectory',
    'MemoryFileSystem',
    'MountTable',
    'PolicyFileSystem',
    'PolicyRule',
    'host',
    'memory',
    'mount',
    'policy',
]
