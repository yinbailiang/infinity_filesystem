"""刷写能力：句柄不携额外元数据，处理器负责 ``sync()``。"""

from abc import abstractmethod
from types import TracebackType
from typing import ClassVar, Protocol, runtime_checkable

from ..protocol import Capability, CapabilityHandler

__all__ = ['SyncCapability', 'SyncHandler']


@runtime_checkable
class SyncHandler(CapabilityHandler, Protocol):
    """刷写处理器；``sync()`` 保证此前的写入持久。"""

    def sync(self) -> None: ...


class SyncCapability(Capability):
    """绑定路径的刷写能力。"""

    kind: ClassVar[str] = 'sync'

    @abstractmethod
    def __enter__(self) -> SyncHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
