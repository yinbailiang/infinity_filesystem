"""文件能力的流式助手：便利形态建立在 ``readinto`` / ``write`` 原语之上。"""

from __future__ import annotations

from collections.abc import Buffer, Iterable, Iterator

from .capabilities import Cursor, ReadableFileCapability, WritableFileCapability

__all__ = ['read_all', 'read_chunks', 'write_all']


def read_chunks(
    readable: ReadableFileCapability,
    cursor: Cursor,
    *,
    size: int = 64 * 1024,
) -> Iterator[bytes]:
    """惰性地从游标当前位置读到 EOF，每次产出不超过 ``size`` 字节。"""
    if size <= 0:
        raise ValueError('chunk size 必须为正')
    while True:
        buffer = bytearray(size)
        count = readable.readinto(cursor, buffer)
        if count == 0:
            return
        yield bytes(buffer[:count])


def read_all(readable: ReadableFileCapability, cursor: Cursor, *, size: int = 64 * 1024) -> bytes:
    """从游标当前位置读到 EOF，返回完整内容。"""
    return b''.join(read_chunks(readable, cursor, size=size))


def write_all(writable: WritableFileCapability, cursor: Cursor, chunks: Iterable[Buffer]) -> int:
    """依次写入所有分块，返回总字节数。"""
    total = 0
    for chunk in chunks:
        total += writable.write(cursor, chunk)
    return total
