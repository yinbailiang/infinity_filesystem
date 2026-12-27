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
        'COM\u00b9',
        'COM\u00b2',
        'COM\u00b3',
        'LPT\u00b9',
        'LPT\u00b2',
        'LPT\u00b3',
    ]
)
_WINDOWS_NAME_MAX_UTF16 = 255

# NTFS 的 $UpCase 表（Windows build 26100；ReactOS 的 UPCASE_TABLE 与新建卷
# $UpCase 一致）是 Unicode 5.1 时代的简单“成对”大写映射：逐 UTF-16 码元、仅 BMP、
# 1:1、无多字符展开、无归一化。Unicode 5.2 之后新增的大小写对（源或目标任一后增）
# 在表中保持恒等；下面列出这些码点（十六进制，`-` 表示闭区间），使 fold 与真实
# NTFS 表一致，而不是跟随 Python 自带的 Unicode 版本。
_WINDOWS_POST_51_RANGES = (
    '019B 023F-0240 0252 025C 0261 0264-0266 026A 026C 0282 0287 029D-029E 03F3 0525 0527 '
    '0529 052B 052D 052F 10D0-10FA 10FD-10FF 13F8-13FD 1C8A 1D8E 2C5F 2CEC 2CEE 2CF3 2D27 2D2D '
    'A661 A699 A69B A791 A793-A794 A797 A799 A79B A79D A79F A7A1 A7A3 A7A5 A7A7 A7A9 A7B5 A7B7 '
    'A7B9 A7BB A7BD A7BF A7C1 A7C3 A7C8 A7CA A7CD A7CF A7D1 A7D3 A7D5 A7D7 A7D9 A7DB A7F6 AB53 '
    'AB70-ABBF'
)


def _windows_post_51_codepoints() -> frozenset[int]:
    code_points: set[int] = set()
    for token in _WINDOWS_POST_51_RANGES.split():
        low, _, high = token.partition('-')
        code_points.update(range(int(low, 16), int(high or low, 16) + 1))
    return frozenset(code_points)


_WINDOWS_POST_51 = _windows_post_51_codepoints()


def _windows_simple_upcase(char: str) -> str:
    """单个 UTF-16 码元的 NTFS 简单大写：仅当大小写能唯一配对回来时才映射。"""
    codepoint = ord(char)
    if codepoint > 0xFFFF or codepoint in _WINDOWS_POST_51:
        return char
    upper = char.upper()
    if len(upper) == 1 and upper.lower() == char:
        return upper
    title = char.title()
    if len(title) == 1 and title.lower() == char:
        return title
    return char


def _windows_fold(name: str) -> str:
    """Win32 名称等价键：Win32 去尾随点/空格 + NTFS 简单大写，不做归一化。

    Windows 不规范化文件名：NFC 与 NFD 是不同目录项；也不是完整 casefold：
    ``ß`` 不等价 ``SS``、``µ`` 不等价 ``μ``、``ς`` 不等价 ``σ``、连字 ``ﬁ`` 不等价 ``fi``。
    """
    return ''.join(_windows_simple_upcase(char) for char in name.rstrip(' .'))


def _windows_validate(name: str) -> None:
    if not name or name in {'.', '..'} or '/' in name or '\x00' in name:
        raise InfFsInvalidPathError('条目名必须是单个路径分量且不含 NUL')
    if any(char in _WINDOWS_FORBIDDEN for char in name):
        raise InfFsInvalidPathError('条目名包含 Windows 不允许的字符')
    if any(ord(char) < 0x20 for char in name):
        raise InfFsInvalidPathError('条目名包含控制字符')
    if len(name.encode('utf-16-le', 'surrogatepass')) // 2 > _WINDOWS_NAME_MAX_UTF16:
        raise InfFsInvalidPathError('条目名超过 255 个 UTF-16 码元（NTFS 限制）')
    if _windows_fold(name).split('.')[0] in _WINDOWS_RESERVED:
        raise InfFsInvalidPathError('条目名是 Windows 保留设备名')


POSIX_NAMES = NameSemantics(fold=lambda name: name, validate=_posix_validate)
CASEFOLD_NAMES = NameSemantics(fold=str.casefold, validate=_posix_validate)
NFD_CASEFOLD_NAMES = NameSemantics(
    fold=lambda name: unicodedata.normalize('NFD', name).casefold(), validate=_posix_validate
)
WINDOWS_NAMES = NameSemantics(fold=_windows_fold, validate=_windows_validate)
