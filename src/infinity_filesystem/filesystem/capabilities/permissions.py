"""权限能力：不透明句柄 + 处理器协议，按平台语义拆分。

POSIX 的权限描述符是 ``mode``（``int``）；Windows 是 DACL（SDDL 字符串）。
两者各成一对读写能力，平台后端只实现自己语义下的处理器协议。
"""

from abc import abstractmethod
from types import TracebackType
from typing import ClassVar, Protocol, runtime_checkable

from ..protocol import Capability, CapabilityHandler

__all__ = [
    'AclReadCapability',
    'AclReadHandler',
    'AclWriteCapability',
    'AclWriteHandler',
    'PosixModeReadCapability',
    'PosixModeReadHandler',
    'PosixModeWriteCapability',
    'PosixModeWriteHandler',
]


@runtime_checkable
class PosixModeReadHandler(CapabilityHandler, Protocol):
    def read_mode(self) -> int: ...


class PosixModeReadCapability(Capability):
    """读取 POSIX 权限位；``read_mode()`` 返回 ``0o7777`` 范围内的 mode。"""

    kind: ClassVar[str] = 'posix_mode_read'

    @abstractmethod
    def __enter__(self) -> PosixModeReadHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


@runtime_checkable
class PosixModeWriteHandler(CapabilityHandler, Protocol):
    def chmod(self, mode: int) -> None: ...


class PosixModeWriteCapability(Capability):
    """修改 POSIX 权限位；``chmod(mode)`` 设置 mode（含特殊位）。"""

    kind: ClassVar[str] = 'posix_mode_write'

    @abstractmethod
    def __enter__(self) -> PosixModeWriteHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


@runtime_checkable
class AclReadHandler(CapabilityHandler, Protocol):
    def read_sddl(self) -> str: ...


class AclReadCapability(Capability):
    """读取 Windows DACL；``read_sddl()`` 返回 SDDL 字符串。"""

    kind: ClassVar[str] = 'acl_read'

    @abstractmethod
    def __enter__(self) -> AclReadHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


@runtime_checkable
class AclWriteHandler(CapabilityHandler, Protocol):
    def write_sddl(self, sddl: str) -> None: ...


class AclWriteCapability(Capability):
    """替换 Windows DACL；``write_sddl(sddl)`` 接收完整 SDDL 字符串。"""

    kind: ClassVar[str] = 'acl_write'

    @abstractmethod
    def __enter__(self) -> AclWriteHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
