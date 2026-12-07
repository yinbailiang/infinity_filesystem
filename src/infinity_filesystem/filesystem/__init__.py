"""InfinitySystem 的虚拟文件系统子系统。

命名空间约定：一个包就是一个命名空间，包内直接模块的名字扁平导出：

- ``protocol`` / ``openfs`` / ``walk`` / ``chunks``：扁平到本层；
- ``backend`` / ``capabilities``：作为子命名空间暴露，不向本层展开。
"""

from __future__ import annotations

from . import backend, capabilities
from .chunks import read_all, read_chunks, write_all
from .openfs import FileHandle, OpenMode, openfs, validate_open_mode
from .protocol import (
    Absent,
    Acquired,
    Capability,
    FileSystem,
    FileSystemMixin,
    Known,
    ProbeResult,
    Unknown,
    Unsupported,
    acquire,
    capability,
)
from .walk import acquire_at, walk

__all__ = [
    'Absent',
    'Acquired',
    'Capability',
    'FileHandle',
    'FileSystem',
    'FileSystemMixin',
    'Known',
    'OpenMode',
    'ProbeResult',
    'Unknown',
    'Unsupported',
    'acquire',
    'acquire_at',
    'backend',
    'capabilities',
    'capability',
    'openfs',
    'read_all',
    'read_chunks',
    'validate_open_mode',
    'walk',
    'write_all',
]
