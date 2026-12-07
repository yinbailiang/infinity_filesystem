"""文件内容能力：正交的读、写、定位、截断能力，流式默认。

与内核 ``read(fd, buf, count)`` / ``write(fd, buf, count)`` 同形态：
- ``readinto(cursor, buffer) -> int``：读入调用方 buffer 并推进游标，0 = EOF；
- ``write(cursor, data: Buffer) -> int``：接受任意 bytes-like，后端自己拷贝；
- ``append(cursor, data: Buffer)``：写永远在 EOF，写后把游标更新为新 EOF。

能力操作接收调用方创建的 ``Cursor``（对齐 ``struct file`` 的 ``f_pos``）：
同一次打开的读、写、定位共享同一个游标。流式后端（无定位能力）同样维护
游标位置，只是不提供 ``SeekableFileCapability``。字段即 API，签名无默认值。

``Cursor.owner`` 是能力所属对象的标识；实现应以 ``is`` 校验，防止把 A 对象
的游标喂给 B 对象。“读到底”等便利形态在助手层（``read_all`` / ``read_chunks``）。
"""

from collections.abc import Buffer, Callable
from dataclasses import dataclass, field

from ..protocol import Capability
from .records import Cursor

__all__ = [
    'ReadableFileCapability',
    'SeekableFileCapability',
    'TruncateFileCapability',
    'WritableFileCapability',
]


@dataclass(frozen=True, kw_only=True)
class ReadableFileCapability(Capability):
    """绑定文件路径的读能力。

    ``readinto(cursor, buffer)`` 从游标位置读入 ``buffer`` 并推进游标，
    返回读取字节数（0 = EOF）。
    """

    kind: str = 'readable-file'
    owner: object = field(repr=False, compare=False)
    readinto: Callable[[Cursor, Buffer], int] = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class WritableFileCapability(Capability):
    """绑定文件路径的写能力；与读能力正交。

    ``write(cursor, data)`` 从游标位置写入并推进游标；``append(cursor, data)``
    **不读取**游标位置（写入永远落在 EOF），写入后把游标更新为新 EOF
    （O_APPEND 语义，因此 cursor 是输出参数）。两者都接受 bytes-like。
    """

    kind: str = 'writable-file'
    owner: object = field(repr=False, compare=False)
    write: Callable[[Cursor, Buffer], int] = field(repr=False)
    append: Callable[[Cursor, Buffer], int] = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class SeekableFileCapability(Capability):
    """可定位能力；流式对象不提供。

    ``seek(cursor, offset, whence)`` 移动游标并返回新位置；
    ``tell(cursor)`` 返回当前位置。

    注意语义边界：读写操作总会推进游标；缺少本能力只表示**无法从外部改位置**
    以及无法提供 ``SEEK_END`` 计算，并不代表位置不会变化。
    """

    kind: str = 'seekable-file'
    owner: object = field(repr=False, compare=False)
    seek: Callable[[Cursor, int, int], int] = field(repr=False)
    tell: Callable[[Cursor], int] = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class TruncateFileCapability(Capability):
    """绑定文件路径的截断能力；与 POSIX 一致，要求文件可写。

    ``truncate(size)`` 把文件长度调整为 ``size`` 字节（扩展补零）。
    """

    kind: str = 'truncate-file'
    truncate: Callable[[int], None] = field(repr=False)
