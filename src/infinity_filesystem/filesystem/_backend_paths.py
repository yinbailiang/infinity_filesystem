"""后端本地路径的共享校验与能力探测。"""

from __future__ import annotations

from ..errors import InfFsInvalidPathError
from ..path import StandardPath

__all__ = ['is_case_sensitive', 'split_backend_path']


def is_case_sensitive(fs: object) -> bool:
    """后端是否区分大小写；未声明 ``case_sensitive`` 时视为区分（保守）。"""
    return bool(getattr(fs, 'case_sensitive', True))


def split_backend_path(path: StandardPath) -> tuple[str, ...]:
    """校验后端本地绝对路径并返回分量（不含根）。"""
    if not path.is_absolute():
        raise InfFsInvalidPathError('后端路径必须是绝对路径', path=path)
    if '\x00' in str(path):
        raise InfFsInvalidPathError('路径不得包含 NUL', path=path)
    parts = path.parts[1:]
    if '..' in parts:
        raise InfFsInvalidPathError('后端路径不得包含 ..', path=path)
    return parts
