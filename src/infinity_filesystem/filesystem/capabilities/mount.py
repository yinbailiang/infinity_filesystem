"""挂载能力：不透明句柄 + 处理器协议。

挂载不是全局特权：持有绑定目录的 ``WritableMountCapability`` 才能在其下
挂载/卸载；``ReadableMountCapability`` 可枚举该子树内的挂载点。
``MountEntry`` 只描述挂载点元数据，不暴露被挂载的文件系统对象本身。
"""

from abc import abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from types import TracebackType
from typing import ClassVar, Protocol, runtime_checkable

from ...path import StandardPath
from ..protocol import Capability, CapabilityHandler, FileSystem

__all__ = [
    'MountEntry',
    'ReadableMountCapability',
    'ReadableMountHandler',
    'WritableMountCapability',
    'WritableMountHandler',
]


@dataclass(frozen=True)
class MountEntry:
    """挂载点元数据：命名空间路径与是否只读。"""

    path: StandardPath
    readonly: bool


@runtime_checkable
class ReadableMountHandler(CapabilityHandler, Protocol):
    """挂载枚举处理器；``mounts()`` 返回挂载点。"""

    def mounts(self) -> Iterator[MountEntry]: ...


class ReadableMountCapability(Capability):
    """绑定目录的挂载枚举能力。"""

    kind: ClassVar[str] = 'readable-mount'

    @abstractmethod
    def __enter__(self) -> ReadableMountHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


@runtime_checkable
class WritableMountHandler(CapabilityHandler, Protocol):
    """挂载变更处理器；``mount``/``unmount`` 为操作。"""

    def mount(self, name: str, filesystem: FileSystem, readonly: bool) -> None: ...

    def unmount(self, name: str) -> None: ...


class WritableMountCapability(Capability):
    """绑定目录的挂载变更能力。"""

    kind: ClassVar[str] = 'writable-mount'

    @abstractmethod
    def __enter__(self) -> WritableMountHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
