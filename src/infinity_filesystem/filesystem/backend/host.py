"""宿主目录后端：POSIX 走 dirfd/ fd，其他平台回退路径实现。"""

from __future__ import annotations

import os
from pathlib import Path

from ...environment import host_mtime_resolution_ns, host_names
from ...errors import (
    InfFsAccessError,
    InfFsInvalidPathError,
    InfFsNotFoundError,
    InfFsPathError,
)
from ...path import StandardPath
from ..protocol import Absent, Resolved
from ._host_common import HostNode

if os.open in os.supports_dir_fd:
    from ._host_posix import PosixPlatform as _HostPlatform
else:
    from ._host_path import PathPlatform as _HostPlatform

__all__ = ['HostDirectory']


class HostDirectory:
    """把宿主目录暴露为文件系统后端；所有路径收容在 ``root`` 内。"""

    __slots__ = ('_names', '_platform')

    def __init__(self, root: Path | str) -> None:
        native_root = Path(root).resolve()
        if not native_root.is_dir():
            raise InfFsNotFoundError('宿主根不是目录', path=StandardPath.from_native(native_root))
        self._names = host_names(native_root)
        self._platform: _HostPlatform = _HostPlatform(native_root, self._names, host_mtime_resolution_ns(native_root))

    def _validate(self, path: StandardPath) -> None:
        if not path.is_absolute():
            raise InfFsInvalidPathError('宿主后端只接受绝对路径', path=path)
        if '..' in path.parts:
            raise InfFsInvalidPathError('后端不接受 .. 分量', path=path)

    def resolve(self, path: StandardPath) -> Resolved:
        try:
            self._validate(path)
            node: HostNode = self._platform.resolve(path)
        except (InfFsPathError, InfFsAccessError) as exc:
            return Absent(exc)
        return node
