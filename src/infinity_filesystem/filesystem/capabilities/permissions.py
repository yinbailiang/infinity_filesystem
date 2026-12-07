"""权限能力：权限描述符的读写，按平台语义拆分。

POSIX 的权限描述符是 ``mode``（``int``，含 setuid/setgid/sticky）；Windows 是 DACL
（以 SDDL 字符串表示）。两者无法互换，因此各成一对读写能力：平台后端只注册自己
语义下的 handler，另一种能力自然 probe 为 ``Unsupported``。
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from ..protocol import Capability

__all__ = [
    'AclReadCapability',
    'AclWriteCapability',
    'PosixModeReadCapability',
    'PosixModeWriteCapability',
]


@dataclass(frozen=True, kw_only=True)
class PosixModeReadCapability(Capability):
    """读取 POSIX 权限位；``read_mode()`` 返回 ``0o7777`` 范围内的 mode。"""

    kind: str = 'posix_mode_read'
    read_mode: Callable[[], int] = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class PosixModeWriteCapability(Capability):
    """修改 POSIX 权限位；``chmod(mode)`` 设置 mode（含 setuid/setgid/sticky）。"""

    kind: str = 'posix_mode_write'
    chmod: Callable[[int], None] = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class AclReadCapability(Capability):
    """读取 Windows DACL；``read_sddl()`` 返回 SDDL 字符串。"""

    kind: str = 'acl_read'
    read_sddl: Callable[[], str] = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class AclWriteCapability(Capability):
    """替换 Windows DACL；``write_sddl(sddl)`` 接收完整 SDDL 字符串。"""

    kind: str = 'acl_write'
    write_sddl: Callable[[str], None] = field(repr=False)
