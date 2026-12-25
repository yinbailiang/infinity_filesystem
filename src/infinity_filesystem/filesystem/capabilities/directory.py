"""目录能力：不透明句柄 + 处理器协议，读（枚举）与写（变更）正交。

句柄携带元数据（``names`` / ``create_exclusive``），操作在处理器协议上：

- ``ReadableDirectoryHandler.entries()``
- ``WritableDirectoryHandler.create / replace / unlink / mkdir / rmdir / rename``

可写不等于可枚举；只注册需要的处理器协议即可。能力类只声明接口与元数据，
具体实现由后端提供。
"""

from abc import abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from types import TracebackType
from typing import ClassVar, Protocol, runtime_checkable

from ..protocol import Capability, CapabilityHandler
from .names import NameSemantics
from .records import FileKind

__all__ = [
    'DirectoryEntry',
    'ReadableDirectoryCapability',
    'ReadableDirectoryHandler',
    'WritableDirectoryCapability',
    'WritableDirectoryHandler',
]


@dataclass(frozen=True)
class DirectoryEntry:
    """目录条目的轻量描述：名字与节点类型。"""

    name: str
    kind: FileKind


@runtime_checkable
class ReadableDirectoryHandler(CapabilityHandler, Protocol):
    """目录枚举处理器；``entries()`` 返回枚举时快照的迭代器。"""

    def entries(self) -> Iterator[DirectoryEntry]: ...


class ReadableDirectoryCapability(Capability):
    """目录读能力；元数据：``names``。"""

    kind: ClassVar[str] = 'readable-directory'

    @property
    @abstractmethod
    def names(self) -> NameSemantics: ...

    @abstractmethod
    def __enter__(self) -> ReadableDirectoryHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


@runtime_checkable
class WritableDirectoryHandler(CapabilityHandler, Protocol):
    """目录变更处理器；方法签名见能力文档。"""

    def create(self, name: str, data: bytes) -> None: ...

    def replace(self, name: str, data: bytes) -> None: ...

    def unlink(self, name: str) -> None: ...

    def mkdir(self, name: str) -> None: ...

    def rmdir(self, name: str) -> None: ...

    def rename(self, old: str, new: str) -> None: ...


class WritableDirectoryCapability(Capability):
    """目录写能力；元数据：``names`` / ``create_exclusive``。"""

    kind: ClassVar[str] = 'writable-directory'

    @property
    @abstractmethod
    def names(self) -> NameSemantics: ...

    @property
    @abstractmethod
    def create_exclusive(self) -> bool: ...

    @abstractmethod
    def __enter__(self) -> WritableDirectoryHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
