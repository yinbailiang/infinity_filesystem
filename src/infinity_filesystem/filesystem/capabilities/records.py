"""能力共用的枚举与记录。"""

from dataclasses import dataclass
from enum import StrEnum

__all__ = ['ClockKind', 'FileInfo', 'FileKind', 'MtimeInfo']


class ClockKind(StrEnum):
    """mtime 的时钟来源；``LOGICAL`` 不能当作墙上时间使用。"""

    WALL = 'wall'
    LOGICAL = 'logical'
    UNKNOWN = 'unknown'


class FileKind(StrEnum):
    """节点类型。"""

    FILE = 'file'
    DIRECTORY = 'directory'
    OTHER = 'other'


@dataclass(frozen=True)
class MtimeInfo:
    """mtime 的 per-path 语义；本次 stat 的当前值见 ``FileInfo.mtime_ns``。"""

    clock: ClockKind = ClockKind.UNKNOWN
    resolution_ns: int | None = None
    settable: bool = False


@dataclass(frozen=True)
class FileInfo:
    """``stat`` 的 per-call 结果；后端不提供的大小与时间留空。

    权限位不属于 ``stat`` 数据：POSIX mode 用 ``PosixModeReadCapability`` 读取，
    Windows ACL 用 ``AclReadCapability`` 读取。
    """

    name: str
    kind: FileKind
    size: int | None = None
    mtime_ns: int | None = None
