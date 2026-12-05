"""InfFs 异常层次：与宿主 ``OSError`` 解耦的 VFS 错误契约。"""

from __future__ import annotations

from typing import Self

from .path import StandardPath

__all__ = [
    'InfFsAlreadyExistsError',
    'InfFsDirectoryNotEmptyError',
    'InfFsError',
    'InfFsIOError',
    'InfFsInvalidPathError',
    'InfFsIsADirectoryError',
    'InfFsMountConflictError',
    'InfFsMountNotFoundError',
    'InfFsNotADirectoryError',
    'InfFsNotFoundError',
    'InfFsPathEscapeError',
    'InfFsPermissionError',
    'InfFsReadOnlyError',
    'InfFsUnsupportedOperationError',
]


class InfFsError(Exception):
    """所有 VFS 错误的基类。"""

    path: StandardPath | None

    def __init__(self, message: str = '', *, path: StandardPath | None = None) -> None:
        super().__init__(message)
        self.path = path

    def with_path(self, path: StandardPath) -> Self:
        """返回携带新路径的同类异常（挂载层重定基用；新增字段时只需改这里）。"""
        return type(self)(str(self), path=path)


class InfFsInvalidPathError(InfFsError):
    """路径形式非法：相对路径、NUL、后端不允许的片段。"""


class InfFsMountNotFoundError(InfFsError):
    """没有挂载覆盖目标路径。"""


class InfFsMountConflictError(InfFsError):
    """挂载点冲突，或挂载构成环。"""


class InfFsPathEscapeError(InfFsError):
    """路径解析越出后端根。"""


class InfFsReadOnlyError(InfFsError):
    """只读挂载拒绝写操作。"""


class InfFsPermissionError(InfFsError):
    """宿主或后端权限拒绝。"""


class InfFsIOError(InfFsError):
    """未归类的后端 I/O 失败。"""


class InfFsNotFoundError(InfFsError):
    """目标路径不存在。"""


class InfFsAlreadyExistsError(InfFsError):
    """目标路径已存在。"""


class InfFsDirectoryNotEmptyError(InfFsError):
    """目录非空，无法删除。"""


class InfFsNotADirectoryError(InfFsError):
    """路径分量不是目录。"""


class InfFsIsADirectoryError(InfFsError):
    """目标路径是目录。"""


class InfFsUnsupportedOperationError(InfFsError):
    """后端不支持该操作。"""
