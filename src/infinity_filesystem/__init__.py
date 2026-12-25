"""InfinitySystem：路径与虚拟文件系统原语。

命名空间约定：一个包就是一个命名空间，包内直接模块的名字扁平导出；
子包只作为命名空间暴露，不再向父层展开。

- 本层：``environment`` / ``errors`` / ``path`` 的名字
- 子包：``filesystem``（协议、能力、后端与 IO 适配）
"""

from __future__ import annotations

from . import filesystem
from .environment import host_case_sensitive, host_mtime_resolution_ns, host_names, is_windows
from .errors import (
    InfFsAccessError,
    InfFsAlreadyExistsError,
    InfFsCapabilityError,
    InfFsDirectoryNotEmptyError,
    InfFsError,
    InfFsInvalidPathError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsPathError,
    InfFsPathEscapeError,
    InfFsPermissionError,
    InfFsReadOnlyError,
    InfFsUnknownCapabilityError,
    InfFsUnsupportedCapabilityError,
)
from .path import AnyPath, StandardPath, is_valid_posix_path, native_to_posix, posix_to_native

__all__ = [
    'AnyPath',
    'InfFsAccessError',
    'InfFsAlreadyExistsError',
    'InfFsCapabilityError',
    'InfFsDirectoryNotEmptyError',
    'InfFsError',
    'InfFsIOError',
    'InfFsInvalidPathError',
    'InfFsIsADirectoryError',
    'InfFsMountConflictError',
    'InfFsMountNotFoundError',
    'InfFsNotADirectoryError',
    'InfFsNotFoundError',
    'InfFsPathError',
    'InfFsPathEscapeError',
    'InfFsPermissionError',
    'InfFsReadOnlyError',
    'InfFsUnknownCapabilityError',
    'InfFsUnsupportedCapabilityError',
    'StandardPath',
    'filesystem',
    'host_case_sensitive',
    'host_mtime_resolution_ns',
    'host_names',
    'is_valid_posix_path',
    'is_windows',
    'native_to_posix',
    'posix_to_native',
]
