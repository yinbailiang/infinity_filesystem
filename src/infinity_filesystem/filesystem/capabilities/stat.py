"""``stat`` 能力：句柄携带 per-path 语义，处理器返回 per-call 快照。"""

from abc import abstractmethod
from types import TracebackType
from typing import ClassVar, Protocol, runtime_checkable

from ..protocol import Capability, CapabilityHandler
from .records import FileInfo, MtimeInfo

__all__ = ['StatCapability', 'StatHandler']


@runtime_checkable
class StatHandler(CapabilityHandler, Protocol):
    """``stat`` 处理器；``stat()`` 返回元数据快照。"""

    def stat(self) -> FileInfo: ...


class StatCapability(Capability):
    """绑定路径的 ``stat`` 能力；元数据：``mtime`` 语义。"""

    kind: ClassVar[str] = 'stat'

    @property
    @abstractmethod
    def mtime(self) -> MtimeInfo | None: ...

    @abstractmethod
    def __enter__(self) -> StatHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
