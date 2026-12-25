"""文件内容能力：不透明句柄 + 处理器协议，读写等能力相互正交。

句柄携带元数据 ``pos``（当前读写位置）；操作全部在处理器协议上：

- ``ReadableFileHandler.readinto(buffer) -> int``
- ``WritableFileHandler.write(data) -> int`` / ``append(data) -> int``
- ``SeekableFileHandler.seek(offset, whence) -> int`` / ``tell() -> int``
- ``TruncateFileHandler.truncate(size) -> None``

处理器协议只声明操作签名，不暴露 ``close()``；资源生命周期由能力的
``__enter__`` / ``__exit__`` 管理。
"""

from abc import abstractmethod
from collections.abc import Buffer
from types import TracebackType
from typing import ClassVar, Protocol, runtime_checkable

from ..protocol import Capability, CapabilityHandler

__all__ = [
    'ReadableFileCapability',
    'ReadableFileHandler',
    'SeekableFileCapability',
    'SeekableFileHandler',
    'TruncateFileCapability',
    'TruncateFileHandler',
    'WritableFileCapability',
    'WritableFileHandler',
]


@runtime_checkable
class ReadableFileHandler(CapabilityHandler, Protocol):
    """文件读处理器；``readinto(buffer)`` 读入 buffer 并推进 ``pos``。"""

    def readinto(self, buffer: Buffer) -> int: ...


class ReadableFileCapability(Capability):
    """文件读能力；元数据：``pos``。"""

    kind: ClassVar[str] = 'readable-file'

    @property
    @abstractmethod
    def pos(self) -> int: ...

    @abstractmethod
    def __enter__(self) -> ReadableFileHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


@runtime_checkable
class WritableFileHandler(CapabilityHandler, Protocol):
    """文件写处理器；``write`` 使用当前位置，``append`` 不读 ``pos``。"""

    def write(self, data: Buffer) -> int: ...

    def append(self, data: Buffer) -> int: ...


class WritableFileCapability(Capability):
    """文件写能力；元数据：``pos``；与读能力正交。"""

    kind: ClassVar[str] = 'writable-file'

    @property
    @abstractmethod
    def pos(self) -> int: ...

    @abstractmethod
    def __enter__(self) -> WritableFileHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


@runtime_checkable
class SeekableFileHandler(CapabilityHandler, Protocol):
    """定位处理器；流式后端不提供。"""

    def seek(self, offset: int, whence: int) -> int: ...

    def tell(self) -> int: ...


class SeekableFileCapability(Capability):
    """可定位能力；元数据：``pos``；缺少它只表示不能从外部改位置。"""

    kind: ClassVar[str] = 'seekable-file'

    @property
    @abstractmethod
    def pos(self) -> int: ...

    @abstractmethod
    def __enter__(self) -> SeekableFileHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


@runtime_checkable
class TruncateFileHandler(CapabilityHandler, Protocol):
    """截断处理器；``truncate(size)`` 扩展时补零。"""

    def truncate(self, size: int) -> None: ...


class TruncateFileCapability(Capability):
    """文件截断能力；元数据：``pos``；要求文件可写。"""

    kind: ClassVar[str] = 'truncate-file'

    @property
    @abstractmethod
    def pos(self) -> int: ...

    @abstractmethod
    def __enter__(self) -> TruncateFileHandler: ...

    @abstractmethod
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
