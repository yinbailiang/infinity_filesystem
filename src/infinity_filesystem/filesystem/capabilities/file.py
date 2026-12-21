"""文件内容能力：不透明句柄 + 处理器协议，读写等能力相互正交。

句柄携带元数据 ``root``（本次解析的 file 对象）与 ``pos`` 当前位置；操作全部在
处理器协议上：

- ``ReadableFileHandler.readinto(buffer) -> int``
- ``WritableFileHandler.write(data) -> int`` / ``append(data) -> int``
- ``SeekableFileHandler.seek(offset, whence) -> int`` / ``tell() -> int``
- ``TruncateFileHandler.truncate(size) -> None``

处理器协议只声明操作签名；后端实现能力接口时负责在 ``with`` 进入时激活资源、
退出时释放。
"""

from abc import abstractmethod
from collections.abc import Buffer
from inspect import Traceback
from typing import ClassVar, Protocol, runtime_checkable

from ..protocol import Capability, CapabilityHandler, File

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
    """文件读处理器；``readinto(buffer)`` 读入 buffer 并推进 ``pos``，``close()`` 幂等。"""

    def readinto(self, buffer: Buffer) -> int: ...

    def close(self) -> None: ...


class ReadableFileCapability(Capability):
    """绑定 ``root`` file 的读能力；元数据：``root`` / ``pos``。"""

    kind: ClassVar[str] = 'readable-file'

    @property
    @abstractmethod
    def root(self) -> File: ...

    @property
    @abstractmethod
    def pos(self) -> int: ...

    @abstractmethod
    def __enter__(self) -> ReadableFileHandler: ...

    @abstractmethod
    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None: ...


@runtime_checkable
class WritableFileHandler(CapabilityHandler, Protocol):
    """文件写处理器；``write`` 使用当前位置，``append`` 不读 ``pos``。"""

    def write(self, data: Buffer) -> int: ...

    def append(self, data: Buffer) -> int: ...


class WritableFileCapability(Capability):
    """绑定 ``root`` file 的写能力；与读能力正交。"""

    kind: ClassVar[str] = 'writable-file'

    @property
    @abstractmethod
    def root(self) -> File: ...

    @property
    @abstractmethod
    def pos(self) -> int: ...

    @abstractmethod
    def __enter__(self) -> WritableFileHandler: ...

    @abstractmethod
    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None: ...


@runtime_checkable
class SeekableFileHandler(CapabilityHandler, Protocol):
    """定位处理器；流式后端不提供。"""

    def seek(self, offset: int, whence: int) -> int: ...

    def tell(self) -> int: ...


class SeekableFileCapability(Capability):
    """可定位能力；缺少它只表示不能从外部改位置。"""

    kind: ClassVar[str] = 'seekable-file'

    @property
    @abstractmethod
    def root(self) -> File: ...

    @property
    @abstractmethod
    def pos(self) -> int: ...

    @abstractmethod
    def __enter__(self) -> SeekableFileHandler: ...

    @abstractmethod
    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None: ...


@runtime_checkable
class TruncateFileHandler(CapabilityHandler, Protocol):
    """截断处理器；``truncate(size)`` 扩展时补零。"""

    def truncate(self, size: int) -> None: ...


class TruncateFileCapability(Capability):
    """绑定 ``root`` file 的截断能力；要求文件可写。"""

    kind: ClassVar[str] = 'truncate-file'

    @property
    @abstractmethod
    def root(self) -> File: ...

    @property
    @abstractmethod
    def pos(self) -> int: ...

    @abstractmethod
    def __enter__(self) -> TruncateFileHandler: ...

    @abstractmethod
    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None: ...
