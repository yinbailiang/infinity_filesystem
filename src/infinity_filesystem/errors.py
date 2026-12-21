"""InfFs 异常层次：与宿主 ``OSError`` 解耦的 VFS 错误契约。"""

from __future__ import annotations

from typing import Self

from .path import StandardPath

__all__ = [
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
]


class InfFsError(Exception):
    """所有 VFS 错误的基类。"""

    path: StandardPath | None

    def __init__(self, message: str = '', *, path: StandardPath | None = None) -> None:
        super().__init__(message)
        self.path = path

    def with_path(self, path: StandardPath) -> Self:
        """返回携带新路径的同类异常。"""
        return type(self)(str(self), path=path)


class InfFsPathError(InfFsError):
    """路径 / 命名空间层错误：定位、类型、冲突。"""


class InfFsInvalidPathError(InfFsPathError):
    """路径形式非法：相对路径、NUL、后端不允许的片段。"""


class InfFsMountNotFoundError(InfFsPathError):
    """没有挂载覆盖目标路径。"""


class InfFsMountConflictError(InfFsPathError):
    """挂载点冲突，或挂载构成环。"""


class InfFsPathEscapeError(InfFsPathError):
    """路径解析越出后端根。"""


class InfFsNotFoundError(InfFsPathError):
    """目标路径不存在。"""


class InfFsAlreadyExistsError(InfFsPathError):
    """目标路径已存在。"""


class InfFsDirectoryNotEmptyError(InfFsPathError):
    """目录非空，无法删除。"""


class InfFsNotADirectoryError(InfFsPathError):
    """路径分量不是目录。"""


class InfFsIsADirectoryError(InfFsPathError):
    """目标路径是目录。"""


class InfFsAccessError(InfFsError):
    """访问控制层错误：权限拒绝。"""


class InfFsPermissionError(InfFsAccessError):
    """宿主或后端权限拒绝。"""


class InfFsReadOnlyError(InfFsAccessError):
    """只读挂载拒绝写操作。"""


class InfFsIOError(InfFsError):
    """未归类的后端 I/O 失败。"""


class InfFsCapabilityError(InfFsError):
    """能力获取语义错误：未知或不支持。"""


class InfFsUnknownCapabilityError(InfFsCapabilityError):
    """后端没有该能力的信息。"""


class InfFsUnsupportedCapabilityError(InfFsCapabilityError):
    """后端明确不支持该能力。"""
