"""目录条目名语义：等价键与合法性，以行为而非枚举描述。"""

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from ...errors import InfFsInvalidPathError

__all__ = ['CASEFOLD_NAMES', 'NFD_CASEFOLD_NAMES', 'POSIX_NAMES', 'WINDOWS_NAMES', 'NameSemantics']


@dataclass(frozen=True)
class NameSemantics:
    """目录的条目名语义。

    - ``fold``：等价键。``fold(a) == fold(b)`` 当且仅当两个名字指向同一目录项；
      大小写折叠、Unicode 归一化与兼容等价都表达在此，大小写敏感就是恒等函数。
    - ``validate``：合法性。非法名字抛 :class:`InfFsInvalidPathError`；
      字符集限制、保留名与长度限制都表达在此。
    """

    fold: Callable[[str], str]
    validate: Callable[[str], None]


def _posix_validate(name: str) -> None:
    if not name or name in {'.', '..'} or '/' in name or '\x00' in name:
        raise InfFsInvalidPathError('条目名必须是单个路径分量且不含 NUL')
    if len(name.encode()) > 255:
        raise InfFsInvalidPathError('条目名超过 255 字节（常见 NAME_MAX）')


_WINDOWS_FORBIDDEN = frozenset('<>:"\\|?*')
_WINDOWS_RESERVED = frozenset(
    [
        'CON',
        'PRN',
        'AUX',
        'NUL',
        *(f'COM{index}' for index in range(1, 10)),
        *(f'LPT{index}' for index in range(1, 10)),
    ]
)


def _windows_fold(name: str) -> str:
    return name.rstrip(' .').casefold()


def _windows_validate(name: str) -> None:
    _posix_validate(name)
    if any(char in _WINDOWS_FORBIDDEN for char in name):
        raise InfFsInvalidPathError('条目名包含 Windows 不允许的字符')
    if any(ord(char) < 0x20 for char in name):
        raise InfFsInvalidPathError('条目名包含控制字符')
    if name.rstrip(' .').split('.')[0].upper() in _WINDOWS_RESERVED:
        raise InfFsInvalidPathError('条目名是 Windows 保留设备名')


POSIX_NAMES = NameSemantics(fold=lambda name: name, validate=_posix_validate)
CASEFOLD_NAMES = NameSemantics(fold=str.casefold, validate=_posix_validate)
NFD_CASEFOLD_NAMES = NameSemantics(
    fold=lambda name: unicodedata.normalize('NFD', name).casefold(), validate=_posix_validate
)
WINDOWS_NAMES = NameSemantics(fold=_windows_fold, validate=_windows_validate)
